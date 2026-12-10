from __future__ import annotations

import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from html import unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import pytest

from core.jobs import JobStore
from core.lifecycle import RuntimeLifecycle
from core.recovery import OperationRecoveryJournal
from core.workflows import StepDefinition, WorkflowDefinition, WorkflowStore
from scripts import supervisor as module
from scripts.supervisor import Supervisor, make_panel, restart_delay


def close_logger(supervisor: Supervisor) -> None:
    for logger in (supervisor.logger, supervisor.transport_logger):
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def _file_text_is(path: Path, expected: str) -> bool:
    try:
        return path.is_file() and path.read_text(encoding="utf-8") == expected
    except (OSError, UnicodeError):
        return False


def test_restart_backoff() -> None:
    assert [restart_delay(i) for i in range(1, 7)] == [5, 10, 30, 60, 60, 60]


def test_console_interrupt_requests_graceful_then_forced_shutdown(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    try:
        assert supervisor.request_console_shutdown(source="ctrl_c") is False
        assert "source=ctrl_c" in (tmp_path / "supervisor.log").read_text(encoding="utf-8")
        assert supervisor.stop.is_set()
        assert not supervisor.force_stop.is_set()
        assert not (tmp_path / "panel-stop.json").exists()
        assert "Press Ctrl+C again to force exit" in capsys.readouterr().out

        assert supervisor.request_console_shutdown() is True
        assert supervisor.stop.is_set()
        assert supervisor.force_stop.is_set()
        assert "Force stopping ComputerPilot" in capsys.readouterr().out
    finally:
        close_logger(supervisor)


@pytest.mark.parametrize("source", ["console_close", "logoff", "system_shutdown", "ctrl_break"])
def test_forced_console_shutdown_records_source(tmp_path: Path, source: str) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    try:
        assert supervisor.request_console_shutdown(force_immediate=True, source=source)
        assert supervisor.force_stop.is_set()
        assert f"Forced console shutdown requested source={source}" in (
            tmp_path / "supervisor.log"
        ).read_text(encoding="utf-8")
    finally:
        close_logger(supervisor)


def test_first_console_stop_preserves_configured_drain_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor(
        [], readiness_url=None, state_dir=tmp_path,
        drain_timeout=5, watchdog_drain_timeout=0.2,
    )
    deadlines: list[float] = []

    class RunningProcess:
        def poll(self) -> None:
            return None

    def write_control(_path: Path, _command: str, _request_id: str, deadline: float) -> None:
        deadlines.append(deadline)

    def force_after_first_poll(_path: Path) -> None:
        supervisor.force_stop.set()
        return None

    monkeypatch.setattr(supervisor, "_write_lifecycle_control", write_control)
    monkeypatch.setattr(supervisor, "_read_lifecycle_status", force_after_first_poll)
    started = time.time()
    try:
        result = supervisor.drain_runtime(
            RunningProcess(),  # type: ignore[arg-type]
            reason="user_stop",
            control_path=tmp_path / "control.json",
            status_path=tmp_path / "status.json",
        )
        assert len(deadlines) == 1
        assert 4.5 <= deadlines[0] - started <= 5.5
        assert result["forced"] is True
    finally:
        close_logger(supervisor)


def test_console_interrupt_is_safe_while_supervisor_lock_is_held(tmp_path: Path) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    finished = threading.Event()

    def request_shutdown() -> None:
        with supervisor.lock:
            supervisor.request_console_shutdown()
        finished.set()

    thread = threading.Thread(target=request_shutdown, daemon=True)
    try:
        thread.start()
        assert finished.wait(1.0)
        assert supervisor.stop.is_set()
    finally:
        close_logger(supervisor)


def test_forced_console_interrupt_aborts_runtime_drain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path, drain_timeout=5)

    class FakeProcess:
        def poll(self) -> None:
            return None

    monkeypatch.setattr(supervisor, "_write_lifecycle_control", lambda *args: None)
    monkeypatch.setattr(
        supervisor,
        "_read_lifecycle_status",
        lambda path: {
            "schema_version": 1,
            "request_id": "different-request",
            "state": "RUNNING",
            "active_mutations": 1,
        },
    )
    supervisor.force_stop.set()
    started = time.monotonic()
    try:
        result = supervisor.drain_runtime(
            FakeProcess(),  # type: ignore[arg-type]
            reason="user_stop",
            control_path=tmp_path / "control.json",
            status_path=tmp_path / "status.json",
        )
        assert result["forced"] is True
        assert result["drained"] is False
        assert result["timed_out"] is False
        assert time.monotonic() - started < 0.5
    finally:
        close_logger(supervisor)


def test_supervisor_snapshot_exposes_timing_events_and_errors(tmp_path: Path) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    try:
        started_at = supervisor.state_snapshot()["supervisor_started_at"]
        supervisor.event("Runtime started pid=123 restart_count=0")
        supervisor.event(json.dumps({
            "level": "ERROR",
            "component": "runtime",
            "msg": "startup failed",
            "error": "boom",
        }))
        runtime_started_at = time.time() - 3
        supervisor.set_state(
            state="running",
            runtime_started_at=runtime_started_at,
            last_runtime_started_at=runtime_started_at,
            runtime_generation=1,
        )

        snapshot = supervisor.state_snapshot()

        assert snapshot["supervisor_started_at"] == started_at
        assert snapshot["supervisor_uptime_seconds"] >= 0
        assert snapshot["runtime_uptime_seconds"] >= 3
        assert snapshot["last_state_change_at"] >= started_at
        assert snapshot["last_event_at"] is not None
        assert snapshot["event_count"] == 2
        assert snapshot["error_count"] == 1
        assert len(snapshot["recent_events"]) == 2
        assert snapshot["recent_events"][-1]["level"] == "ERROR"
        assert snapshot["recent_events"][-1]["component"] == "runtime"
        assert snapshot["recent_errors"][-1]["message"].endswith("startup failed | boom")
        assert snapshot["last_error"].endswith("startup failed | boom")
    finally:
        close_logger(supervisor)


def test_supervisor_treats_canceled_controlplane_response_retry_as_warning(tmp_path: Path) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    try:
        supervisor.event(json.dumps({
            "level": "ERROR",
            "component": "dispatcher",
            "msg": "failed to post error response to control plane",
            "error": "controlplane responder: retry wait: context canceled",
        }))

        snapshot = supervisor.state_snapshot()

        assert snapshot["event_count"] == 1
        assert snapshot["error_count"] == 0
        assert snapshot["recent_errors"] == []
        assert snapshot["last_error"] is None
        assert snapshot["recent_events"][-1]["level"] == "WARN"
        assert snapshot["recent_events"][-1]["component"] == "dispatcher"
        assert snapshot["recent_events"][-1]["message"] == (
            "WARN dispatcher: failed to post error response to control plane"
            " | controlplane responder: retry wait: context canceled"
        )
    finally:
        close_logger(supervisor)


def test_supervisor_keeps_other_controlplane_post_failures_as_errors(tmp_path: Path) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    try:
        supervisor.event(json.dumps({
            "level": "ERROR",
            "component": "dispatcher",
            "msg": "failed to post error response to control plane",
            "error": "controlplane responder: unexpected status 503",
        }))

        snapshot = supervisor.state_snapshot()

        assert snapshot["error_count"] == 1
        assert snapshot["recent_events"][-1]["level"] == "ERROR"
        assert snapshot["recent_errors"][-1]["message"].endswith("unexpected status 503")
    finally:
        close_logger(supervisor)


def test_process_snapshot_tolerates_process_table_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    supervisor.set_state(pid=12345)

    class BrokenParent:
        pid = 12345

        def children(self, *, recursive: bool = False) -> list[object]:
            raise OSError(1455, "The paging file is too small for this operation to complete")

        def name(self) -> str:
            return "runtime.exe"

        def status(self) -> str:
            return "running"

    monkeypatch.setattr(module.psutil, "Process", lambda pid: BrokenParent())
    try:
        snapshot = supervisor.process_snapshot()
        assert snapshot == {
            "active_processes": [{"pid": 12345, "name": "runtime.exe", "status": "running", "role": "runtime"}],
            "process_count": 1,
        }
        assert any("Process-tree inspection degraded" in line for line in supervisor.state_snapshot()["logs"])
    finally:
        close_logger(supervisor)


def test_cleanup_falls_back_to_popen_when_psutil_is_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)

    class FakeProcess:
        pid = 54321

        def __init__(self) -> None:
            self.alive = True
            self.kill_calls = 0
            self.returncode: int | None = None

        def poll(self) -> int | None:
            return None if self.alive else self.returncode

        def kill(self) -> None:
            self.kill_calls += 1
            self.alive = False
            self.returncode = 1

        def wait(self, timeout: float | None = None) -> int:
            self.alive = False
            self.returncode = 1
            return 1

    def broken_process(pid: int) -> object:
        raise OSError(1455, "The paging file is too small for this operation to complete")

    monkeypatch.setattr(module.psutil, "Process", broken_process)
    process = FakeProcess()
    try:
        supervisor.cleanup(process)  # type: ignore[arg-type]
        assert process.kill_calls == 1
        assert process.poll() == 1
        assert supervisor.owned == {}
        assert any("Could not inspect runtime root" in line for line in supervisor.state_snapshot()["logs"])
    finally:
        close_logger(supervisor)


def test_cleanup_fallback_releases_runtime_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    ready = tmp_path / "ready.txt"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])

    code = (
        "import socket,time;from pathlib import Path;"
        f"s=socket.socket();s.bind(('127.0.0.1',{port}));s.listen();"
        f"Path({str(ready)!r}).write_text('ready');time.sleep(30)"
    )
    process = subprocess.Popen([sys.executable, "-c", code], cwd=tmp_path)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not ready.exists():
            time.sleep(0.02)
        assert ready.exists()

        def broken_process(pid: int) -> object:
            raise OSError(1455, "The paging file is too small for this operation to complete")

        monkeypatch.setattr(module.psutil, "Process", broken_process)
        supervisor.cleanup(process)
        assert process.poll() is not None

        bind_deadline = time.monotonic() + 5
        while True:
            try:
                with socket.socket() as rebound:
                    rebound.bind(("127.0.0.1", port))
                break
            except OSError:
                if time.monotonic() >= bind_deadline:
                    raise
                time.sleep(0.05)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        close_logger(supervisor)


def test_supervisor_survives_transient_children_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original_children = module.psutil.Process.children
    failures = 0

    def flaky_children(self: object, recursive: bool = False) -> list[object]:
        nonlocal failures
        if threading.current_thread() is thread and failures == 0:
            failures += 1
            raise OSError(1455, "The paging file is too small for this operation to complete")
        return original_children(self, recursive=recursive)

    code = (
        "import os,time;from pathlib import Path;"
        "h=Path(os.environ['MCP_HEARTBEAT_FILE']);"
        "h.write_text(str(os.getpid()));"
        "time.sleep(30)"
    )
    supervisor = Supervisor([sys.executable, "-c", code], readiness_url=None, state_dir=tmp_path, grace=2, interval=0.03)
    thread = threading.Thread(target=supervisor.run)
    monkeypatch.setattr(module.psutil.Process, "children", flaky_children)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            snapshot = supervisor.state_snapshot()
            if snapshot["state"] == "running":
                break
            time.sleep(0.03)
        else:
            raise AssertionError(supervisor.state_snapshot())
        assert failures == 1
        assert snapshot["restart_count"] == 0
        assert any("Could not enumerate runtime children" in line for line in snapshot["logs"])
    finally:
        supervisor.stop.set()
        thread.join(timeout=10)
        close_logger(supervisor)
    assert not thread.is_alive()


def test_watchdog_recovers_hung_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "restart_delay", lambda failures: 0)
    counter = tmp_path / "attempts"
    code = f"""
import os
import time
from pathlib import Path

p = Path({str(counter)!r})
n = int(p.read_text()) + 1 if p.exists() else 1
p.write_text(str(n))
h = Path(os.environ["MCP_HEARTBEAT_FILE"])
if n == 1:
    time.sleep(60)
while True:
    h.write_text(str(os.getpid()))
    time.sleep(0.03)
"""
    supervisor = Supervisor([sys.executable, "-c", code], readiness_url=None, state_dir=tmp_path, grace=3.0, interval=0.03)
    thread = threading.Thread(target=supervisor.run)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            snapshot = supervisor.snapshot()
            if snapshot["restart_count"] >= 1 and snapshot["state"] == "running":
                break
            time.sleep(0.03)
        else:
            raise AssertionError(supervisor.snapshot())
        assert counter.read_text() == "2"
        assert any("watchdog_unhealthy" in message for message in snapshot["logs"])
        assert "Runtime startup failed reason=watchdog_unhealthy restart_count=0" in snapshot["logs"]
        assert snapshot["local_startup_status"] == "ready"
        assert snapshot["local_startup_failure_reason"] is None
    finally:
        supervisor.stop.set()
        thread.join(timeout=10)
    assert not thread.is_alive()
    assert not supervisor.heartbeat.exists()


def test_startup_launch_failure_is_visible_before_retry(tmp_path: Path) -> None:
    supervisor = Supervisor(
        [str(tmp_path / "missing-runtime.exe")], readiness_url=None, state_dir=tmp_path,
    )
    thread = threading.Thread(target=supervisor.run)
    thread.start()
    try:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = supervisor.state_snapshot()
            if state["state"] == "retrying":
                break
            time.sleep(0.02)
        else:
            raise AssertionError(supervisor.state_snapshot())
        assert state["pid"] is None
        assert state["mcp_healthy"] is False
        assert state["local_startup_status"] == "failed"
        assert state["local_startup_failure_reason"] == "runtime_launch_failed"
        assert any("Runtime launch failed: FileNotFoundError" in line for line in state["logs"])
    finally:
        supervisor.stop.set()
        thread.join(timeout=10)
    assert not thread.is_alive()


def test_local_http_readiness_rejects_a_stale_listener(tmp_path: Path) -> None:
    class StaleGeneration(BaseHTTPRequestHandler):
        def do_HEAD(self) -> None:
            if self.path.endswith("/slow"):
                for _ in range(40):
                    try:
                        self.wfile.write(b" ")
                    except OSError:
                        break
                    time.sleep(0.05)
                return
            self.send_response(204)
            self.send_header("X-ComputerPilot-Generation", "previous-generation")
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), StaleGeneration)
    thread = threading.Thread(target=server.serve_forever)
    supervisor = Supervisor(
        [], readiness_url=None, local_http_port=server.server_port, state_dir=tmp_path,
    )
    supervisor.heartbeat.touch()
    thread.start()
    try:
        assert not supervisor.healthy("new-generation", "/.computerpilot/ready/new-generation")
        state = supervisor.state_snapshot()
        assert state["mcp_healthy"] is True
        assert state["local_http_ready"] is False
        assert state["tunnel_healthy"] is None
        started = time.monotonic()
        assert not supervisor.healthy("new-generation", "/.computerpilot/ready/slow")
        assert time.monotonic() - started < 1.5
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        close_logger(supervisor)


def test_supervised_local_http_waits_for_current_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(module, "audit_action", lambda *args, **kwargs: None)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    # Use the real entry point with isolated storage and a loopback-only test port.
    code = (
        "from dataclasses import replace;from pathlib import Path;import core.config;"
        f"state=Path({str(tmp_path)!r});"
        "core.config.SETTINGS=replace(core.config.SETTINGS,state_dir=state/'child',memory_dir=state/'memory');"
        "from main import main;"
        f"raise SystemExit(main(['--transport','streamable-http','--port',{str(port)!r}]))"
    )
    supervisor = Supervisor(
        [sys.executable, "-c", code], readiness_url=None, local_http_port=port,
        state_dir=tmp_path / "supervisor", grace=5, interval=0.04,
    )
    thread = threading.Thread(target=supervisor.run)
    thread.start()
    try:
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            state = supervisor.state_snapshot()
            if state["state"] == "running":
                break
            time.sleep(0.04)
        else:
            raise AssertionError(supervisor.state_snapshot())
        assert state["runtime_generation"] == 1
        assert state["local_startup_status"] == "ready"
        assert state["local_http_ready"] is True
        assert state["tunnel_healthy"] is None
    finally:
        supervisor.stop.set()
        thread.join(timeout=10)
    assert not thread.is_alive()


def test_panel_suppresses_expected_client_disconnect_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    panel = make_panel(supervisor, 0)
    thread = threading.Thread(target=panel.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{panel.server_port}"

    def aborting_write(_writer: Any, _data: bytes) -> int:
        raise ConnectionAbortedError(10053, "client disconnected")

    writer_type = vars(socketserver)["_SocketWriter"]
    monkeypatch.setattr(writer_type, "write", aborting_write)
    try:
        with pytest.raises(ConnectionError):
            urllib.request.urlopen(base + "/api/summary", timeout=2)
        assert "ConnectionAbortedError" not in capsys.readouterr().err
    finally:
        panel.shutdown()
        thread.join(timeout=5)
        panel.server_close()
        close_logger(supervisor)


def test_panel_status_controls_and_cross_origin_rejection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    panel = make_panel(supervisor, 0)
    thread = threading.Thread(target=panel.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{panel.server_port}"
    try:
        with urllib.request.urlopen(base) as response:
            html = response.read().decode()
        token = re.search(r"const token='([^']+)'", html)
        assert token
        assert '<html lang="en" dir="ltr">' in html
        assert "ComputerPilot MCP Control Panel" in html
        assert "System & Build Identity" in unescape(html)
        assert "Resource Budgets" in html
        assert "Transport History" in html
        assert "Recovery Center" in html
        assert "Workflow Dashboard" in html
        assert "Recent Operations" in html
        assert 'id="auditFilter"' in html
        assert 'id="auditSearch"' in html
        assert 'id="auditPrev"' in html
        assert 'id="auditNext"' in html
        assert 'id="auditModal"' in html
        assert 'id="auditCopy"' in html
        assert 'id="auditFields"' in html
        assert 'id="auditOutcome"' in html
        assert "metaCard('Correlation ID'" in html
        assert "metaCard('Parent operation'" in html
        assert "JSON.stringify(item,null,2)" in html
        assert "content.textContent=" in html
        assert "refreshAll().then(scrollToHashSection)" in html
        diagnostics_index = html.index('<div id="diagnostics" class="section-anchor">')
        operations_index = html.index('<h2>Recent Operations</h2>', diagnostics_index)
        history_index = html.index('<h2>Transport History</h2>', diagnostics_index)
        assert diagnostics_index < operations_index < history_index
        assert '<div class="grid two">' not in html[diagnostics_index:operations_index]
        assert "Runtime Health" in html
        assert "Tool Activity" in html
        assert "Execution Routing" in html
        assert 'id="routingPill"' in html
        assert 'id="routingPolicy"' in html
        assert 'id="routingDecisions"' in html
        assert 'id="routingFallbacks"' in html
        assert 'id="routingRejected"' in html
        assert 'id="routingDistribution"' in html
        assert 'id="routingRecentRows"' in html
        assert "renderExecutionRouting" in html
        assert "execution_router" in html
        assert "Browser Runtime" in html
        assert "Slowest Tools" in html
        assert "System Doctor" in html
        assert "Session Budget" in html
        assert "Operation Recovery" in html
        assert "Response Deadline Drops" in html
        assert "Load more stdout" in html
        assert "o.has_more" in html
        assert "chunk.has_more" in html
        assert 'id="storageCategories"' in html
        assert 'id="processDetail" class="meta-grid"' in html
        assert "Timing & Lifecycle" in unescape(html)
        assert "Last Exit / Drain" in html
        assert "Recent Events" in html
        assert "Runtime Errors" in html
        assert "Raw Logs" in html
        assert "Job details" in html
        assert "Copy command" in html
        assert "Download stdout" in html
        assert "/api/jobs/" in html
        assert 'aria-label="Section navigation"' in html
        assert 'id="overview"' in html
        assert 'id="incidentBanner"' in html
        assert 'aria-live="polite"' in html
        assert 'aria-label="Close job details"' in html
        assert 'tabindex="-1"' in html
        assert "previousFocus" in html
        assert "modal-open" in html
        assert "document.visibilityState" in html
        assert "AbortController" in html
        assert "singleFlight" in html
        assert "schedulePoll" in html
        assert "setInterval(" not in html
        assert "UPSTREAM_IDLE" in html
        assert "prefers-reduced-motion" in html
        assert 'class="workflow-timeline"' in html
        assert 'class="log-details"' in html
        assert re.search(r"[\u0600-\u06FF]", html) is None
        with urllib.request.urlopen(base + "/api/status") as response:
            status = json.load(response)
        assert status["state"] == "starting"
        assert status["supervisor_started_at"] > 0
        assert status["supervisor_uptime_seconds"] >= 0
        assert status["runtime_uptime_seconds"] is None
        assert status["event_count"] == 0
        assert status["error_count"] == 0
        assert status["recent_events"] == []
        assert status["recent_errors"] == []
        assert status["jobs"]["counts"] == {}
        assert status["jobs"]["active_count"] == 0
        assert status["jobs"]["problem_count"] == 0
        assert status["storage_bytes"]["total"] >= 0

        job_store = JobStore(tmp_path / "jobs.sqlite3")
        job_id = "a" * 32
        created = time.time() - 5
        updated = time.time() - 1
        spec = json.dumps({
            "command": [sys.executable, "-c", "print('panel detail')"],
            "cwd": str(tmp_path),
            "timeout_sec": 15,
            "queue_timeout_sec": 4,
            "encoding": "utf-8",
        }, sort_keys=True)
        db = job_store.connect()
        try:
            with db:
                db.execute(
                    "INSERT INTO jobs "
                    "(id,request_key,fingerprint,spec,status,created,updated,version,worker_pid,pid,exit_code,"
                    "cancel_requested,error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        job_id,
                        "panel-detail",
                        "fingerprint",
                        spec,
                        "succeeded",
                        created,
                        updated,
                        2,
                        111,
                        222,
                        0,
                        0,
                        None,
                    ),
                )
        finally:
            db.close()
        output_dir = job_store.output_dir / job_id
        output_dir.mkdir(exist_ok=True)
        (output_dir / "stdout.bin").write_bytes(b"hello stdout\n")
        (output_dir / "stderr.bin").write_bytes(b"warning stderr\n")

        missing_token = urllib.request.Request(base + f"/api/jobs/{job_id}")
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(missing_token)
        try:
            assert error.value.code == 403
        finally:
            error.value.close()

        detail_request = urllib.request.Request(
            base + f"/api/jobs/{job_id}",
            headers={"X-Control-Token": token[1]},
        )
        with urllib.request.urlopen(detail_request) as response:
            detail = json.load(response)
        assert detail["job_id"] == job_id
        assert detail["status"] == "succeeded"
        assert detail["command"][-1] == "print('panel detail')"
        assert detail["command_line"]
        assert detail["cwd"] == str(tmp_path)
        assert detail["timeout_sec"] == 15
        assert detail["queue_timeout_sec"] == 4
        assert detail["worker_pid"] == 111
        assert detail["pid"] == 222
        assert detail["stdout"]["text"] == "hello stdout\n"
        assert detail["stderr"]["text"] == "warning stderr\n"
        assert detail["output_preview_limit_bytes"] == module.PANEL_JOB_OUTPUT_PREVIEW_BYTES

        output_request = urllib.request.Request(
            base + f"/api/jobs/{job_id}/output?stdout_since=6&stderr_since=8&max_bytes=1024",
            headers={"X-Control-Token": token[1]},
        )
        with urllib.request.urlopen(output_request) as response:
            output = json.load(response)
        assert output["stdout"]["text"] == "stdout\n"
        assert output["stderr"]["text"] == "stderr\n"

        download_request = urllib.request.Request(
            base + f"/api/jobs/{job_id}/output/download?stream=stdout",
            headers={"X-Control-Token": token[1]},
        )
        with urllib.request.urlopen(download_request) as response:
            assert response.read() == b"hello stdout\n"
            assert response.headers["Content-Disposition"].startswith("attachment;")

        for origin, key in [("https://evil.example", token[1]), (base, "wrong")]:
            request = urllib.request.Request(base + "/api/stop", data=b"", headers={"Origin": origin, "X-Control-Token": key})
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(request)
            try:
                assert error.value.code == 403
            finally:
                error.value.close()
        assert not supervisor.restart.is_set()
        assert not supervisor.stop.is_set()
        marker = tmp_path / "panel-stop.json"
        assert not marker.exists()
        stop_request = urllib.request.Request(
            base + "/api/stop", data=b"", headers={"Origin": base, "X-Control-Token": token[1]},
        )
        with monkeypatch.context() as patch:
            def failed_marker(_path: Path) -> None:
                raise OSError("fixture disk unavailable")

            patch.setattr(module, "record_panel_stop", failed_marker)
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(stop_request)
            assert error.value.code == 500
            error.value.close()
        assert not supervisor.stop.is_set()
        assert not marker.exists()
        for action, event in [("restart", supervisor.restart), ("stop", supervisor.stop)]:
            request = urllib.request.Request(base + "/api/" + action, data=b"",
                                             headers={"Origin": base, "X-Control-Token": token[1]})
            with urllib.request.urlopen(request) as response:
                assert json.load(response)["ok"]
            assert event.is_set()
            assert marker.exists() == (action == "stop")
        request = urllib.request.Request(base, headers={"Host": "evil.example"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        try:
            assert error.value.code == 403
        finally:
            error.value.close()
    finally:
        panel.shutdown()
        panel.server_close()
        thread.join(timeout=5)
        close_logger(supervisor)


def test_panel_observability_endpoints_are_guarded_and_bounded(tmp_path: Path) -> None:
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    workflow_store = WorkflowStore(tmp_path / "workflows.sqlite3")
    workflow = workflow_store.create(
        WorkflowDefinition(
            "panel-observability",
            (StepDefinition("inspect", "verify_changes", {"cwd": str(tmp_path)}),),
        ),
        {"api_token": "must-not-leak", "safe": "visible"},
    )
    health_path = tmp_path / "runtime-health-test.json"
    supervisor.current_runtime_health_path = health_path
    health_path.write_text(json.dumps({
        "ok": True,
        "server": "ali_windows_agent_mcp",
        "version": module.SETTINGS.version,
        "tool_profile": "full",
        "tool_count": 112,
        "tool_domains": ["filesystem", "jobs", "recovery", "workflows"],
        "platform_key": "windows-amd64",
        "capabilities": {"secure_tunnel": True, "browser": True},
        "health_status": "healthy",
        "degraded_reasons": [],
        "resource_pressure": "normal",
        "resource_usage": {
            "ast_cache_bytes": {"value": 1024, "max": 4096, "unit": "bytes", "usage_ratio": 0.25},
            "running_jobs": {"value": 0, "max": 4, "unit": "jobs", "usage_ratio": 0.0},
        },
        "rss_mb": 64.0,
        "workflow_total": 0,
        "queued_workflows": 0,
        "running_workflows": 0,
        "uncertain_workflows": 0,
        "unresolved_workflow_operations": 0,
        "operation_recovery": {"uncertain_count": 0, "pending_count": 0, "uncertain": []},
    }), encoding="utf-8")
    (tmp_path / "transport-health.jsonl").write_text(
        json.dumps({"time": time.time(), "diagnosis": "HEALTHY", "severity": "ok"}) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "audit.jsonl").write_text(
        json.dumps({
            "time": "2026-09-27T22:00:00+00:00",
            "operation": "run_process",
            "outcome": "completed",
            "pid": 123,
            "target": str(tmp_path),
            "details": {"exit_code": 0},
        }) + "\n",
        encoding="utf-8",
    )
    panel = make_panel(supervisor, 0)
    thread = threading.Thread(target=panel.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{panel.server_port}"
    try:
        with urllib.request.urlopen(base) as response:
            html = response.read().decode()
        token_match = re.search(r"const token='([^']+)'", html)
        assert token_match
        token = token_match[1]

        with urllib.request.urlopen(base + "/api/summary") as response:
            summary = json.load(response)
        assert summary["state"] == "starting"
        assert "recent_events" not in summary
        assert "recent_errors" not in summary
        assert "logs" not in summary
        assert "items" not in summary["jobs"]

        guarded = (
            "/api/insights",
            "/api/transport/history",
            "/api/audit",
            "/api/workflows",
            "/api/recovery",
            "/api/config",
            "/api/doctor",
            "/api/diagnostics",
            "/api/extensions",
        )
        for endpoint in guarded:
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base + endpoint)
            try:
                assert error.value.code == 403
            finally:
                error.value.close()

        def get_json(endpoint: str) -> dict[str, Any]:
            request = urllib.request.Request(
                base + endpoint,
                headers={"X-Control-Token": token},
            )
            with urllib.request.urlopen(request) as response:
                return json.load(response)

        insights = get_json("/api/insights")
        assert insights["identity"]["product"] == "ComputerPilot MCP"
        assert insights["identity"]["version"] == module.SETTINGS.version
        assert insights["runtime_health"]["tool_count"] == 112
        assert insights["runtime_health"]["resource_pressure"] == "normal"
        assert insights["tunnel"]["mode"] == "local-http"
        assert insights["storage"]["total"] >= 0
        assert "cpu_percent" in insights["system"]
        assert "memory" in insights["system"]

        transport = get_json("/api/transport/history")
        assert transport["items"][0]["diagnosis"] == "HEALTHY"
        audit = get_json("/api/audit")
        assert audit["items"][0]["operation"] == "run_process"
        assert get_json("/api/workflows")["items"] == []
        workflow_detail = get_json(f"/api/workflows/{workflow['workflow_id']}")
        assert workflow_detail["workflow_id"] == workflow["workflow_id"]
        assert workflow_detail["steps"][0]["step_index"] == 0
        serialized_workflow = json.dumps(workflow_detail).casefold()
        assert "must-not-leak" not in serialized_workflow
        assert "inputs" not in workflow_detail
        assert "definition" not in workflow_detail
        assert "evidence" not in serialized_workflow
        assert get_json("/api/recovery")["items"] == []
        config = get_json("/api/config")
        assert config["tunnel_poll_watchdog_enabled"] is True
        doctor = get_json("/api/doctor")
        assert doctor["status"] in {"healthy", "warning", "critical", "pending"}
        diagnostics = get_json("/api/diagnostics")
        assert diagnostics["identity"]["product"] == "ComputerPilot MCP"
        assert "secrets" not in json.dumps(diagnostics).casefold()
        extensions = get_json("/api/extensions")
        assert "enabled" in extensions
        assert "items" in extensions
        assert isinstance(extensions["items"], list)
        assert "secrets" not in json.dumps(extensions).casefold()
    finally:
        panel.shutdown()
        panel.server_close()
        thread.join(timeout=5)
        close_logger(supervisor)


def test_rotating_log_and_secret_masking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "test-sensitive-secret")
    supervisor = Supervisor([], readiness_url=None, state_dir=tmp_path)
    supervisor.event("error test-sensitive-secret")
    for _ in range(600):
        supervisor.event("x" * 4096)
    close_logger(supervisor)
    assert (tmp_path / "supervisor.log.1").exists()
    for path in tmp_path.glob("supervisor.log*"):
        assert "test-sensitive-secret" not in path.read_text()
    assert len(supervisor.snapshot()["logs"]) == 100


def test_runtime_restart_preserves_durable_job(tmp_path: Path) -> None:
    database = tmp_path / "jobs.sqlite3"
    output = tmp_path / "completed"
    started = tmp_path / "job-started"
    release = tmp_path / "job-release"
    job_code = (
        "import time;from pathlib import Path;"
        f"started=Path({str(started)!r});release=Path({str(release)!r});output=Path({str(output)!r});"
        "started.write_text('ready');"
        "deadline=time.monotonic()+15;"
        "exec(\"while not release.exists():\\n"
        "    if time.monotonic() >= deadline: raise TimeoutError('release marker timeout')\\n"
        "    time.sleep(0.02)\");"
        "output.write_text('once')"
    )
    code = (
        "import os,sys,time;from pathlib import Path;from core.jobs import JobStore;"
        f"s=JobStore(Path({str(database)!r}));"
        f"s.submit([sys.executable,'-c',{job_code!r}],Path({str(tmp_path)!r}),15,'persistent');"
        "Path(os.environ['MCP_HEARTBEAT_FILE']).write_text(str(os.getpid()));time.sleep(60)"
    )
    supervisor = Supervisor([sys.executable, "-c", code], readiness_url=None, state_dir=tmp_path,
                            grace=10, interval=0.05)
    thread = threading.Thread(target=supervisor.run)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        requested = False
        while time.monotonic() < deadline:
            state = supervisor.snapshot()
            if state["state"] == "running" and _file_text_is(started, "ready") and not requested:
                supervisor.restart.set()
                requested = True
            if state["state"] == "running" and state["restart_count"] == 1:
                release.write_text("go", encoding="ascii")
            if state["state"] == "running" and state["restart_count"] == 1 and _file_text_is(output, "once"):
                break
            time.sleep(0.05)
        else:
            raise AssertionError(supervisor.snapshot())
        assert output.read_text() == "once"
        assert JobStore(database).list(0, 10)["total_count"] == 1
    finally:
        supervisor.stop.set()
        thread.join(timeout=10)
        close_logger(supervisor)
    assert not thread.is_alive()


def test_consecutive_runtime_restarts_preserve_one_durable_job(tmp_path: Path) -> None:
    database = tmp_path / "jobs.sqlite3"
    output = tmp_path / "completed-twice"
    started = tmp_path / "job-started-twice"
    release = tmp_path / "job-release-twice"
    job_code = (
        "import time;from pathlib import Path;"
        f"started=Path({str(started)!r});release=Path({str(release)!r});output=Path({str(output)!r});"
        "started.write_text('ready');"
        "deadline=time.monotonic()+15;"
        "exec(\"while not release.exists():\\n"
        "    if time.monotonic() >= deadline: raise TimeoutError('release marker timeout')\\n"
        "    time.sleep(0.02)\");"
        "output.write_text('once')"
    )
    code = (
        "import os,sys,time;from pathlib import Path;from core.jobs import JobStore;"
        f"s=JobStore(Path({str(database)!r}));"
        f"s.submit([sys.executable,'-c',{job_code!r}],Path({str(tmp_path)!r}),15,'persistent-twice');"
        "Path(os.environ['MCP_HEARTBEAT_FILE']).write_text(str(os.getpid()));time.sleep(60)"
    )
    supervisor = Supervisor(
        [sys.executable, "-c", code],
        readiness_url=None,
        state_dir=tmp_path,
        grace=10,
        interval=0.05,
    )
    thread = threading.Thread(target=supervisor.run)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        requested_restarts = 0
        while time.monotonic() < deadline:
            state = supervisor.snapshot()
            if (
                state["state"] == "running"
                and _file_text_is(started, "ready")
                and state["restart_count"] == requested_restarts
                and requested_restarts < 2
            ):
                supervisor.restart.set()
                requested_restarts += 1
            if state["state"] == "running" and state["restart_count"] == 2:
                release.write_text("go", encoding="ascii")
            if state["state"] == "running" and state["restart_count"] == 2 and _file_text_is(output, "once"):
                break
            time.sleep(0.05)
        else:
            raise AssertionError(supervisor.snapshot())
        assert requested_restarts == 2
        assert output.read_text() == "once"
        jobs = JobStore(database).list(0, 10)
        assert jobs["total_count"] == 1
    finally:
        supervisor.stop.set()
        thread.join(timeout=10)
        close_logger(supervisor)
    assert not thread.is_alive()


def test_user_restart_drains_active_mutation_before_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    console_released = threading.Event()

    def print_to_console(*_args: object, **_kwargs: object) -> None:
        console_released.wait(15)

    monkeypatch.setattr(module, "print", print_to_console, raising=False)
    monkeypatch.setattr(module, "audit_action", lambda *args, **kwargs: None)
    attempts = tmp_path / "attempts.txt"
    target = tmp_path / "mutation.txt"
    script = tmp_path / "runtime_probe.py"
    script.write_text(
        f"""
import os
import sys
import threading
import time
from pathlib import Path
sys.path.insert(0, {str(module.PROJECT_ROOT)!r})
from core.lifecycle import RUNTIME_LIFECYCLE

heartbeat = Path(os.environ["MCP_HEARTBEAT_FILE"])
attempts = Path({str(attempts)!r})
target = Path({str(target)!r})
RUNTIME_LIFECYCLE.configure_from_env()


def watch() -> None:
    while True:
        RUNTIME_LIFECYCLE.poll_control()
        time.sleep(0.01)


def pulse() -> None:
    while True:
        heartbeat.write_text(str(os.getpid()), encoding="ascii")
        time.sleep(0.03)


threading.Thread(target=watch, daemon=True).start()
threading.Thread(target=pulse, daemon=True).start()
number = int(attempts.read_text()) + 1 if attempts.exists() else 1
attempts.write_text(str(number))
if number == 1:
    with RUNTIME_LIFECYCLE.mutation("safe_refactor"):
        target.write_text("started", encoding="utf-8")
        # Keep the in-flight mutation long enough that the drain still has well over
        # the asserted 250ms remaining after the parent observes "started" and sets
        # restart; a 0.45s window left only ~30ms of margin on loaded CI runners.
        time.sleep(1.0)
        target.write_text("complete", encoding="utf-8")
while True:
    time.sleep(1)
""",
        encoding="utf-8",
    )
    supervisor = Supervisor(
        [sys.executable, str(script)],
        readiness_url=None,
        state_dir=tmp_path,
        grace=3,
        interval=0.02,
        drain_timeout=2,
        watchdog_drain_timeout=0.2,
    )
    thread = threading.Thread(target=supervisor.run)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if target.exists() and target.read_text(encoding="utf-8") == "started":
                break
            time.sleep(0.02)
        else:
            raise AssertionError(supervisor.snapshot())

        supervisor.restart.set()
        while time.monotonic() < deadline:
            state = supervisor.snapshot()
            if state["restart_count"] >= 1 and state["state"] == "running":
                break
            time.sleep(0.02)
        else:
            raise AssertionError(supervisor.snapshot())

        assert target.read_text(encoding="utf-8") == "complete"
        drain = state["last_drain_result"]
        assert drain["reason"] == "user_restart"
        assert drain["acknowledged"] is True
        assert drain["drained"] is True
        assert drain["active_mutations"] == 0
        assert drain["elapsed_ms"] >= 250
        assert state["runtime_generation"] == 2
        assert state["local_startup_status"] == "ready"
        assert state["mcp_healthy"] is True
        assert state["tunnel_healthy"] is None
        logs = state["logs"]
        draining = logs.index("Runtime drain requested reason=user_restart")
        starting = logs.index("Runtime starting restart_count=1")
        ready = logs.index(f"Runtime locally ready pid={state['pid']} restart_count=1")
        assert draining < starting < ready
    finally:
        supervisor.stop.set()
        console_released.set()
        thread.join(timeout=10)
        close_logger(supervisor)
    assert not thread.is_alive()


def test_lifecycle_control_write_retries_transient_windows_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "control.json"
    original_replace = module.os.replace
    calls = 0

    def flaky_replace(source: str | bytes | Path, destination: str | bytes | Path) -> None:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise OSError("transient sharing violation")
        original_replace(source, destination)

    monkeypatch.setattr(module.os, "replace", flaky_replace)
    Supervisor._write_lifecycle_control(path, "drain", "request-1", time.time() + 5)
    assert calls == 3
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["command"] == "drain"
    assert payload["request_id"] == "request-1"


def test_drain_ignores_transient_status_read_failure_after_runtime_was_seen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    control = tmp_path / "control.json"
    status = tmp_path / "status.json"
    process = module.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    supervisor = Supervisor(
        [],
        readiness_url=None,
        state_dir=tmp_path,
        drain_timeout=1.0,
        watchdog_drain_timeout=0.2,
    )
    monkeypatch.setattr(module, "LIFECYCLE_POLL_SEC", 0.001)
    calls = 0

    def intermittent_read(path: Path) -> dict[str, object] | None:
        nonlocal calls
        calls += 1
        payload = json.loads(control.read_text(encoding="utf-8"))
        request_id = payload["request_id"]
        if calls <= 11:
            return {
                "schema_version": 1,
                "request_id": request_id,
                "state": "DRAINING",
                "active_mutations": 1,
            }
        if calls == 12:
            return None
        return {
            "schema_version": 1,
            "request_id": request_id,
            "state": "DRAINING",
            "active_mutations": 0,
        }

    monkeypatch.setattr(supervisor, "_read_lifecycle_status", intermittent_read)
    try:
        result = supervisor.drain_runtime(
            process,
            reason="user_restart",
            control_path=control,
            status_path=status,
        )
        assert calls >= 13
        assert result["acknowledged"] is True
        assert result["drained"] is True
        assert result["active_mutations"] == 0
    finally:
        process.kill()
        process.wait(timeout=5)
        close_logger(supervisor)


def test_watchdog_drain_is_bounded_when_mutation_does_not_finish(tmp_path: Path) -> None:
    control = tmp_path / "control.json"
    status = tmp_path / "status.json"
    lifecycle = RuntimeLifecycle()
    lifecycle.configure(control, status)
    entered = threading.Event()
    release = threading.Event()
    watcher_stop = threading.Event()

    def mutate() -> None:
        with lifecycle.mutation("run_process"):
            entered.set()
            release.wait(timeout=5)

    def watch() -> None:
        while not watcher_stop.is_set():
            lifecycle.poll_control()
            time.sleep(0.005)

    mutation_thread = threading.Thread(target=mutate)
    watcher_thread = threading.Thread(target=watch)
    mutation_thread.start()
    watcher_thread.start()
    assert entered.wait(timeout=5)
    process = module.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    supervisor = Supervisor(
        [],
        readiness_url=None,
        state_dir=tmp_path,
        drain_timeout=1,
        watchdog_drain_timeout=0.5,
    )
    try:
        result = supervisor.drain_runtime(
            process,
            reason="watchdog_unhealthy",
            control_path=control,
            status_path=status,
        )
        assert result["acknowledged"] is True
        assert result["drained"] is False
        assert result["timed_out"] is True
        assert result["active_mutations"] == 1
        assert result["elapsed_ms"] < 1_000
    finally:
        release.set()
        mutation_thread.join(timeout=5)
        watcher_stop.set()
        watcher_thread.join(timeout=5)
        process.kill()
        process.wait(timeout=5)
        close_logger(supervisor)


def test_watchdog_restart_marks_inflight_mutation_uncertain_without_replay(tmp_path: Path) -> None:
    attempts = tmp_path / "attempts.txt"
    marker = tmp_path / "side-effect.txt"
    second_ready = tmp_path / "second-runtime-ready.txt"
    journal_path = tmp_path / "operation-recovery.jsonl"
    script = tmp_path / "uncertain_runtime.py"
    script.write_text(
        f"""
import os
import threading
import time
from pathlib import Path
import sys
sys.path.insert(0, {str(module.PROJECT_ROOT)!r})
from core.lifecycle import RUNTIME_LIFECYCLE
from core.recovery import OperationRecoveryJournal

heartbeat = Path(os.environ["MCP_HEARTBEAT_FILE"])
attempts = Path({str(attempts)!r})
marker = Path({str(marker)!r})
second_ready = Path({str(second_ready)!r})
journal_path = Path({str(journal_path)!r})
RUNTIME_LIFECYCLE.configure_from_env()
journal = OperationRecoveryJournal()
journal.configure(journal_path, os.environ["MCP_RUNTIME_GENERATION_ID"])
number = int(attempts.read_text()) + 1 if attempts.exists() else 1
attempts.write_text(str(number), encoding="ascii")


def watch() -> None:
    while True:
        RUNTIME_LIFECYCLE.poll_control()
        time.sleep(0.005)


threading.Thread(target=watch, daemon=True).start()
if number == 1:
    heartbeat.write_text(str(os.getpid()), encoding="ascii")
    with RUNTIME_LIFECYCLE.mutation("run_process"):
        journal.begin("run_process", "cwd=test")
        marker.write_text("once", encoding="utf-8")
        os.utime(heartbeat, (0, 0))
        while True:
            time.sleep(1)
else:
    heartbeat.write_text(str(os.getpid()), encoding="ascii")
    second_ready.write_text("ready", encoding="ascii")
    while True:
        heartbeat.write_text(str(os.getpid()), encoding="ascii")
        time.sleep(0.03)
""",
        encoding="utf-8",
    )
    supervisor = Supervisor(
        [sys.executable, str(script)],
        readiness_url=None,
        state_dir=tmp_path,
        grace=2.0,
        interval=0.025,
        drain_timeout=1,
        watchdog_drain_timeout=0.12,
    )
    thread = threading.Thread(target=supervisor.run)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = supervisor.snapshot()
            if (
                state["restart_count"] >= 1
                and state["state"] == "running"
                and _file_text_is(second_ready, "ready")
            ):
                break
            time.sleep(0.03)
        else:
            raise AssertionError(supervisor.snapshot())
        assert marker.read_text(encoding="utf-8") == "once"
        assert attempts.read_text(encoding="ascii") == "2"
        journal = OperationRecoveryJournal()
        journal.configure(journal_path, "inspection-runtime")
        summary = journal.summary()
        assert summary["uncertain_count"] == 1
        assert summary["uncertain"][0]["operation_type"] == "run_process"
        assert state["last_exit_reason"] == "watchdog_unhealthy"
        assert state["last_drain_result"]["drained"] is False
    finally:
        supervisor.stop.set()
        thread.join(timeout=10)
        close_logger(supervisor)
    assert not thread.is_alive()


def test_supervisor_reclaims_orphaned_managed_runtime_holding_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("scripts.supervisor.restart_delay", lambda failures: 1)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = int(reservation.getsockname()[1])

    orphan_ready = tmp_path / "orphan-ready"
    script = tmp_path / "fake_runtime.py"
    script.write_text(
        """
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

port = int(sys.argv[1])
ready_marker = Path(sys.argv[2])

class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return
    def do_GET(self) -> None:
        body = b"ok" if self.path == "/readyz" else json.dumps({"components": {}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
ready_marker.write_text(str(os.getpid()), encoding="ascii")
heartbeat = os.environ.get("MCP_HEARTBEAT_FILE")
while True:
    if heartbeat:
        Path(heartbeat).write_text(str(os.getpid()), encoding="ascii")
    time.sleep(0.05)
""",
        encoding="utf-8",
    )
    # The fixture remains owned by pytest. Simulate only the verified-dead
    # parent predicate, not executable, argv, listener or generation matching.
    monkeypatch.setattr(Supervisor, "_orphan_parent_exited", staticmethod(lambda proc: proc.pid == orphan.pid))
    fixture_python = getattr(sys, "_base_executable", sys.executable)
    orphan = subprocess.Popen([fixture_python, str(script), str(port), str(orphan_ready)], cwd=module.PROJECT_ROOT)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not orphan_ready.exists():
            time.sleep(0.02)
        assert orphan_ready.exists()

        supervisor = Supervisor(
            [fixture_python, str(script), str(port), str(orphan_ready)],
            readiness_url=f"http://127.0.0.1:{port}/readyz",
            state_dir=tmp_path / "state",
            grace=5,
            interval=0.05,
        )
        thread = threading.Thread(target=supervisor.run)
        thread.start()
        try:
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                snap = supervisor.state_snapshot()
                if snap["state"] == "running":
                    break
                time.sleep(0.05)
            else:
                raise AssertionError(supervisor.state_snapshot())
            assert orphan.poll() is not None
            assert snap["restart_count"] == 0
            assert snap["tunnel_healthy"] is True
            assert snap["mcp_healthy"] is True
            assert any("Reclaiming orphaned runtime" in line for line in snap["logs"])
        finally:
            supervisor.stop.set()
            thread.join(timeout=10)
            close_logger(supervisor)
        assert not thread.is_alive()
    finally:
        if orphan.poll() is None:
            orphan.kill()
            orphan.wait(timeout=5)


def test_supervisor_refuses_unrelated_port_owner_without_terminating_it(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = int(reservation.getsockname()[1])

    ready = tmp_path / "foreign-ready"
    foreign_code = (
        "import time;from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer;from pathlib import Path;"
        f"h=type('H',(BaseHTTPRequestHandler,),{{'log_message':lambda *a:None,'do_GET':lambda s:(s.send_response(200),s.end_headers())}});"
        f"s=ThreadingHTTPServer(('127.0.0.1',{port}),h);"
        "import threading;threading.Thread(target=s.serve_forever,daemon=True).start();"
        f"Path({str(ready)!r}).write_text('ready',encoding='ascii');time.sleep(30)"
    )
    foreign = subprocess.Popen([sys.executable, "-c", foreign_code], cwd=tmp_path)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not ready.exists():
            time.sleep(0.02)
        assert ready.exists()

        supervisor = Supervisor(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            readiness_url=f"http://127.0.0.1:{port}/readyz",
            state_dir=tmp_path / "state",
            grace=2,
            interval=0.05,
        )
        thread = threading.Thread(target=supervisor.run)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                snap = supervisor.state_snapshot()
                if snap["state"] == "retrying":
                    break
                time.sleep(0.02)
            else:
                raise AssertionError(supervisor.state_snapshot())
            assert foreign.poll() is None
            assert snap["last_exit_reason"] == "port_in_use"
            assert snap["local_startup_failure_reason"] == "port_in_use"
            assert snap["tunnel_healthy"] is None
            assert any("refusing launch without terminating unrelated process" in line for line in snap["logs"])
        finally:
            supervisor.stop.set()
            thread.join(timeout=10)
            close_logger(supervisor)
        assert not thread.is_alive()
    finally:
        if foreign.poll() is None:
            foreign.kill()
            foreign.wait(timeout=5)


def test_healthy_ignores_foreign_readiness_listener(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = int(reservation.getsockname()[1])

    ready = tmp_path / "foreign-ready"
    foreign_code = (
        "import json,threading,time\nfrom http.server import BaseHTTPRequestHandler,ThreadingHTTPServer\nfrom pathlib import Path\n"
        "payload={'components':{'control-plane':{'status':'degraded','state':'backoff','details':{'consecutive_failures':9,'http_status':403}}}}\n"
        "class H(BaseHTTPRequestHandler):\n"
        " def log_message(self,*a): return\n"
        " def do_GET(self):\n"
        "  body=b'ok' if self.path=='/readyz' else json.dumps(payload).encode()\n"
        "  self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)\n"
        f"s=ThreadingHTTPServer(('127.0.0.1',{port}),H);"
        "threading.Thread(target=s.serve_forever,daemon=True).start();"
        f"Path({str(ready)!r}).write_text('ready',encoding='ascii');time.sleep(30)"
    )
    foreign = subprocess.Popen([sys.executable, "-c", foreign_code], cwd=tmp_path)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=tmp_path)
    supervisor = Supervisor(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        readiness_url=f"http://127.0.0.1:{port}/readyz",
        state_dir=tmp_path / "state",
    )
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not ready.exists():
            time.sleep(0.02)
        assert ready.exists()
        supervisor.heartbeat.touch()
        supervisor._active_process = child
        supervisor.remember_children(child)

        assert supervisor.healthy("gen-1", "") is False
        snap = supervisor.state_snapshot()
        assert snap["tunnel_healthy"] is False
        assert snap["transport_diagnosis"] != "CONTROL_PLANE_REJECTED"
    finally:
        supervisor._active_process = None
        close_logger(supervisor)
        for proc in (foreign, child):
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

def test_unknown_listener_ownership_blocks_start_and_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    supervisor = Supervisor([sys.executable, "-c", "pass"], readiness_url="http://127.0.0.1:8080/readyz",
                            state_dir=tmp_path)
    try:
        monkeypatch.setattr(supervisor, "_loopback_listener_pids", lambda port: None)
        assert supervisor._ensure_runtime_port_available() == (False, "port_in_use")
        monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: pytest.fail("unowned HTTP probe"))
        assert not supervisor.healthy()
    finally:
        close_logger(supervisor)


def test_matching_runtime_with_live_parent_is_not_reaped(tmp_path: Path) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=module.PROJECT_ROOT)
    try:
        proc = module.psutil.Process(child.pid)
        assert not Supervisor._orphan_parent_exited(proc)
    finally:
        child.kill()
        child.wait(timeout=5)


def test_port_scan_access_denied_is_not_free(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(**kwargs: Any) -> Any:
        raise module.psutil.AccessDenied()
    monkeypatch.setattr(module.psutil, "net_connections", denied)
    assert Supervisor._loopback_listener_pids(8080) is None


def test_matches_managed_runtime_distinguishes_venv_launcher_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    venv_dir = tmp_path / "venv"
    venv_dir.mkdir()
    venv_python = venv_dir / "python.exe"
    venv_python.write_text("", encoding="ascii")
    other_python = tmp_path / "other-python.exe"
    other_python.write_text("", encoding="ascii")
    base_python = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
    monkeypatch.setattr(sys, "executable", str(venv_python))
    supervisor = Supervisor(
        [str(venv_python), "main.py", "--port", "8765"],
        readiness_url=None,
        local_http_port=8765,
        state_dir=tmp_path / "state",
    )
    try:
        current_user = module.psutil.Process().username()

        class FakeProc:
            def __init__(self, argv0: Path, exe_path: Path) -> None:
                self._argv0 = str(argv0)
                self._exe = str(exe_path)

            def cmdline(self) -> list[str]:
                return [self._argv0, "main.py", "--port", "8765"]

            def exe(self) -> str:
                return self._exe

            def cwd(self) -> str:
                return str(module.PROJECT_ROOT)

            def username(self) -> str:
                return current_user

            def is_running(self) -> bool:
                return True

        assert supervisor._matches_managed_runtime(cast(Any, FakeProc(venv_python, base_python)), 8765) is True
        assert supervisor._matches_managed_runtime(cast(Any, FakeProc(other_python, base_python)), 8765) is False
    finally:
        close_logger(supervisor)


def test_orphan_parent_exited_handles_pid_reuse_and_self_or_init_pid(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeChild:
        def __init__(self, ppid: int, created: float, running: bool = True) -> None:
            self._ppid = ppid
            self._created = created
            self._running = running

        def ppid(self) -> int:
            return self._ppid

        def create_time(self) -> float:
            return self._created

        def is_running(self) -> bool:
            return self._running

    class FakeParent:
        def __init__(self, created: float) -> None:
            self._created = created

        def create_time(self) -> float:
            return self._created

    assert Supervisor._orphan_parent_exited(cast(Any, FakeChild(1, 100.0))) is False
    assert Supervisor._orphan_parent_exited(cast(Any, FakeChild(os.getpid(), 100.0))) is False

    def missing_parent(pid: int) -> Any:
        raise module.psutil.NoSuchProcess(pid)

    monkeypatch.setattr(module.psutil, "Process", missing_parent)
    assert Supervisor._orphan_parent_exited(cast(Any, FakeChild(999999, 100.0, running=True))) is True
    assert Supervisor._orphan_parent_exited(cast(Any, FakeChild(999999, 100.0, running=False))) is False

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(module.psutil, "Process", lambda pid: FakeParent(200.0))
    assert Supervisor._orphan_parent_exited(cast(Any, FakeChild(8888, 100.0))) is True
    monkeypatch.setattr(module.psutil, "Process", lambda pid: FakeParent(50.0))
    assert Supervisor._orphan_parent_exited(cast(Any, FakeChild(8888, 100.0))) is False

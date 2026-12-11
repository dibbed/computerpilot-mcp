from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from scripts.supervisor import Supervisor


def _close(supervisor: Supervisor) -> None:
    for logger in (supervisor.logger, supervisor.transport_logger):
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def _payload(*, poll_age: float, last_enqueue_age: float = 1.0) -> dict[str, object]:
    now = time.time()
    return {
        "runtime": {
            "instance_id": "runtime-test",
            "version": "0.0.15",
            "uptime_seconds": 123,
            "lifecycle": "running",
        },
        "components": {
            "control-plane": {
                "status": "ok",
                "state": "polling",
                "details": {
                    "last_attempt": now - poll_age,
                    "last_success": now - poll_age,
                    "consecutive_failures": 0,
                    "current_poll_age_seconds": poll_age,
                    "configured_wait_seconds": 30,
                    "effective_wait_seconds": 30,
                    "deadline_seconds": 35,
                },
            },
            "queue": {
                "status": "ok",
                "state": "available",
                "details": {
                    "depth": 0,
                    "capacity": 20,
                    "last_enqueue": now - last_enqueue_age,
                    "last_dequeue": now - last_enqueue_age,
                    "backpressure_seconds": 0,
                },
            },
            "dispatcher": {
                "status": "ok",
                "state": "accepting",
                "details": {
                    "active": 0,
                    "pool_limit": 10,
                    "accepting": True,
                },
            },
            "response-delivery": {
                "status": "ok",
                "state": "accepted",
                "details": {
                    "in_progress": 0,
                    "disposition": "accepted",
                    "http_status": 200,
                },
            },
        },
    }


def test_transport_watchdog_requires_consecutive_confirmations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor(
        [],
        readiness_url="http://127.0.0.1:8080/readyz",
        state_dir=tmp_path,
    )
    monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: _payload(poll_age=120))
    try:
        first = supervisor.transport_snapshot(True)
        second = supervisor.transport_snapshot(True)
        third = supervisor.transport_snapshot(True)

        assert first["diagnosis"] == "POLL_STALLED"
        assert first["stall_observations"] == 1
        assert first["restart_confirmed"] is False
        assert second["stall_observations"] == 2
        assert second["restart_confirmed"] is False
        assert third["stall_observations"] == 3
        assert third["restart_confirmed"] is True

        snapshot = supervisor.state_snapshot()
        assert snapshot["transport_diagnosis"] == "POLL_STALLED"
        assert snapshot["transport_restart_confirmed"] is True
        assert snapshot["transport_stall_observations"] == 3

        history = tmp_path / "transport-health.jsonl"
        assert history.is_file()
        records = [
            json.loads(line)
            for line in history.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert records
        assert records[-1]["diagnosis"] == "POLL_STALLED"
    finally:
        _close(supervisor)


def test_healthy_observation_resets_poll_stall_confirmation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor(
        [],
        readiness_url="http://127.0.0.1:8080/readyz",
        state_dir=tmp_path,
    )
    payloads = iter([
        _payload(poll_age=120),
        _payload(poll_age=120),
        _payload(poll_age=1),
        _payload(poll_age=120),
    ])
    monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: next(payloads))
    try:
        assert supervisor.transport_snapshot(True)["stall_observations"] == 1
        assert supervisor.transport_snapshot(True)["stall_observations"] == 2
        healthy = supervisor.transport_snapshot(True)
        assert healthy["diagnosis"] == "HEALTHY"
        assert healthy["stall_observations"] == 0
        again = supervisor.transport_snapshot(True)
        assert again["stall_observations"] == 1
        assert again["restart_confirmed"] is False
    finally:
        _close(supervisor)


def test_upstream_idle_never_counts_toward_transport_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor(
        [],
        readiness_url="http://127.0.0.1:8080/readyz",
        state_dir=tmp_path,
    )
    activity = tmp_path / "activity.json"
    activity.write_text(
        json.dumps({
            "schema_version": 1,
            "active_calls": 0,
            "last_tool_name": "server_health",
            "last_received_at": time.time() - 900,
            "last_completed_at": time.time() - 899,
        }),
        encoding="utf-8",
    )
    supervisor.current_tool_activity_path = activity
    monkeypatch.setattr(
        supervisor,
        "_fetch_tunnel_health",
        lambda: _payload(poll_age=1, last_enqueue_age=900),
    )
    try:
        for _ in range(5):
            result = supervisor.transport_snapshot(True)
            assert result["diagnosis"] == "UPSTREAM_IDLE"
            assert result["restart_recommended"] is False
            assert result["restart_confirmed"] is False
            assert result["stall_observations"] == 0
        assert supervisor.state_snapshot()["transport_restart_confirmed"] is False
    finally:
        _close(supervisor)


def test_supervisor_observes_terminal_job_without_next_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlite3

    now = time.time()
    with sqlite3.connect(tmp_path / "jobs.sqlite3") as db:
        db.execute("CREATE TABLE jobs (status TEXT, updated REAL, exit_code INTEGER)")
        db.execute("INSERT INTO jobs VALUES ('failed', ?, 1)", (now - 900,))
    activity = tmp_path / "activity.json"
    activity.write_text(json.dumps({
        "generation_id": "test-generation", "active_calls": 0,
        "last_received_at": now - 1200, "last_completed_at": now - 1199,
    }), encoding="utf-8")
    tunnel = _payload(poll_age=1, last_enqueue_age=1200)
    components = tunnel["components"]
    assert isinstance(components, dict)
    response = components["response-delivery"]
    assert isinstance(response, dict)
    details = response["details"]
    assert isinstance(details, dict)
    details["last_accepted"] = now - 1198

    supervisor = Supervisor([], readiness_url="http://127.0.0.1:8080/readyz", state_dir=tmp_path)
    supervisor.current_tool_activity_path = activity
    monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: tunnel)
    try:
        result = supervisor.transport_snapshot(True)
        continuation = result["continuation"]
        assert continuation["state"] == "JOB_FINISHED_NO_NEXT_POLL_OBSERVED"
        assert continuation["job_exit_code"] == 1
        assert result["restart_recommended"] is False
        history = (tmp_path / "transport-health.jsonl").read_text(encoding="utf-8")
        assert "JOB_FINISHED_NO_NEXT_POLL_OBSERVED" in history
    finally:
        _close(supervisor)


def test_supervisor_marks_failed_terminal_delivery_uncertain_without_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = time.time()
    activity = tmp_path / "activity.json"
    activity.write_text(json.dumps({
        "active_calls": 0, "last_received_at": now - 900, "last_completed_at": now - 899,
    }), encoding="utf-8")
    tunnel = _payload(poll_age=1, last_enqueue_age=900)
    components = tunnel["components"]
    assert isinstance(components, dict)
    response = components["response-delivery"]
    assert isinstance(response, dict)
    response["status"] = "error"
    response["state"] = "failed"
    response["details"] = {"disposition": "failed", "http_status": 503, "in_progress": 0}
    supervisor = Supervisor([], readiness_url="http://127.0.0.1:8080/readyz", state_dir=tmp_path)
    supervisor.current_tool_activity_path = activity
    monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: tunnel)
    try:
        result = supervisor.transport_snapshot(True)
        assert result["diagnosis"] == "RESPONSE_DELIVERY_STALLED"
        assert result["continuation"]["state"] == "TRANSPORT_RESPONSE_UNCERTAIN"
        assert result["restart_recommended"] is False
        assert result["restart_confirmed"] is False
    finally:
        _close(supervisor)


def test_sustained_outage_requires_confirmations_and_success_resets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor([], readiness_url="http://127.0.0.1:8080/readyz", state_dir=tmp_path)
    tunnel = _payload(poll_age=0)
    components = tunnel["components"]
    assert isinstance(components, dict)
    control = components["control-plane"]
    details = control["details"]
    details.update(last_success=time.time() - 240, consecutive_failures=4)
    control.update(status="degraded", state="backoff")
    monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: tunnel)
    try:
        assert supervisor.transport_snapshot(True)["restart_confirmed"] is False
        assert supervisor.transport_snapshot(True)["restart_confirmed"] is False
        result = supervisor.transport_snapshot(True)
        assert result["diagnosis"] == "POLL_OUTAGE"
        assert result["restart_confirmed"] is True
        history = (tmp_path / "transport-health.jsonl").read_text(encoding="utf-8")
        assert any(json.loads(line)["restart_confirmed"] for line in history.splitlines())
        details.update(last_success=time.time(), consecutive_failures=0)
        control.update(status="ok", state="idle")
        result = supervisor.transport_snapshot(True)
        assert result["diagnosis"] == "HEALTHY"
        assert result["stall_observations"] == 0
        assert result["restart_confirmed"] is False
    finally:
        _close(supervisor)


def test_supervisor_budget_blocks_repeated_transport_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor([], readiness_url="http://127.0.0.1:8080/readyz", state_dir=tmp_path)
    clock = [1000.0]
    monkeypatch.setattr("scripts.supervisor.time.monotonic", lambda: clock[0])
    tunnel = _payload(poll_age=120)
    monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: tunnel)
    try:
        for attempt in (800.0, 900.0, 999.0):
            supervisor._recovery_budget.record_restart(attempt)
        for _ in range(5):
            result = supervisor.transport_snapshot(True)
            assert result["diagnosis"] == "POLL_STALLED"
            assert result["restart_confirmed"] is False
            assert result["recovery_budget"]["state"] == "open"
        assert supervisor.state_snapshot()["transport_restart_confirmed"] is False
        clock[0] = 1899.0
        result = supervisor.transport_snapshot(True)
        assert result["recovery_budget"]["state"] == "half_open"
        assert result["restart_confirmed"] is True
        history = (tmp_path / "transport-health.jsonl").read_text(encoding="utf-8")
        assert '"recovery_budget"' in history
    finally:
        _close(supervisor)


def test_initial_failure_timer_is_monotonic_and_scoped_to_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor([], readiness_url="http://127.0.0.1:8080/readyz", state_dir=tmp_path)
    tunnel = _payload(poll_age=0)
    components = tunnel["components"]
    runtime = tunnel["runtime"]
    assert isinstance(components, dict) and isinstance(runtime, dict)
    runtime["uptime_seconds"] = 7200
    control = components["control-plane"]
    details = control["details"]
    details.pop("last_success")
    details["consecutive_failures"] = 4
    control.update(status="degraded", state="backoff")
    clock = [100.0]
    monkeypatch.setattr("scripts.supervisor.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: tunnel)
    try:
        assert supervisor.transport_snapshot(True)["restart_recommended"] is False
        clock[0] += 200
        assert supervisor.transport_snapshot(True)["restart_recommended"] is True
        # A different runtime cannot inherit the previous failure duration.
        runtime["instance_id"] = "runtime-new"
        assert supervisor.transport_snapshot(True)["restart_recommended"] is False
        clock[0] += 200
        assert supervisor.transport_snapshot(True)["restart_recommended"] is True
        # Missing evidence resets the timer; recovery must be reconfirmed.
        monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: None)
        assert supervisor.transport_snapshot(True)["restart_recommended"] is False
        monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: tunnel)
        assert supervisor.transport_snapshot(True)["restart_recommended"] is False
    finally:
        _close(supervisor)


def test_supervisor_restarts_sustained_poll_outage_with_healthy_local_probes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise real supervisor, child heartbeat and HTTP readiness boundaries."""
    monkeypatch.setattr("scripts.supervisor.restart_delay", lambda failures: 0)
    monkeypatch.setattr("scripts.supervisor.audit_action", lambda *args, **kwargs: None)
    counter = tmp_path / "attempts"
    outage = threading.Event()
    code = f"""
import os
import time
from pathlib import Path

p = Path({str(counter)!r})
n = int(p.read_text()) + 1 if p.exists() else 1
p.write_text(str(n))
heartbeat = Path(os.environ["MCP_HEARTBEAT_FILE"])
while True:
    heartbeat.write_text(str(os.getpid()))
    time.sleep(0.05)
"""

    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b"ready"
            if self.path.startswith("/health"):
                tunnel = _payload(poll_age=0)
                components = tunnel["components"]
                assert isinstance(components, dict)
                if outage.is_set() and counter.is_file() and counter.read_text() == "1":
                    control = components["control-plane"]
                    control.update(status="degraded", state="backoff")
                    control["details"].update(last_success=time.time() - 240, consecutive_failures=4)
                body = json.dumps(tunnel).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), HealthHandler)
    http_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    supervisor = Supervisor(
        [sys.executable, "-c", code],
        readiness_url=f"http://127.0.0.1:{httpd.server_port}/readyz",
        state_dir=tmp_path, grace=2.0, interval=0.05,
    )
    # This watchdog fixture intentionally serves HTTP from pytest, not from
    # the runtime child. Isolate that synthetic ownership boundary.
    monkeypatch.setattr(supervisor, "_ensure_runtime_port_available", lambda: (True, None))
    monkeypatch.setattr(supervisor, "_listener_owned", lambda port, active: active.poll() is None)
    thread = threading.Thread(target=supervisor.run)
    http_thread.start()
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            snapshot = supervisor.state_snapshot()
            if snapshot["state"] == "running" and snapshot["restart_count"] == 0:
                break
            time.sleep(0.05)
        else:
            raise AssertionError(supervisor.state_snapshot())
        assert snapshot["mcp_healthy"] is True
        assert snapshot["tunnel_healthy"] is True
        outage.set()

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            snapshot = supervisor.state_snapshot()
            if snapshot["state"] == "running" and snapshot["restart_count"] == 1:
                break
            time.sleep(0.05)
        else:
            raise AssertionError(supervisor.state_snapshot())
        assert counter.read_text() == "2"
        assert snapshot["last_exit_reason"] == "watchdog_poll_outage"
        assert snapshot["mcp_healthy"] is True
        assert snapshot["tunnel_healthy"] is True
        history = (tmp_path / "transport-health.jsonl").read_text(encoding="utf-8")
        assert any(
            item["diagnosis"] == "POLL_OUTAGE" and item["restart_confirmed"] and item["ready"]
            for item in (json.loads(line) for line in history.splitlines())
        )
    finally:
        supervisor.stop.set()
        thread.join(timeout=10)
        httpd.shutdown()
        httpd.server_close()
        http_thread.join(timeout=5)
        _close(supervisor)
    assert not thread.is_alive()


def test_repeated_control_plane_rejection_is_visible_without_watchdog_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor = Supervisor([], readiness_url="http://127.0.0.1:8080/readyz", state_dir=tmp_path)
    tunnel = _payload(poll_age=0)
    components = tunnel["components"]
    assert isinstance(components, dict)
    control = components["control-plane"]
    control.update(status="degraded", state="backoff")
    control["details"].update(last_success=time.time() - 2520, consecutive_failures=253, http_status=403)
    response = components["response-delivery"]
    response.update(status="degraded", state="failed")
    response["details"].update(http_status=403, disposition="failed")
    monkeypatch.setattr(supervisor, "_fetch_tunnel_health", lambda: tunnel)
    try:
        for _ in range(6):
            result = supervisor.transport_snapshot(True)
            assert result["diagnosis"] == "CONTROL_PLANE_REJECTED"
            assert result["restart_recommended"] is False
            assert result["restart_confirmed"] is False
            assert result["stall_observations"] == 0
        assert supervisor.state_snapshot()["transport_diagnosis"] == "CONTROL_PLANE_REJECTED"
    finally:
        _close(supervisor)

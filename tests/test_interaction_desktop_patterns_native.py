"""Independent application effect oracle for native UIA patterns."""
from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import psutil
import pytest

from core.interaction.actions import ActionRequest, Expectation, ExpectationProperty, Verb
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.interaction.workflow import create_action_workflow, create_task_workflow, execute_action_workflow, execute_task_workflow
from core.process_ownership import spawn_owned_process
from core.recovery import OPERATION_RECOVERY
from core.resource_claims import RESOURCE_CAPABILITY_ENV
from core.workflow_store import WorkflowStore
from tools.desktop import interaction_worker
from tools.desktop.interaction_adapter import DesktopBinding


def _compile_fixture(tmp_path: Path) -> Path:
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    compiler = framework / "csc.exe"
    source = Path(__file__).parent / "fixtures/interaction_wpf_patterns.cs"
    executable = tmp_path / "patterns.exe"
    subprocess.run(
        [str(compiler), "/nologo", "/target:winexe", f"/r:{framework / 'System.Xaml.dll'}",
         *[f"/r:{framework / 'WPF' / dll}" for dll in ("WindowsBase.dll", "PresentationCore.dll", "PresentationFramework.dll")],
         f"/out:{executable}", str(source)],
        check=True, capture_output=True, timeout=30,
    )
    return executable


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires interactive Windows UIA")
def test_real_wpf_toggle_select_expand_collapse(tmp_path: Path) -> None:
    executable = _compile_fixture(tmp_path)
    title = "CP WPF fixture " + uuid.uuid4().hex
    output = tmp_path / "effects.txt"
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)),
                                                              window_title=title, timeout_sec=20))

            async def act(verb: Verb, locator: Locator, prop: ExpectationProperty, equals: str, value: str | None = None) -> None:
                snapshot = await engine.observe("fixture", ref)
                assert not snapshot.truncated
                target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb=verb, value=value,
                    expected=Expectation(locator=locator, property=prop, equals=equals), timeout_sec=10,
                )
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == "verified", result
                assert await engine.act("fixture", request) == result

            check = Locator(role="checkbox", name="Fixture choice", identifier="fixture-check")
            selected = Locator(role="listitem", name="Second fixture", identifier="fixture-second")
            parent = Locator(role="treeitem", name="Fixture parent", identifier="fixture-parent")
            await act("toggle", check, "checked", "true", "true")
            await act("toggle", check, "checked", "false", "false")
            await act("select", selected, "selected", "true", "Second fixture")
            await act("expand", parent, "expanded", "true")
            await act("collapse", parent, "expanded", "false")
            assert output.read_text(encoding="utf-8-sig").splitlines() == [
                "toggle:True", "toggle:False", "select:Second fixture",
                "expand:Fixture parent", "collapse:Fixture parent",
            ]

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

def run_crash_post(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    executable = _compile_fixture(tmp_path)
    title = "CP WPF fault " + uuid.uuid4().hex
    output = tmp_path / "effects.txt"
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    injected: list[int] = []

    def spawn(command: Any, **kwargs: Any) -> Any:
        if RESOURCE_CAPABILITY_ENV in kwargs["env"]:
            # Crash the real native worker at the durable terminal-write
            # boundary after two independent native state observations.
            code = """
import os
from core.recovery import OPERATION_RECOVERY
from tools.desktop.interaction_worker import main
original = OPERATION_RECOVERY.finish
def lost_result(handle, **kwargs):
    if kwargs.get("known_result") == "verified":
        os._exit(37)
    return original(handle, **kwargs)
OPERATION_RECOVERY.finish = lost_result
raise SystemExit(main())
"""
            proc = spawn_owned_process([sys.executable, "-E", "-s", "-c", code], **kwargs)
            injected.append(proc.pid)
            return proc
        return spawn_owned_process(command, **kwargs)

    monkeypatch.setattr(interaction_worker, "spawn_owned_process", spawn)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)),
                                                              window_title=title, timeout_sec=20))
            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, DesktopBinding) and binding.owned is not None
            locator = Locator(role="checkbox", identifier="fixture-check")
            snapshot = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="toggle", value="true",
                expected=Expectation(locator=locator, property="checked", equals="true"), timeout_sec=10,
            )
            await engine.approve("fixture", request)
            result = await engine.act("fixture", request)
            assert result.outcome == "uncertain", result
            assert await engine.act("fixture", request) == result
            assert OPERATION_RECOVERY.interaction_status("fixture", request.request_id)["state"] == "uncertain"
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["toggle:True"]
            assert await engine.close("fixture", ref)
            assert binding.owned.poll() is not None
        async with native_engine() as restarted:
            replay = await restarted.act("fixture", request)
            assert replay.outcome == "uncertain"
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["toggle:True"]
        assert len(injected) == 1
        assert all(not psutil.pid_exists(pid) for pid in injected)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
    return {"artifact_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "fixture_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
            "worker_crash_count": len(injected), "effect_count": 1, "outcome": "uncertain"}


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires interactive Windows UIA")
def test_actual_uia_worker_exit_after_effect_cannot_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_crash_post(tmp_path, monkeypatch)


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires interactive Windows UIA")
def test_real_desktop_workflow_exact_action(tmp_path: Path) -> None:
    executable = _compile_fixture(tmp_path)
    title = "CP WPF workflow " + uuid.uuid4().hex
    output = tmp_path / "effects.txt"
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflow.sqlite3")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)),
                                                              window_title=title, timeout_sec=20))
            locator = Locator(role="checkbox", identifier="fixture-check")
            snapshot = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="toggle", value="true",
                expected=Expectation(locator=locator, property="checked", equals="true"), timeout_sec=10,
            )
            wid = create_action_workflow(store, "fixture", request)["workflow_id"]
            await engine.approve("fixture", request)
            result = await execute_action_workflow(store, engine, "fixture", request, wid)
            assert result["state"] == "completed", result
            assert not store.active_admissions(wid)
            assert (await execute_action_workflow(store, engine, "fixture", request, wid))["state"] == "completed"
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["toggle:True"]
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires native UIA and Chromium")
def test_real_cross_app_task(tmp_path: Path) -> None:
    executable = _compile_fixture(tmp_path)
    title = "CP WPF cross app " + uuid.uuid4().hex
    output = tmp_path / "effects.txt"
    effects: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            page = b"<label>Draft<input oninput=\"fetch('/effect',{method:'POST'})\"></label>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
        def do_POST(self) -> None:
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["toggle:True"]
            effects.append("browser")
            self.send_response(204)
            self.end_headers()
        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflow.sqlite3")

    async def run() -> None:
        async with native_engine() as engine:
            desktop = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)),
                                                                  window_title=title, timeout_sec=20))
            browser = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            check = Locator(role="checkbox", identifier="fixture-check")
            draft = Locator(role="textbox", name="Draft")
            snapshot = await engine.observe("fixture", desktop)
            first = ActionRequest(
                request_id=uuid.uuid4().hex, target=await engine.find("fixture", desktop, snapshot.snapshot_id, check),
                verb="toggle", value="true", expected=Expectation(locator=check, property="checked", equals="true"), timeout_sec=10,
            )
            snapshot = await engine.observe("fixture", browser)
            second = ActionRequest(
                request_id=uuid.uuid4().hex, target=await engine.find("fixture", browser, snapshot.snapshot_id, draft),
                verb="fill", value="fixture cross app", expected=Expectation(locator=draft, property="value", equals="fixture cross app"),
            )
            requests = (first, second)
            wid = create_task_workflow(store, "fixture", uuid.uuid4().hex, requests)["workflow_id"]
            for request in requests:
                await engine.approve("fixture", request)
            result = await execute_task_workflow(store, engine, "fixture", requests, wid)
            assert result["state"] == "completed", result
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["toggle:True"]
            assert effects == ["browser"]
            assert not store.active_admissions(wid)
            assert (await execute_task_workflow(store, engine, "fixture", requests, wid))["state"] == "completed"
            assert effects == ["browser"]
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

"""Restart tests run in independent Python/GUI processes, with persistent app effects."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from core.workflow_store import WorkflowStore

NATIVE = os.getenv("CP_RUN_NATIVE_INTERACTION") == "1"
ROOT = Path(__file__).resolve().parents[1]
CHILD = r"""
import asyncio, json, sys, uuid
from pathlib import Path
from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.interaction.plan import ActionStep, LiteralText, PlanExpectation, PlanSpec
from core.interaction.task import create_rebindable_plan_task, run_rebindable_plan_task
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore

root, kind, endpoint, task_id, wid, consent = sys.argv[1:]
root=Path(root)
store=WorkflowStore(root/"workflow.sqlite3")
OPERATION_RECOVERY.configure(root/"recovery.jsonl",uuid.uuid4().hex)
plan=PlanSpec(steps=tuple(
    ActionStep(surface="app",locator=Locator(role="button",identifier="apply"),verb="click",
       expected=PlanExpectation(locator=Locator(identifier="result"),property="text",equals=LiteralText(text=str(n))),
       timeout_sec=15 if kind=="desktop" else 5)
    for n in (1,2)),deadline_sec=180)
approved=[]
async def approve(req:ActionRequest)->bool:
    approved.append(req.expected.equals)
    return True
async def run():
    async with native_engine() as engine:
        if kind=="desktop":
            request=DesktopLaunch(executable=endpoint, argv=("CP rebind fixture",str(root/"effects.txt")),
                                  window_title="CP rebind fixture",timeout_sec=20)
        else:
            request=BrowserOpen(url=endpoint)
        ref=await engine.open("fixture",request)
        refs={"app":ref}
        versions={"app":"fixture-v1"}
        if consent=="race":
            from tools.browser.interaction_adapter import BrowserBinding
            original=engine.check_checkpoint
            async def change_after_review(owner, surface, expected):
                result=await original(owner,surface,expected)
                if result:
                    binding=engine._surfaces[ref.surface_id].binding
                    assert isinstance(binding,BrowserBinding)
                    await binding.page.evaluate("() => document.querySelector('p').textContent='changed after review'")
                return result
            engine.check_checkpoint=change_after_review
        try:
            actual=wid
            if wid=="new":
                actual=(await create_rebindable_plan_task(store,engine,"fixture",task_id,plan,refs,versions,
                    consent=consent in {"yes","race"}))["workflow_id"]
            state=await run_rebindable_plan_task(store,engine,"fixture",task_id,actual,plan,refs,versions,
                consent=consent in {"yes","race"},approve=approve,pause_after=1 if wid=="new" else None)
            print(json.dumps({"state":state["state"],"workflow_id":actual,"approvals":approved,
                "surface_id":ref.surface_id,"epoch":ref.epoch}))
        except ToolError as exc:
            print(json.dumps({"error":exc.code,"approvals":approved}))
try:
    asyncio.run(run())
finally:
    OPERATION_RECOVERY.configure(None,None)
"""


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[int]] = []
    override: ClassVar[str | None] = None

    def do_GET(self) -> None:
        count = self.override if self.override is not None else str(len(self.events))
        page = (f'<p data-testid="result">{count}</p>'
                '<button data-testid="apply" onclick="fetch(\'/effect\',{method:\'POST\'}).then(r=>r.text())'
                '.then(n=>document.querySelector(\'p\').textContent=n)">Apply</button>').encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        n = len(self.events) + 1
        self.events.append(n)
        payload = str(n).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        pass


def _child(root: Path, kind: str, endpoint: str, task_id: str, wid: str = "new", consent: str = "yes") -> dict[str, object]:
    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(root), kind, endpoint, task_id, wid, consent],
        cwd=ROOT, capture_output=True, text=True, timeout=100,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    return dict(json.loads(result.stdout.strip().splitlines()[-1]))


@pytest.mark.skipif(not NATIVE, reason="Requires real Chromium")
def test_rebind_browser_task_across_processes(tmp_path: Path) -> None:
    Handler.events.clear()
    Handler.override = None
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    task_id = uuid.uuid4().hex
    try:
        first = _child(tmp_path, "browser", url, task_id)
        assert first.get("state") == "paused", first
        wid = str(first["workflow_id"])
        assert first["approvals"] == ["1"] and Handler.events == [1]
        denied = _child(tmp_path, "browser", url, task_id, wid, consent="no")
        assert denied == {"error": "interaction_rebind_consent", "approvals": []}
        wrong = _child(tmp_path, "browser", url.replace("127.0.0.1", "localhost"), task_id, wid)
        assert wrong == {"error": "interaction_workflow_conflict", "approvals": []}
        Handler.override = "changed"
        changed = _child(tmp_path, "browser", url, task_id, wid)
        assert changed == {"error": "interaction_task_checkpoint_changed", "approvals": []}
        assert WorkflowStore(tmp_path/"workflow.sqlite3").get(wid)["state"] == "paused"
        assert Handler.events == [1]
        Handler.override = None
        second = _child(tmp_path, "browser", url, task_id, wid)
        assert second.get("state") == "completed", second
        assert second["epoch"] != first["epoch"] and second["surface_id"] != first["surface_id"]
        assert second["workflow_id"] == wid and second["approvals"] == ["2"]
        assert Handler.events == [1, 2]
        replay = _child(tmp_path, "browser", url, task_id, wid)
        assert replay["state"] == "completed" and not replay["approvals"]
        assert Handler.events == [1, 2]
        assert not WorkflowStore(tmp_path/"workflow.sqlite3").active_admissions(wid)
    finally:
        Handler.override = None
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(os.name != "nt" or not NATIVE, reason="Requires real WPF")
def test_rebind_desktop_task_across_processes(tmp_path: Path) -> None:
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    exe = tmp_path / "rebind.exe"
    source = Path(__file__).parent / "fixtures/interaction_wpf_rebind.cs"
    subprocess.run(
        [str(framework / "csc.exe"), "/nologo", "/target:winexe", f"/r:{framework / 'System.Xaml.dll'}",
         *[f"/r:{framework / 'WPF' / dll}" for dll in ("WindowsBase.dll", "PresentationCore.dll", "PresentationFramework.dll")],
         f"/out:{exe}", str(source)], check=True, capture_output=True, timeout=30,
    )
    task_id = uuid.uuid4().hex
    first = _child(tmp_path, "desktop", str(exe), task_id)
    assert first.get("state") == "paused", first
    wid = str(first["workflow_id"])
    effects = tmp_path / "effects.txt"
    assert effects.read_text(encoding="utf-8-sig").splitlines() == ["1"]
    second = _child(tmp_path, "desktop", str(exe), task_id, wid)
    assert second.get("state") == "completed", second
    assert second["epoch"] != first["epoch"] and second["surface_id"] != first["surface_id"]
    assert second["workflow_id"] == wid and second["approvals"] == ["2"]
    assert effects.read_text(encoding="utf-8-sig").splitlines() == ["1", "2"]
    assert not WorkflowStore(tmp_path/"workflow.sqlite3").active_admissions(wid)

@pytest.mark.skipif(not NATIVE, reason="Requires real Chromium")
def test_rebind_checkpoint_change_after_review_blocks_admission(tmp_path: Path) -> None:
    Handler.events.clear()
    Handler.override = None
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    task_id = uuid.uuid4().hex
    try:
        first = _child(tmp_path, "browser", url, task_id)
        assert first.get("state") == "paused", first
        wid = str(first["workflow_id"])
        raced = _child(tmp_path, "browser", url, task_id, wid, consent="race")
        assert raced["state"] == "failed" and raced["approvals"] == [], raced
        assert Handler.events == [1]
        store = WorkflowStore(tmp_path/"workflow.sqlite3")
        ops = store.list_operations(wid)["items"]
        assert [op["state"] for op in ops] == ["succeeded", "failed"]
        assert not store.active_admissions(wid)
        rejected = _child(tmp_path, "browser", url, task_id, wid)
        assert rejected == {"error": "interaction_task_state", "approvals": []}
        assert Handler.events == [1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

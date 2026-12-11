"""Real durable dynamic task pause/resume and exact operation binding."""
from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.interaction.plan import ActionStep, LiteralText, PlanExpectation, PlanSpec
from core.interaction.task import cancel_plan_task, create_plan_task, plan_task_status, run_plan_task
from core.recovery import OPERATION_RECOVERY
from core.workflow_executor import NATIVE_ONLY_ROUTING, WorkflowExecutor
from core.workflow_store import WorkflowStore


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        data = b"""<button data-testid="apply" onclick="fetch('/effect',{method:'POST'}).then(r=>r.text()).then(n=>
document.querySelector('p').textContent=n)">Apply</button><p data-testid="result">0</p>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        type(self).events.append(self.path)
        data = str(len(type(self).events)).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_dynamic_task_pause_reopen_store_resume_and_no_replay(tmp_path: Path) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflow.sqlite3")
    task_id = uuid.uuid4().hex
    plan = PlanSpec(steps=tuple(
        ActionStep(surface="page", locator=Locator(identifier="apply"), verb="click",
                   expected=PlanExpectation(locator=Locator(identifier="result"), property="text", equals=LiteralText(text=str(n))))
        for n in (1, 2, 3)
    ), deadline_sec=90)
    approvals: list[str] = []

    async def approve(request: ActionRequest) -> bool:
        approvals.append(request.expected.equals)
        return True

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            refs = {"page": ref}
            created = create_plan_task(store, "fixture", task_id, plan, refs)
            wid = created["workflow_id"]
            assert create_plan_task(store, "fixture", task_id, plan, refs)["workflow_id"] == wid
            with pytest.raises(ToolError, match="adapter"):
                await asyncio.to_thread(WorkflowExecutor(store, route_planner=NATIVE_ONLY_ROUTING, enable_dag_execution=True).execute,
                                        wid, owner_id="generic")
            assert Handler.events == []
            result = await run_plan_task(store, engine, "fixture", task_id, wid, plan, refs, approve=approve, pause_after=1)
            assert result["state"] == "paused", result
            assert Handler.events == ["/effect"] and approvals == ["1"]
            assert not store.active_admissions(wid)
            reopened = WorkflowStore(store.path)
            assert plan_task_status(reopened, "fixture", wid)["state"] == "paused"
            with pytest.raises(ToolError, match="owner"):
                plan_task_status(reopened, "other", wid)
            with pytest.raises(ToolError, match="owner"):
                cancel_plan_task(reopened, "other", wid, result["version"])
            with pytest.raises(ToolError, match="exact plan"):
                await run_plan_task(reopened, engine, "fixture", task_id, wid,
                                    plan.model_copy(update={"deadline_sec": 80.0}), refs, approve=approve)
            other = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            with pytest.raises(ToolError, match="exact plan"):
                await run_plan_task(reopened, engine, "fixture", task_id, wid, plan, {"page": other}, approve=approve)
            assert Handler.events == ["/effect"]
            result = await run_plan_task(reopened, engine, "fixture", task_id, wid, plan, refs, approve=approve, pause_after=1)
            assert result["state"] == "paused", result
            assert approvals == ["1", "2"] and len(Handler.events) == 2
            result = await run_plan_task(reopened, engine, "fixture", task_id, wid, plan, refs, approve=approve)
            assert result["state"] == "completed", result
            assert approvals == ["1", "2", "3"] and len(Handler.events) == 3
            assert not reopened.active_admissions(wid)
            assert (await run_plan_task(reopened, engine, "fixture", task_id, wid, plan, refs, approve=approve))["state"] == "completed"
            assert len(Handler.events) == 3 and approvals == ["1", "2", "3"]
            for op in reopened.list_operations(wid)["items"]:
                exact = reopened.get_operation_for_reconciliation(op["operation_id"])
                binding = exact["postcondition"]["expected"]
                assert exact["postcondition"]["kind"] == "interaction_receipt"
                assert OPERATION_RECOVERY.interaction_receipt_evidence(**binding)["satisfied"] is True

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
@pytest.mark.parametrize("scenario", ["deny", "uncertain", "cancel", "closed"])
def test_dynamic_task_failure_stops_and_never_replays(tmp_path: Path, scenario: str) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflow.sqlite3")
    task_id = uuid.uuid4().hex
    plan = PlanSpec(steps=tuple(
        ActionStep(surface="page", locator=Locator(identifier="apply"), verb="click", timeout_sec=2,
                   expected=PlanExpectation(locator=Locator(identifier="result"), property="text", equals=LiteralText(text=n)))
        for n in ("never" if scenario == "uncertain" else "1", "2")
    ), deadline_sec=60)
    approvals = []

    async def approve(request: ActionRequest) -> bool:
        approvals.append(request.expected.equals)
        return scenario != "deny"

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            refs = {"page": ref}
            wid = create_plan_task(store, "fixture", task_id, plan, refs)["workflow_id"]
            result = await run_plan_task(store, engine, "fixture", task_id, wid, plan, refs, approve=approve, pause_after=1)
            assert len(approvals) == 1
            if scenario == "deny":
                assert result["state"] == "failed", result
                assert not Handler.events and not store.active_admissions(wid)
                assert store.list_operations(wid)["items"][0]["state"] == "failed"
            elif scenario == "uncertain":
                assert result["state"] == "uncertain", result
                assert Handler.events == ["/effect"]
                operation = store.get_operation(store.list_operations(wid)["items"][0]["operation_id"])
                assert operation["state"] == "uncertain"
                assert not OPERATION_RECOVERY.interaction_receipt_evidence(**operation["postcondition"]["expected"])["conclusive"]
            else:
                assert result["state"] == "paused", result
                assert Handler.events == ["/effect"] and not store.active_admissions(wid)
                if scenario == "cancel":
                    assert cancel_plan_task(store, "fixture", wid, result["version"])["state"] == "cancelled"
                else:
                    await engine.close("fixture", ref)
            with pytest.raises(ToolError, match=r"queued|closed|missing|stale"):
                await run_plan_task(store, engine, "fixture", task_id, wid, plan, refs, approve=approve)
            assert len(Handler.events) == (0 if scenario == "deny" else 1)
            assert len(approvals) == 1

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

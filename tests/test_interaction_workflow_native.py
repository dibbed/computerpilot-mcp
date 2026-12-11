"""Real native action admitted by the existing WorkflowStore, no remote grant."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
import uuid
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.interaction.plan import run_plan
from core.interaction.recipe import Recipe, RecipeAction, RecipeExpectation, Slot
from core.interaction.workflow import (
    cancel_task,
    create_action_workflow,
    create_task_workflow,
    execute_action_workflow,
    execute_task_workflow,
    task_status,
)
from core.reconcilers import evaluate_postcondition
from core.recovery import OPERATION_RECOVERY
from core.recovery_models import Postcondition
from core.workflow_actions import ACTION_HANDLERS, ActionContext, SideEffectUncertain
from core.workflow_executor import NATIVE_ONLY_ROUTING, WorkflowExecutor
from core.workflow_reconciliation import reconcile_operation
from core.workflow_store import WorkflowStore


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[int] = 0

    def do_GET(self) -> None:
        page = b"""<label>Draft<input data-testid="draft" oninput="fetch('/effect',{method:'POST'})"></label>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        type(self).events += 1
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
@pytest.mark.parametrize("lose_result", [False, True])
def test_real_workflow_exact_action_and_durable_postcondition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lose_result: bool,
) -> None:
    Handler.events = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    journal = tmp_path / "recovery.jsonl"
    OPERATION_RECOVERY.configure(journal, "workflow-fixture")
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    marker = "fixture-value-" + uuid.uuid4().hex
    if lose_result:
        original = ACTION_HANDLERS["interaction_action"]

        def lost(arguments: dict[str, Any], timeout: float, context: ActionContext) -> dict[str, Any]:
            assert original(arguments, timeout, context)["outcome"] == "verified"
            raise SideEffectUncertain("Injected loss of workflow result after verified UI effect.")

        monkeypatch.setitem(ACTION_HANDLERS, "interaction_action", lost)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            locator = Locator(role="textbox", name="Draft")
            snapshot = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="fill", value=marker,
                expected=Expectation(locator=locator, property="value", equals=marker), timeout_sec=5,
            )
            workflow = create_action_workflow(store, "fixture", request)
            wid = workflow["workflow_id"]
            assert create_action_workflow(store, "fixture", request)["workflow_id"] == wid
            with pytest.raises(ToolError):
                create_action_workflow(store, "other", request)
            with pytest.raises(ToolError):
                create_action_workflow(store, "fixture", request.model_copy(update={"value": "changed"}))
            executor = WorkflowExecutor(store, route_planner=NATIVE_ONLY_ROUTING, enable_dag_execution=True)
            with pytest.raises(ToolError, match="trusted local"):
                await asyncio.to_thread(executor.execute, wid, owner_id="generic")
            assert Handler.events == 0
            assert store.get(wid)["state"] == "queued"
            with pytest.raises(ToolError, match="approval"):
                await execute_action_workflow(store, engine, "fixture", request, wid)
            assert store.get(wid)["state"] == "queued"
            await engine.approve("fixture", request)
            with pytest.raises(ToolError):
                await execute_action_workflow(store, engine, "fixture", request.model_copy(update={"value": "changed"}), wid)
            result = await execute_action_workflow(store, engine, "fixture", request, wid)
            assert result["state"] == ("uncertain" if lose_result else "completed"), result
            if lose_result:
                operation = store.list_operations(wid)["items"][0]
                reconciled = reconcile_operation(store, operation["operation_id"], expected_version=operation["version"])
                # Existing DAG authority separately fences unknown cleanup.
                # A verified effect alone must not release that quarantine.
                assert reconciled["workflow"]["state"] == "uncertain", reconciled
                assert reconciled["operation"]["state"] == "succeeded", reconciled
                assert await engine.close("fixture", ref)
                with closing(sqlite3.connect(store.path)) as db:
                    claims = db.execute(
                        "SELECT request_id, owner_token FROM workflow_resource_requests WHERE workflow_id=? AND state='quarantined'",
                        (wid,),
                    ).fetchall()
                assert len(claims) == 1
                request_id, owner_token = claims[0]
                store.resolve_quarantined_resource_request(
                    request_id, owner_token=owner_token, resolution="released",
                    evidence="Fixture browser surface explicitly closed after the drained native action.",
                )
                assert store.get(wid)["state"] == "completed"
                assert not store.active_admissions(wid)
            assert (await execute_action_workflow(store, engine, "fixture", request, wid))["state"] == "completed"
            assert Handler.events == 1
            step = store.execution_definition(wid).steps[0]
            assert marker not in str(step.arguments) and marker not in str(step.postcondition)
            assert step.postcondition is not None
            expected = dict(step.postcondition["expected"])
        OPERATION_RECOVERY.configure(journal, "new-runtime")
        evidence = evaluate_postcondition(Postcondition("interaction_receipt", expected))
        assert evidence.data["conclusive"] and evidence.data["satisfied"]
        forged = evaluate_postcondition(Postcondition("interaction_receipt", {**expected, "digest": "0"*64}))
        assert not forged.data["conclusive"]
        assert Handler.events == 1
        assert marker not in journal.read_text(encoding="utf-8")

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_native_two_surface_task(tmp_path: Path) -> None:
    Handler.events = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "task-fixture")
    store = WorkflowStore(tmp_path / "workflows.sqlite3")

    async def run() -> None:
        async with native_engine() as engine:
            requests = []
            for value in ("first-private", "second-private"):
                ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
                locator = Locator(role="textbox", name="Draft")
                snapshot = await engine.observe("fixture", ref)
                target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
                requests.append(ActionRequest(request_id=uuid.uuid4().hex, target=target, verb="fill", value=value,
                    expected=Expectation(locator=locator, property="value", equals=value), timeout_sec=5))
            exact = tuple(requests)
            key = uuid.uuid4().hex
            wid = create_task_workflow(store, "fixture", key, exact)["workflow_id"]
            assert create_task_workflow(store, "fixture", key, exact)["workflow_id"] == wid
            with pytest.raises(ToolError):
                create_task_workflow(store, "fixture", key, tuple(reversed(exact)))
            with pytest.raises(ToolError):
                task_status(store, "other", wid)
            with pytest.raises(ToolError):
                cancel_task(store, "other", wid, task_status(store, "fixture", wid)["version"])
            await engine.approve("fixture", exact[0])
            with pytest.raises(ToolError, match="approval"):
                await execute_task_workflow(store, engine, "fixture", exact, wid)
            assert Handler.events == 0
            await engine.approve("fixture", exact[1])
            result = await execute_task_workflow(store, engine, "fixture", exact, wid)
            assert result["state"] == "completed", result
            assert Handler.events == 2
            assert (await execute_task_workflow(store, engine, "fixture", exact, wid))["state"] == "completed"
            assert Handler.events == 2
            assert not store.active_admissions(wid)
            assert [op["state"] for op in store.list_operations(wid)["items"]] == ["succeeded", "succeeded"]
            assert "first-private" not in repr(store.execution_definition(wid))
            wid2 = create_task_workflow(store, "fixture", uuid.uuid4().hex, exact)["workflow_id"]
            cancelled = cancel_task(store, "fixture", wid2, task_status(store, "fixture", wid2)["version"])
            assert cancelled["state"] == "cancelled"
            assert Handler.events == 2
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_recipe_binds_and_revalidates_real_browser(tmp_path: Path) -> None:
    Handler.events = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "recipe-fixture")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            locator = Locator(role="textbox", identifier="draft")
            recipe = Recipe(recipe_id="fill", version=1, slots=("value",), steps=(RecipeAction(
                surface="page", locator=locator, verb="fill", value=Slot(name="value"),
                expected=RecipeExpectation(locator=locator, property="value", equals=Slot(name="value")),
            ),))
            async def no(request: ActionRequest) -> bool:
                return False
            async def yes(request: ActionRequest) -> bool:
                return request.value == "runtime-private"
            assert recipe.dry_run()["approval_required"]
            assert Handler.events == 0
            plan = recipe.bind({"value": "runtime-private"})
            denied = await run_plan(engine, "fixture", plan, {"page": ref}, approve=no)
            assert denied.outcome == "blocked" and Handler.events == 0
            result = await run_plan(engine, "fixture", plan, {"page": ref}, approve=yes)
            assert result.outcome == "verified", result
            assert Handler.events == 1
            assert "runtime-private" not in recipe.model_dump_json()
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

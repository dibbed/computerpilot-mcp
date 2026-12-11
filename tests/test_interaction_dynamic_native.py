"""Real dynamic workflow-admitted plans and classic Notepad scope proof."""
from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from test_interaction_desktop_patterns_native import _compile_fixture
from test_interaction_native import Handler, verified_action

from core.interaction.actions import ActionRequest, Expectation
from core.interaction.goal import GoalSpec, HostRecipePlanner, run_goal
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.interaction.plan import ActionStep, LiteralText, OutputText, PlanExpectation, PlanSpec, ReadStep
from core.interaction.recipe import Recipe, RecipeAction, RecipeExpectation
from core.interaction.workflow import run_admitted_plan
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore

NATIVE = os.getenv("CP_RUN_NATIVE_INTERACTION") == "1"


@pytest.mark.skipif(not NATIVE, reason="Requires real Chromium")
def test_dynamic_same_surface_plan_has_durable_effects(tmp_path: Path) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflow.sqlite3")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            draft = Locator(role="textbox", name="Name")
            plan = PlanSpec(steps=(
                ReadStep(surface="page", locator=Locator(identifier="transfer"), output="value"),
                ActionStep(surface="page", locator=draft, verb="fill", value=OutputText(output="value"),
                    expected=PlanExpectation(locator=draft, property="value", equals=OutputText(output="value"))),
                ActionStep(surface="page", locator=Locator(role="button", name="Apply"), verb="click",
                    expected=PlanExpectation(locator=Locator(identifier="result"), property="text",
                                              equals=LiteralText(text="Applied: Cross app fixture seed"))),
            ))
            async def approve(request: ActionRequest) -> bool:
                return request.verb in {"fill", "click"}
            result = await run_admitted_plan(store, engine, "fixture", plan, {"page": ref}, approve=approve)
            assert result.result.outcome == "verified", result
            assert result.result.completed_steps == 3
            assert len(result.workflow_ids) == 2 and len(set(result.workflow_ids)) == 2
            assert Handler.events == [b"Cross app fixture seed"]
            for wid in result.workflow_ids:
                assert store.get(wid)["state"] == "completed"
                assert not store.active_admissions(wid)
                assert "Cross app fixture seed" not in repr(store.execution_definition(wid))
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(os.name != "nt" or not NATIVE, reason="Requires owned Windows WPF")
def test_real_desktop_recipe_workflow(tmp_path: Path) -> None:
    exe = _compile_fixture(tmp_path)
    title = "CP recipe " + uuid.uuid4().hex
    file = tmp_path / "effects.txt"
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflow.sqlite3")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(exe), argv=(title, str(file)), window_title=title))
            check = Locator(role="checkbox", identifier="fixture-check")
            recipe = Recipe(recipe_id="choice", version=1, steps=(
                RecipeAction(surface="app", locator=check, verb="toggle", value=LiteralText(text="true"),
                    expected=RecipeExpectation(locator=check, property="checked", equals=LiteralText(text="true")), timeout_sec=10),
                RecipeAction(surface="app", locator=check, verb="toggle", value=LiteralText(text="false"),
                    expected=RecipeExpectation(locator=check, property="checked", equals=LiteralText(text="false")), timeout_sec=10),
            ), deadline_sec=90)
            async def approve(request: ActionRequest) -> bool:
                return request.verb == "toggle"
            result = await run_goal(store, engine, "fixture", GoalSpec(goal="run choice v1", deadline_sec=90),
                                    HostRecipePlanner(), [recipe], {}, {"app": ref}, approve=approve)
            assert result.result.outcome == "verified", result
            assert result.result.completed_steps == 2 and len(result.workflow_ids) == 2
            assert file.read_text(encoding="utf-8-sig").splitlines() == ["toggle:True", "toggle:False"]
            assert all(store.get(wid)["state"] == "completed" for wid in result.workflow_ids)
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)


@pytest.mark.skipif(os.name != "nt" or not NATIVE, reason="Requires classic Windows Notepad")
def test_real_notepad_owned_edit_not_save(tmp_path: Path) -> None:
    exe = Path(os.environ["WINDIR"]) / "System32/notepad.exe"
    file = tmp_path / ("cp-fixture-" + uuid.uuid4().hex + ".txt")
    file.write_text("fixture original", encoding="utf-8")
    initial = file.read_bytes()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(exe), argv=(str(file),), window_title=file.name+" - Notepad"))
            target = Locator(role="textbox", identifier="15")
            snapshot = await engine.observe("fixture", ref)
            assert "fixture original" not in snapshot.model_dump_json()
            await verified_action(engine, ref, target, "fill",
                Expectation(locator=target, property="value", equals="fixture edited"), "fixture edited")
            # Deliberately do not claim save: no physical key fallback or
            # arbitrary external command is used. Owned process is cleaned.
            assert file.read_bytes() == initial
            assert await engine.close("fixture", ref)
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

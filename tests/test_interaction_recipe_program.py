from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_interaction_desktop_patterns_native import _compile_fixture
from test_interaction_recipe_runtime_native import Handler

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.interaction.plan import LiteralText
from core.interaction.recipe import RecipeAction, RecipeExpectation, Slot
from core.interaction.recipe_catalog import RecipeCatalog
from core.interaction.recipe_program import RecipeProgram, RecipeRepeat
from core.interaction.recipe_recording import RecipeRecorder
from core.interaction.recipe_runtime import reviewed_scopes, run_saved_recipe
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore


def fill(slot: str) -> RecipeAction:
    loc = Locator(role="textbox", identifier="draft")
    return RecipeAction(
        surface="page", locator=loc, verb="fill", value=Slot(name=slot),
        expected=RecipeExpectation(locator=loc, property="value", equals=Slot(name=slot)),
    )


def test_bounded_repeat_compiles_without_runtime_loop() -> None:
    program = RecipeProgram(recipe_id="repeat", version=1, slots=("a", "b"), steps=(
        RecipeRepeat(count=2, body=(fill("a"), fill("b"))),
    ))
    recipe = program.compile()
    assert recipe.steps == (fill("a"), fill("b"), fill("a"), fill("b"))
    assert recipe.dry_run()["effects"] == 4
    bad = RecipeRepeat(count=1, body=(fill("a"),)).model_copy(update={"count": 17})
    with pytest.raises(ValidationError):
        program.model_copy(update={"steps": (bad,)}).compile()
    assert len(recipe.bind({"a": "x", "b": "y"}).steps) == 4
    with pytest.raises(ValidationError):
        RecipeRepeat(count=17, body=(fill("a"),))
    with pytest.raises(ValidationError):
        RecipeProgram(recipe_id="too-large", version=1, slots=("a",), steps=(
            RecipeRepeat(count=16, body=(fill("a"),) * 7),
        ))
    with pytest.raises(ValidationError):
        RecipeProgram(recipe_id="bad-slot", version=1, steps=(RecipeRepeat(count=2, body=(fill("a"),)),))


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_record_and_repeat_recipe_real_effects(tmp_path: Path) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    catalog = RecipeCatalog("fixture", root=tmp_path / "recipes", enabled=True)
    versions = {"page": "fixture-v1"}
    approved: list[str] = []

    async def approve(request: ActionRequest) -> bool:
        assert request.value is not None
        approved.append(request.value)
        return True

    async def deny(request: ActionRequest) -> bool:
        return False

    async def run() -> None:
        async with native_engine() as engine:
            url = f"http://127.0.0.1:{server.server_port}/"
            ref = await engine.open("fixture", BrowserOpen(url=url))
            refs = {"page": ref}
            with pytest.raises(ToolError, match="consent"):
                await RecipeRecorder.start(engine, store, "fixture", refs, versions, consent=False)
            recorder = await RecipeRecorder.start(engine, store, "fixture", refs, versions, consent=True)
            result = await recorder.record_action(fill("a"), {"a": "private-recorded"}, approve=approve)
            assert result.result.outcome == "verified"
            with pytest.raises(ToolError, match="consent"):
                await recorder.publish(catalog, "recorded", 1, consent=False)
            draft = await recorder.review("recorded", 1)
            assert "private-recorded" not in draft.model_dump_json()
            assert not catalog.path.exists()
            revision = await recorder.publish(catalog, "recorded", 1, consent=True)
            assert revision.recipe == draft
            assert revision.recipe is not None
            assert revision.recipe.steps == (fill("a"),)
            assert "private-recorded" not in catalog.path.read_text(encoding="utf-8")
            with pytest.raises(ToolError, match="closed"):
                await recorder.record_action(fill("a"), {"a": "forbidden"}, approve=approve)
            replay = await run_saved_recipe(catalog, store, engine, "recorded", 1, {"a": "replayed"}, refs, versions, approve=approve)
            assert replay.result.outcome == "verified"
            rejected = await RecipeRecorder.start(engine, store, "fixture", refs, versions, consent=True)
            result = await rejected.record_action(fill("a"), {"a": "denied"}, approve=deny)
            assert result.result.outcome == "blocked"
            with pytest.raises(ToolError, match="closed"):
                await rejected.publish(catalog, "denied", 1, consent=True)
            program = RecipeProgram(recipe_id="repeat", version=1, slots=("a", "b"), steps=(
                RecipeRepeat(count=2, body=(fill("a"), fill("b"))),
            ))
            catalog.publish(program.compile(), await reviewed_scopes(engine, "fixture", refs, versions), consent=True)
            result = await run_saved_recipe(
                catalog, store, engine, "repeat", 1, {"a": "alpha", "b": "beta"}, refs, versions, approve=approve,
            )
            assert result.result.outcome == "verified", result
            assert len(result.workflow_ids) == 4
            assert len(set(result.workflow_ids)) == 4
            assert all(store.get(wid)["state"] == "completed" for wid in result.workflow_ids)
            assert Handler.events == [b"private-recorded", b"replayed", b"alpha", b"beta", b"alpha", b"beta"]
            assert approved == ["private-recorded", "replayed", "alpha", "beta", "alpha", "beta"]
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires owned WPF")
def test_record_and_repeat_desktop_recipe(tmp_path: Path) -> None:
    exe = _compile_fixture(tmp_path)
    file = tmp_path / "effects.txt"
    title = "CP recording " + uuid.uuid4().hex
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    catalog = RecipeCatalog("fixture", root=tmp_path / "recipes", enabled=True)
    loc = Locator(role="checkbox", identifier="fixture-check")
    approvals: list[str] = []
    versions = {"app": "fixture-v1"}

    def toggle(value: str) -> RecipeAction:
        return RecipeAction(
            surface="app", locator=loc, verb="toggle", value=LiteralText(text=value),
            expected=RecipeExpectation(locator=loc, property="checked", equals=LiteralText(text=value)),
            timeout_sec=10,
        )

    async def approve(request: ActionRequest) -> bool:
        assert request.value is not None
        approvals.append(request.value)
        return True

    async def run() -> None:
        launch = DesktopLaunch(executable=str(exe), argv=(title, str(file)), window_title=title, timeout_sec=20)
        async with native_engine() as engine:
            ref = await engine.open("fixture", launch)
            refs = {"app": ref}
            recorder = await RecipeRecorder.start(engine, store, "fixture", refs, versions, consent=True)
            for value in ("true", "false"):
                result = await recorder.record_action(toggle(value), {}, approve=approve)
                assert result.result.outcome == "verified", result
            draft = await recorder.review("recorded", 1)
            assert draft.steps == (toggle("true"), toggle("false"))
            await recorder.publish(catalog, "recorded", 1, consent=True)
            program = RecipeProgram(recipe_id="repeat", version=1, steps=(
                RecipeRepeat(count=2, body=(toggle("true"), toggle("false"))),
            ), deadline_sec=120)
            catalog.publish(program.compile(), await reviewed_scopes(engine, "fixture", refs, versions), consent=True)
            result = await run_saved_recipe(catalog, store, engine, "repeat", 1, {}, refs, versions, approve=approve)
            assert result.result.outcome == "verified", result
            assert len(set(result.workflow_ids)) == 4
            assert file.read_text(encoding="utf-8-sig").splitlines() == ["toggle:True", "toggle:False"] * 3
            assert approvals == ["true", "false"] * 3
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

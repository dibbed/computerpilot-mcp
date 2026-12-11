"""Persist, reopen and run reviewed recipes on actual isolated native applications."""
from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from test_interaction_desktop_patterns_native import _compile_fixture

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.interaction.plan import LiteralText
from core.interaction.recipe import Recipe, RecipeAction, RecipeExpectation, Slot
from core.interaction.recipe_catalog import RecipeCatalog
from core.interaction.recipe_runtime import reviewed_scopes, run_saved_recipe
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore

NATIVE = os.getenv("CP_RUN_NATIVE_INTERACTION") == "1"


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []

    def do_GET(self) -> None:
        payload = b"""<label>Draft<input data-testid="draft" oninput="fetch('/effect',{method:'POST',body:this.value})"></label>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        type(self).events.append(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(not NATIVE, reason="Requires real Chromium")
def test_saved_browser_recipe_reopen_and_revocation(tmp_path: Path) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    catalog = RecipeCatalog("fixture", root=tmp_path / "recipes", enabled=True)
    versions = {"page": "review-1"}
    loc = Locator(role="textbox", identifier="draft")
    recipe = Recipe(recipe_id="fill", version=1, slots=("value",), steps=(RecipeAction(
        surface="page", locator=loc, verb="fill", value=Slot(name="value"),
        expected=RecipeExpectation(locator=loc, property="value", equals=Slot(name="value")),
    ),))

    async def approve(request: ActionRequest) -> bool:
        return request.value == "private fixture"

    async def run() -> None:
        url = f"http://127.0.0.1:{server.server_port}/"
        async with native_engine() as engine:
            first = await engine.open("fixture", BrowserOpen(url=url))
            scopes = await reviewed_scopes(engine, "fixture", {"page": first}, versions)
            catalog.publish(recipe, scopes, consent=True)
            await engine.close("fixture", first)
        reopened = RecipeCatalog("fixture", root=tmp_path / "recipes", enabled=True)
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=url))
            other = await engine.open("fixture", BrowserOpen(url=url.replace("127.0.0.1", "localhost")))
            assert await reviewed_scopes(engine, "fixture", {"page": ref}, versions) == scopes
            with pytest.raises(ToolError, match="changed"):
                await run_saved_recipe(reopened, store, engine, "fill", 1, {"value": "private fixture"},
                                       {"page": other}, versions, approve=approve)
            with pytest.raises(ToolError, match="changed"):
                await run_saved_recipe(reopened, store, engine, "fill", 1, {"value": "private fixture"},
                                       {"page": ref}, {"page": "review-2"}, approve=approve)
            assert not Handler.events
            result = await run_saved_recipe(reopened, store, engine, "fill", 1, {"value": "private fixture"},
                                            {"page": ref}, versions, approve=approve)
            assert result.result.outcome == "verified", result
            assert Handler.events == [b"private fixture"]
            assert len(result.workflow_ids) == 1
            assert store.get(result.workflow_ids[0])["state"] == "completed"

            async def revoke_during_approval(request: ActionRequest) -> bool:
                assert reopened.revoke("fill", 1, consent=True)
                return True

            stopped = await run_saved_recipe(reopened, store, engine, "fill", 1, {"value": "must not dispatch"},
                                             {"page": ref}, versions, approve=revoke_during_approval)
            assert stopped.result.outcome == "blocked" and not stopped.workflow_ids
            assert Handler.events == [b"private fixture"]
            assert "private fixture" not in catalog.path.read_text(encoding="utf-8")
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(os.name != "nt" or not NATIVE, reason="Requires owned Windows WPF")
def test_saved_desktop_recipe_exact_binary_profile(tmp_path: Path) -> None:
    exe = _compile_fixture(tmp_path)
    file = tmp_path / "effects.txt"
    title = "CP saved recipe " + uuid.uuid4().hex
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    catalog = RecipeCatalog("fixture", root=tmp_path / "recipes", enabled=True)
    versions = {"app": "fixture-schema-1"}
    loc = Locator(role="checkbox", identifier="fixture-check")
    recipe = Recipe(recipe_id="toggle", version=1, steps=(RecipeAction(
        surface="app", locator=loc, verb="toggle", value=LiteralText(text="true"),
        expected=RecipeExpectation(locator=loc, property="checked", equals=LiteralText(text="true")), timeout_sec=10,
    ),), deadline_sec=90)

    async def approve(request: ActionRequest) -> bool:
        return request.verb == "toggle" and request.value == "true"

    async def run() -> None:
        launch = DesktopLaunch(executable=str(exe), argv=(title, str(file)), window_title=title, timeout_sec=20)
        async with native_engine() as engine:
            first = await engine.open("fixture", launch)
            scopes = await reviewed_scopes(engine, "fixture", {"app": first}, versions)
            catalog.publish(recipe, scopes, consent=True)
            await engine.close("fixture", first)
        async with native_engine() as engine:
            second = await engine.open("fixture", launch)
            assert await reviewed_scopes(engine, "fixture", {"app": second}, versions) == scopes
            reopened = RecipeCatalog("fixture", root=tmp_path / "recipes", enabled=True)
            result = await run_saved_recipe(reopened, store, engine, "toggle", 1, {}, {"app": second}, versions, approve=approve)
            assert result.result.outcome == "verified", result
            assert file.read_text(encoding="utf-8-sig").splitlines() == ["toggle:True"]
            assert store.get(result.workflow_ids[0])["state"] == "completed"
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

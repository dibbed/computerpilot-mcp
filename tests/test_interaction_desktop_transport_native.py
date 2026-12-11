"""Real owned Browser-to-Desktop task through the trusted SDK transport."""
from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any

import pytest
from interaction_fixture_http import browser_fixture_server
from mcp.types import CallToolResult
from test_interaction_native import Handler

from core.client_auth import CURRENT_CLIENT, ClientIdentity
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest
from core.interaction.app_profiles import ProfileSurface, ReviewedAppProfile
from core.interaction.goal_program import GoalOperation, GoalProgram
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator, SurfaceRef
from core.interaction.native import native_engine
from core.interaction.plan import ActionStep, LiteralText, OutputText, PlanExpectation, PlanSpec, ReadStep
from core.interaction.recipe_catalog import RecipeScope
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore
from tools.browser.manager import MANAGER
from tools.desktop.interaction_adapter import DesktopBinding
from tools.interaction.registry import register
from tools.interaction.reviewed_host import DesktopProfile, GoalProfile, ReviewedHost, ReviewedHostCatalog


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Windows and Chromium")
def test_trusted_host_desktop_transport_cross_app_task(tmp_path: Path) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures" / "interaction_winforms.cs"
    executable = tmp_path / "fixture.exe"
    subprocess.run(
        [str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
         f"/out:{executable}", str(source)], check=True, capture_output=True, timeout=30,
    )
    title = "CP host transport " + uuid.uuid4().hex
    output = tmp_path / "effect.txt"
    launch = DesktopLaunch(executable=str(executable), argv=(title, str(output)), window_title=title, timeout_sec=20)
    seed = "Cross app fixture seed"
    store = WorkflowStore(tmp_path / "workflow.sqlite3")
    Handler.events.clear()
    fixture = browser_fixture_server(Handler)
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    approvals: list[str] = []
    owned: SurfaceRef | None = None

    async def resolve(owner: str, profile: str) -> DesktopLaunch | None:
        return launch if (owner, profile) == ("fixture", "editor") else None

    async def approve(owner: str, request: ActionRequest) -> bool:
        if owner != "fixture" or request.target.surface != owned:
            return False
        if request.verb == "fill" and request.value == seed and request.expected.equals == seed:
            approvals.append("fill")
            return True
        if request.verb == "click" and request.expected.equals == "Applied: " + seed:
            approvals.append("click")
            return True
        return False

    async def run() -> None:
        nonlocal owned
        async with native_engine() as engine:
            server = ExtensionMCPServer(name="desktop-host-fixture")
            register(server, lambda: engine, task_store=store, host_approve=approve, host_desktop=resolve)
            server.client_auth_required = True
            server.runtime_started = True

            async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
                response = await server.call_tool(name, args)
                assert isinstance(response, CallToolResult)
                assert response.structured_content is not None
                return response.structured_content

            identity = CURRENT_CLIENT.set(ClientIdentity("fixture", None))
            try:
                assert not (await call("interaction_desktop_open", {"profile": "unreviewed"}))["ok"]
                browser = await call("interaction_open", {"request": {"url": f"http://127.0.0.1:{fixture.server_port}/"}})
                desktop = await call("interaction_desktop_open", {"profile": "editor"})
                assert browser["ok"] and desktop["ok"], (browser, desktop)
                owned = SurfaceRef.model_validate(desktop["surface"])
                binding = engine._surfaces[owned.surface_id].binding
                assert isinstance(binding, DesktopBinding) and binding.owned is not None
                refs = {"browser": browser["surface"], "desktop": desktop["surface"]}
                spec = PlanSpec(steps=(
                    ReadStep(surface="browser", locator=Locator(identifier="transfer"), output="source"),
                    ActionStep(surface="desktop", locator=Locator(name="Fixture input"), verb="fill",
                               value=OutputText(output="source"), timeout_sec=10,
                               expected=PlanExpectation(locator=Locator(name="Fixture input"), property="value",
                                                        equals=OutputText(output="source"))),
                    ActionStep(surface="desktop", locator=Locator(name="Apply fixture"), verb="click", timeout_sec=10,
                               expected=PlanExpectation(locator=Locator(name="Applied: " + seed), property="name",
                                                        equals=LiteralText(text="Applied: " + seed))),
                ), deadline_sec=120)
                args = {"task_id": uuid.uuid4().hex, "plan": spec.model_dump(mode="json"), "surfaces": refs}
                denied = await call("interaction_run", {"plan": args["plan"], "surfaces": refs})
                assert not denied["ok"] and not output.exists() and not approvals
                paused = await call("interaction_task_run", {**args, "pause_after": 1})
                assert paused["ok"] and paused["state"] == "paused", paused
                wid = paused["workflow_id"]
                assert not approvals and not output.exists()
                other = CURRENT_CLIENT.set(ClientIdentity("other", None))
                try:
                    assert not (await call("interaction_task_status", {"workflow_id": wid}))["ok"]
                    assert not (await call("interaction_task_run", args))["ok"]
                    assert not (await call("interaction_desktop_open", {"profile": "editor"}))["ok"]
                finally:
                    CURRENT_CLIENT.reset(other)
                assert (await call("interaction_task_status", {"workflow_id": wid}))["state"] == "paused"
                retry = await call("interaction_task_run", args)
                assert retry["state"] == "paused" and not approvals and not output.exists()
                final = await call("interaction_task_run", {**args, "resume_version": paused["version"]})
                assert final["ok"] and final["state"] == "completed" and final["workflow_id"] == wid, final
                assert output.read_text(encoding="utf-8-sig") == seed
                assert approvals == ["fill", "click"] and not Handler.events
                assert (await call("interaction_task_run", args))["workflow_id"] == wid
                assert approvals == ["fill", "click"] and not store.active_admissions(wid)
                assert (await call("interaction_close", {"surface": desktop["surface"]}))["closed"]
                assert binding.owned.poll() is not None
                assert (await call("interaction_close", {"surface": browser["surface"]}))["closed"]
                assert (await MANAGER.stats())["active_sessions"] == 0
            finally:
                CURRENT_CLIENT.reset(identity)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        fixture.shutdown()
        fixture.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()

@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Windows and Chromium")
def test_reviewed_goal_cross_app_and_owner_lookup(tmp_path: Path) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures" / "interaction_winforms.cs"
    executable = tmp_path / "fixture.exe"
    subprocess.run(
        [str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
         f"/out:{executable}", str(source)], check=True, capture_output=True, timeout=30,
    )
    title = "CP reviewed fixture " + uuid.uuid4().hex
    output = tmp_path / "effect.txt"
    launch = DesktopLaunch(executable=str(executable), argv=(title, str(output)), window_title=title, timeout_sec=20)
    seed = "Cross app fixture seed"
    store = WorkflowStore(tmp_path / "workflow.sqlite3")
    Handler.events.clear()
    fixture = browser_fixture_server(Handler)
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    reviews: list[str] = []
    url = f"http://127.0.0.1:{fixture.server_port}/"

    async def review(kind: str, payload: dict[str, Any]) -> bool:
        reviews.append(kind)
        return True

    async def run() -> None:
        async with native_engine() as engine:
            probe_browser = await engine.open("fixture", BrowserOpen(url=url))
            probe_desktop = await engine.open("fixture", launch)
            try:
                browser_id = await engine.profile_identity("fixture", probe_browser)
                desktop_id = await engine.profile_identity("fixture", probe_desktop)
            finally:
                await engine.close("fixture", probe_desktop)
                await engine.close("fixture", probe_browser)
            profile = ReviewedAppProfile(
                profile_id="transfer", revision=1,
                surfaces=(
                    ProfileSurface(alias="browser", family="chromium",
                                   scope=RecipeScope(kind="browser", identity=browser_id, app_version="fixture")),
                    ProfileSurface(alias="desktop", family="notepad",
                                   scope=RecipeScope(kind="desktop", identity=desktop_id, app_version="fixture")),
                ),
                program=GoalProgram(operations=(
                    GoalOperation(operation="read_source",
                                  step=ReadStep(surface="browser", locator=Locator(identifier="transfer"), output="source")),
                    GoalOperation(operation="fill", requires=("read_source",),
                                  step=ActionStep(surface="desktop", locator=Locator(name="Fixture input"), verb="fill",
                                                  value=OutputText(output="source"), timeout_sec=10,
                                                  expected=PlanExpectation(locator=Locator(name="Fixture input"), property="value",
                                                                           equals=OutputText(output="source")))),
                    GoalOperation(operation="apply", requires=("fill",),
                                  step=ActionStep(surface="desktop", locator=Locator(name="Apply fixture"), verb="click", timeout_sec=10,
                                                  expected=PlanExpectation(locator=Locator(name="Applied: " + seed), property="name",
                                                                           equals=LiteralText(text="Applied: " + seed)))),
                )),
            )
            catalog = ReviewedHostCatalog(
                desktops=(DesktopProfile(owner="fixture", profile="editor", request=launch),),
                goals=(GoalProfile(owner="fixture", profile=profile),),
            )
            host = ReviewedHost(catalog, review, lambda: engine)
            server = ExtensionMCPServer(name="reviewed-goal-fixture")
            register(server, lambda: engine, task_store=store, host_approve=host.approve,
                     host_desktop=host.desktop, host_goal=host.goal)
            server.client_auth_required = True
            server.runtime_started = True

            async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
                response = await server.call_tool(name, args)
                assert isinstance(response, CallToolResult)
                assert response.structured_content is not None
                return response.structured_content

            identity = CURRENT_CLIENT.set(ClientIdentity("fixture", None))
            try:
                runtime = server.interaction_task_runtime
                assert runtime is not None
                async with runtime.lifespan():
                    browser = await call("interaction_open", {"request": {"url": url}})
                    desktop = await call("interaction_desktop_open", {"profile": "editor"})
                    assert browser["ok"] and desktop["ok"], (browser, desktop)
                    refs = {"browser": browser["surface"], "desktop": desktop["surface"]}
                    args = {"task_id": uuid.uuid4().hex, "profile": "transfer",
                            "goal": {"goal": "do read_source then fill then apply", "deadline_sec": 120.0},
                            "surfaces": refs}
                    started = await call("interaction_goal_start", args)
                    assert started["ok"], started
                    wid = started["workflow_id"]
                    other = CURRENT_CLIENT.set(ClientIdentity("other", None))
                    try:
                        assert not (await call("interaction_task_lookup", {"task_id": args["task_id"]}))["ok"]
                    finally:
                        CURRENT_CLIENT.reset(other)
                    async with asyncio.timeout(90):
                        while True:
                            result = await call("interaction_task_lookup", {"task_id": args["task_id"]})
                            if not result["active"]:
                                break
                            await asyncio.sleep(.05)
                    assert result["state"] == "completed" and result["workflow_id"] == wid, (
                        result, reviews, store.list_operations(wid, limit=20),
                    )
                    assert output.read_text(encoding="utf-8-sig") == seed
                    assert reviews == ["desktop_acquisition", "goal_catalog", "exact_action", "exact_action"]
                    assert not Handler.events and not store.active_admissions(wid)
                    assert (await call("interaction_close", {"surface": refs["desktop"]}))["closed"]
                    assert (await call("interaction_close", {"surface": refs["browser"]}))["closed"]
            finally:
                CURRENT_CLIENT.reset(identity)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        fixture.shutdown()
        fixture.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()

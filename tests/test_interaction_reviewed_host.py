from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from core.interaction.actions import ActionRequest, Expectation
from core.interaction.app_profiles import ProfileSurface, ReviewedAppProfile
from core.interaction.engine import InteractionEngine
from core.interaction.goal import GoalSpec
from core.interaction.goal_program import GoalOperation, GoalProgram
from core.interaction.models import BrowserOpen, DriverObservation, Locator, SurfaceRef, TargetRef, UINode
from core.interaction.plan import ActionStep, LiteralText, PlanExpectation, PlanSpec
from core.interaction.recipe_catalog import RecipeScope
from core.interaction.task import create_plan_task
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore
from tools.interaction.reviewed_host import GoalProfile, ReviewedHost, ReviewedHostCatalog


def test_catalog_requires_exact_owner_context_and_prepared_target() -> None:
    async def exercise() -> None:
        ref = SurfaceRef(surface_id="1" * 32, owner="reviewer", epoch="2" * 32, kind="browser")
        locator = Locator(role="button", identifier="fixture-apply")
        expected = Locator(role="text", identifier="fixture-status")
        node = UINode(ref="button", role="button", identifier="fixture-apply", provenance="dom")
        scope = ProfileSurface(alias="app", family="chromium",
                               scope=RecipeScope(kind="browser", identity="a" * 64, app_version="fixture"))
        step = ActionStep(surface="app", locator=locator, verb="click",
                          expected=PlanExpectation(locator=expected, property="text", equals=LiteralText(text="Applied")))
        profile = ReviewedAppProfile(profile_id="apply", revision=1, surfaces=(scope,),
                                     program=GoalProgram(operations=(GoalOperation(operation="apply", step=step),)))
        request = ActionRequest(request_id="3" * 32,
                                target=TargetRef(target_id="4" * 32, surface=ref, snapshot_id="5" * 32, revision=1, node_ref=node.ref),
                                verb="click", expected=Expectation(locator=expected, property="text", equals="Applied"))
        current = node
        reviews = []

        async def identity(owner: str, surface: SurfaceRef) -> str:
            assert (owner, surface) == ("reviewer", ref)
            return scope.scope.identity

        async def prepared(owner: str, action: ActionRequest) -> UINode:
            assert owner == "reviewer" and action.target == request.target
            return current

        async def review(kind: str, payload: dict[str, Any]) -> bool:
            reviews.append(kind)
            return True

        engine = cast(InteractionEngine, SimpleNamespace(profile_identity=identity, review_prepared_action=prepared))
        host = ReviewedHost(ReviewedHostCatalog(goals=(GoalProfile(owner="reviewer", profile=profile),)), review, lambda: engine)
        assert not await host.approve("reviewer", request)
        assert await host.goal("other", "apply", GoalSpec(goal="do apply"), {"app": ref}) is None
        assert await host.goal("reviewer", "apply", GoalSpec(goal="do apply"), {"app": ref}) is not None
        assert await host.approve("reviewer", request)
        current = node.model_copy(update={"identifier": "wrong-target"})
        assert not await host.approve("reviewer", request)
        assert reviews == ["goal_catalog", "exact_action"]

    asyncio.run(exercise())

def test_reviewed_task_has_budget_for_local_operator_confirmation(tmp_path: Path) -> None:
    ref = SurfaceRef(surface_id="1" * 32, owner="reviewer", epoch="2" * 32, kind="browser")
    plan = PlanSpec(steps=(ActionStep(surface="app", locator=Locator(role="button", identifier="fixture-apply"),
                                     verb="click", timeout_sec=10,
                                     expected=PlanExpectation(locator=Locator(identifier="status"), property="text",
                                                              equals=LiteralText(text="Applied"))),), deadline_sec=120)
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "fixture")
    try:
        store = WorkflowStore(tmp_path / "workflow.sqlite3")
        ordinary = create_plan_task(store, "reviewer", "3" * 32, plan, {"app": ref})
        reviewed = create_plan_task(store, "reviewer", "4" * 32, plan, {"app": ref}, profile_digest="a" * 64)
        plain_timeout = store.execution_definition(ordinary["workflow_id"]).steps[0].timeout_sec
        reviewed_timeout = store.execution_definition(reviewed["workflow_id"]).steps[0].timeout_sec
        assert plain_timeout == 25
        # The console explicitly offers 25 seconds, and native preparation
        # and post-review scope revalidation need their own bounded allowance.
        assert reviewed_timeout >= 10 + 25 + 15
    finally:
        OPERATION_RECOVERY.configure(None, None)

def test_closed_reviewed_bindings_do_not_exhaust_host_capacity() -> None:
    class ReadDriver:
        async def open(self, request: Any) -> object:
            return object()

        async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
            return DriverObservation(nodes=(UINode(ref="label", role="text", name="Fixture", provenance="dom"),))

        async def close(self, binding: object) -> None:
            pass

        async def profile_identity(self, binding: object) -> str:
            return "a" * 64

    async def exercise() -> None:
        from core.interaction.plan import ReadStep

        engine = InteractionEngine({"browser": ReadDriver()}, max_surfaces=1)
        scope = ProfileSurface(alias="app", family="chromium",
                               scope=RecipeScope(kind="browser", identity="a" * 64, app_version="fixture"))
        profile = ReviewedAppProfile(profile_id="read", revision=1, surfaces=(scope,),
                                     program=GoalProgram(operations=(GoalOperation(
                                         operation="read", step=ReadStep(surface="app", locator=Locator(name="Fixture"),
                                                                        output="data")),)))
        async def review(kind: str, payload: dict[str, Any]) -> bool:
            return True

        host = ReviewedHost(ReviewedHostCatalog(goals=(GoalProfile(owner="reviewer", profile=profile),)), review, lambda: engine)
        for _ in range(70):
            ref = await engine.open("reviewer", BrowserOpen(url="https://example.test"))
            assert await host.goal("reviewer", "read", GoalSpec(goal="do read"), {"app": ref}) is not None
            assert await engine.close("reviewer", ref)
        assert len(host.bound) <= 1

    asyncio.run(exercise())

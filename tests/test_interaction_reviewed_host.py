from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

from core.interaction.actions import ActionRequest, Expectation
from core.interaction.app_profiles import ProfileSurface, ReviewedAppProfile
from core.interaction.engine import InteractionEngine
from core.interaction.goal import GoalSpec
from core.interaction.goal_program import GoalOperation, GoalProgram
from core.interaction.models import Locator, SurfaceRef, TargetRef, UINode
from core.interaction.plan import ActionStep, LiteralText, PlanExpectation
from core.interaction.recipe_catalog import RecipeScope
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

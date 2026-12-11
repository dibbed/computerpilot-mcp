"""Profile contract and scope tests; no external app or account required."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast

import pytest
from pydantic import ValidationError

from core.errors import ToolError
from core.interaction.actions import Expectation
from core.interaction.app_profiles import AppFamily, ProfileSurface, ReviewedAppProfile, ReviewedGoalBinding
from core.interaction.engine import InteractionEngine
from core.interaction.goal_program import GoalOperation, GoalProgram, HostProgramPlanner
from core.interaction.models import Locator, SurfaceRef
from core.interaction.plan import ActionStep, LiteralText, PlanExpectation, ReadStep
from core.interaction.recipe_catalog import RecipeScope


def profile_surface(family: AppFamily) -> ProfileSurface:
    return ProfileSurface(
        alias="app", family=family,
        scope=RecipeScope(kind="desktop", identity="a" * 64, app_version="fixture-only"),
        context=(Expectation(locator=Locator(role="text", identifier="fixture-context"),
                             property="name", equals="Reviewed test context"),),
    )


def draft_step() -> ActionStep:
    locator = Locator(role="textbox", identifier="fixture-draft")
    value = LiteralText(text="draft only")
    return ActionStep(surface="app", locator=locator, verb="fill", value=value,
                      expected=PlanExpectation(locator=locator, property="value", equals=value))


def test_telegram_draft_does_not_authorize_send() -> None:
    surface = profile_surface("telegram")
    step = draft_step()
    approved = ReviewedAppProfile(profile_id="draft", revision=1, surfaces=(surface,),
                                 program=GoalProgram(operations=(GoalOperation(operation="fill_draft", step=step),)))
    assert approved.digest() == approved.digest()
    with pytest.raises(ValidationError, match="no other mutation"):
        ReviewedAppProfile(profile_id="draft", revision=1, surfaces=(surface,),
                           program=GoalProgram(operations=(GoalOperation(operation="send_message", step=step),)))


def test_explorer_rejects_mutation_and_missing_context() -> None:
    with pytest.raises(ValidationError, match="read-only"):
        ReviewedAppProfile(profile_id="files", revision=1, surfaces=(profile_surface("explorer"),),
                           program=GoalProgram(operations=(GoalOperation(operation="fill", step=draft_step()),)))
    with pytest.raises(ValidationError, match="context markers"):
        ProfileSurface(alias="app", family="explorer",
                       scope=RecipeScope(kind="desktop", identity="a" * 64, app_version="fixture-only"))


def test_context_change_and_host_denial_fail_closed() -> None:
    surface = profile_surface("explorer")
    profile = ReviewedAppProfile(
        profile_id="files", revision=1, surfaces=(surface,),
        program=GoalProgram(operations=(GoalOperation(operation="read_file",
                            step=ReadStep(surface="app", locator=Locator(role="text", identifier="fixture-file"),
                                          output="filename")),)),
    )
    ref = SurfaceRef(surface_id="1" * 32, owner="reviewer", epoch="2" * 32, kind="desktop")
    allowed = False
    marker_ok = True

    async def fingerprint(owner: str, received: SurfaceRef) -> str:
        assert (owner, received) == ("reviewer", ref)
        return surface.scope.identity

    async def marker(owner: str, received: SurfaceRef, expected: Expectation) -> bool:
        assert (owner, received, expected) == ("reviewer", ref, surface.context[0])
        return marker_ok

    async def guard(owner: str, received: SurfaceRef, scope: ProfileSurface) -> bool:
        assert (owner, received, scope) == ("reviewer", ref, surface)
        return allowed

    engine = cast(InteractionEngine, SimpleNamespace(profile_identity=fingerprint, check_profile_context=marker))
    binding = ReviewedGoalBinding(profile, HostProgramPlanner(), guard)
    with pytest.raises(ToolError, match="Trusted context guard"):
        asyncio.run(binding.require_scope(engine, "reviewer", {"app": ref}, ref))
    allowed = True
    asyncio.run(binding.require_scope(engine, "reviewer", {"app": ref}, ref))
    marker_ok = False
    with pytest.raises(ToolError, match="marker is no longer present"):
        asyncio.run(binding.require_scope(engine, "reviewer", {"app": ref}, ref))

"""Bounded host goal planning by selecting a trusted recipe revision.

The provider proposes only an ID/version, not code, locators, destinations,
credentials or approval. The included deterministic host provider implements
a deliberately limited goal grammar; it is not a general LLM planner.
"""
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Annotated, Protocol

from pydantic import Field, ValidationError

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import Contract, SurfaceRef
from core.interaction.plan import Alias, PlanSpec
from core.interaction.recipe import Recipe
from core.interaction.workflow import AdmittedPlanResult, run_admitted_plan
from core.workflow_store import WorkflowStore


class GoalSpec(Contract):
    goal: Annotated[str, Field(min_length=1, max_length=2000)]
    max_steps: Annotated[int, Field(ge=1, le=100)] = 16
    deadline_sec: Annotated[float, Field(gt=0, le=300, allow_inf_nan=False)] = 60.0
    planner_timeout_sec: Annotated[float, Field(gt=0, le=60, allow_inf_nan=False)] = 5.0
    max_repairs: Annotated[int, Field(ge=0, le=2)] = 0


class RecipeChoice(Contract):
    recipe_id: Alias
    version: Annotated[int, Field(ge=1)]


class GoalPlanner(Protocol):
    async def propose(self, goal: str, choices: tuple[RecipeChoice, ...]) -> bytes: ...


class HostRecipePlanner:
    """Actual deterministic local planner: 'run <recipe-id> v<version>'."""

    async def propose(self, goal: str, choices: tuple[RecipeChoice, ...]) -> bytes:
        match = re.fullmatch(r"run ([A-Za-z][A-Za-z0-9_-]{0,63}) v([1-9][0-9]{0,8})", goal.strip())
        if match is None:
            raise ToolError("interaction_goal_unsupported", "Use an explicitly allowed recipe goal.")
        choice = RecipeChoice(recipe_id=match[1], version=int(match[2]))
        if choice not in choices:
            raise ToolError("interaction_goal_scope", "Requested recipe is not in the authorized catalog.")
        return choice.model_dump_json().encode()


async def compile_goal(
    spec: GoalSpec, planner: GoalPlanner, recipes: Sequence[Recipe], values: Mapping[str, str],
    owner: str, surfaces: Mapping[str, SurfaceRef],
) -> PlanSpec:
    """Validate an untrusted provider proposal before any live UI interaction."""
    started = time.monotonic()
    if not 1 <= len(recipes) <= 64 or not 1 <= len(surfaces) <= 16:
        raise ToolError("interaction_goal_scope", "Goal catalog or surface scope is out of bounds.")
    allowed = {(recipe.recipe_id, recipe.version): recipe for recipe in recipes}
    if len(allowed) != len(recipes) or any(ref.owner != owner for ref in surfaces.values()):
        raise ToolError("interaction_goal_scope", "Duplicate recipe revision or wrong surface owner.")
    choices = tuple(RecipeChoice(recipe_id=rid, version=version) for rid, version in allowed)
    try:
        # The provider sees only the operator's goal and approved recipe IDs.
        # No input values, raw UI observations or native capabilities.
        raw = await asyncio.wait_for(planner.propose(spec.goal, choices), timeout=min(spec.planner_timeout_sec, spec.deadline_sec))
        if type(raw) is not bytes or not 0 < len(raw) <= 4096:
            raise ValueError("Invalid bounded proposal")
        selection = RecipeChoice.model_validate_json(raw)
    except asyncio.TimeoutError:
        raise ToolError("interaction_goal_timeout", "Goal planning exceeded its deadline.") from None
    except (ValueError, ValidationError):
        raise ToolError("interaction_goal_invalid", "Planner returned an invalid recipe proposal.") from None
    recipe = allowed.get((selection.recipe_id, selection.version))
    if recipe is None or any(step.surface not in surfaces for step in recipe.steps):
        raise ToolError("interaction_goal_scope", "Planner proposal exceeds authorized recipe or surface scope.")
    if len(recipe.steps) > spec.max_steps:
        raise ToolError("interaction_goal_budget", "Recipe exceeds the goal step budget.")
    plan = recipe.bind(values)
    remaining = min(plan.deadline_sec, spec.deadline_sec - (time.monotonic() - started))
    if remaining <= 0:
        raise ToolError("interaction_goal_timeout", "Goal deadline expired.")
    return plan.model_copy(update={"deadline_sec": remaining})


async def run_goal(
    store: WorkflowStore, engine: InteractionEngine, owner: str, spec: GoalSpec, planner: GoalPlanner,
    recipes: Sequence[Recipe], values: Mapping[str, str], surfaces: Mapping[str, SurfaceRef],
    *, approve: Callable[[ActionRequest], Awaitable[bool]], max_repairs: int = 0,
) -> AdmittedPlanResult:
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        raise ToolError("interaction_repair_budget", "Bounded goal repair limit must be between 0 and 2.")
    plan = await compile_goal(spec, planner, recipes, values, owner, surfaces)
    effective_repairs = spec.max_repairs if max_repairs == 0 else max_repairs
    return await run_admitted_plan(store, engine, owner, plan, surfaces, approve=approve, max_repairs=effective_repairs)

"""Compose host-authorized typed operations from a bounded goal proposal.

The planner receives aliases and dependencies only. The host owns the
catalog, exact data bindings, mandatory steps, and effect approvals.
No provider can introduce a locator, verb, origin, argument, or raw code.
"""
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Annotated, Protocol

from pydantic import Field, ValidationError, model_validator

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.goal import GoalSpec
from core.interaction.models import Contract, SurfaceRef
from core.interaction.plan import Alias, PlanSpec, PlanStep
from core.interaction.task import create_plan_task, run_plan_task
from core.workflow_store import WorkflowStore


class GoalOperation(Contract):
    operation: Alias
    step: PlanStep
    requires: Annotated[tuple[Alias, ...], Field(max_length=16)] = ()
    required: bool = True


class GoalProgram(Contract):
    operations: Annotated[tuple[GoalOperation, ...], Field(min_length=1, max_length=64)]

    @model_validator(mode="after")
    def validate_catalog(self) -> GoalProgram:
        names = {operation.operation for operation in self.operations}
        if len(names) != len(self.operations):
            raise ValueError("Duplicate goal operation alias")
        for operation in self.operations:
            if (
                len(set(operation.requires)) != len(operation.requires)
                or operation.operation in operation.requires or not set(operation.requires) <= names
            ):
                raise ValueError("Invalid goal operation prerequisites")
        return self


class OperationChoice(Contract):
    operation: Alias
    requires: Annotated[tuple[Alias, ...], Field(max_length=16)]
    required: bool


class GoalProposal(Contract):
    operations: Annotated[list[Alias], Field(min_length=1, max_length=64)]


class ProgramPlanner(Protocol):
    async def propose(self, goal: str, choices: tuple[OperationChoice, ...]) -> bytes: ...


class HostProgramPlanner:
    """Local deterministic host planner: 'do read-source then fill-draft'.

    This is explicit composition, not a claim of free-form LLM reasoning.
    The same protocol can be used by a separately authorized model provider.
    """

    async def propose(self, goal: str, choices: tuple[OperationChoice, ...]) -> bytes:
        if not re.fullmatch(r"do [A-Za-z][A-Za-z0-9_-]{0,63}(?: then [A-Za-z][A-Za-z0-9_-]{0,63})*", goal):
            raise ToolError("interaction_goal_unsupported", "Use an explicit sequence of authorized operation aliases.")
        return GoalProposal(operations=goal[3:].split(" then ")).model_dump_json().encode()


async def compile_program(
    spec: GoalSpec, planner: ProgramPlanner, program: GoalProgram, owner: str, surfaces: Mapping[str, SurfaceRef],
) -> PlanSpec:
    started = time.monotonic()
    planning_budget = min(spec.planner_timeout_sec, spec.deadline_sec / 4)
    # Revalidate models at this trust boundary, including model_copy inputs.
    try:
        catalog = GoalProgram.model_validate_json(program.model_dump_json())
    except ValidationError:
        raise ToolError("interaction_goal_invalid", "Invalid authorized operation catalog.") from None
    if not 1 <= len(surfaces) <= 16 or any(ref.owner != owner for ref in surfaces.values()):
        raise ToolError("interaction_goal_scope", "Goal surface ownership does not match.")
    allowed = {op.operation: op for op in catalog.operations}
    if any(op.step.surface not in surfaces for op in allowed.values()):
        raise ToolError("interaction_goal_scope", "Operation catalog exceeds the authorized surfaces.")
    choices = tuple(OperationChoice(operation=op.operation, requires=op.requires, required=op.required) for op in catalog.operations)
    try:
        raw = await asyncio.wait_for(planner.propose(spec.goal, choices), timeout=planning_budget)
        if type(raw) is not bytes or not 1 <= len(raw) <= 8192:
            raise ValueError("Invalid proposal size")
        proposal = GoalProposal.model_validate_json(raw)
    except asyncio.TimeoutError:
        raise ToolError("interaction_goal_timeout", "Goal proposal exceeded the planning deadline.") from None
    except (ValueError, ValidationError):
        raise ToolError("interaction_goal_invalid", "Planner returned an invalid bounded operation proposal.") from None
    if len(proposal.operations) > min(spec.max_steps, 16):
        raise ToolError("interaction_goal_budget", "Goal proposal exceeds its step budget.")
    selected: set[str] = set()
    steps: list[PlanStep] = []
    for name in proposal.operations:
        op = allowed.get(name)
        if op is None or name in selected or not set(op.requires) <= selected:
            raise ToolError("interaction_goal_scope", "Unknown, duplicate or out-of-order operation proposal.")
        selected.add(name)
        steps.append(op.step)
    if any(op.required and op.operation not in selected for op in catalog.operations):
        raise ToolError("interaction_goal_scope", "Proposal omitted a mandatory operation.")
    if time.monotonic()-started > planning_budget:
        raise ToolError("interaction_goal_timeout", "Goal deadline expired.")
    try:
        return PlanSpec(steps=tuple(steps), deadline_sec=spec.deadline_sec-planning_budget)
    except ValidationError:
        raise ToolError("interaction_goal_invalid", "Proposed operations do not form a valid typed plan.") from None


async def run_program(
    store: WorkflowStore, engine: InteractionEngine, owner: str, task_id: str, spec: GoalSpec,
    planner: ProgramPlanner, program: GoalProgram, surfaces: Mapping[str, SurfaceRef],
    *, approve: Callable[[ActionRequest], Awaitable[bool]], max_repairs: int = 0,
) -> dict[str, object]:
    """Use the existing durable task authority; never create a new executor."""
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        raise ToolError("interaction_repair_budget", "Bounded goal repair limit must be between 0 and 2.")
    plan = await compile_program(spec, planner, program, owner, surfaces)
    used = {name: ref for name, ref in surfaces.items() if any(step.surface == name for step in plan.steps)}
    created = create_plan_task(store, owner, task_id, plan, used)
    effective_repairs = spec.max_repairs if max_repairs == 0 else max_repairs
    result = await run_plan_task(
        store, engine, owner, task_id, created["workflow_id"], plan, used,
        approve=approve, max_repairs=effective_repairs,
    )
    return dict(result)

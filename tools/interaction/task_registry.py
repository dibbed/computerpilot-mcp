"""Opt-in host-authorized task transport using the existing durable workflow."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Protocol

from pydantic import Field

from core.errors import ToolError
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest
from core.interaction.app_profiles import HostGoal, ReviewedGoalBinding
from core.interaction.engine import InteractionEngine
from core.interaction.goal import GoalSpec
from core.interaction.goal_program import compile_program
from core.interaction.models import OpaqueId, SurfaceRef
from core.interaction.plan import Alias, PlanSpec
from core.interaction.task import cancel_plan_task, create_plan_task, lookup_plan_task, plan_task_status, run_plan_task
from core.lifecycle import RUNTIME_LIFECYCLE
from core.tooling import MUTATING, OPEN_WORLD_WRITE, READ_ONLY, compact_errors
from core.workflow_store import WorkflowStore
from tools.interaction.registry import PlanInput, _safe
from tools.interaction.task_transport_runtime import TaskTransportRuntime

HostApproval = Callable[[str, ActionRequest], Awaitable[bool]]


def _start_allowed(runtime: TaskTransportRuntime, created: dict[str, Any], resume_version: int | None) -> bool:
    # A retried submission after a pause is observational. Resume requires
    # the exact current durable version and still goes through the executor.
    state = created["state"]
    if state == "completed":
        return False
    if runtime.active(created["workflow_id"]):
        return True
    if state == "paused":
        if resume_version is None:
            return False
        if resume_version != created["version"]:
            raise ToolError("interaction_task_resume_conflict", "Resume requires the exact paused workflow version.")
        return True
    if state != "queued" or resume_version is not None:
        raise ToolError("interaction_task_state", "Only queued or explicitly resumed paused tasks may start.")
    return True


class _PrepareReviewed(Protocol):
    def __call__(
        self, task_id: str, spec: PlanSpec, surfaces: dict[str, SurfaceRef], pause_after: int | None,
        *, reviewed: ReviewedGoalBinding | None = None, reviewed_refs: dict[str, SurfaceRef] | None = None,
        max_repairs: int = 0,
    ) -> tuple[dict[str, Any], Callable[[], Awaitable[dict[str, Any]]]]: ...


def _register_goal(
    server: ExtensionMCPServer, context: Callable[[], tuple[str, InteractionEngine]],
    runtime: TaskTransportRuntime, require_surface: Callable[[str, SurfaceRef], None],
    resolve_goal: HostGoal, prepare_spec: _PrepareReviewed,
    start_prepared: Callable[[dict[str, Any], Callable[[], Awaitable[dict[str, Any]]], int | None], dict[str, Any]],
) -> None:
    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_goal_start")
    async def interaction_goal_start(
        task_id: OpaqueId, profile: Alias, goal: GoalSpec,
        surfaces: Annotated[dict[Alias, SurfaceRef], Field(min_length=1, max_length=16)],
        pause_after: Annotated[int | None, Field(ge=1, le=16)] = None,
        resume_version: Annotated[int | None, Field(ge=1)] = None,
    ) -> dict[str, Any]:
        """Submit a host-reviewed goal. Resume requires its exact paused workflow version."""
        owner, engine = context()
        if not runtime.available:
            raise ToolError("interaction_task_unavailable", "The host task transport is not running.")
        refs = dict(surfaces)
        for ref in refs.values():
            require_surface(owner, ref)
        review_budget = min(30.0, goal.deadline_sec / 4)

        async def review_binding() -> ReviewedGoalBinding:
            binding = await resolve_goal(owner, profile, goal, dict(refs))
            if not isinstance(binding, ReviewedGoalBinding) or binding.profile.profile_id != profile:
                raise ToolError("interaction_goal_scope", "The independent host did not approve this exact profile.")
            binding = binding.validated()
            await binding.require_all(engine, owner, refs)
            return binding

        try:
            binding = await asyncio.wait_for(review_binding(), timeout=review_budget)
        except TimeoutError:
            raise ToolError("interaction_goal_timeout", "Trusted profile review exceeded the goal budget.") from None
        bounded = GoalSpec.model_validate({**goal.model_dump(), "deadline_sec": goal.deadline_sec - review_budget})
        spec = await _safe(compile_program(bounded, binding.planner, binding.profile.program, owner, refs))
        current_owner, current_engine = context()
        if current_owner != owner or current_engine is not engine or not runtime.available:
            raise ToolError("interaction_stale_surface", "Runtime changed during goal review.")
        used = {name: ref for name, ref in refs.items() if any(step.surface == name for step in spec.steps)}
        with RUNTIME_LIFECYCLE.mutation("interaction_goal_start"):
            created, execute = prepare_spec(
                task_id, spec, used, pause_after, reviewed=binding, reviewed_refs=refs, max_repairs=goal.max_repairs,
            )
            return start_prepared(created, execute, resume_version)



def register_task_transport(
    server: ExtensionMCPServer, context: Callable[[], tuple[str, InteractionEngine]],
    store: WorkflowStore, approve: HostApproval,
    *, require_surface: Callable[[str, SurfaceRef], None], host_goal: HostGoal | None = None,
) -> None:
    runtime = TaskTransportRuntime()
    server.interaction_task_runtime = runtime

    def status(result: dict[str, Any]) -> dict[str, Any]:
        wid = result["workflow_id"]
        return {"ok": True, "workflow_id": wid, "state": result["state"],
                "version": result["version"], "current_step": result["current_step"],
                "active": runtime.active(wid), "transport_error": runtime.error(wid)}

    def prepare_spec(
        task_id: str, spec: PlanSpec, surfaces: dict[str, SurfaceRef], pause_after: int | None,
        *, reviewed: ReviewedGoalBinding | None = None, reviewed_refs: dict[str, SurfaceRef] | None = None,
        max_repairs: int = 0,
    ) -> tuple[dict[str, Any], Callable[[], Awaitable[dict[str, Any]]]]:
        owner, engine = context()
        for ref in surfaces.values():
            require_surface(owner, ref)
        refs = dict(surfaces)
        profile_digest = reviewed.profile.digest() if reviewed is not None else None
        scope_refs = dict(reviewed_refs) if reviewed_refs is not None else refs

        async def guard(ref: SurfaceRef) -> None:
            if reviewed is None:
                raise ToolError("interaction_profile_scope", "Reviewed profile unavailable.")
            require_surface(owner, ref)
            await reviewed.require_scope(engine, owner, scope_refs, ref)

        created = create_plan_task(store, owner, task_id, spec, refs, profile_digest=profile_digest)
        wid = created["workflow_id"]

        async def local(request: ActionRequest) -> bool:
            return await approve(owner, request) is True

        async def execute() -> dict[str, Any]:
            if max_repairs:
                return await _safe(run_plan_task(
                    store, engine, owner, task_id, wid, spec, refs, approve=local, pause_after=pause_after,
                    profile_digest=profile_digest, scope_guard=guard if reviewed is not None else None,
                    max_repairs=max_repairs,
                ))
            return await _safe(run_plan_task(
                store, engine, owner, task_id, wid, spec, refs, approve=local, pause_after=pause_after,
                profile_digest=profile_digest, scope_guard=guard if reviewed is not None else None,
            ))

        return created, execute

    def prepare(
        task_id: str, plan: PlanInput, surfaces: dict[str, SurfaceRef], pause_after: int | None,
    ) -> tuple[dict[str, Any], Callable[[], Awaitable[dict[str, Any]]]]:
        return prepare_spec(task_id, plan.to_plan(), surfaces, pause_after, max_repairs=plan.max_repairs)

    def start_prepared(
        created: dict[str, Any], execute: Callable[[], Awaitable[dict[str, Any]]], resume_version: int | None,
    ) -> dict[str, Any]:
        if _start_allowed(runtime, created, resume_version):
            runtime.start(created["workflow_id"], execute)
        return {**status(created), "accepted": True}

    if host_goal is not None:
        _register_goal(server, context, runtime, require_surface, host_goal, prepare_spec, start_prepared)

    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_task_start")
    async def interaction_task_start(
        task_id: OpaqueId, plan: PlanInput,
        surfaces: Annotated[dict[Alias, SurfaceRef], Field(min_length=1, max_length=16)],
        pause_after: Annotated[int | None, Field(ge=1, le=16)] = None,
        resume_version: Annotated[int | None, Field(ge=1)] = None,
    ) -> dict[str, Any]:
        """Accept a bounded host-authorized task; poll the workflow ID. Resume needs its exact paused version."""
        context()
        if not runtime.available:
            raise ToolError("interaction_task_unavailable", "The host task transport is not running.")
        with RUNTIME_LIFECYCLE.mutation("interaction_task_start"):
            created, execute = prepare(task_id, plan, surfaces, pause_after)
            return start_prepared(created, execute, resume_version)

    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_task_run")
    async def interaction_task_run(
        task_id: OpaqueId, plan: PlanInput,
        surfaces: Annotated[dict[Alias, SurfaceRef], Field(min_length=1, max_length=16)],
        pause_after: Annotated[int | None, Field(ge=1, le=16)] = None,
        resume_version: Annotated[int | None, Field(ge=1)] = None,
    ) -> dict[str, Any]:
        """Run an owner-bound task; resume requires its exact paused version."""
        if runtime.sealed:
            raise ToolError("interaction_task_unavailable", "The host task transport is draining.")
        with RUNTIME_LIFECYCLE.mutation("interaction_task_run"):
            created, execute = prepare(task_id, plan, surfaces, pause_after)
            wid = created["workflow_id"]
            if not _start_allowed(runtime, created, resume_version):
                return status(created)
            if runtime.available:
                waiter = runtime.start(wid, execute)
                result, error = await asyncio.shield(waiter)
                if result is None:
                    raise ToolError(
                        error or "interaction_task_transport_error",
                        "Task execution did not settle normally; inspect durable status.",
                    )
            else:
                result = await execute()
        return {**status(result), "ok": result["state"] in {"completed", "paused"}}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_task_lookup")
    def interaction_task_lookup(task_id: OpaqueId) -> dict[str, Any]:
        """Recover the owner-bound workflow ID after a lost submission reply, without planning or dispatch."""
        owner, _ = context()
        return status(lookup_plan_task(store, owner, task_id))

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_task_status")
    def interaction_task_status(workflow_id: OpaqueId) -> dict[str, Any]:
        """Return persisted owner-bound task progress, even after a client reconnect."""
        owner, _ = context()
        return status(plan_task_status(store, owner, workflow_id))

    @server.tool(annotations=MUTATING, structured_output=True)
    @compact_errors("interaction_task_cancel")
    def interaction_task_cancel(workflow_id: OpaqueId, expected_version: Annotated[int, Field(ge=1)]) -> dict[str, Any]:
        """Request cancellation through the existing workflow authority."""
        owner, _ = context()
        result = cancel_plan_task(store, owner, workflow_id, expected_version)
        return status(result)

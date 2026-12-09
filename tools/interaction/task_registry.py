"""Opt-in host-authorized task transport using the existing durable workflow."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from pydantic import Field

from core.errors import ToolError
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import OpaqueId, SurfaceRef
from core.interaction.plan import Alias
from core.interaction.task import cancel_plan_task, create_plan_task, plan_task_status, run_plan_task
from core.lifecycle import RUNTIME_LIFECYCLE
from core.tooling import MUTATING, OPEN_WORLD_WRITE, READ_ONLY, compact_errors
from core.workflow_store import WorkflowStore
from tools.interaction.registry import PlanInput, _safe
from tools.interaction.task_transport_runtime import TaskTransportRuntime

HostApproval = Callable[[str, ActionRequest], Awaitable[bool]]


def register_task_transport(
    server: ExtensionMCPServer, context: Callable[[], tuple[str, InteractionEngine]],
    store: WorkflowStore, approve: HostApproval,
    *, require_surface: Callable[[str, SurfaceRef], None],
) -> None:
    runtime = TaskTransportRuntime()
    server.interaction_task_runtime = runtime

    def status(result: dict[str, Any]) -> dict[str, Any]:
        wid = result["workflow_id"]
        return {"ok": True, "workflow_id": wid, "state": result["state"],
                "version": result["version"], "current_step": result["current_step"],
                "active": runtime.active(wid), "transport_error": runtime.error(wid)}

    def prepare(
        task_id: str, plan: PlanInput, surfaces: dict[str, SurfaceRef], pause_after: int | None,
    ) -> tuple[dict[str, Any], Callable[[], Awaitable[dict[str, Any]]]]:
        owner, engine = context()
        for ref in surfaces.values():
            require_surface(owner, ref)
        spec = plan.to_plan()
        refs = dict(surfaces)
        created = create_plan_task(store, owner, task_id, spec, refs)
        wid = created["workflow_id"]

        async def local(request: ActionRequest) -> bool:
            return await approve(owner, request) is True

        async def execute() -> dict[str, Any]:
            return await _safe(run_plan_task(
                store, engine, owner, task_id, wid, spec, refs, approve=local, pause_after=pause_after,
            ))

        return created, execute

    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_task_start")
    async def interaction_task_start(
        task_id: OpaqueId, plan: PlanInput,
        surfaces: Annotated[dict[Alias, SurfaceRef], Field(min_length=1, max_length=16)],
        pause_after: Annotated[int | None, Field(ge=1, le=16)] = None,
    ) -> dict[str, Any]:
        """Accept a bounded host-authorized task; poll the workflow ID for actual completion."""
        context()
        if not runtime.available:
            raise ToolError("interaction_task_unavailable", "The host task transport is not running.")
        with RUNTIME_LIFECYCLE.mutation("interaction_task_start"):
            created, execute = prepare(task_id, plan, surfaces, pause_after)
            wid = created["workflow_id"]
            if created["state"] != "completed":
                if not runtime.active(wid) and created["state"] not in {"queued", "paused"}:
                    raise ToolError("interaction_task_state", "Only queued or safely paused tasks may start.")
                runtime.start(wid, execute)
        return {**status(created), "accepted": True}

    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_task_run")
    async def interaction_task_run(
        task_id: OpaqueId, plan: PlanInput,
        surfaces: Annotated[dict[Alias, SurfaceRef], Field(min_length=1, max_length=16)],
        pause_after: Annotated[int | None, Field(ge=1, le=16)] = None,
    ) -> dict[str, Any]:
        """Run an owner-bound task; local host approves each effect independently."""
        if runtime.sealed:
            raise ToolError("interaction_task_unavailable", "The host task transport is draining.")
        with RUNTIME_LIFECYCLE.mutation("interaction_task_run"):
            created, execute = prepare(task_id, plan, surfaces, pause_after)
            wid = created["workflow_id"]
            if runtime.available and created["state"] != "completed":
                if not runtime.active(wid) and created["state"] not in {"queued", "paused"}:
                    raise ToolError("interaction_task_state", "Only queued or safely paused tasks may run.")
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

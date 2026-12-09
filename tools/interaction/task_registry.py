"""Opt-in host-authorized task transport using the existing durable workflow.

Only a trusted embedding host supplies the store and exact approval callback.
No tool grants authority, accepts a caller's approval claim, or spawns a second
scheduler. The default preview deliberately has no such host binding.
"""
from __future__ import annotations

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

HostApproval = Callable[[str, ActionRequest], Awaitable[bool]]


def register_task_transport(
    server: ExtensionMCPServer, context: Callable[[], tuple[str, InteractionEngine]],
    store: WorkflowStore, approve: HostApproval,
) -> None:
    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_task_run")
    async def interaction_task_run(
        task_id: OpaqueId, plan: PlanInput,
        surfaces: Annotated[dict[Alias, SurfaceRef], Field(min_length=1, max_length=16)],
        pause_after: Annotated[int | None, Field(ge=1, le=16)] = None,
    ) -> dict[str, Any]:
        """Run an owner-bound browser task; local host approves each effect independently."""
        owner, engine = context()
        if any(ref.kind != "browser" or ref.owner != owner for ref in surfaces.values()):
            raise ToolError("interaction_task_scope", "Only the caller's owned browser surfaces are admitted.")
        spec = plan.to_plan()

        async def local(request: ActionRequest) -> bool:
            return await approve(owner, request) is True

        with RUNTIME_LIFECYCLE.mutation("interaction_task_run"):
            created = create_plan_task(store, owner, task_id, spec, surfaces)
            wid = created["workflow_id"]
            result = await _safe(run_plan_task(
                store, engine, owner, task_id, wid, spec, surfaces, approve=local, pause_after=pause_after,
            ))
        # Only the existing workflow's bounded redacted status, not input data.
        return {"ok": result["state"] in {"completed", "paused"}, "workflow_id": wid, "state": result["state"],
                "version": result["version"], "current_step": result["current_step"]}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_task_status")
    def interaction_task_status(workflow_id: OpaqueId) -> dict[str, Any]:
        """Return persisted owner-bound task progress, even after a client reconnect."""
        owner, _ = context()
        result = plan_task_status(store, owner, workflow_id)
        return {"ok": True, "workflow_id": workflow_id, "state": result["state"],
                "version": result["version"], "current_step": result["current_step"]}

    @server.tool(annotations=MUTATING, structured_output=True)
    @compact_errors("interaction_task_cancel")
    def interaction_task_cancel(workflow_id: OpaqueId, expected_version: Annotated[int, Field(ge=1)]) -> dict[str, Any]:
        """Request cancellation through the existing workflow authority."""
        owner, _ = context()
        result = cancel_plan_task(store, owner, workflow_id, expected_version)
        return {"ok": True, "workflow_id": workflow_id, "state": result["state"], "version": result["version"]}

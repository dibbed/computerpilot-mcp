"""Authenticated opt-in native interaction transport with no self-approval.

Default preview remains browser-only. A separately trusted embedding host may
resolve and approve desktop profile aliases, plus independently approve each
effect through the existing durable task authority. No remote path or HWND
is accepted as a desktop acquisition grant.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypeVar

from pydantic import Field, ValidationError

from core.client_auth import CURRENT_CLIENT
from core.errors import ToolError
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import PHYSICAL_VERBS, ActionRequest
from core.interaction.delta import SnapshotDelta
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, Contract, Locator, OpaqueId, SurfaceRef
from core.interaction.plan import ActionStep, Alias, PlanSpec, PlanStep, run_plan
from core.lifecycle import RUNTIME_LIFECYCLE
from core.tooling import MUTATING, OPEN_WORLD_WRITE, READ_ONLY, compact_errors
from tools.interaction.desktop_scope import DesktopScope

if TYPE_CHECKING:
    from core.interaction.app_profiles import HostGoal
    from core.workflow_store import WorkflowStore
    from tools.interaction.desktop_scope import HostDesktop
    from tools.interaction.task_registry import HostApproval

T = TypeVar("T")


class PlanInput(Contract):
    """JSON array transport adapter; the interpreter retains immutable tuples."""

    schema_version: Literal[1] = 1
    steps: Annotated[list[PlanStep], Field(min_length=1, max_length=100)]
    deadline_sec: Annotated[float, Field(gt=0, le=300, allow_inf_nan=False)] = 60.0
    max_repairs: Annotated[int, Field(ge=0, le=2)] = 0

    def to_plan(self) -> PlanSpec:
        try:
            return PlanSpec(schema_version=self.schema_version, steps=tuple(self.steps), deadline_sec=self.deadline_sec)
        except ValidationError:
            raise ToolError("interaction_invalid_plan", "Invalid plan references.") from None


async def _safe(operation: Awaitable[T]) -> T:
    try:
        return await operation
    except ToolError:
        raise
    except Exception:
        raise ToolError("interaction_driver_error", "The native interaction operation could not be completed.") from None


def _register_physical(
    server: ExtensionMCPServer, context: Callable[[], tuple[str, InteractionEngine]],
    desktop: DesktopScope, review: HostApproval,
) -> None:
    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_reviewed_physical_act")
    async def interaction_reviewed_physical_act(request: ActionRequest) -> dict[str, Any]:
        """Ask the independent local host to review one exact physical action; never auto-approve or replay."""
        owner, engine = context()
        if request.verb not in PHYSICAL_VERBS:
            raise ToolError("interaction_unsupported", "This route is only for explicitly reviewed physical input.")
        desktop.require_action(owner, request)
        try:
            previous = await _safe(engine.verify(owner, request))
        except ToolError as exc:
            if exc.code != "interaction_receipt_not_found":
                raise
        else:
            return {"ok": previous.outcome == "verified", "receipt": previous.model_dump(mode="json")}
        try:
            approved = await asyncio.wait_for(review(owner, request), timeout=30)
        except TimeoutError:
            raise ToolError("interaction_approval_required", "Independent host review expired.") from None
        if approved is not True:
            raise ToolError("interaction_approval_required", "Independent host did not approve this exact effect.")
        current_owner, current_engine = context()
        if current_owner != owner or current_engine is not engine:
            raise ToolError("interaction_stale_surface", "Runtime or owner changed during independent review.")
        desktop.require_action(owner, request)
        with RUNTIME_LIFECYCLE.mutation("interaction_reviewed_physical_act"):
            await _safe(engine.approve(owner, request))
            try:
                receipt = await _safe(engine.act(owner, request))
            finally:
                engine.revoke_approval(owner, request)
        return {"ok": receipt.outcome == "verified", "receipt": receipt.model_dump(mode="json")}



def register(
    server: ExtensionMCPServer, get_engine: Callable[[], InteractionEngine | None],
    *, task_store: WorkflowStore | None = None, host_approve: HostApproval | None = None,
    host_desktop: HostDesktop | None = None, allow_physical_pilot: bool = False, host_goal: HostGoal | None = None,
) -> None:
    if host_goal is not None and (task_store is None or host_approve is None):
        raise ValueError("Goal transport requires existing durable task authority and independent effect approval.")
    if allow_physical_pilot and (host_desktop is None or host_approve is None or task_store is None):
        raise ValueError("Physical pilot requires independent host admission and approval.")
    if host_desktop is not None and (task_store is None or host_approve is None):
        raise ValueError("Desktop transport requires independent host task admission and action approval.")
    desktop = DesktopScope(host_desktop)

    def context() -> tuple[str, InteractionEngine]:
        identity = CURRENT_CLIENT.get()
        if not server.client_auth_required or identity is None or identity.tools is not None:
            raise ToolError("interaction_owner_required", "An authenticated owner is required for interaction preview.")
        engine = get_engine()
        if not server.runtime_started or engine is None:
            raise ToolError("interaction_unavailable", "The interaction preview runtime is not ready.")
        desktop.bind_engine(engine)
        return identity.client_id, engine

    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_open")
    async def interaction_open(request: BrowserOpen) -> dict[str, Any]:
        """Open an isolated browser surface; authenticated owner preview, no desktop attachment."""
        owner, engine = context()
        with RUNTIME_LIFECYCLE.mutation("interaction_open"):
            surface = await _safe(engine.open(owner, request))
        return {"ok": True, "surface": surface.model_dump(mode="json")}

    if host_desktop is not None:
        @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
        @compact_errors("interaction_desktop_open")
        async def interaction_desktop_open(profile: Alias) -> dict[str, Any]:
            """Open only a desktop profile explicitly resolved and approved by the local embedding host."""
            owner, engine = context()
            with RUNTIME_LIFECYCLE.mutation("interaction_desktop_open"):
                surface = await _safe(desktop.open(owner, engine, profile))
            return {"ok": True, "surface": surface.model_dump(mode="json")}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_observe")
    async def interaction_observe(
        surface: SurfaceRef,
        max_nodes: Annotated[int, Field(ge=1, le=5000)] = 500,
        max_bytes: Annotated[int, Field(ge=1024, le=4194304)] = 262144,
        base_snapshot_id: OpaqueId | None = None,
    ) -> dict[str, Any]:
        """Observe a fresh owned snapshot; optional exact-base delta, otherwise full refresh."""
        owner, engine = context()
        desktop.require(owner, surface)
        if base_snapshot_id is None:
            observation = await _safe(engine.observe(owner, surface, max_nodes=max_nodes, max_bytes=max_bytes))
        else:
            update = await _safe(engine.observe_delta(
                owner, surface, base_snapshot_id, max_nodes=max_nodes, max_bytes=max_bytes,
            ))
            if isinstance(update, SnapshotDelta):
                return {"ok": True, "delta": update.model_dump(mode="json")}
            observation = update
        return {"ok": True, "observation": observation.model_dump(mode="json")}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_query")
    async def interaction_query(
        surface: SurfaceRef, snapshot_id: OpaqueId, locator: Locator | None = None,
        offset: Annotated[int, Field(ge=0, le=5000)] = 0,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
        max_bytes: Annotated[int, Field(ge=1024, le=4194304)] = 262144,
    ) -> dict[str, Any]:
        """Page/filter the current snapshot; counts describe captured matches only, not a live action grant."""
        owner, engine = context()
        desktop.require(owner, surface)
        page = await _safe(engine.query(owner, surface, snapshot_id, locator, offset=offset, limit=limit, max_bytes=max_bytes))
        return {"ok": True, "page": page.model_dump(mode="json")}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_find")
    async def interaction_find(surface: SurfaceRef, snapshot_id: OpaqueId, locator: Locator) -> dict[str, Any]:
        """Resolve a unique scoped target for observation; this does not authorize an action."""
        owner, engine = context()
        desktop.require(owner, surface)
        target = await _safe(engine.find(owner, surface, snapshot_id, locator))
        return {"ok": True, "target": target.model_dump(mode="json")}

    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_act")
    async def interaction_act(request: ActionRequest) -> dict[str, Any]:
        """Attempt one exact admitted action only after independent trusted local approval; never self-approve."""
        owner, engine = context()
        desktop.require_action(owner, request)
        receipt = await _safe(engine.act(owner, request))
        return {"ok": receipt.outcome == "verified", "receipt": receipt.model_dump(mode="json")}

    if allow_physical_pilot and host_approve is not None:
        _register_physical(server, context, desktop, host_approve)

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_verify")
    async def interaction_verify(request: ActionRequest) -> dict[str, Any]:
        """Read an existing exact request receipt; no new native action or approval."""
        owner, engine = context()
        desktop.require(owner, request.target.surface)
        receipt = await _safe(engine.verify(owner, request))
        return {"ok": receipt.outcome == "verified", "receipt": receipt.model_dump(mode="json")}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_run")
    async def interaction_run(
        plan: PlanInput, surfaces: Annotated[dict[Alias, SurfaceRef], Field(min_length=1, max_length=16)],
    ) -> dict[str, Any]:
        """Run a bounded read-only plan on admitted surfaces; mutation plans require local task admission."""
        owner, engine = context()
        if any(isinstance(step, ActionStep) for step in plan.steps):
            raise ToolError("interaction_approval_required", "This preview cannot admit mutation plans.")
        for ref in surfaces.values():
            desktop.require(owner, ref)

        async def deny(_: ActionRequest) -> bool:
            return False

        result = await _safe(run_plan(engine, owner, plan.to_plan(), surfaces, approve=deny))
        return {"ok": result.outcome == "verified", "result": result.model_dump(mode="json")}

    @server.tool(annotations=MUTATING, structured_output=True)
    @compact_errors("interaction_close")
    async def interaction_close(surface: SurfaceRef) -> dict[str, Any]:
        """Release only a caller-owned, transport-admitted surface."""
        owner, engine = context()
        desktop.require(owner, surface)
        with RUNTIME_LIFECYCLE.mutation("interaction_close"):
            closed = await _safe(engine.close(owner, surface))
        desktop.closed(surface)
        return {"ok": True, "closed": closed}


    if task_store is not None and host_approve is not None:
        from tools.interaction.task_registry import register_task_transport

        register_task_transport(server, context, task_store, host_approve, require_surface=desktop.require, host_goal=host_goal)

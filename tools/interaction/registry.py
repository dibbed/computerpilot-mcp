"""Authenticated opt-in browser preview with no self-approval.

Single actions require an exact trusted local grant already installed in the
engine. Structured plans are read-only here until durable task admission is
integrated; there is no remote approval, desktop attachment or external planner.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypeVar

from pydantic import Field, ValidationError

from core.client_auth import CURRENT_CLIENT
from core.errors import ToolError
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest
from core.interaction.delta import SnapshotDelta
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, Contract, Locator, OpaqueId, SurfaceRef
from core.interaction.plan import ActionStep, Alias, PlanSpec, PlanStep, run_plan
from core.lifecycle import RUNTIME_LIFECYCLE
from core.tooling import MUTATING, OPEN_WORLD_WRITE, READ_ONLY, compact_errors

if TYPE_CHECKING:
    from core.workflow_store import WorkflowStore
    from tools.interaction.task_registry import HostApproval

T = TypeVar("T")


class PlanInput(Contract):
    """JSON array transport adapter; the interpreter retains immutable tuples."""

    schema_version: Literal[1] = 1
    steps: Annotated[list[PlanStep], Field(min_length=1, max_length=100)]
    deadline_sec: Annotated[float, Field(gt=0, le=300, allow_inf_nan=False)] = 60.0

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


def register(
    server: ExtensionMCPServer, get_engine: Callable[[], InteractionEngine | None],
    *, task_store: WorkflowStore | None = None, host_approve: HostApproval | None = None,
) -> None:
    def context() -> tuple[str, InteractionEngine]:
        identity = CURRENT_CLIENT.get()
        if not server.client_auth_required or identity is None or identity.tools is not None:
            raise ToolError("interaction_owner_required", "An authenticated owner is required for interaction preview.")
        engine = get_engine()
        if not server.runtime_started or engine is None:
            raise ToolError("interaction_unavailable", "The interaction preview runtime is not ready.")
        return identity.client_id, engine

    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_open")
    async def interaction_open(request: BrowserOpen) -> dict[str, Any]:
        """Open an isolated browser surface; authenticated owner preview, no desktop attachment."""
        owner, engine = context()
        with RUNTIME_LIFECYCLE.mutation("interaction_open"):
            surface = await _safe(engine.open(owner, request))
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
        page = await _safe(engine.query(owner, surface, snapshot_id, locator, offset=offset, limit=limit, max_bytes=max_bytes))
        return {"ok": True, "page": page.model_dump(mode="json")}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_find")
    async def interaction_find(surface: SurfaceRef, snapshot_id: OpaqueId, locator: Locator) -> dict[str, Any]:
        """Resolve a unique scoped target for observation; this does not authorize an action."""
        owner, engine = context()
        target = await _safe(engine.find(owner, surface, snapshot_id, locator))
        return {"ok": True, "target": target.model_dump(mode="json")}

    @server.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("interaction_act")
    async def interaction_act(request: ActionRequest) -> dict[str, Any]:
        """Attempt one exact browser action only after independent trusted local approval; never self-approve."""
        owner, engine = context()
        if request.target.surface.kind != "browser":
            raise ToolError("interaction_surface_unsupported", "The MCP preview supports browser surfaces only.")
        receipt = await _safe(engine.act(owner, request))
        return {"ok": receipt.outcome == "verified", "receipt": receipt.model_dump(mode="json")}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_verify")
    async def interaction_verify(request: ActionRequest) -> dict[str, Any]:
        """Read an existing exact request receipt; no new native action or approval."""
        owner, engine = context()
        if request.target.surface.kind != "browser":
            raise ToolError("interaction_surface_unsupported", "The MCP preview supports browser surfaces only.")
        receipt = await _safe(engine.verify(owner, request))
        return {"ok": receipt.outcome == "verified", "receipt": receipt.model_dump(mode="json")}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("interaction_run")
    async def interaction_run(
        plan: PlanInput, surfaces: Annotated[dict[Alias, SurfaceRef], Field(min_length=1, max_length=16)],
    ) -> dict[str, Any]:
        """Run a bounded read-only plan on owned browser surfaces; mutation plans require local task admission."""
        owner, engine = context()
        if any(isinstance(step, ActionStep) for step in plan.steps):
            raise ToolError("interaction_approval_required", "This preview cannot admit mutation plans.")
        if any(ref.kind != "browser" for ref in surfaces.values()):
            raise ToolError("interaction_surface_unsupported", "The MCP preview supports browser surfaces only.")

        async def deny(_: ActionRequest) -> bool:
            return False

        result = await _safe(run_plan(engine, owner, plan.to_plan(), surfaces, approve=deny))
        return {"ok": result.outcome == "verified", "result": result.model_dump(mode="json")}

    @server.tool(annotations=MUTATING, structured_output=True)
    @compact_errors("interaction_close")
    async def interaction_close(surface: SurfaceRef) -> dict[str, Any]:
        """Release only the caller's owned browser surface."""
        owner, engine = context()
        with RUNTIME_LIFECYCLE.mutation("interaction_close"):
            closed = await _safe(engine.close(owner, surface))
        return {"ok": True, "closed": closed}


    if task_store is not None and host_approve is not None:
        from tools.interaction.task_registry import register_task_transport

        register_task_transport(server, context, task_store, host_approve)

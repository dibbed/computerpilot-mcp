"""Host-only desktop acquisition; the engine retains live action authority."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import DesktopAttach, DesktopLaunch, ExplorerAttach, SurfaceRef

HostDesktop = Callable[[str, str], Awaitable[DesktopAttach | DesktopLaunch | ExplorerAttach | None]]


class DesktopScope:
    """Transport admission only; never grants an action or accepts a remote path."""

    def __init__(self, authorize: HostDesktop | None) -> None:
        self._authorize = authorize
        self._engine: InteractionEngine | None = None
        self._refs: set[SurfaceRef] = set()
        self._opening = asyncio.Lock()

    def bind_engine(self, engine: InteractionEngine) -> None:
        if self._engine is not engine:
            self._refs.clear()
            self._engine = engine

    def require(self, owner: str, surface: SurfaceRef) -> None:
        if owner != surface.owner:
            raise ToolError("interaction_wrong_owner", "Surface owner does not match the caller.")
        if surface.kind == "desktop" and surface not in self._refs:
            raise ToolError("interaction_surface_unsupported", "Desktop surface requires independent host admission.")

    def require_action(self, owner: str, request: ActionRequest) -> None:
        self.require(owner, request.target.surface)
        if request.verb == "physical_switch" and not any(
            ref.surface_id == request.value and ref.owner == owner and ref.epoch == request.target.surface.epoch
            for ref in self._refs
        ):
            raise ToolError("interaction_switch_scope", "Source requires independent desktop transport admission.")

    async def open(self, owner: str, engine: InteractionEngine, profile: str) -> SurfaceRef:
        authorize = self._authorize
        if authorize is None or self._engine is not engine:
            raise ToolError("interaction_surface_unsupported", "Desktop transport is not enabled by a trusted host.")
        async with self._opening:
            if len(self._refs) >= 64:
                raise ToolError("interaction_surface_limit", "Close admitted desktop surfaces before opening more.")
            try:
                request = await asyncio.wait_for(authorize(owner, profile), timeout=30)
            except asyncio.TimeoutError:
                raise ToolError("interaction_approval_required", "Desktop profile approval expired.") from None
            if type(request) not in (DesktopAttach, DesktopLaunch, ExplorerAttach) or request is None:
                raise ToolError("interaction_approval_required", "Desktop profile was not approved by the local host.")
            # Revalidate trusted host models too, including model_copy inputs.
            request = type(request).model_validate_json(request.model_dump_json())
            if self._engine is not engine:
                raise ToolError("interaction_stale_surface", "Desktop runtime changed during host review.")
            ref = await engine.open(owner, request)
            if self._engine is not engine:
                await engine.close(owner, ref)
                raise ToolError("interaction_stale_surface", "Desktop runtime changed during acquisition.")
            self._refs.add(ref)
            return ref

    def closed(self, surface: SurfaceRef) -> None:
        self._refs.discard(surface)

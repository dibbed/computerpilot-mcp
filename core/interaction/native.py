"""Construct native adapters lazily without an MCP server or transport."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from core.interaction.engine import InteractionDriver, InteractionEngine
from core.interaction.models import SurfaceKind
from core.interaction.policy import native_policy


@asynccontextmanager
async def native_engine(*, allow_visual_pilot: bool = False, allow_physical_pilot: bool = False) -> AsyncIterator[InteractionEngine]:
    from core.recovery import OPERATION_RECOVERY
    from tools.browser.interaction_adapter import BrowserInteractionDriver
    from tools.browser.manager import MANAGER

    drivers: dict[SurfaceKind, InteractionDriver] = {"browser": BrowserInteractionDriver(MANAGER)}
    if os.name == "nt":
        from tools.desktop.interaction_adapter import DesktopInteractionDriver

        drivers["desktop"] = DesktopInteractionDriver()
    await MANAGER.start_lifespan()
    engine = InteractionEngine(
        drivers, recovery=OPERATION_RECOVERY, policy=native_policy(drivers.keys(), allow_physical_pilot=allow_physical_pilot),
        allow_visual_pilot=allow_visual_pilot, allow_physical_pilot=allow_physical_pilot,
    )
    try:
        yield engine
    finally:
        try:
            await engine.shutdown()
        finally:
            await MANAGER.stop_lifespan()

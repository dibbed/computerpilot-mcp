"""Native HTML drag in one owned browser page; no caller coordinates or selectors."""
from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Any

from core.interaction.concurrency import await_settled
from core.interaction.engine import NotDispatched
from tools.browser.semantics import ANCESTOR_IDS_JS

_POINT = """(el) => {
  if (!el.isConnected || el.getRootNode() !== document ||
      el.closest('[hidden],[aria-hidden=true],[inert],[contenteditable],input,textarea,select')) return null;
  const r=el.getBoundingClientRect();
  const x=r.x+r.width/2, y=r.y+r.height/2;
  if (r.width<=0 || r.height<=0 || x<0 || y<0 || x>=innerWidth || y>=innerHeight) return null;
  const hit=document.elementFromPoint(x,y);
  return hit && (hit===el || el.contains(hit)) ? [x,y] : null;
}"""


async def _point(handle: Any) -> tuple[float, float]:
    point = await handle.evaluate(_POINT)
    if not isinstance(point, list) or len(point) != 2:
        raise NotDispatched("interaction_drag_hit_test", "Drag endpoint is not an unobstructed in-viewport target.")
    x, y = float(point[0]), float(point[1])
    if not math.isfinite(x) or not math.isfinite(y):
        raise NotDispatched("interaction_drag_hit_test", "Invalid drag geometry.")
    return x, y


@dataclass(frozen=True)
class DragBinding:
    page: Any
    source: Any
    destination: Any
    identifier: str
    ancestors: tuple[str, ...]

    async def points(self) -> tuple[tuple[float, float], tuple[float, float]]:
        locator = self.page.get_by_test_id(self.identifier)
        if await locator.count() != 1:
            raise NotDispatched("interaction_drag_target_changed", "Drag destination is no longer unique.")
        live = await locator.element_handle(timeout=1000)
        if live is None:
            raise NotDispatched("interaction_drag_target_changed", "Drag destination disappeared.")
        try:
            if not await self.destination.evaluate("(el, candidate) => el === candidate && el.isConnected", live):
                raise NotDispatched("interaction_drag_target_changed", "Drag destination identity changed.")
        finally:
            await live.dispose()
        ancestry = await self.destination.evaluate(ANCESTOR_IDS_JS)
        if not isinstance(ancestry, list) or tuple(ancestry) != self.ancestors or not await self.destination.is_enabled():
            raise NotDispatched("interaction_drag_target_changed", "Drag destination ancestry or state changed.")
        if not await self.source.evaluate("(el) => el.draggable === true"):
            raise NotDispatched("interaction_drag_unsupported", "Source is not a native draggable element.")
        return await _point(self.source), await _point(self.destination)

    async def perform(self, timeout_ms: int) -> None:
        deadline = time.monotonic() + timeout_ms / 1000
        source, destination = await self.points()
        if source == destination:
            raise RuntimeError("Drag endpoints overlap.")
        mouse = self.page.mouse
        pressed = False

        async def release() -> None:
            # Try to cancel the native drag before releasing a held button.
            try:
                await self.page.keyboard.press("Escape")
            finally:
                await mouse.up()

        try:
            await asyncio.wait_for(mouse.move(*source), timeout=max(.001, deadline-time.monotonic()))
            if await self.points() != (source, destination):
                raise RuntimeError("Drag geometry changed before mouse down.")
            pressed = True
            await asyncio.wait_for(mouse.down(), timeout=max(.001, deadline-time.monotonic()))
            await asyncio.wait_for(mouse.move(*destination, steps=12), timeout=max(.001, deadline-time.monotonic()))
            await asyncio.wait_for(mouse.move(*destination), timeout=max(.001, deadline-time.monotonic()))
            if await self.points() != (source, destination):
                raise RuntimeError("Drag geometry changed before drop.")
            await asyncio.wait_for(mouse.up(), timeout=max(.001, deadline-time.monotonic()))
            pressed = False
        finally:
            if pressed:
                await await_settled(asyncio.create_task(asyncio.wait_for(release(), timeout=2)))


async def prepare_drag(page: Any, source: Any, identifier: str, ancestors: tuple[str, ...]) -> DragBinding:
    locator = page.get_by_test_id(identifier)
    if await locator.count() != 1:
        raise NotDispatched("interaction_drag_target_changed", "Drag destination must be unique.")
    destination = await locator.element_handle(timeout=1000)
    if destination is None:
        raise NotDispatched("interaction_drag_target_changed", "Drag destination is missing.")
    try:
        binding = DragBinding(page, source, destination, identifier, ancestors)
        await binding.points()
        return binding
    except BaseException:
        await destination.dispose()
        raise

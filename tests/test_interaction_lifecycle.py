"""Regression tests for live ownership, duplicate requests and shutdown."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DriverObservation, Locator, UINode
from tools.browser.manager import BrowserManager


class BlockingDriver:
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.count = 0
        self.closed = 0

    async def open(self, request: object) -> object:
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=(UINode(ref="n1", role="button", name="Apply", provenance="dom"),))

    async def prepare(self, binding: object, node: UINode) -> object:
        return node

    async def discard(self, prepared: object) -> None:
        pass

    async def dispatch(self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt) -> None:
        self.count += 1
        self.entered.set()
        await self.release.wait()

    async def close(self, binding: object) -> None:
        self.closed += 1


def test_concurrent_duplicate_waits_for_terminal_receipt() -> None:
    async def run() -> None:
        driver = BlockingDriver()
        engine = InteractionEngine({"browser": driver})
        ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
        snap = await engine.observe("alice", ref)
        target = await engine.find("alice", ref, snap.snapshot_id, Locator(name="Apply"))
        request = ActionRequest(
            request_id=uuid.uuid4().hex,
            target=target,
            verb="click",
            expected=Expectation(locator=Locator(name="Done"), property="text", equals="Done"),
        )
        await engine.approve("alice", request)
        first = asyncio.create_task(engine.act("alice", request))
        await driver.entered.wait()
        duplicate = asyncio.create_task(engine.act("alice", request))
        try:
            await asyncio.sleep(0)
            assert not duplicate.done()
        finally:
            driver.release.set()
            one, two = await asyncio.gather(first, duplicate)
        assert one == two and one.outcome == "verified"
        assert driver.count == 1
        await engine.close("alice", ref)

    asyncio.run(run())


def test_shutdown_closes_owned_surfaces_and_fences_reuse() -> None:
    async def run() -> None:
        driver = BlockingDriver()
        engine = InteractionEngine({"browser": driver})
        req = BrowserOpen(url="https://example.test")
        ref = await engine.open("alice", req)
        await engine.open("bob", req)
        await engine.shutdown()
        assert driver.closed == 2
        await engine.shutdown()
        assert driver.closed == 2
        with pytest.raises(ToolError):
            await engine.open("alice", req)
        with pytest.raises(ToolError):
            await engine.observe("alice", ref)

    asyncio.run(run())


def test_browser_shutdown_drains_reserved_context() -> None:
    async def run() -> None:
        manager = BrowserManager()
        page = SimpleNamespace(
            set_default_timeout=lambda n: None,
            goto=AsyncMock(return_value=None),
            title=AsyncMock(return_value="fixture"),
            url="about:blank",
        )
        context = SimpleNamespace(new_page=AsyncMock(return_value=page), close=AsyncMock())
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
        manager._playwright = SimpleNamespace(chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)), stop=AsyncMock())
        await manager.start_lifespan()
        await manager.open(
            "owned", "about:blank", browser_name="chromium", headless=True, timeout_ms=1000, wait_until="load", scope_token="trusted"
        )
        with pytest.raises(ToolError):
            await manager.close("owned")
        await manager.stop_lifespan()
        context.close.assert_awaited_once()
        assert not manager._sessions

    asyncio.run(run())

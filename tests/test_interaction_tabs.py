"""Native tab selection must preserve ownership and invalidate old targets."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DriverObservation, Locator, SurfaceTab, UINode
from tools.browser.interaction_adapter import BrowserInteractionDriver
from tools.browser.manager import BrowserManager


def test_owned_browser_tabs_only_same_origin() -> None:
    async def run() -> None:
        manager = BrowserManager()
        original = SimpleNamespace(
            set_default_timeout=lambda n: None,
            goto=AsyncMock(), title=AsyncMock(return_value="fixture"), url="https://example.test/",
        )
        other = SimpleNamespace(url="https://example.test/other")
        outside = SimpleNamespace(url="https://elsewhere.test/")
        context = SimpleNamespace(
            new_page=AsyncMock(return_value=original), close=AsyncMock(), pages=[original, other, outside],
        )
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
        manager._playwright = SimpleNamespace(chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)), stop=AsyncMock())
        await manager.start_lifespan()
        driver = BrowserInteractionDriver(manager)
        binding = await driver.open(BrowserOpen(url="https://example.test/"))
        try:
            tabs = await driver.list_tabs(binding)
            assert len(tabs) == 2 and sum(tab.active for tab in tabs) == 1
            with pytest.raises(ToolError, match="reserved"):
                await manager.tabs(binding.session_id)
            with pytest.raises(ToolError):
                await driver.activate_tab(binding, "p3")
            target = next(tab.page_id for tab in tabs if not tab.active)
            new_binding = await driver.activate_tab(binding, target)
            assert new_binding.page is other
            with pytest.raises(ToolError):
                await driver.list_tabs(binding)
            assert len(await driver.list_tabs(new_binding)) == 2
        finally:
            await driver.close(binding)
            await manager.stop_lifespan()

    asyncio.run(run())


def test_engine_tab_selection_invalidates_prepared_target() -> None:
    class Driver:
        async def open(self, request: object) -> object:
            return object()

        async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
            return DriverObservation(nodes=(UINode(ref="n1", role="button", name="Apply", provenance="dom"),))

        async def close(self, binding: object) -> None:
            pass

        async def list_tabs(self, binding: object) -> tuple[SurfaceTab, ...]:
            return (SurfaceTab(page_id="p1", active=True), SurfaceTab(page_id="p2", active=False))

        async def activate_tab(self, binding: object, page_id: str) -> object:
            return object()

    async def run() -> None:
        engine = InteractionEngine({"browser": Driver()})
        ref = await engine.open("alice", BrowserOpen(url="https://example.test/"))
        snapshot = await engine.observe("alice", ref)
        target = await engine.find("alice", ref, snapshot.snapshot_id, Locator(name="Apply"))
        with pytest.raises(ToolError):
            await engine.list_tabs("bob", ref)
        assert len(await engine.list_tabs("alice", ref)) == 2
        await engine.activate_tab("alice", ref, "p2")
        with pytest.raises(ToolError, match="snapshot"):
            await engine.find("alice", ref, snapshot.snapshot_id, Locator(name="Apply"))
        request = ActionRequest(
            request_id=uuid.uuid4().hex, target=target, verb="click",
            expected=Expectation(locator=Locator(name="Done"), property="text", equals="Done"),
        )
        with pytest.raises(ToolError, match="stale"):
            await engine.approve("alice", request)
        await engine.shutdown()

    asyncio.run(run())

"""Router-backed admission is advisory and never grants native input authority."""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from core.errors import ToolError
from core.execution_router import ExecutionRouter
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DriverObservation, Locator, UINode
from core.interaction.policy import NativeInteractionPolicy
from core.platform import detect_capabilities


class Driver:
    dispatched = 0

    async def open(self, request: object) -> object:
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=(UINode(ref="n1", role="button", name="Save", provenance="dom"),))

    async def prepare(self, binding: object, node: UINode) -> object:
        return object()

    async def discard(self, prepared: object) -> None:
        pass

    async def dispatch(self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt) -> None:
        self.dispatched += 1

    async def close(self, binding: object) -> None:
        pass


@pytest.mark.parametrize("available", [False, True])
def test_native_router_never_falls_back_or_grants_approval(available: bool) -> None:
    async def run() -> None:
        caps = replace(detect_capabilities(), browser=available, desktop_input=True)
        router = ExecutionRouter(registered_tools={"browser_click_semantic", "mouse_click"}, capabilities=caps)
        driver = Driver()
        engine = InteractionEngine({"browser": driver}, policy=NativeInteractionPolicy(router))
        try:
            ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
            snapshot = await engine.observe("alice", ref)
            target = await engine.find("alice", ref, snapshot.snapshot_id, Locator(name="Save"))
            request = ActionRequest(
                request_id="a"*32, target=target, verb="click",
                expected=Expectation(locator=Locator(name="Done"), property="text", equals="Done"),
            )
            with pytest.raises(ToolError):
                await engine.act("alice", request)
            assert driver.dispatched == 0
            if not available:
                with pytest.raises(ToolError, match="semantic route"):
                    await engine.approve("alice", request)
                assert driver.dispatched == 0
            else:
                await engine.approve("alice", request)
                result = await engine.act("alice", request)
                assert result.outcome == "verified"
                assert driver.dispatched == 1
        finally:
            await engine.shutdown()

    asyncio.run(run())

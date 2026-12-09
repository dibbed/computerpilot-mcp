from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DriverObservation, Locator, UINode


class Driver:
    def __init__(self) -> None:
        self.count = 0
        self.fail = False

    async def open(self, request: Any) -> object:
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=(UINode(ref="n1", role="button", name="Apply", provenance="dom"),))

    async def prepare(self, binding: object, node: UINode) -> object:
        return node

    async def discard(self, prepared: object) -> None:
        pass

    async def dispatch(self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt) -> None:
        self.count += 1
        if self.fail:
            raise TimeoutError("Lost acknowledgement")

    async def close(self, binding: object) -> None:
        pass


@pytest.mark.parametrize("fail", [False, True])
def test_exact_approval_and_never_repeat_unknown(fail: bool) -> None:
    async def run() -> None:
        driver = Driver()
        driver.fail = fail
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
        with pytest.raises(ToolError, match="approval"):
            await engine.act("alice", request)
        assert driver.count == 0
        await engine.approve("alice", request)
        receipt = await engine.act("alice", request)
        assert receipt.outcome == ("uncertain" if fail else "verified")
        assert await engine.act("alice", request) == receipt
        assert driver.count == 1
        with pytest.raises(ToolError, match="different action"):
            await engine.act("alice", request.model_copy(update={"expected": request.expected.model_copy(update={"equals": "Different"})}))
        with pytest.raises(ToolError, match="owner"):
            await engine.act("bob", request)
        await engine.close("alice", ref)

    asyncio.run(run())


def test_approval_invalid_after_new_observation() -> None:
    async def run() -> None:
        driver = Driver()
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
        await engine.observe("alice", ref)
        with pytest.raises(ToolError, match="stale"):
            await engine.act("alice", request)
        assert driver.count == 0
        await engine.close("alice", ref)

    asyncio.run(run())

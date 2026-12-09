"""Uncertain effects cannot be replayed as a fresh action in the same surface."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation
from core.interaction.concurrency import await_settled
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DriverObservation, Locator, UINode


class Driver:
    def __init__(self) -> None:
        self.count = 0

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
        raise TimeoutError("Lost ack")

    async def close(self, binding: object) -> None:
        pass


def test_uncertain_surface_denies_fresh_action_but_receipt_and_observe_are_available() -> None:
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
        receipt = await engine.act("alice", request)
        assert receipt.outcome == "uncertain"
        assert await engine.receipt_status("alice", ref, request.request_id) == receipt
        assert await engine.act("alice", request) == receipt
        with pytest.raises(ToolError, match="owner"):
            await engine.receipt_status("bob", ref, request.request_id)
        snap = await engine.observe("alice", ref)
        target = await engine.find("alice", ref, snap.snapshot_id, Locator(name="Apply"))
        new = request.model_copy(update={"request_id": uuid.uuid4().hex, "target": target})
        with pytest.raises(ToolError, match="uncertain"):
            await engine.approve("alice", new)
        with pytest.raises(ToolError, match="uncertain"):
            await engine.act("alice", new)
        assert driver.count == 1
        await engine.shutdown()

    asyncio.run(run())


def test_repeated_cancellation_does_not_abandon_native_task() -> None:
    async def run() -> None:
        entered = asyncio.Event()
        release = asyncio.Event()
        complete = asyncio.Event()

        async def native() -> int:
            entered.set()
            await release.wait()
            complete.set()
            return 7

        async def owner() -> None:
            await await_settled(asyncio.create_task(native()))

        task = asyncio.create_task(owner())
        await entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert not complete.is_set()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert complete.is_set()

    asyncio.run(run())

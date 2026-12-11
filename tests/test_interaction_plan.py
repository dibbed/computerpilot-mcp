"""Typed local plan execution; no scheduler or durable state is implied."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import ValidationError

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DriverObservation, Locator, UINode
from core.interaction.plan import ActionStep, LiteralText, OutputText, PlanExpectation, PlanSpec, ReadStep, run_plan


class Driver:
    def __init__(self) -> None:
        self.actions: list[str] = []
        self.fail = False

    async def open(self, request: object) -> object:
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(
            nodes=(
                UINode(ref="n1", role="text", name="Source", text="fixture text", provenance="dom"),
                UINode(ref="n2", role="textbox", name="Destination", sensitive=True, provenance="dom"),
            )
        )

    async def prepare(self, binding: object, node: UINode) -> object:
        return node

    async def discard(self, prepared: object) -> None:
        pass

    async def dispatch(self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt) -> None:
        self.actions.append(request.value or "")
        if self.fail:
            raise TimeoutError("Lost ack")

    async def close(self, binding: object) -> None:
        pass


def plan() -> PlanSpec:
    return PlanSpec(
        steps=(
            ReadStep(surface="source", locator=Locator(name="Source"), output="value"),
            ActionStep(
                surface="destination",
                locator=Locator(name="Destination"),
                verb="fill",
                value=OutputText(output="value"),
                expected=PlanExpectation(locator=Locator(name="Destination"), property="value", equals=OutputText(output="value")),
            ),
        )
    )


@pytest.mark.parametrize("authorized,fail,expected", [(True, False, "verified"), (False, False, "blocked"), (True, True, "uncertain")])
def test_local_plan_reads_transfers_and_stops(authorized: bool, fail: bool, expected: str) -> None:
    async def run() -> None:
        driver = Driver()
        driver.fail = fail
        engine = InteractionEngine({"browser": driver})
        first = await engine.open("alice", BrowserOpen(url="https://example.test"))
        second = await engine.open("alice", BrowserOpen(url="https://example.test"))
        approved: list[ActionRequest] = []

        async def operator(request: ActionRequest) -> bool:
            approved.append(request)
            return authorized

        result = await run_plan(engine, "alice", plan(), {"source": first, "destination": second}, approve=operator)
        assert result.outcome == expected
        assert result.completed_steps == (2 if authorized and not fail else 1)
        assert approved[0].value == "fixture text"
        assert driver.actions == (["fixture text"] if authorized else [])
        assert result.reads[0].text == "fixture text"
        await engine.shutdown()

    asyncio.run(run())


def test_forward_reference_and_duplicate_output_rejected() -> None:
    p = plan()
    with pytest.raises(ValidationError):
        PlanSpec(steps=tuple(reversed(p.steps)))
    with pytest.raises(ValidationError):
        PlanSpec(steps=(p.steps[0], p.steps[0]))


def test_unknown_fields_and_code_not_allowed() -> None:
    data: dict[str, Any] = {"steps": [{"kind": "shell", "command": "whoami", "surface": "a"}]}
    with pytest.raises(ValidationError):
        PlanSpec.model_validate_json(__import__("json").dumps(data))
    with pytest.raises(ValidationError):
        ActionStep(
            surface="x",
            locator=Locator(name="Apply"),
            verb="click",
            value=LiteralText(text="invalid"),
            expected=PlanExpectation(locator=Locator(name="Done"), property="text", equals=LiteralText(text="Done")),
        )

def test_plan_retains_verified_receipt_when_cleanup_fails() -> None:
    class CleanupDriver(Driver):
        failed = False

        async def discard(self, prepared: object) -> None:
            if self.actions and not self.failed:
                self.failed = True
                raise RuntimeError("cleanup failed")

    async def run() -> None:
        driver = CleanupDriver()
        engine = InteractionEngine({"browser": driver})
        first = await engine.open("alice", BrowserOpen(url="https://example.test"))
        second = await engine.open("alice", BrowserOpen(url="https://example.test"))

        async def operator(request: ActionRequest) -> bool:
            return True

        result = await run_plan(engine, "alice", plan(), {"source": first, "destination": second}, approve=operator)
        assert result.outcome == "blocked"
        assert result.reason == "interaction_cleanup_failed"
        assert result.completed_steps == 2
        assert len(result.receipts) == 1
        assert result.receipts[0].outcome == "verified"
        assert driver.actions == ["fixture text"]
        await engine.shutdown()

    asyncio.run(run())

def test_dispatch_callback_cannot_forge_receipt_or_retain_unused_grant() -> None:
    async def run() -> None:
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        first = await engine.open("alice", BrowserOpen(url="https://example.test"))
        second = await engine.open("alice", BrowserOpen(url="https://example.test"))
        captured: list[ActionRequest] = []

        async def operator(request: ActionRequest) -> bool:
            return True

        async def forged(request: ActionRequest, remaining: float) -> ActionReceipt:
            captured.append(request)
            return ActionReceipt(request_id=request.request_id, surface=request.target.surface, digest="0"*64,
                                 outcome="verified", evidence="fabricated")

        result = await run_plan(engine, "alice", plan(), {"source": first, "destination": second},
                                approve=operator, dispatch=forged)
        assert result.outcome != "verified" and result.completed_steps == 1
        assert driver.actions == []
        with pytest.raises(ToolError, match="approval"):
            await engine.act("alice", captured[0])
        await engine.shutdown()

    asyncio.run(run())


def test_local_approval_cannot_outlive_deadline_or_grant_late_effect() -> None:
    async def run() -> None:
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        first = await engine.open("alice", BrowserOpen(url="https://example.test"))
        second = await engine.open("alice", BrowserOpen(url="https://example.test"))
        cancelled = asyncio.Event()

        async def operator(request: ActionRequest) -> bool:
            try:
                await asyncio.sleep(.2)
                return True
            finally:
                cancelled.set()

        try:
            result = await run_plan(
                engine, "alice", plan().model_copy(update={"deadline_sec": .05}),
                {"source": first, "destination": second}, approve=operator,
            )
            assert result.outcome == "blocked" and result.reason == "interaction_plan_deadline"
            assert cancelled.is_set() and not driver.actions
            assert not result.receipts and result.completed_steps == 1
        finally:
            await engine.shutdown()

    # With the current implementation this timeout fires because approval
    # itself is unbounded, despite the plan's shorter deadline.
    async def bounded() -> None:
        await asyncio.wait_for(run(), timeout=.15)

    asyncio.run(bounded())

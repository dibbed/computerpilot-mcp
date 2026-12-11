"""Native interaction contracts; unit drivers are not real acceptance evidence."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import ValidationError

from core.errors import ToolError
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DriverObservation, Locator, UINode


class Driver:
    def __init__(self) -> None:
        self.nodes: tuple[UINode, ...] = (UINode(ref="n1", role="button", name="Save", provenance="dom"),)
        self.closed = 0

    async def open(self, request: Any) -> object:
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=self.nodes, truncated=len(self.nodes) > max_nodes)

    async def close(self, binding: object) -> None:
        self.closed += 1


def test_owner_epoch_and_stale_snapshot() -> None:
    async def run() -> None:
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
        first = await engine.observe("alice", ref)
        target = await engine.find("alice", ref, first.snapshot_id, Locator(role="button", name="Save"))
        assert target.node_ref == "n1"
        with pytest.raises(ToolError, match="owner"):
            await engine.observe("bob", ref)
        second = await engine.observe("alice", ref)
        assert second.revision > first.revision
        with pytest.raises(ToolError, match="snapshot"):
            await engine.find("alice", ref, first.snapshot_id, Locator(name="Save"))
        with pytest.raises(ToolError):
            await InteractionEngine({"browser": driver}).observe("alice", ref)
        assert await engine.close("alice", ref)
        assert not await engine.close("alice", ref)
        assert driver.closed == 1

    asyncio.run(run())


def test_ambiguous_truncated_and_bounded_surfaces() -> None:
    async def run() -> None:
        driver = Driver()
        driver.nodes += (UINode(ref="n2", role="button", name="Save", provenance="dom"),)
        engine = InteractionEngine({"browser": driver}, max_surfaces=1)
        ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
        snapshot = await engine.observe("alice", ref)
        with pytest.raises(ToolError, match="ambiguous"):
            await engine.find("alice", ref, snapshot.snapshot_id, Locator(name="Save"))
        snapshot = await engine.observe("alice", ref, max_nodes=1)
        assert snapshot.truncated and len(snapshot.nodes) == 1
        with pytest.raises(ToolError, match="truncated"):
            await engine.find("alice", ref, snapshot.snapshot_id, Locator(name="Save"))
        with pytest.raises(ToolError, match="limit"):
            await engine.open("alice", BrowserOpen(url="https://example.test"))
        await engine.close("alice", ref)

    asyncio.run(run())


@pytest.mark.parametrize("data", [
    {"url": "file:///etc/passwd"}, {"url": "https://user:secret@example.test"},
    {"url": "https://example.test", "shell": "whoami"}, {"url": 5},
])
def test_browser_request_rejects_unsafe_or_untyped_input(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        BrowserOpen.model_validate(data)


def test_empty_locator_rejected() -> None:
    with pytest.raises(ValidationError):
        Locator()

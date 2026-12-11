from __future__ import annotations

import asyncio

import pytest

from core.errors import ToolError
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DriverObservation, Locator, Observation, SurfaceRef, UINode
from core.interaction.query import page_observation


class Driver:
    async def open(self, request: object) -> object:
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        nodes = tuple(UINode(ref=f"n{i}", role="button" if i % 2 == 0 else "text", name=f"Fixture {i}",
                             text="x"*100, provenance="dom") for i in range(60))
        return DriverObservation(nodes=nodes[:max_nodes], truncated=max_nodes < len(nodes))

    async def close(self, binding: object) -> None:
        pass


def test_query_snapshot_pages_are_bounded_and_owner_scoped() -> None:
    async def run() -> None:
        engine = InteractionEngine({"browser": Driver()})
        ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
        try:
            snap = await engine.observe("alice", ref)
            found: list[UINode] = []
            offset = 0
            while True:
                page = await engine.query("alice", ref, snap.snapshot_id, Locator(role="button"),
                                          offset=offset, limit=7, max_bytes=2048)
                assert page.snapshot_id == snap.snapshot_id and page.revision == snap.revision
                assert page.total_matches == 30 and not page.truncated
                assert len(page.model_dump_json().encode()) <= 2048
                found.extend(page.nodes)
                if page.next_offset is None:
                    break
                assert page.next_offset > offset
                offset = page.next_offset
            assert tuple(found) == tuple(n for n in snap.nodes if n.role == "button")
            with pytest.raises(ToolError, match="owner"):
                await engine.query("bob", ref, snap.snapshot_id)
            fresh = await engine.observe("alice", ref, max_nodes=10)
            with pytest.raises(ToolError, match="snapshot"):
                await engine.query("alice", ref, snap.snapshot_id)
            missing = await engine.query("alice", ref, fresh.snapshot_id, Locator(name="Fixture 50"))
            assert missing.total_matches == 0 and missing.truncated
            with pytest.raises(ToolError, match="truncated"):
                await engine.find("alice", ref, fresh.snapshot_id, Locator(name="Fixture 0"))
            with pytest.raises(ToolError):
                await engine.query("alice", ref, fresh.snapshot_id, offset=-1)
            with pytest.raises(ToolError):
                await engine.query("alice", ref, fresh.snapshot_id, max_bytes=10)
        finally:
            await engine.shutdown()

    asyncio.run(run())

@pytest.mark.parametrize("locator", [
    None,
    Locator(role="button"),
    Locator(name="Straße"),
    Locator(text="می‌روم"),
    Locator(identifier="dup", ancestors=("parent",), frame="nested/frame"),
    Locator(label="Field", enabled=False, visible=False),
    Locator(name="missing"),
])
@pytest.mark.parametrize("truncated", [False, True])
def test_query_projection_preserves_exact_order_and_state(locator: Locator | None, truncated: bool) -> None:
    nodes = tuple(
        UINode(
            ref=f"n{i}", role="button" if i % 2 else "text", name="Straße" if i % 3 else "STRASSE",
            text="می‌روم" if i % 2 else "ميروم", identifier="dup", label="Field",
            enabled=i % 2 == 0, visible=i % 2 == 0, provenance="dom",
            ancestors=("parent",) if i % 3 else ("other",), frame="nested/frame" if i % 2 else "",
        )
        for i in range(120)
    )
    obs = Observation(
        surface=SurfaceRef(surface_id="1" * 32, owner="fixture", epoch="2" * 32, kind="browser"),
        snapshot_id="3" * 32, revision=1, nodes=nodes, truncated=truncated,
    )
    expected = tuple(n for n in nodes if locator is None or locator.matches(n))
    actual: list[UINode] = []
    offset = 0
    while True:
        page = page_observation(obs, locator, offset=offset, limit=7, max_bytes=2048)
        assert page.total_matches == len(expected)
        assert page.truncated is truncated
        assert page.snapshot_id == obs.snapshot_id and page.revision == obs.revision
        assert len(page.model_dump_json().encode("utf-8")) <= 2048
        actual.extend(page.nodes)
        if page.next_offset is None:
            break
        assert page.next_offset > offset
        offset = page.next_offset
    assert tuple(actual) == expected

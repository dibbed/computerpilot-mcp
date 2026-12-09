"""Reference locator corpus, including exact Unicode and incomplete observations."""

from __future__ import annotations

import asyncio

import pytest

from core.errors import ToolError
from core.interaction.engine import InteractionEngine
from core.interaction.matching import exact_matches
from core.interaction.models import BrowserOpen, DriverObservation, Locator, UINode


@pytest.mark.parametrize("provenance", ["dom", "uia"])
@pytest.mark.parametrize("index", range(100))
def test_exact_locator_corpus(provenance: str, index: int) -> None:
    labels = ("ذخیره", "می‌روم", "ميروم", "Straße", "STRASSE", "a\u0301", "á", "حَرَکَت")
    label = labels[index % len(labels)]
    nodes = tuple(
        UINode.model_validate(
            {"ref": f"n{i}", "role": "button", "name": label, "identifier": f"id-{i}", "provenance": provenance, "enabled": i % 3 != 0}
        )
        for i in range(10)
    )
    wanted = index % len(nodes)
    criteria = (
        Locator(role="button", name=label, identifier=f"id-{wanted}"),
        Locator(name=label),
        Locator(name=label + " "),
        Locator(identifier=f"id-{wanted}", enabled=nodes[wanted].enabled),
        Locator(identifier=f"id-{wanted}", enabled=not nodes[wanted].enabled),
    )[index % 5]
    expected = tuple(node for node in nodes if criteria.matches(node))
    assert exact_matches(nodes, criteria) == expected
    oracle = ((nodes[wanted],), nodes, (), (nodes[wanted],), ())[index % 5]
    assert expected == oracle


def test_literal_text_and_state_match_without_casefold_or_unicode_loss() -> None:
    nodes = (
        UINode(ref="n1", role="text", name="Straße", text="می‌روم", provenance="dom"),
        UINode(ref="n2", role="text", name="STRASSE", text="ميروم", provenance="dom", visible=False),
    )
    assert exact_matches(nodes, Locator(text="می‌روم")) == nodes[:1]
    assert exact_matches(nodes, Locator(name="Straße")) == nodes[:1]
    assert exact_matches(nodes, Locator(visible=False)) == nodes[1:]


class Driver:
    async def open(self, request: object) -> object:
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(
            nodes=(
                UINode(ref="n1", role="text", name="Heading", text="Public fixture", provenance="dom"),
                UINode(ref="n2", role="textbox", name="Draft", sensitive=True, provenance="dom"),
            )
        )

    async def close(self, binding: object) -> None:
        pass


def test_read_observed_is_owner_and_revision_scoped_and_denies_editable() -> None:
    async def run() -> None:
        engine = InteractionEngine({"browser": Driver()})
        ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
        snapshot = await engine.observe("alice", ref)
        result = await engine.read_observed("alice", ref, snapshot.snapshot_id, Locator(name="Heading"))
        assert result.text == "Public fixture"
        with pytest.raises(ToolError, match="owner"):
            await engine.read_observed("bob", ref, snapshot.snapshot_id, Locator(name="Heading"))
        with pytest.raises(ToolError, match="sensitive"):
            await engine.read_observed("alice", ref, snapshot.snapshot_id, Locator(name="Draft"))
        await engine.observe("alice", ref)
        with pytest.raises(ToolError, match="snapshot"):
            await engine.read_observed("alice", ref, snapshot.snapshot_id, Locator(name="Heading"))
        await engine.shutdown()

    asyncio.run(run())

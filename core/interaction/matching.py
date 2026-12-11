"""Deterministic exact matching over bounded, already validated observations."""

from __future__ import annotations

from core.interaction.models import Locator, UINode


def exact_matches(nodes: tuple[UINode, ...], locator: Locator) -> tuple[UINode, ...]:
    # Compile criteria once per query; no case-folding or fuzzy auto-selection.
    # This is the Python reference path, not an execution or approval authority.
    criteria = tuple((name, value) for name, value in locator.model_dump().items() if value is not None)
    return tuple(node for node in nodes if all(getattr(node, key) == value for key, value in criteria))

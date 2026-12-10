"""Explicit experimental Rust interaction candidates, outside production dispatch.

The existing Python matcher and delta remain active in every ordinary mode.
Calling these functions is an explicit qualification experiment. Missing or
incompatible candidate capability is an error, never a hidden native fallback.
"""
from __future__ import annotations

import json
import struct
from collections.abc import Hashable, Sequence
from itertools import pairwise
from typing import Any

from core.interaction.delta import SnapshotDelta, _bounded_digest, _compatible, _identity
from core.interaction.models import Locator, Observation, UINode
from core.interaction.query import ObservationPage, _page_matches, _validate_query_budget
from core.native_acceleration import interaction_candidate_kernel

MATCH_FIELDS = ("role", "name", "identifier", "label", "text", "enabled", "visible", "ancestors", "frame")
MAX_PACKET = 16 * 1024 * 1024
MAX_NODES = 5000
MAX_QUERIES = 64


class _Packet:
    def __init__(self) -> None:
        self.data = bytearray()

    def number(self, value: int) -> None:
        if len(self.data) + 4 > MAX_PACKET:
            raise ValueError("Interaction candidate packet exceeds byte budget")
        self.data.extend(struct.pack("<I", value))

    def field(self, value: bytes) -> None:
        if len(self.data) + 4 + len(value) > MAX_PACKET:
            raise ValueError("Interaction candidate packet exceeds byte budget")
        self.number(len(value))
        self.data.extend(value)


def _encode(value: Any) -> bytes:
    # Preserve exact Unicode and distinguish booleans, strings, arrays and null.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


class _Tokens:
    """Packet-local exact equality IDs. No UI strings leave Python."""
    def __init__(self) -> None:
        self.values: dict[Hashable, bytes] = {}
        self.source_bytes = 0

    def token(self, value: Hashable) -> bytes:
        prior = self.values.get(value)
        if prior is not None:
            return prior
        size = len(_encode(value))
        if self.source_bytes + size > MAX_PACKET:
            raise ValueError("Interaction source exceeds candidate byte budget")
        self.source_bytes += size
        result = str(len(self.values) + 1).encode("ascii")
        self.values[value] = result
        return result


def _criteria(packet: _Packet, table: _Tokens, locator: Locator) -> None:
    criteria = [(i, getattr(locator, field)) for i, field in enumerate(MATCH_FIELDS)
                if getattr(locator, field) is not None]
    if not criteria:
        raise ValueError("Empty interaction locator")
    packet.number(len(criteria))
    for index, value in criteria:
        packet.number(index)
        packet.field(table.token(value))


def _node_fields(packet: _Packet, table: _Tokens, nodes: tuple[UINode, ...]) -> None:
    for node in nodes:
        for field in MATCH_FIELDS:
            packet.field(table.token(getattr(node, field)))


def match_packet(nodes: tuple[UINode, ...], locator: Locator) -> bytes:
    if len(nodes) > MAX_NODES:
        raise ValueError("Interaction candidate exceeds node budget")
    packet, table = _Packet(), _Tokens()
    packet.number(len(nodes))
    _criteria(packet, table, locator)
    _node_fields(packet, table, nodes)
    return bytes(packet.data)


def batch_match_packet(nodes: tuple[UINode, ...], locators: Sequence[Locator]) -> bytes:
    if len(nodes) > MAX_NODES or len(locators) > MAX_QUERIES:
        raise ValueError("Interaction candidate exceeds node or query budget")
    packet, table = _Packet(), _Tokens()
    packet.number(len(nodes))
    packet.number(len(locators))
    for locator in locators:
        _criteria(packet, table, locator)
    _node_fields(packet, table, nodes)
    return bytes(packet.data)


def _matched_nodes(nodes: tuple[UINode, ...], raw: object) -> tuple[UINode, ...]:
    if not isinstance(raw, list) or len(raw) > len(nodes) or any(type(i) is not int or not 0 <= i < len(nodes) for i in raw):
        raise ValueError("Invalid native match indices")
    if any(left >= right for left, right in pairwise(raw)):
        raise ValueError("Native match order or uniqueness is invalid")
    return tuple(nodes[i] for i in raw)


def experimental_batch_matches(nodes: tuple[UINode, ...], locators: Sequence[Locator]) -> tuple[tuple[UINode, ...], ...]:
    raw = interaction_candidate_kernel("interaction_batch_indices_v1")(batch_match_packet(nodes, locators))
    if not isinstance(raw, list) or len(raw) != len(locators):
        raise ValueError("Invalid native batch match count")
    return tuple(_matched_nodes(nodes, indices) for indices in raw)


def experimental_exact_matches(nodes: tuple[UINode, ...], locator: Locator) -> tuple[UINode, ...]:
    raw = interaction_candidate_kernel("interaction_match_indices_v1")(match_packet(nodes, locator))
    return _matched_nodes(nodes, raw)


def reuse_packet(base: Observation, current: Observation) -> bytes:
    packet = _Packet()
    references, identities, contents = _Tokens(), _Tokens(), _Tokens()
    for observation in (base, current):
        if len(observation.nodes) > MAX_NODES:
            raise ValueError("Interaction candidate exceeds node budget")
        packet.number(len(observation.nodes))
        for node in observation.nodes:
            packet.field(references.token(node.ref))
            packet.field(identities.token(_identity(node)))
            packet.field(contents.token(node.model_dump_json(exclude={"ref"})))
    return bytes(packet.data)


def experimental_make_delta(base: Observation, current: Observation) -> SnapshotDelta | None:
    if not _compatible(base, current):
        return None
    base_digest, current_digest = _bounded_digest(base), _bounded_digest(current)
    if base_digest is None or current_digest is None:
        return None
    indices = interaction_candidate_kernel("interaction_reuse_indices_v1")(reuse_packet(base, current))
    if not isinstance(indices, list) or len(indices) != len(current.nodes):
        raise ValueError("Invalid native reuse result length")
    used: set[int] = set()
    reuse: dict[str, str] = {}
    upserts: list[UINode] = []
    for node, index in zip(current.nodes, indices, strict=True):
        if index is None:
            upserts.append(node)
            continue
        if type(index) is not int or not 0 <= index < len(base.nodes) or index in used:
            raise ValueError("Invalid or repeated native reuse index")
        previous = base.nodes[index]
        if previous.model_copy(update={"ref": node.ref}) != node:
            raise ValueError("Native reuse content differs")
        used.add(index)
        reuse[node.ref] = previous.ref
    delta = SnapshotDelta(
        surface=current.surface, base_snapshot_id=base.snapshot_id, base_revision=base.revision,
        base_sha256=base_digest[1], snapshot_id=current.snapshot_id, revision=current.revision,
        target_sha256=current_digest[1], order=tuple(node.ref for node in current.nodes),
        reuse=reuse, upserts=tuple(upserts),
    )
    return delta if len(delta.model_dump_json().encode("utf-8")) < current_digest[0] else None


def experimental_page_observation(
    observation: Observation, locator: Locator | None = None,
    *, offset: int = 0, limit: int = 100, max_bytes: int = 262144,
) -> ObservationPage:
    """Qualification-only projection with identical Python page limits."""
    _validate_query_budget(offset, limit, max_bytes)
    matches = observation.nodes if locator is None else experimental_exact_matches(observation.nodes, locator)
    return _page_matches(observation, locator, matches, offset=offset, limit=limit, max_bytes=max_bytes)

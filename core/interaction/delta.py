"""Lossless bounded snapshot transport, never an identity or action authority."""
from __future__ import annotations

import hashlib
from collections import Counter
from typing import Annotated, Literal

from pydantic import Field

from core.errors import ToolError
from core.interaction.models import Contract, NodeRef, Observation, OpaqueId, SurfaceRef, UINode

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
_MAX_BYTES = 4_194_304


class SnapshotDelta(Contract):
    schema_version: Literal[1] = 1
    surface: SurfaceRef
    base_snapshot_id: OpaqueId
    base_revision: Annotated[int, Field(ge=1)]
    base_sha256: Digest
    snapshot_id: OpaqueId
    revision: Annotated[int, Field(ge=2)]
    target_sha256: Digest
    order: Annotated[tuple[NodeRef, ...], Field(max_length=5000)]
    # Keys are NEW refs, values are OLD refs; exact unchanged content only.
    reuse: Annotated[dict[NodeRef, NodeRef], Field(max_length=5000)]
    upserts: Annotated[tuple[UINode, ...], Field(max_length=5000)]
    truncated: Literal[False] = False


def _bytes(observation: Observation) -> bytes:
    return observation.model_dump_json().encode("utf-8")


def _bounded_digest(observation: Observation) -> tuple[int, str] | None:
    """Calculate the size and integrity digest from the same serialization."""
    payload = _bytes(observation)
    if len(payload) > _MAX_BYTES:
        return None
    return len(payload), hashlib.sha256(payload).hexdigest()


def _identity(node: UINode) -> tuple[str, str, str, tuple[str, ...], str, str, str]:
    # This is a compression hint, not persistent element identity. Duplicate
    # semantic identifiers never imply a unique target or an approval.
    if node.identifier:
        return node.provenance, node.frame, node.role, node.ancestors, "id", node.identifier, ""
    return node.provenance, node.frame, node.role, node.ancestors, "name", node.name, node.label


def _unique_refs(observation: Observation) -> bool:
    return len({node.ref for node in observation.nodes}) == len(observation.nodes)


def _compatible(base: Observation, current: Observation) -> bool:
    return (
        base.surface == current.surface and not base.truncated and not current.truncated
        and base.revision + 1 == current.revision and base.snapshot_id != current.snapshot_id
        and _unique_refs(base) and _unique_refs(current)
    )


def make_delta(base: Observation, current: Observation) -> SnapshotDelta | None:
    if not _compatible(base, current):
        return None
    base_digest, current_digest = _bounded_digest(base), _bounded_digest(current)
    if base_digest is None or current_digest is None:
        return None
    _, base_sha256 = base_digest
    current_size, target_sha256 = current_digest
    old_by_ref = {node.ref: node for node in base.nodes}
    old_counts = Counter(_identity(node) for node in base.nodes)
    new_counts = Counter(_identity(node) for node in current.nodes)
    stable = {_identity(node): node for node in base.nodes if old_counts[_identity(node)] == 1}
    used: set[str] = set()
    reuse: dict[str, str] = {}
    upserts: list[UINode] = []
    for node in current.nodes:
        key = _identity(node)
        previous = stable.get(key) if new_counts[key] == 1 else None
        if previous is None:
            previous = old_by_ref.get(node.ref)
        if previous is not None and previous.ref not in used and previous.model_copy(update={"ref": node.ref}) == node:
            reuse[node.ref] = previous.ref
            used.add(previous.ref)
        else:
            upserts.append(node)
    delta = SnapshotDelta(
        surface=current.surface, base_snapshot_id=base.snapshot_id, base_revision=base.revision, base_sha256=base_sha256,
        snapshot_id=current.snapshot_id, revision=current.revision, target_sha256=target_sha256,
        order=tuple(node.ref for node in current.nodes), reuse=reuse, upserts=tuple(upserts),
    )
    return delta if len(delta.model_dump_json().encode("utf-8")) < current_size else None


def apply_delta(base: Observation, delta: SnapshotDelta) -> Observation:
    if (
        base.truncated or not _unique_refs(base) or base.surface != delta.surface
        or base.snapshot_id != delta.base_snapshot_id or base.revision != delta.base_revision
        or base.revision + 1 != delta.revision or base.snapshot_id == delta.snapshot_id
    ):
        raise ToolError("interaction_delta_base", "Snapshot delta base is invalid or stale; request a full observation.")
    base_digest = _bounded_digest(base)
    if base_digest is None or base_digest[1] != delta.base_sha256:
        raise ToolError("interaction_delta_base", "Snapshot delta base is invalid or stale; request a full observation.")
    if len(delta.model_dump_json().encode("utf-8")) > _MAX_BYTES:
        raise ToolError("interaction_delta_budget", "Snapshot delta exceeds the byte limit.")
    old = {node.ref: node for node in base.nodes}
    upserts = {node.ref: node for node in delta.upserts}
    refs = set(delta.order)
    if (
        len(refs) != len(delta.order) or len(upserts) != len(delta.upserts)
        or set(delta.reuse).intersection(upserts) or set(delta.reuse).union(upserts) != refs
        or len(set(delta.reuse.values())) != len(delta.reuse)
        or not set(delta.reuse.values()).issubset(old)
    ):
        raise ToolError("interaction_delta_invalid", "Invalid delta references or ordering.")
    nodes = tuple(
        upserts[ref] if ref in upserts else old[delta.reuse[ref]].model_copy(update={"ref": ref})
        for ref in delta.order
    )
    result = Observation(
        surface=delta.surface, snapshot_id=delta.snapshot_id, revision=delta.revision,
        nodes=nodes, truncated=False,
    )
    result_digest = _bounded_digest(result)
    if result_digest is None or result_digest[1] != delta.target_sha256:
        raise ToolError("interaction_delta_invalid", "Snapshot reconstruction digest does not match.")
    return result

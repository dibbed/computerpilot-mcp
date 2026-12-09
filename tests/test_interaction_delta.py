"""Lossless snapshot deltas are transport-only and fail closed on stale bases."""
from __future__ import annotations

import uuid

import pytest

from core.errors import ToolError
from core.interaction import delta as delta_module
from core.interaction.delta import apply_delta, make_delta
from core.interaction.models import Observation, SurfaceRef, UINode


def _snap(ref: SurfaceRef, rev: int, nodes: tuple[UINode, ...], *, truncated: bool = False) -> Observation:
    return Observation(surface=ref, snapshot_id=uuid.uuid4().hex, revision=rev, nodes=nodes, truncated=truncated)


def _node(ref: str, i: int, **changes: object) -> UINode:
    return UINode.model_validate({"ref": ref, "identifier": f"control-{i}", "role": "button",
                                  "name": f"Control {i}", "provenance": "dom", **changes})


def test_lossless_delta_insert_move_delete_state_and_duplicate_identity() -> None:
    surface = SurfaceRef(surface_id=uuid.uuid4().hex, owner="alice", epoch=uuid.uuid4().hex, kind="browser")
    nodes = tuple(_node(f"n{i}", i) for i in range(1, 150))
    base = _snap(surface, 1, nodes)
    # Reordering changes all positional refs. State updates must not disappear.
    rotated = nodes[40:] + nodes[:40]
    updated = tuple(
        node.model_copy(update={"ref": f"n{i}", **({"enabled": False} if i == 3 else {})})
        for i, node in enumerate(rotated[1:], 1)
    )
    duplicate = updated[2].model_copy(update={"ref": "duplicate"})
    fresh = _snap(surface, 2, (*updated, _node("new", 999), duplicate))
    delta = make_delta(base, fresh)
    assert delta is not None
    assert apply_delta(base, delta) == fresh
    assert len(delta.model_dump_json().encode()) < 0.7 * len(fresh.model_dump_json().encode())
    with pytest.raises(ToolError, match="base"):
        apply_delta(base.model_copy(update={"snapshot_id": uuid.uuid4().hex}), delta)
    with pytest.raises(ToolError):
        apply_delta(base, delta.model_copy(update={"order": (*delta.order, delta.order[0])}))
    with pytest.raises(ToolError):
        apply_delta(base, delta.model_copy(update={"target_sha256": "0"*64}))
    assert make_delta(base, fresh.model_copy(update={"surface": surface.model_copy(update={"owner": "bob"})})) is None
    assert make_delta(base, fresh.model_copy(update={"truncated": True})) is None
    assert make_delta(base.model_copy(update={"truncated": True}), fresh) is None
    assert make_delta(base, fresh.model_copy(update={"revision": 3})) is None
    assert make_delta(base, fresh.model_copy(update={"nodes": (*fresh.nodes, fresh.nodes[0])})) is None

def test_repeated_control_ids_in_distinct_ancestors_reuse_exact_data() -> None:
    surface = SurfaceRef(surface_id=uuid.uuid4().hex, owner="alice", epoch=uuid.uuid4().hex, kind="browser")
    nodes = tuple(_node(f"n{i}", 0, ancestors=(f"group{i}",)) for i in range(1, 101))
    base = _snap(surface, 1, nodes)
    fresh = _snap(surface, 2, tuple(
        node.model_copy(update={"ref": f"n{i}"}) for i, node in enumerate(reversed(nodes), 1)
    ))
    delta = make_delta(base, fresh)
    assert delta is not None
    assert len(delta.reuse) == 100
    assert not delta.upserts
    assert apply_delta(base, delta) == fresh


def test_delta_serializes_each_snapshot_once(monkeypatch: pytest.MonkeyPatch) -> None:
    surface = SurfaceRef(surface_id=uuid.uuid4().hex, owner="alice", epoch=uuid.uuid4().hex, kind="browser")
    base = _snap(surface, 1, tuple(_node(f"n{i}", i) for i in range(100)))
    fresh = _snap(surface, 2, tuple(
        node.model_copy(update={"text": "changed"}) if i % 10 == 0 else node
        for i, node in enumerate(base.nodes)
    ))
    serialize = delta_module._bytes
    calls: list[str] = []

    def counted(observation: Observation) -> bytes:
        calls.append(observation.snapshot_id)
        return serialize(observation)

    monkeypatch.setattr(delta_module, "_bytes", counted)
    delta = make_delta(base, fresh)
    assert delta is not None
    assert calls == [base.snapshot_id, fresh.snapshot_id]
    calls.clear()
    assert apply_delta(base, delta) == fresh
    assert calls == [base.snapshot_id, fresh.snapshot_id]

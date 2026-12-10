"""Written for the final candidate qualification run; no activation in runtime."""
from __future__ import annotations

import os
import random

import pytest

from core.interaction.delta import apply_delta, make_delta
from core.interaction.matching import exact_matches
from core.interaction.models import Locator, Observation, SurfaceRef, UINode
from core.interaction.native_candidates import experimental_exact_matches, experimental_make_delta, match_packet
from core.native_acceleration import NativeBackendUnavailable, native_kernels

requires_rust = pytest.mark.skipif(
    os.getenv("CP_TEST_NATIVE_BACKEND") != "rust",
    reason="Explicit Rust candidate qualification requires the newly built wheel",
)


@requires_rust
@pytest.mark.parametrize("seed", range(40))
def test_experimental_matching_differential(seed: int) -> None:
    rng = random.Random(seed)
    names = ("می‌روم", "ميروم", "Straße", "STRASSE", "a\u0301", "á", "保存")
    nodes = tuple(UINode(ref=f"n{i}", role="button" if i % 2 else "text", provenance="dom",
                         name=rng.choice(names), identifier=f"id{i % 7}", ancestors=("parent",) if i % 3 else (),
                         enabled=bool(i % 2), visible=bool(i % 3), frame="nested" if i % 2 else "")
                  for i in range(100))
    locators = (Locator(name=rng.choice(names)), Locator(identifier="id2", enabled=True),
                Locator(role="text", ancestors=()), Locator(role="button", frame="nested"),
                Locator(visible=False), Locator(name="missing"))
    for locator in locators:
        assert experimental_exact_matches(nodes, locator) == exact_matches(nodes, locator)


@requires_rust
@pytest.mark.parametrize("seed", range(30))
def test_experimental_delta_matches_reference(seed: int) -> None:
    rng = random.Random(seed)
    surface = SurfaceRef(surface_id="1" * 32, owner="fixture", epoch="2" * 32, kind="browser")
    nodes = tuple(UINode(ref=f"n{i}", role="text", provenance="dom", identifier=f"id{i % 37}",
                         name=f"Fixture {i}", text="سلام" * 30, enabled=bool(i % 2))
                  for i in range(100))
    base = Observation(surface=surface, snapshot_id="3" * 32, revision=1, nodes=nodes, truncated=False)
    changed = [node.model_copy(update={"ref": f"new{i}" if i % 3 else node.ref,
                                       "text": "changed" if i % 9 == 0 else node.text})
               for i, node in enumerate(nodes) if i % 13]
    rng.shuffle(changed)
    changed.append(UINode(ref="added", role="button", provenance="dom", name="New"))
    current = Observation(surface=surface, snapshot_id="4" * 32, revision=2, nodes=tuple(changed), truncated=False)
    actual = experimental_make_delta(base, current)
    expected = make_delta(base, current)
    assert actual == expected
    if actual is not None:
        assert apply_delta(base, actual) == current


@requires_rust
def test_malformed_packets_fail_without_fallback() -> None:
    kernels = native_kernels()
    assert kernels is not None
    from core.native_acceleration import interaction_candidate_kernel

    native = interaction_candidate_kernel("interaction_match_indices_v1")
    packet = match_packet((UINode(ref="n1", role="text", name="a", provenance="dom"),), Locator(name="a"))
    assert native(packet) == [0]
    for index in range(len(packet)):
        with pytest.raises(ValueError):
            native(packet[:index])
    with pytest.raises(ValueError):
        native(packet + b"x")
    with pytest.raises(ValueError):
        interaction_candidate_kernel("interaction_reuse_indices_v1")(b"\xff" * 4)


def test_candidate_does_not_silently_run_python_when_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "python")
    with pytest.raises(NativeBackendUnavailable):
        experimental_exact_matches((), Locator(role="button"))


def test_packets_do_not_contain_ui_strings() -> None:
    from core.interaction.native_candidates import batch_match_packet, reuse_packet

    label = "private-content-not-for-native-buffer-می‌روم"
    node = UINode(ref="sensitive-ref", role="text", name=label, text=label, provenance="dom")
    loc = Locator(name=label)
    ref = SurfaceRef(surface_id="1" * 32, owner="fixture", epoch="2" * 32, kind="browser")
    base = Observation(surface=ref, snapshot_id="3" * 32, revision=1, nodes=(node,), truncated=False)
    current = base.model_copy(update={"snapshot_id": "4" * 32, "revision": 2})
    for packet in (match_packet((node,), loc), batch_match_packet((node,), (loc,)), reuse_packet(base, current)):
        assert label.encode() not in packet
        assert b"sensitive-ref" not in packet


@requires_rust
@pytest.mark.parametrize("seed", range(24))
def test_batch_index_and_page_projection(seed: int) -> None:
    from core.interaction.native_candidates import experimental_batch_matches, experimental_page_observation
    from core.interaction.query import page_observation

    rng = random.Random(seed)
    nodes = tuple(UINode(ref=f"n{i}", role="button" if i % 2 else "text", name=rng.choice(("می‌روم", "Straße", "保存")),
                         identifier=f"id{i % 5}", enabled=bool(i % 3), visible=bool(i % 4),
                         ancestors=("root",) if i % 3 else (), provenance="dom") for i in range(100))
    locators = (Locator(role="button"), Locator(identifier="id2"), Locator(name="Straße", enabled=False),
                Locator(visible=False), Locator(role="text", ancestors=()), Locator(name="unmatched"))
    assert experimental_batch_matches(nodes, locators) == tuple(exact_matches(nodes, loc) for loc in locators)
    surface = SurfaceRef(surface_id="1" * 32, owner="fixture", epoch="2" * 32, kind="browser")
    observed = Observation(surface=surface, snapshot_id="3" * 32, revision=1, nodes=nodes, truncated=bool(seed % 2))
    for locator in locators:
        assert experimental_page_observation(observed, locator, limit=7) == page_observation(observed, locator, limit=7)


@requires_rust
def test_delta_rejects_stale_truncated_or_duplicate_base() -> None:
    surface = SurfaceRef(surface_id="1" * 32, owner="fixture", epoch="2" * 32, kind="browser")
    node = UINode(ref="same", role="text", name="fixture", provenance="dom")
    base = Observation(surface=surface, snapshot_id="3" * 32, revision=1, nodes=(node,), truncated=False)
    current = base.model_copy(update={"snapshot_id": "4" * 32, "revision": 2})
    for invalid in (base.model_copy(update={"truncated": True}), base.model_copy(update={"revision": 0}),
                    base.model_copy(update={"nodes": (node, node)})):
        assert experimental_make_delta(invalid, current) is None

"""Offline interaction candidate qualification. Never enables a production fast path."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from functools import partial
from pathlib import Path
from typing import Any

from core.interaction.delta import apply_delta, make_delta
from core.interaction.geometry import (
    Rect,
    Transform,
    clip_rectangles,
    experimental_clip_rectangles,
    experimental_transform_rectangles,
    transform_rectangles,
)
from core.interaction.matching import exact_matches
from core.interaction.models import Locator, Observation, SurfaceRef, UINode
from core.interaction.native_candidates import (
    batch_match_packet,
    experimental_batch_matches,
    experimental_exact_matches,
    experimental_make_delta,
    experimental_page_observation,
    match_packet,
    reuse_packet,
)
from core.interaction.native_image_candidate import experimental_redaction_mask, redaction_mask
from core.interaction.query import page_observation
from core.native_acceleration import interaction_candidate_kernel, interaction_candidate_status
from scripts.interaction_acceptance import fingerprint
from scripts.interaction_profile import measure_operation, paired, synthetic_nodes


def wheel_identity() -> dict[str, str]:
    from importlib.metadata import version

    from core.native_acceleration import native_kernels

    native_kernels()
    binaries = []
    for name, module in tuple(sys.modules.items()):
        if name != "computerpilot_native" and not name.startswith("computerpilot_native."):
            continue
        location = getattr(module, "__file__", None)
        if isinstance(location, str) and Path(location).suffix in {".pyd", ".so"}:
            binaries.append(Path(location))
    if len(binaries) != 1:
        raise RuntimeError("Cannot establish exact loaded native binary identity")
    binary = binaries[0]
    return {"package_version": version("computerpilot-native"), "binary_name": binary.name,
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest()}


def _match(nodes: tuple[UINode, ...], locator: Locator, *, native: bool) -> list[str]:
    return [node.ref for node in (experimental_exact_matches if native else exact_matches)(nodes, locator)]


def _batch(nodes: tuple[UINode, ...], locators: tuple[Locator, ...], *, native: bool) -> list[list[str]]:
    groups = experimental_batch_matches(nodes, locators) if native else tuple(exact_matches(nodes, loc) for loc in locators)
    return [[node.ref for node in group] for group in groups]


def _page(observation: Observation, locator: Locator, *, native: bool) -> dict[str, Any]:
    return (experimental_page_observation if native else page_observation)(observation, locator).model_dump(mode="json")


def _delta(base: Observation, current: Observation, *, native: bool) -> dict[str, Any] | None:
    result = (experimental_make_delta if native else make_delta)(base, current)
    if result is not None and apply_delta(base, result) != current:
        raise AssertionError("Delta reconstruction differs from exact current snapshot")
    return result.model_dump(mode="json") if result is not None else None


def _mask(width: int, height: int, rectangles: tuple[Rect, ...], *, native: bool) -> str:
    result = (experimental_redaction_mask if native else redaction_mask)(width, height, rectangles)
    return hashlib.sha256(result).hexdigest()


def _ffi_cost(name: str, pack: Any, repetitions: int) -> dict[str, Any]:
    packet, encoding = measure_operation(pack, repetitions)
    kernel = interaction_candidate_kernel(name)
    _, call = measure_operation(partial(kernel, packet), repetitions)
    return {"packet_bytes": len(packet), "python_packet_conversion": encoding, "ffi_and_native_result": call}


def profiles(repetitions: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    surface = SurfaceRef(surface_id="1" * 32, owner="profile", epoch="2" * 32, kind="browser")
    for size in (100, 1000, 5000):
        nodes = synthetic_nodes(size)
        base = Observation(surface=surface, snapshot_id="3" * 32, revision=1, nodes=nodes, truncated=False)
        current = Observation(
            surface=surface, snapshot_id="4" * 32, revision=2, truncated=False,
            nodes=tuple(node.model_copy(update={"text": "changed"}) if i % 10 == 0 else node
                        for i, node in enumerate(nodes)),
        )
        locator = Locator(identifier=nodes[-1].identifier)
        locators = (Locator(role="button"), Locator(visible=True), Locator(name="missing"),
                    *(Locator(identifier=nodes[i].identifier) for i in range(0, size, max(1, size // 20))))
        rows.append({"kind": "exact_locator", "nodes": size,
                     **paired(partial(_match, nodes, locator, native=False), partial(_match, nodes, locator, native=True), repetitions),
                     "conversion": _ffi_cost("interaction_match_indices_v1", partial(match_packet, nodes, locator), repetitions)})
        rows.append({"kind": "batch_index", "nodes": size, "queries": len(locators),
                     **paired(partial(_batch, nodes, locators, native=False), partial(_batch, nodes, locators, native=True), repetitions),
                     "conversion": _ffi_cost("interaction_batch_indices_v1", partial(batch_match_packet, nodes, locators), repetitions)})
        rows.append({"kind": "query_page", "nodes": size,
                     **paired(partial(_page, base, Locator(role="button"), native=False),
                              partial(_page, base, Locator(role="button"), native=True), repetitions)})
        rows.append({"kind": "snapshot_delta_roundtrip", "nodes": size,
                     **paired(partial(_delta, base, current, native=False), partial(_delta, base, current, native=True), repetitions),
                     "conversion": _ffi_cost("interaction_reuse_indices_v1", partial(reuse_packet, base, current), repetitions)})

        clip_rows: tuple[tuple[Rect, Rect], ...] = tuple(
            ((i - 2500, -i, i - 2480, 50), (-1920, -1080, 3840, 2160)) for i in range(size)
        )
        transforms: tuple[Transform, ...] = tuple(
            (*rect, -1920, -1080, 5, 4, 3, 2) for rect, _ in clip_rows
        )
        rows.append({"kind": "geometry_intersections", "rectangles": size,
                     **paired(partial(clip_rectangles, clip_rows), partial(experimental_clip_rectangles, clip_rows), repetitions)})
        rows.append({"kind": "geometry_transform", "rectangles": size,
                     **paired(partial(transform_rectangles, transforms),
                              partial(experimental_transform_rectangles, transforms), repetitions)})
        masks = tuple((i % 800, i % 600, i % 800 + 40, i % 600 + 40) for i in range(size))
        rows.append({"kind": "redaction_mask", "pixels": 1024 * 768, "rectangles": size,
                     **paired(partial(_mask, 1024, 768, masks, native=False),
                              partial(_mask, 1024, 768, masks, native=True), repetitions)})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, choices=range(30, 101), default=30)
    args = parser.parse_args()
    os.environ["MCP_NATIVE_BACKEND"] = "rust"
    before = fingerprint()
    if not before["clean"] or args.output.exists():
        raise RuntimeError("Candidate evidence requires immutable clean source and fresh output")
    from scripts.interaction_benchmark import Resources

    wheel = wheel_identity()
    with Resources() as resources:
        rows = profiles(args.repetitions)
    if fingerprint() != before or wheel_identity() != wheel:
        raise RuntimeError("Candidate source or loaded wheel changed during measurement")
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump({"schema_version": 2, "source": before, "wheel": wheel,
                   "scope": "synthetic_microbenchmark_only", "conversion_and_validation_included": True,
                   "repetitions": args.repetitions, "production_activation": False,
                   "backend": interaction_candidate_status(), "aggregate_resources": resources.report(),
                   "results": rows, "limitations": [
                       "Aggregate RSS is not a per-candidate improvement measure.",
                       "Mask benchmark includes an equal SHA256 cost; image decoding remains Pillow.",
                       "Real workload and safety gates are required separately; no synthetic activation decision.",
                   ]}, handle, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

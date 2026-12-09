"""Reproducible, synthetic N00 profiling. No private UI, networking or runtime state.

Microbenchmarks are hotspot evidence, not release acceptance. Run against an
explicit developer environment; an optional verified native wheel can be on
PYTHONPATH. A missing native wheel is recorded as unavailable, never as pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil

from core.extensions.transport import scan_json_depth
from core.interaction.models import Locator, UINode
from core.native_acceleration import NativeBackendUnavailable, native_backend_status, native_kernels
from tools.filesystem.service import _changed_bytes

ROOT = Path(__file__).resolve().parents[1]


def percentile(samples: list[int], fraction: float) -> int:
    return sorted(samples)[max(0, math.ceil(len(samples) * fraction) - 1)]


def timed(call: Callable[[], Any]) -> tuple[Any, dict[str, int]]:
    cpu = time.process_time_ns()
    wall = time.perf_counter_ns()
    result = call()
    return result, {"wall_ns": time.perf_counter_ns() - wall, "cpu_ns": time.process_time_ns() - cpu}


def summarize(samples: list[dict[str, int]]) -> dict[str, Any]:
    wall = [sample["wall_ns"] for sample in samples]
    cpu = [sample["cpu_ns"] for sample in samples]
    return {
        "n": len(wall),
        "p50_wall_ns": statistics.median(wall),
        "p95_wall_ns": percentile(wall, 0.95),
        "p50_cpu_ns": statistics.median(cpu),
        "wall_stdev_ns": statistics.pstdev(wall),
        "samples": samples,
    }


def paired(reference: Callable[[], Any], candidate: Callable[[], Any], repetitions: int) -> dict[str, Any]:
    expected = reference()
    if candidate() != expected:
        raise AssertionError("Candidate output differs from Python reference")
    # Warm both paths; alternate order to reduce systematic time/order bias.
    for _ in range(3):
        reference()
        candidate()
    paths = {"reference": reference, "candidate": candidate}
    samples: dict[str, list[dict[str, int]]] = {"reference": [], "candidate": []}
    for index in range(repetitions):
        for name in ("reference", "candidate") if index % 2 == 0 else ("candidate", "reference"):
            result, timing = timed(paths[name])
            if result != expected:
                raise AssertionError("Non-deterministic or different output")
            samples[name].append(timing)
    return {
        "parity": True,
        "output_sha256": hashlib.sha256(json.dumps(expected, ensure_ascii=False).encode("utf-8")).hexdigest(),
        **{name: summarize(group) for name, group in samples.items()},
    }


def synthetic_nodes(size: int) -> tuple[UINode, ...]:
    return tuple(
        UINode(ref=f"n{i}", role="button" if i % 2 else "text", name=f"کنترل‌ {i} Straße", identifier=f"id{i}", provenance="dom")
        for i in range(size)
    )


def locator_profiles(repetitions: int) -> list[dict[str, Any]]:
    output = []
    for size in (100, 1000, 5000):
        nodes = synthetic_nodes(size)
        locator = Locator(role=nodes[-1].role, identifier=nodes[-1].identifier)
        criteria = tuple((name, value) for name, value in locator.model_dump().items() if value is not None)

        def reference(nodes: tuple[UINode, ...] = nodes, locator: Locator = locator) -> list[str]:
            return [node.ref for node in nodes if locator.matches(node)]

        def candidate(nodes: tuple[UINode, ...] = nodes, criteria: tuple[tuple[str, Any], ...] = criteria) -> list[str]:
            return [node.ref for node in nodes if all(getattr(node, key) == value for key, value in criteria)]

        output.append(
            {
                "workload": "exact_locator",
                "nodes": size,
                "candidate_kind": "python_batch_criteria",
                **paired(reference, candidate, repetitions),
            }
        )
    return output


def native_profiles(repetitions: int) -> dict[str, Any]:
    original = os.environ.get("MCP_NATIVE_BACKEND")
    try:
        os.environ["MCP_NATIVE_BACKEND"] = "rust"
        try:
            kernels = native_kernels()
        except NativeBackendUnavailable:
            return {"status": "unavailable", "backend": native_backend_status(), "workloads": []}
        if kernels is None:
            raise RuntimeError("Strict Rust unexpectedly selected Python")
        before = b"a" * 262144
        after = before[:131072] + b"b" + before[131073:]
        payload = json.dumps([{"name": f"کنترل‌ {i}", "nested": [1, {"ok": True}]} for i in range(1000)], ensure_ascii=False).encode("utf-8")
        return {
            "status": "measured",
            "backend": native_backend_status(),
            "workloads": [
                {
                    "workload": "legacy_changed_bytes",
                    "input_bytes": len(before) + len(after),
                    **paired(lambda: _changed_bytes(before, after), lambda: kernels.changed_bytes(before, after), repetitions),
                },
                {
                    "workload": "legacy_json_depth",
                    "input_bytes": len(payload),
                    **paired(
                        lambda: scan_json_depth(payload.decode("utf-8")), lambda: kernels.scan_json_depth_utf8(payload, 32), repetitions
                    ),
                },
            ],
        }
    finally:
        if original is None:
            os.environ.pop("MCP_NATIVE_BACKEND", None)
        else:
            os.environ["MCP_NATIVE_BACKEND"] = original


def source_identity() -> dict[str, Any]:
    # The source tree is not necessarily a clean release candidate. Hash the
    # actual measured sources and preserve this distinction.
    paths = (
        "core/interaction/models.py",
        "core/interaction/engine.py",
        "core/native_acceleration.py",
        "core/extensions/transport.py",
        "tools/filesystem/service.py",
        "native/src/lib.rs",
        "scripts/interaction_profile.py",
    )
    return {
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=10).strip(),
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, timeout=10).strip()),
        "files_sha256": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in paths},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, choices=range(30, 101), default=30)
    args = parser.parse_args()
    process = psutil.Process()
    initial_rss = process.memory_info().rss
    report = {
        "schema_version": 1,
        "scope": "synthetic_microbenchmark_only",
        "source": source_identity(),
        "python": sys.version.split()[0],
        "logical_cpus": psutil.cpu_count(),
        "method": "paired_alternating_order_three_warmups",
        "repetitions": args.repetitions,
        "native_gates": {
            "min_improvement_percent": 10,
            "max_cpu_rss_option_p95_regression_percent": 5,
            "max_legacy_primitive_regression_percent": 10,
        },
        "locator": locator_profiles(args.repetitions),
        "existing_native": native_profiles(args.repetitions),
        "harness_rss_before": initial_rss,
        "harness_rss_after": process.memory_info().rss,
        "not_measured": [
            "real_task_latency",
            "process_tree_peak_rss",
            "COM_round_trips",
            "browser_wait",
            "event_loop_lag",
            "vision_pipeline",
            "new_rust_interaction_kernel",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(json.dumps({"output": str(args.output), "native": report["existing_native"]["status"], "source": report["source"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Offline structural validation of continuous soak evidence, not release approval."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from itertools import pairwise
from pathlib import Path
from typing import Any

from scripts.interaction_continuous_soak import HEARTBEAT_SECONDS, MAX_CYCLES, SPLIT_RESOURCE_KEYS, resource_summary

MAX_EVIDENCE_BYTES = 64 * 1024 * 1024


def number(value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid resource or elapsed measurement")
    return float(value)


def validate(rows: list[dict[str, Any]], *, source_sha: str, backend: str, hours: int) -> dict[str, Any]:
    if len(rows) < 3 or rows[0].get("kind") != "start" or rows[-1].get("kind") != "complete":
        raise ValueError("No complete uninterrupted soak evidence")
    start, end = rows[0], rows[-1]
    if any(row.get("kind") not in {"heartbeat", "cycle"} for row in rows[1:-1]):
        raise ValueError("Unexpected or interrupted evidence")
    schema = start.get("resource_schema", 1)
    if type(schema) is not int or schema not in (1, 2) or end.get("resource_schema", 1) != schema:
        raise ValueError("Resource evidence schema mismatch")
    source = start.get("source")
    if (not isinstance(source, dict) or source.get("head") != source_sha or source.get("clean") is not True
            or source != end.get("source") or start.get("duration_hours") != hours or hours not in (1, 24, 72)):
        raise ValueError("Wrong or changed clean source or duration")
    selected = {"mode": backend, "state": "active" if backend == "rust" else "disabled", "selected": backend}
    if backend not in ("python", "rust") or end.get("backend") != selected:
        raise ValueError("Backend selection was not established")
    duration = number(end.get("duration_seconds"))
    if duration < hours * 3600 or end.get("cleanup") is not True or end.get("new_child_generations") != 0:
        raise ValueError("Duration or owned cleanup is incomplete")
    cycles = [row for row in rows[1:-1] if row["kind"] == "cycle"]
    beats = [row for row in rows[1:-1] if row["kind"] == "heartbeat"]
    if (len(cycles) != MAX_CYCLES or end.get("cycles") != MAX_CYCLES
            or end.get("verified_actions") != 4 * MAX_CYCLES
            or [row.get("index") for row in cycles] != list(range(MAX_CYCLES))
            or any(row.get("verified_actions") != 4 for row in cycles)):
        raise ValueError("Independently verified workload cycles are incomplete")
    if not beats:
        raise ValueError("No continuity samples")
    elapsed = [number(row.get("elapsed_seconds")) for row in beats]
    gaps = [elapsed[0], *(b - a for a, b in pairwise(elapsed)), duration - elapsed[-1]]
    if any(gap < 0 or gap > 3 * HEARTBEAT_SECONDS for gap in gaps):
        raise ValueError("Heartbeat discontinuity")
    first_wall = number(beats[0].get("wall_time"))
    for row in rows[1:-1]:
        t = number(row.get("elapsed_seconds"))
        if t > duration or abs((number(row.get("wall_time")) - first_wall) - (t - elapsed[0])) > 5:
            raise ValueError("Wall/monotonic duration mismatch")
        keys: tuple[str, ...] = ("tree_rss_bytes", "children", "threads", "tree_handles", "tree_cpu_seconds")
        if schema == 2:
            keys += SPLIT_RESOURCE_KEYS
        for key in keys:
            number(row.get(key))
    if abs((number(end.get("wall_time")) - first_wall) - (duration - elapsed[0])) > 30:
        raise ValueError("Completion wall time differs from continuous duration")
    trend = resource_summary(cycles, beats)
    if schema == 2 and trend.get("split_metrics") is not True:
        raise ValueError("Required root and child resource evidence missing")
    if trend != end.get("resources"):
        raise ValueError("Resource summary differs from recorded samples")
    return {"scope": "structural_continuity_and_recorded_resource_evidence_only",
            "source": source, "backend": backend, "duration_seconds": duration, "cycles": len(cycles),
            "verified_actions": 4 * len(cycles), "max_heartbeat_gap_seconds": max(gaps),
            "resources": trend, "independent_review_required": False, "release_approved": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--backend", choices=("python", "rust"), required=True)
    parser.add_argument("--duration-hours", choices=(1, 24, 72), type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.events.open("rb") as stream:
        raw = stream.read(MAX_EVIDENCE_BYTES + 1)
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError("Evidence exceeds inspection budget")
    rows = [json.loads(line) for line in raw.splitlines()]
    result = validate(rows, source_sha=args.source_sha, backend=args.backend, hours=args.duration_hours)
    result["events_sha256"] = hashlib.sha256(raw).hexdigest()
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    print(json.dumps({key: result[key] for key in ("duration_seconds", "cycles", "verified_actions", "max_heartbeat_gap_seconds")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

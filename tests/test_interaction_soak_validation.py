from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from scripts.interaction_continuous_soak import MAX_CYCLES, resource_summary
from scripts.interaction_soak_evidence import validate


def rows() -> list[dict[str, Any]]:
    source = {"head": "a" * 40, "clean": True, "source_sha256": "b" * 64}
    samples = {"tree_rss_bytes": 1000, "children": 0, "threads": 2, "tree_handles": 20, "tree_cpu_seconds": 0.0}
    beats: list[dict[str, Any]] = [{"kind": "heartbeat", "elapsed_seconds": float(t), "wall_time": 10000.0 + t, **samples}
             for t in range(0, 3601, 10)]
    cycles: list[dict[str, Any]] = [{"kind": "cycle", "index": i, "verified_actions": 4, "elapsed_seconds": 18.0 * i + 1,
               "wall_time": 10001.0 + 18 * i, **samples} for i in range(MAX_CYCLES)]
    return [{"kind": "start", "source": source, "duration_hours": 1, "wall_time": 9999.0},
            *sorted(beats + cycles, key=lambda row: row["elapsed_seconds"]),
            {"kind": "complete", "source": source, "duration_seconds": 3600.0, "cycles": MAX_CYCLES,
             "verified_actions": 4 * MAX_CYCLES, "cleanup": True, "new_child_generations": 0,
             "backend": {"mode": "rust", "state": "active", "selected": "rust"}, "wall_time": 13601.0,
             "resources": resource_summary(cycles, beats)}]


def test_soak_evidence_validation_does_not_authorize_release() -> None:
    report = validate(rows(), source_sha="a" * 40, backend="rust", hours=1)
    assert report["verified_actions"] == 800
    assert report["max_heartbeat_gap_seconds"] == 10
    assert report["release_approved"] is False
    assert report["independent_review_required"] is True


@pytest.mark.parametrize("defect", ["incomplete", "heartbeat", "wrong_source", "missing_cycle", "cleanup", "summary", "wrong_backend"])
def test_soak_evidence_rejects_incomplete_or_inconsistent_logs(defect: str) -> None:
    values = deepcopy(rows())
    if defect == "incomplete":
        values.append({"kind": "incomplete"})
    elif defect == "heartbeat":
        values = [row for row in values if row["kind"] != "heartbeat" or not 100 <= row["elapsed_seconds"] <= 150]
    elif defect == "wrong_source":
        values[-1]["source"] = {"head": "c" * 40}
    elif defect == "missing_cycle":
        values = [row for row in values if row.get("index") != 10]
    elif defect == "cleanup":
        values[-1]["new_child_generations"] = 1
    elif defect == "summary":
        values[-1]["resources"]["post_cycle_samples"] = 0
    else:
        values[-1]["backend"]["selected"] = "python"
    with pytest.raises(ValueError):
        validate(values, source_sha="a" * 40, backend="rust", hours=1)

def test_new_resource_schema_requires_every_split_sample() -> None:
    values = rows()
    values[0]["resource_schema"] = values[-1]["resource_schema"] = 2
    with pytest.raises(ValueError):
        validate(values, source_sha="a" * 40, backend="rust", hours=1)
    for row in values[1:-1]:
        row.update(root_rss_bytes=500, root_handles=10, root_cpu_seconds=0.0)
    cycles = [row for row in values if row["kind"] == "cycle"]
    beats = [row for row in values if row["kind"] == "heartbeat"]
    values[-1]["resources"] = resource_summary(cycles, beats)
    result = validate(values, source_sha="a" * 40, backend="rust", hours=1)
    assert result["resources"]["split_metrics"] is True
    values[1]["root_handles"] = 21
    with pytest.raises(ValueError):
        validate(values, source_sha="a" * 40, backend="rust", hours=1)

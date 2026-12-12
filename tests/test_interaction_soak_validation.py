from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from scripts.interaction_continuous_soak import MAX_CYCLES, desktop_cycle, resource_summary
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
    assert report["independent_review_required"] is False


@pytest.mark.parametrize("defect", [
    "incomplete", "desktop_failure", "heartbeat", "wrong_source", "missing_cycle", "cleanup", "summary", "wrong_backend",
])
def test_soak_evidence_rejects_incomplete_or_inconsistent_logs(defect: str) -> None:
    values = deepcopy(rows())
    if defect == "incomplete":
        values.append({"kind": "incomplete"})
    elif defect == "desktop_failure":
        values.insert(2, {"kind": "desktop_failure"})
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

@pytest.mark.parametrize("failed_verb", ["fill", "click"])
def test_failed_desktop_soak_keeps_receipt_and_does_not_repeat(tmp_path: Path, failed_verb: str) -> None:
    from core.errors import ToolError
    from core.interaction.actions import ActionReceipt, ActionRequest
    from core.interaction.models import SurfaceRef, TargetRef
    from tools.desktop import interaction_worker
    from tools.desktop.interaction_adapter import DesktopBinding

    ref = SurfaceRef(surface_id="a"*32, owner="benchmark", epoch="b"*32, kind="desktop")
    target = TargetRef(target_id="c"*32, surface=ref, snapshot_id="d"*32, revision=1, node_ref="n1")
    binding = Mock(spec=DesktopBinding)
    binding.owned = Mock()
    binding.owned.poll.return_value = 0
    effect = tmp_path / "effect-000.txt"
    seen: list[str] = []

    async def act(owner: str, request: ActionRequest) -> ActionReceipt:
        seen.append(request.verb)
        failed = request.verb == failed_verb
        if failed:
            # Exercise the actual diagnostic wrapper with a bounded worker code.
            with pytest.raises(ToolError):
                interaction_worker.call_worker(Mock(), timeout_sec=15)
            if request.verb == "click":
                effect.write_text("synthetic", encoding="utf-8")
        return ActionReceipt(request_id=request.request_id, surface=ref, digest="e"*64,
                             outcome="uncertain" if failed else "verified",
                             evidence="effect_not_verified" if failed else "expected_transition_observed",
                             elapsed_ms=42, route="semantic.desktop")

    engine = SimpleNamespace(_surfaces={ref.surface_id: SimpleNamespace(binding=binding)},
        open=AsyncMock(return_value=ref), observe=AsyncMock(return_value=SimpleNamespace(truncated=False, snapshot_id=target.snapshot_id)),
        find=AsyncMock(return_value=target), approve=AsyncMock(), act=AsyncMock(side_effect=act), close=AsyncMock())
    with patch.object(interaction_worker, "call_worker",
                      side_effect=ToolError("interaction_uia_worker_timeout", "private text")):
        with pytest.raises(RuntimeError, match="Desktop effect was not verified; no retry"):
            # Launch is mocked: use the same Windows path syntax on every host.
            # tmp_path is only for the real, platform-local evidence files.
            asyncio.run(desktop_cycle(engine, Path("C:/cp-soak-fixture/fixture.exe"), effect, "synthetic"))
    assert seen == (["fill"] if failed_verb == "fill" else ["fill", "click"])
    engine.close.assert_awaited_once_with("benchmark", ref)
    rows = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "desktop_failure" and row["verb"] == failed_verb
    assert row["outcome"] == "uncertain" and row["evidence"] == "effect_not_verified"
    assert row["worker_error"] == "interaction_uia_worker_timeout"
    assert row["elapsed_ms"] == 42 and row["retry_allowed"] is False
    assert row["effect_matches"] is (failed_verb == "click")
    assert "private text" not in str(row) and "synthetic" not in str(row)

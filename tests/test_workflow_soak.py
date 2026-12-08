from __future__ import annotations

import os
from pathlib import Path

import pytest

from scripts.workflow_soak import run_soak


def test_soak_refuses_existing_state_without_modifying_it(tmp_path: Path) -> None:
    marker = tmp_path / "workflows.sqlite3"
    marker.write_bytes(b"existing state")
    with pytest.raises(ValueError, match="empty"):
        run_soak(tmp_path, workflows=12, failures=2, uncertain=2, restarts=1, durable_jobs=0)
    assert marker.read_bytes() == b"existing state"


def test_workflow_soak_smoke_covers_restarts_reconciliation_retention_and_leaks(tmp_path: Path) -> None:
    result = run_soak(
        tmp_path,
        workflows=12,
        failures=2,
        uncertain=2,
        restarts=1,
        durable_jobs=4,
    )

    assert result["ok"] is True
    assert result["workflows_requested"] == 12
    assert result["completed"] == 10
    assert result["failed"] == 2
    assert result["uncertain_reconciled"] == 2
    assert result["process_restarts"] == 1
    assert len(result["mcp_restart_checks"]) == 1
    restart = result["mcp_restart_checks"][0]
    assert restart["health_status"] == "healthy"
    assert restart["workflow_total"] == 12
    assert restart["unique_tool_names"] is True
    assert isinstance(restart["tool_count"], int) and restart["tool_count"] > 0
    if os.name == "nt":
        assert restart["tool_count"] == 157
    assert result["leaked_leases"] == 0
    assert result["orphan_operations"] == 0
    assert result["orphan_events"] == 0
    assert result["workflow_main_db_bytes_before_cleanup"] > 0
    assert result["workflow_wal_bytes_before_cleanup"] >= 0
    assert result["workflow_shm_bytes_before_cleanup"] >= 0
    assert result["workflow_main_db_bytes_after_cleanup"] > 0
    assert result["workflow_wal_bytes_after_cleanup"] >= 0
    assert result["workflow_wal_bytes_delta"] <= result["workflow_wal_bytes_after_cleanup"]
    assert result["durable_jobs"] == {"submitted": 4, "succeeded": 4, "active": 0}
    assert result["rss_growth_mb"] >= 0


def test_repeated_soak_cycles_preserve_authority(tmp_path: Path) -> None:
    from scripts.workflow_soak import _run_soak_cycle

    first = run_soak(
        tmp_path, workflows=12, failures=2, uncertain=2, restarts=1, durable_jobs=2,
    )
    second = _run_soak_cycle(
        tmp_path, workflows=12, failures=2, uncertain=2, restarts=1, durable_jobs=2, cycle=1,
    )
    expected = first["workflow_total_after_cleanup"] + 12
    assert second["workflow_total_before_cleanup"] == expected
    assert second["reopen_counts"] == [expected]
    assert second["mcp_restart_checks"][0]["workflow_total"] == expected
    assert second["durable_jobs"] == {"submitted": 2, "succeeded": 2, "active": 0}

def test_repeated_soak_can_explicitly_close_only_synthetic_failures(tmp_path: Path) -> None:
    from core.workflow_models import WorkflowState
    from core.workflows import StepDefinition, WorkflowDefinition, WorkflowStore
    from scripts.workflow_soak import _run_soak_cycle

    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    protected = store.create(
        WorkflowDefinition("operator-failure", (StepDefinition("check", "check_file", {"path": "unused"}),)),
        initial_state=WorkflowState.FAILED,
    )
    result = _run_soak_cycle(
        tmp_path, workflows=12, failures=2, uncertain=2, restarts=1, durable_jobs=0,
        cycle=0, close_failed_fixtures=True,
    )
    assert result["failed"] == result["failed_fixtures_closed"] == 2
    assert WorkflowStore(store.path).get(protected["workflow_id"])["state"] == "failed"

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.duration_soak import SCHEMA, Progress, read_progress, verify_resume_state

SOURCE = "a" * 40


def journal(path: Path, *records: dict[str, object]) -> Path:
    initial = {"event": "duration_started", "schema_version": SCHEMA, "authority_mode": "split", "source_commit": SOURCE,
               "duration_sec": 7200, "interval_sec": 60}
    path.write_text("".join(json.dumps(row) + "\n" for row in (initial, *records)), encoding="utf-8")
    return path


def test_resume_counts_only_completed_session_time(tmp_path: Path) -> None:
    path = journal(
        tmp_path / "report",
        {"event": "session_started", "session": 1, "cycles": 0, "elapsed_sec": 0},
        {"event": "cycle_started", "cycle": 1, "session": 1},
        {"event": "cycle_completed", "cycle": 1, "session": 1, "elapsed_sec": 3601, "peak_sampled_rss_growth_bytes": 100,
         "result": {"ok": True, "authority_mode": "split", "workflow_total_after_cleanup": 30,
                    "leaked_leases": 0, "orphan_events": 0, "orphan_operations": 0},
         "job_retention": {"remaining_terminal_rows": 8}},
        {"event": "milestone_completed", "seconds": 3600, "cycles": 1, "source_commit": SOURCE},
        {"event": "session_started", "session": 2, "cycles": 1, "elapsed_sec": 3601},
        {"event": "cycle_started", "cycle": 2, "session": 2},
        {"event": "cycle_completed", "cycle": 2, "session": 2, "elapsed_sec": 3700, "peak_sampled_rss_growth_bytes": 200,
         "result": {"ok": True, "authority_mode": "split", "workflow_total_after_cleanup": 50,
                    "leaked_leases": 0, "orphan_events": 0, "orphan_operations": 0},
         "job_retention": {"remaining_terminal_rows": 16}},
    )
    assert read_progress(path, SOURCE, 7200, 60) == Progress(2, 3700, 2, 200, frozenset({3600}), 50, 16)
    with pytest.raises(ValueError, match="match"):
        read_progress(path, "b" * 40, 7200, 60)


def test_partial_cycle_and_truncated_record_fail_closed(tmp_path: Path) -> None:
    path = journal(tmp_path / "report", {"event": "session_started", "session": 1, "cycles": 0, "elapsed_sec": 0},
                   {"event": "cycle_started", "cycle": 1, "session": 1})
    with pytest.raises(ValueError, match="interrupted"):
        read_progress(path, SOURCE, 7200, 60)
    with path.open("a") as out:
        out.write('{"event":')
    with pytest.raises(ValueError, match="Incomplete"):
        read_progress(path, SOURCE, 7200, 60)


def test_already_completed_run_is_not_replayed(tmp_path: Path) -> None:
    path = journal(tmp_path / "report", {"event": "duration_completed"})
    with pytest.raises(ValueError, match="already completed"):
        read_progress(path, SOURCE, 7200, 60)

def test_resume_requires_matching_persisted_state(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="missing"):
        verify_resume_state(tmp_path, Progress(cycles=1, workflow_rows=30, job_rows=8))
    (tmp_path / "unexpected.txt").write_text("do not replay", encoding="utf-8")
    with pytest.raises(ValueError, match="Unrecorded"):
        verify_resume_state(tmp_path, Progress())

def test_paused_session_is_resumable_but_cannot_start_another_cycle(tmp_path: Path) -> None:
    start = {"event": "session_started", "session": 1, "cycles": 0, "elapsed_sec": 0}
    cycle = {"event": "cycle_started", "cycle": 1, "session": 1}
    finish = {
        "event": "cycle_completed", "cycle": 1, "session": 1, "elapsed_sec": 30, "peak_sampled_rss_growth_bytes": 1,
        "result": {"ok": True, "authority_mode": "split", "workflow_total_after_cleanup": 30,
                   "leaked_leases": 0, "orphan_events": 0, "orphan_operations": 0},
        "job_retention": {"remaining_terminal_rows": 8},
    }
    pause = {"event": "session_paused", "session": 1, "cycles": 1, "elapsed_sec": 30}
    path = journal(tmp_path / "report", start, cycle, finish, pause)
    assert read_progress(path, SOURCE, 7200, 60).cycles == 1
    with pytest.raises(ValueError, match="match"):
        read_progress(path, SOURCE, 7200, 60, "unified-preview")
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"event": "cycle_started", "cycle": 2, "session": 1}) + "\n")
    with pytest.raises(ValueError, match="boundary"):
        read_progress(path, SOURCE, 7200, 60)

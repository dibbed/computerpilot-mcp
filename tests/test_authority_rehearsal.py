from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from core.jobs import JobStore
from core.workflow_models import StepDefinition, WorkflowDefinition
from core.workflow_store import WorkflowStore
from scripts.authority_rehearsal import REHEARSAL_SCHEMA_VERSION, rehearse


def _sources(path: Path) -> tuple[Path, Path]:
    path.mkdir()
    jobs = JobStore(path / "jobs.sqlite3")
    workflows = WorkflowStore(path / "workflows.sqlite3", recover=False)
    workflows.create(WorkflowDefinition("verify", (StepDefinition("check", "verify_changes", {"cwd": str(path)}),)))
    workflows.close()
    with closing(jobs.connect()) as db, db:
        db.execute(
            "INSERT INTO jobs(rowid,id,request_key,fingerprint,spec,status,created,updated) VALUES (?,?,?,?,?,?,?,?)",
            (42, "fixture", "dedup-key", "fingerprint", '{"command":["fixture"]}', "succeeded", 1.0, 2.0),
        )
    return jobs.path, path / "workflows.sqlite3"


def test_rehearsal_preserves_rows_and_leaves_sources_unchanged(tmp_path: Path) -> None:
    jobs, workflows = _sources(tmp_path / "source")
    before = (jobs.read_bytes(), workflows.read_bytes())
    output = tmp_path / "out"
    result = rehearse(jobs.parent, output, offline_confirmed=True)
    assert result["jobs"] == result["workflows"] == 1
    assert result["runtime_activated"] is False
    assert (jobs.read_bytes(), workflows.read_bytes()) == before
    candidate = output / "authority.sqlite3"
    with closing(sqlite3.connect(candidate)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == REHEARSAL_SCHEMA_VERSION
        assert db.execute("SELECT rowid,request_key,status FROM jobs").fetchall() == [(42, "dedup-key", "succeeded")]
        assert db.execute("SELECT COUNT(*) FROM workflows").fetchone()[0] == 1
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    with pytest.raises(RuntimeError, match="not runnable"):
        JobStore(candidate)
    with pytest.raises((RuntimeError, ValueError)):
        WorkflowStore(candidate, recover=False)


def test_rehearsal_requires_confirmation_and_refuses_active_jobs(tmp_path: Path) -> None:
    jobs, _ = _sources(tmp_path / "source")
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="offline"):
        rehearse(jobs.parent, output)
    with closing(sqlite3.connect(jobs)) as db, db:
        db.execute("UPDATE jobs SET status='running'")
    with pytest.raises(ValueError, match="active or unresolved"):
        rehearse(jobs.parent, output, offline_confirmed=True)
    assert not output.exists()


def test_rehearsal_refuses_existing_destination(tmp_path: Path) -> None:
    jobs, _ = _sources(tmp_path / "source")
    output = tmp_path / "out"
    output.mkdir()
    marker = output / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="already exist"):
        rehearse(jobs.parent, output, offline_confirmed=True)
    assert marker.read_text(encoding="utf-8") == "keep"


def test_rehearsal_preserves_capacity_and_rejects_unknown_versions(tmp_path: Path) -> None:
    jobs, _ = _sources(tmp_path / "source")
    import time

    from core.job_policy import HostPressureSample, apply_adaptive_capacity

    with closing(sqlite3.connect(jobs)) as db, db:
        apply_adaptive_capacity(db, 4, HostPressureSample(time.monotonic(), 0.0, 0, 1))
    output = tmp_path / "out"
    result = rehearse(jobs.parent, output, offline_confirmed=True)
    assert result["adaptive_capacity_rows"] == 1
    with closing(sqlite3.connect(jobs)) as source, closing(sqlite3.connect(output / "authority.sqlite3")) as target:
        assert source.execute("SELECT * FROM job_adaptive_capacity").fetchall() == target.execute(
            "SELECT * FROM job_adaptive_capacity"
        ).fetchall()
    with closing(sqlite3.connect(jobs)) as db, db:
        db.execute("PRAGMA user_version=999")
    with pytest.raises(ValueError, match="Unsupported source schema"):
        rehearse(jobs.parent, tmp_path / "bad", offline_confirmed=True)
    assert not (tmp_path / "bad").exists()

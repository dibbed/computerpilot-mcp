from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest

from core.jobs import JobStore
from core.workflow_store import WorkflowStore
from scripts.prepare_unified_authority import migrate_offline

JOB_ID = "a" * 32


def source(tmp_path: Path) -> Path:
    root = tmp_path / "offline"
    root.mkdir()
    store = JobStore(root / "jobs.sqlite3")
    WorkflowStore(root / "workflows.sqlite3", recover=False).close()
    with closing(store.connect()) as db, db:
        db.execute(
            "INSERT INTO jobs(id,request_key,fingerprint,spec,status,created,updated) VALUES (?,?,?,?,?,?,?)",
            (JOB_ID, "key", "fingerprint", json.dumps({"encoding": "utf-8"}), "succeeded", 1.0, 2.0),
        )
    job = store.output_dir / JOB_ID
    job.mkdir()
    (job / "stdout.bin").write_bytes(b"synthetic stdout")
    (job / "stderr.bin").write_bytes(b"synthetic stderr")
    (job / "worker.log").write_bytes(b"synthetic worker log")
    return root


def test_offline_migration_preserves_output_and_source(tmp_path: Path) -> None:
    root = source(tmp_path)
    output = tmp_path / "candidate"
    before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    report = migrate_offline(root, output, offline_confirmed=True)
    assert report["jobs"] == 1 and report["output_files"] == 3 and report["runtime_activated"] is False
    store = JobStore(output / "authority.sqlite3")
    assert store.raw(JOB_ID)["request_key"] == "key"
    assert (store.output_dir / JOB_ID / "stdout.bin").read_bytes() == b"synthetic stdout"
    assert (store.output_dir / JOB_ID / "stderr.bin").read_bytes() == b"synthetic stderr"
    assert (store.output_dir / JOB_ID / "worker.log").read_bytes() == b"synthetic worker log"
    assert store.output(JOB_ID)["stdout"]["text"] == "synthetic stdout"
    assert {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    repeated = migrate_offline(root, tmp_path / "second", offline_confirmed=True)
    assert repeated["source_database_sha256"] == report["source_database_sha256"]
    assert {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_migration_refuses_sidecar_appearing_during_rehearsal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import prepare_unified_authority as migration

    root = source(tmp_path)
    output = tmp_path / "candidate"
    original = migration._copy_job_outputs

    def copy_and_open_writer(source_dir: Path, staged: Path) -> list[dict[str, object]]:
        rows = original(source_dir, staged)
        (source_dir / "jobs.sqlite3-wal").touch()
        return rows

    monkeypatch.setattr(migration, "_copy_job_outputs", copy_and_open_writer)
    with pytest.raises(ValueError, match="sidecars"):
        migrate_offline(root, output, offline_confirmed=True)
    assert not output.exists()
    assert (root / "jobs.sqlite3-wal").exists()


@pytest.mark.parametrize("kind", ["missing", "extra", "orphan", "linked"])
def test_migration_refuses_incomplete_or_unsafe_artifacts(tmp_path: Path, kind: str) -> None:
    root = source(tmp_path)
    job = root / "jobs" / JOB_ID
    if kind == "missing":
        (job / "stdout.bin").unlink()
    elif kind == "extra":
        (job / "extra.bin").touch()
    elif kind == "orphan":
        (root / "jobs" / ("b" * 32)).mkdir()
    else:
        (job / "stdout.bin").unlink()
        try:
            (job / "stdout.bin").symlink_to(job / "stderr.bin")
        except OSError:
            pytest.skip("Symlink creation unavailable")
    output = tmp_path / "candidate"
    with pytest.raises(ValueError):
        migrate_offline(root, output, offline_confirmed=True)
    assert not output.exists()


def test_migration_requires_explicit_offline_confirmation(tmp_path: Path) -> None:
    root = source(tmp_path)
    with pytest.raises(ValueError, match="offline"):
        migrate_offline(root, tmp_path / "candidate")

"""Prepare empty or offline-copy unified preview state; never activate production."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

from core.authority_schema import COMPONENTS, UNIFIED_SCHEMA_VERSION
from core.jobs import JobStore
from core.state_paths import unlinked_directory_tree, unlinked_regular_file
from core.workflow_store import WorkflowStore
from scripts.authority_rehearsal import rehearse


def prepare_empty(output: Path) -> Path:
    output = output.resolve()
    if output.exists():
        raise ValueError("Unified preview requires a new output directory.")
    with tempfile.TemporaryDirectory(prefix="unified-preview-", dir=output.parent) as temp:
        scratch = Path(temp)
        legacy = scratch / "legacy"
        legacy.mkdir()
        JobStore(legacy / "jobs.sqlite3")
        WorkflowStore(legacy / "workflows.sqlite3", recover=False).close()
        staged = scratch / "staged"
        rehearsal = rehearse(legacy, staged, offline_confirmed=True)
        if rehearsal["jobs"] or rehearsal["workflows"]:
            raise ValueError("Runtime preview accepts only empty source databases.")
        _promote_schema(staged / "authority.sqlite3")
        output.mkdir(exist_ok=False)
        (staged / "authority.sqlite3").rename(output / "authority.sqlite3")
    return output / "authority.sqlite3"


def _promote_schema(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE authority_schema_versions (component TEXT PRIMARY KEY, version INTEGER NOT NULL)")
        db.executemany("INSERT INTO authority_schema_versions VALUES (?,?)", sorted(COMPONENTS.items()))
        db.execute("""
            CREATE TABLE authority_job_admissions (
                job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
                request_id TEXT UNIQUE NOT NULL REFERENCES workflow_resource_requests(request_id) ON DELETE CASCADE,
                owner_token TEXT NOT NULL, worker_pid INTEGER NOT NULL, worker_created REAL NOT NULL
            )
        """)
        db.execute("""
            CREATE TRIGGER authority_release_terminal_queue_request
            AFTER UPDATE OF status ON jobs
            WHEN OLD.status='queued' AND NEW.status NOT IN ('queued','running')
            BEGIN
                UPDATE workflow_resource_requests
                SET state=CASE WHEN
                    EXISTS (SELECT 1 FROM resource_dispatch_attempts d
                            WHERE d.request_id=workflow_resource_requests.request_id AND d.state!='settled')
                    OR EXISTS (SELECT 1 FROM runtime_capacity_requests c
                            WHERE c.resource_request_id=workflow_resource_requests.request_id AND c.state!='released')
                    THEN 'quarantined' ELSE 'released' END,
                    reason='job_queue_terminal',
                    updated_at=strftime('%Y-%m-%dT%H:%M:%f+00:00','now')
                WHERE state='pending' AND category='native.job'
                    AND EXISTS (SELECT 1 FROM authority_job_admissions a WHERE a.job_id=NEW.id
                        AND a.request_id=workflow_resource_requests.request_id
                        AND a.owner_token=workflow_resource_requests.owner_token);
            END
        """)
        db.execute("""
            CREATE TRIGGER authority_reconcile_dead_job
            AFTER UPDATE OF status ON jobs
            WHEN OLD.status IN ('running','orphaned') AND NEW.status IN ('interrupted','orphaned')
                AND OLD.status<>NEW.status
            BEGIN
                -- Only the explicit pre-dispatch phase with no other evidence
                -- proves this owned resource had no external effect.
                UPDATE workflow_resource_requests
                SET state='released',reason='stale_job_before_dispatch',
                    updated_at=strftime('%Y-%m-%dT%H:%M:%f+00:00','now')
                WHERE NEW.status='interrupted' AND OLD.dispatch_phase='pending'
                    AND NEW.pid IS NULL AND dispatch_pid IS NULL AND dispatch_recorded_at IS NULL
                    AND (state='active' OR
                        (state='quarantined' AND reason='stale_native_owner_dispatch_unknown'))
                    AND category='native.job'
                    AND EXISTS (SELECT 1 FROM authority_job_admissions a WHERE a.job_id=NEW.id
                        AND a.request_id=workflow_resource_requests.request_id
                        AND a.owner_token=workflow_resource_requests.owner_token
                        AND a.worker_pid=OLD.worker_pid AND a.worker_created=OLD.worker_created)
                    AND NOT EXISTS (SELECT 1 FROM resource_dispatch_attempts d
                        WHERE d.request_id=workflow_resource_requests.request_id)
                    AND NOT EXISTS (SELECT 1 FROM runtime_capacity_requests c
                        WHERE c.resource_request_id=workflow_resource_requests.request_id AND c.state!='released');

                -- A lost worker after a possibly dispatched effect is not
                -- evidence of safe cleanup; retain the fence for reconciliation.
                UPDATE workflow_resource_requests
                SET state='quarantined',reason='stale_native_owner_dispatch_unknown',
                    updated_at=strftime('%Y-%m-%dT%H:%M:%f+00:00','now')
                WHERE state='active' AND category='native.job'
                    AND EXISTS (SELECT 1 FROM authority_job_admissions a WHERE a.job_id=NEW.id
                        AND a.request_id=workflow_resource_requests.request_id
                        AND a.owner_token=workflow_resource_requests.owner_token
                        AND a.worker_pid=OLD.worker_pid AND a.worker_created=OLD.worker_created);
            END
        """)
        db.execute(f"PRAGMA user_version={UNIFIED_SCHEMA_VERSION}")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Candidate database integrity failed")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("Candidate foreign keys failed")


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_verified(source: Path, destination: Path) -> dict[str, Any]:
    if not unlinked_regular_file(source) or source.lstat().st_nlink != 1:
        raise ValueError("Missing or linked job output")
    before = source.stat()
    digest = hashlib.sha256()
    with source.open("rb") as reader, destination.open("xb") as writer:
        for chunk in iter(lambda: reader.read(1024 * 1024), b""):
            digest.update(chunk)
            writer.write(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    after = source.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise ValueError("Source output changed during copy")
    expected = digest.hexdigest()
    if _digest(destination) != expected or _digest(source) != expected:
        raise ValueError("Output digest verification failed")
    return {"bytes": before.st_size, "sha256": expected}


def _copy_job_outputs(source: Path, staged: Path) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(staged / "authority.sqlite3")) as db:
        ids = [row[0] for row in db.execute("SELECT id FROM jobs ORDER BY id")]
    if any(not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id) for job_id in ids):
        raise ValueError("Invalid persisted job ID")
    jobs = source / "jobs"
    if not unlinked_directory_tree(jobs) or {item.name for item in jobs.iterdir()} != set(ids):
        raise ValueError("Job output directory inventory differs from database")
    target = staged / "jobs"
    target.mkdir(mode=0o700)
    evidence = []
    for job_id in ids:
        original = jobs / job_id
        if not unlinked_directory_tree(original):
            raise ValueError("Unsafe job output directory")
        names = {item.name for item in original.iterdir()}
        if not {"stdout.bin", "stderr.bin"} <= names <= {"stdout.bin", "stderr.bin", "worker.log"}:
            raise ValueError("Incomplete or unexpected job output inventory")
        destination = target / job_id
        destination.mkdir(mode=0o700)
        for name in sorted(names):
            evidence.append({"job_id": job_id, "name": name, **_copy_verified(original / name, destination / name)})
    return evidence


def _checkpointed_digest(path: Path) -> str:
    if not unlinked_regular_file(path) or path.lstat().st_nlink != 1:
        raise ValueError("Unsafe source database")
    if any(os.path.lexists(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("Offline copies must be checkpointed, without SQLite sidecars")
    return _digest(path)


def migrate_offline(source: Path, output: Path, *, offline_confirmed: bool = False) -> dict[str, Any]:
    """Build a separate preview from explicitly offline, checkpointed copies only.

    The caller must fence all writers externally. This does not move workspace
    files, general artifacts, memory, audit logs, or activate a new runtime.
    """
    if not offline_confirmed:
        raise ValueError("Confirm that the input is an offline copy with all writers stopped")
    if not unlinked_directory_tree(source):
        raise ValueError("Unsafe source directory")
    source = source.resolve(strict=True)
    output = output.absolute()
    if os.path.lexists(output) or source == output.resolve() or source in output.resolve().parents:
        raise ValueError("Choose a new destination outside the source")
    if not unlinked_directory_tree(output.parent):
        raise ValueError("Unsafe output parent")
    originals = [source / name for name in ("jobs.sqlite3", "workflows.sqlite3")]
    before = {path.name: _checkpointed_digest(path) for path in originals}
    with tempfile.TemporaryDirectory(prefix="unified-offline-", dir=output.parent) as temp:
        # Even mode=ro can create WAL/SHM beside a checkpointed database.
        # Give SQLite private copies and preserve its normal locking and backup checks.
        inputs = Path(temp) / "inputs"
        inputs.mkdir(mode=0o700)
        for path in originals:
            if _copy_verified(path, inputs / path.name)["sha256"] != before[path.name]:
                raise ValueError("Source database changed during snapshot")
        staged = Path(temp) / "staged"
        rehearsal = rehearse(inputs, staged, offline_confirmed=True)
        evidence = _copy_job_outputs(source, staged)
        if any(_checkpointed_digest(path) != before[path.name] for path in originals):
            raise ValueError("Source databases changed during preparation")
        _promote_schema(staged / "authority.sqlite3")
        report = {"ok": True, "mode": "offline_preview_copy", "runtime_activated": False,
                  "jobs": rehearsal["jobs"], "workflows": rehearsal["workflows"],
                  "schema_version": UNIFIED_SCHEMA_VERSION, "source_database_sha256": before,
                  "output_files": len(evidence), "output_inventory": evidence,
                  "candidate_database_sha256": _digest(staged / "authority.sqlite3")}
        (staged / "migration-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        # A destination must not exist; keep rollback sources untouched.
        output.mkdir(mode=0o700, exist_ok=False)
        # A partial directory stays non-runnable until the database is published last.
        for name in ("jobs", "migration-report.json", "authority.sqlite3"):
            (staged / name).rename(output / name)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-dir", type=Path)
    parser.add_argument("--confirm-offline-copies", action="store_true")
    args = parser.parse_args()
    if args.source_dir is None:
        print(prepare_empty(args.output))
    else:
        result = migrate_offline(args.source_dir, args.output, offline_confirmed=args.confirm_offline_copies)
        print(json.dumps({key: value for key, value in result.items() if key != "output_inventory"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

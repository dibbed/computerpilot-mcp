"""Offline database-consolidation rehearsal; never activates a runtime authority."""

from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

from core.jobs import JOB_SCHEMA_VERSION, JobStore
from core.workflow_store import SCHEMA_VERSION

# Deliberately incompatible with both current runtime stores. A future cutover
# needs its own schema contract and atomic job/resource transition protocol.
REHEARSAL_SCHEMA_VERSION = 1000
_JOB_COLUMNS = (
    "id", "request_key", "fingerprint", "spec", "status", "created", "updated",
    "version", "queue_deadline", "launch_token", "launch_started", "worker_pid",
    "worker_created", "pid", "pid_created", "exit_code", "cancel_requested",
    "error", "dispatch_phase",
)
_CAPACITY_COLUMNS = ("singleton", "observed_monotonic", "effective_limit", "healthy_samples", "reason")
_CAPACITY_DDL = (
    "CREATE TABLE job_adaptive_capacity (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
    "observed_monotonic REAL NOT NULL, effective_limit INTEGER NOT NULL, "
    "healthy_samples INTEGER NOT NULL, reason TEXT NOT NULL)"
)


def _readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=5)


def _integrity(db: sqlite3.Connection) -> None:
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Database integrity check failed.")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("Database foreign key check failed.")


def _version(db: sqlite3.Connection, expected: int) -> None:
    if db.execute("PRAGMA user_version").fetchone()[0] != expected:
        raise ValueError("Unsupported source schema version; no candidate created.")


def _quiescent(jobs: sqlite3.Connection, workflows: sqlite3.Connection) -> None:
    checks = (
        (jobs, "SELECT 1 FROM jobs WHERE status NOT IN ('succeeded','failed','cancelled','timed_out','interrupted')"),
        (jobs, "SELECT 1 FROM jobs WHERE launch_token IS NOT NULL"),
        (workflows, "SELECT 1 FROM workflows WHERE state IN ('queued','running','cancelling','uncertain','reconciling')"),
        (workflows, "SELECT 1 FROM workflow_operations WHERE state IN ('running','uncertain','reconciling','unresolvable')"),
        (workflows, "SELECT 1 FROM workflow_leases"),
        (workflows, "SELECT 1 FROM workflow_execution_admissions"),
        (workflows, "SELECT 1 FROM workflow_resource_requests WHERE state IN ('pending','active','quarantined')"),
        (workflows, "SELECT 1 FROM runtime_capacity_requests WHERE state IN ('pending','active','quarantined')"),
        (workflows, "SELECT 1 FROM resource_dispatch_attempts WHERE state <> 'settled'"),
    )
    if any(db.execute(sql + " LIMIT 1").fetchone() is not None for db, sql in checks):
        raise ValueError("Sources contain active or unresolved execution state; reconcile before rehearsing.")


def _copy_table(
    source: sqlite3.Connection, target: sqlite3.Connection, name: str, columns: tuple[str, ...],
) -> int:
    # All SQL identifiers come from the fixed schema declarations above, not
    # source data or CLI inputs. Explicit rowid preserves legacy queue ordering.
    actual = {row[1] for row in source.execute(f"PRAGMA table_info({name})")}
    if actual != set(columns):
        raise ValueError("Unexpected job table columns.")
    projection = ",".join(("rowid", *columns))
    placeholders = ",".join("?" for _ in range(len(columns) + 1))
    rows = source.execute(f"SELECT {projection} FROM {name} ORDER BY rowid")
    count = 0
    while batch := rows.fetchmany(512):
        target.executemany(f"INSERT INTO {name} ({projection}) VALUES ({placeholders})", batch)
        count += len(batch)
    original = source.execute(f"SELECT {projection} FROM {name} ORDER BY rowid")
    copied = target.execute(f"SELECT {projection} FROM {name} ORDER BY rowid")
    while expected := original.fetchmany(512):
        if copied.fetchmany(512) != expected:
            raise ValueError("Copied job data does not match the source.")
    if copied.fetchone() is not None:
        raise ValueError("Unexpected extra rows in candidate.")
    return count


def rehearse(source_dir: Path, output_dir: Path, *, offline_confirmed: bool = False) -> dict[str, Any]:
    """Build a non-runnable candidate from operator-supplied offline source copies.

    The caller must stop all writers before taking the two source snapshots.
    Per-file SQLite backup cannot prove a cross-file consistent live snapshot.
    This function never replaces or modifies either source or runtime config.
    """
    if not offline_confirmed:
        raise ValueError("Confirm that the input directory contains offline, quiescent database copies.")
    source_dir = source_dir.resolve(strict=True)
    output_dir = output_dir.resolve()
    if output_dir == source_dir or output_dir.exists():
        raise ValueError("Output directory must not already exist.")
    with tempfile.TemporaryDirectory(prefix="authority-rehearsal-", dir=output_dir.parent) as temp:
        scratch = Path(temp)
        job_copy, candidate = scratch / "jobs.snapshot.sqlite3", scratch / "authority.sqlite3"
        with (
            closing(_readonly(source_dir / "jobs.sqlite3")) as jobs_source,
            closing(_readonly(source_dir / "workflows.sqlite3")) as workflow_source,
            closing(sqlite3.connect(job_copy)) as jobs,
            closing(sqlite3.connect(candidate)) as combined,
        ):
            jobs_source.backup(jobs)
            workflow_source.backup(combined)
            _version(jobs, JOB_SCHEMA_VERSION)
            _version(combined, SCHEMA_VERSION)
            _integrity(jobs)
            _integrity(combined)
            _quiescent(jobs, combined)
            tables = {row[0] for row in jobs.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables not in ({"jobs"}, {"jobs", "job_adaptive_capacity"}):
                raise ValueError("Unexpected job schema tables.")
            template = JobStore(scratch / "template.sqlite3")
            with closing(template.connect()) as schema, combined:
                combined.execute("BEGIN IMMEDIATE")
                for row in schema.execute(
                    "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND tbl_name='jobs' "
                    "ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END"
                ):
                    combined.execute(row[0])
                job_count = _copy_table(jobs, combined, "jobs", _JOB_COLUMNS)
                capacity_count = 0
                if "job_adaptive_capacity" in tables:
                    combined.execute(_CAPACITY_DDL)
                    capacity_count = _copy_table(jobs, combined, "job_adaptive_capacity", _CAPACITY_COLUMNS)
                combined.execute("CREATE TABLE authority_rehearsal (component TEXT PRIMARY KEY, source_version INTEGER NOT NULL)")
                combined.executemany("INSERT INTO authority_rehearsal VALUES (?,?)", (
                    ("jobs", JOB_SCHEMA_VERSION), ("workflows", SCHEMA_VERSION),
                ))
                combined.execute(f"PRAGMA user_version={REHEARSAL_SCHEMA_VERSION}")
            _integrity(combined)
            workflow_count = combined.execute("SELECT COUNT(*) FROM workflows").fetchone()[0]
            combined.execute("PRAGMA journal_mode=DELETE")
        # A fresh directory avoids clobbering user data. The file is not
        # published until all validation and source connections have closed.
        output_dir.mkdir(exist_ok=False)
        candidate.rename(output_dir / "authority.sqlite3")
    return {
        "ok": True, "mode": "offline_rehearsal_only", "runtime_activated": False,
        "jobs": job_count, "workflows": workflow_count, "adaptive_capacity_rows": capacity_count,
        "schema_version": REHEARSAL_SCHEMA_VERSION,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--confirm-offline-copies", action="store_true")
    args = parser.parse_args()
    try:
        result = rehearse(args.source_dir, args.output_dir, offline_confirmed=args.confirm_offline_copies)
    except (OSError, sqlite3.Error, ValueError) as exc:
        # Database exceptions may include private persisted data; expose only
        # their type. Our own validation messages contain no row contents.
        parser.exit(1, f"Rehearsal failed: {str(exc) if isinstance(exc, ValueError) else type(exc).__name__}\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Durable command jobs with atomic request deduplication and explicit recovery."""

from __future__ import annotations

import codecs
import hashlib
import json
import math
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import psutil

from core.artifacts import Delivery, deliver_file
from core.authority_schema import component_version, is_preview_path, require_existing_preview, require_preview
from core.config import SETTINGS
from core.errors import ToolError
from core.job_policy import HostPressureSample, apply_adaptive_capacity
from core.resource_claims import (
    RESOURCE_CAPABILITY_ENV,
    ResourceClaim,
    canonical_claims,
    claim_sets_conflict,
    coordination_claim,
    native_resource_owner_alive,
    path_claim,
)
from core.resource_locks import RESOURCE_LOCKS
from core.timings import current_trace_metadata, invocation_trace, validated_trace_metadata

JOB_SCHEMA_VERSION = 4
JOB_STATUS_COLUMNS = (
    "id,status,created,updated,version,queue_deadline,worker_pid,worker_created,pid,pid_created,"
    "exit_code,cancel_requested,error"
)
JOB_MUTABLE_COLUMNS = {
    "status",
    "worker_pid",
    "worker_created",
    "pid",
    "pid_created",
    "exit_code",
    "cancel_requested",
    "error",
}
QUEUE_TIMEOUT_ERROR = "Queue deadline exceeded before execution started."
LAUNCH_RESERVATION_STALE_SEC = 10.0
ACTIVE_JOB_STATUSES = ("running", "orphaned")
ClaimResult = Literal["claimed", "wait", "terminal"]
MAX_JOB_WAIT_SEC = 300.0
JOB_WAIT_HEARTBEAT_SEC = 5.0
JOB_PROGRESS_CHUNK_BYTES = 16 * 1024
MAX_JOB_PROGRESS_CHUNK_BYTES = 64 * 1024


def _job_wait_poll_interval(elapsed: float) -> float:
    """Poll quickly at first, then reduce SQLite read pressure for long waits."""
    if elapsed < 1.0:
        return 0.05
    if elapsed < 5.0:
        return 0.1
    if elapsed < 30.0:
        return 0.25
    return 0.5


def job_resource_claims(spec: dict[str, Any]) -> tuple[ResourceClaim, ...]:
    """Map a durable job's stored intent to the actual resource-admission claims."""
    cwd = str(spec["cwd"])
    declared = spec.get("parallel_resources")
    if declared is None:
        return canonical_claims((coordination_claim(exclusive=True), path_claim(cwd, "write", scope="subtree")))
    if not isinstance(declared, list) or not declared:
        raise ValueError("Declared jobs must carry nonempty persisted resource claims.")
    return canonical_claims((
        coordination_claim(),
        path_claim(cwd, "read"),
        *(path_claim(item["key"], item["mode"], scope=item["scope"]) for item in declared),
    ))


def _eligible_scoped_waiter(spec: dict[str, Any], claims: Sequence[ResourceClaim]) -> bool:
    # Parent-capability jobs may be needed to release a holder. An exclusive
    # waiter must not turn every unrelated long-lived job into a global fence.
    return not spec.get("_resource_capability") and not any(
        claim.kind == "coordination" and claim.mode == "write" for claim in claims
    )


def _known_job_conflict(
    spec: dict[str, Any], wanted: tuple[ResourceClaim, ...],
    occupying: Sequence[tuple[ResourceClaim, ...]], external: Sequence[tuple[ResourceClaim, ...]],
) -> bool:
    return any(claim_sets_conflict(wanted, held) for held in occupying) or (
        not spec.get("_resource_capability") and any(claim_sets_conflict(wanted, held) for held in external)
    )


def _process_identity_alive(pid: int | None, created: float | None) -> bool | None:
    """Distinguish verified death/PID reuse from inaccessible identity evidence."""
    if not pid:
        return False
    try:
        process = psutil.Process(pid)
        if created is None or not math.isfinite(created) or created <= 0:
            return False if not process.is_running() else None
        return (
            abs(process.create_time() - created) < 0.01
            and process.is_running()
            and process.status() != psutil.STATUS_ZOMBIE
        )
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError):
        return None


def same_process(pid: int | None, created: float | None) -> bool:
    """Return True only for a verified live identity; not a death-proof API."""
    return _process_identity_alive(pid, created) is True


def lazy_job_store(factory: Callable[[], JobStore]) -> Callable[[], JobStore]:
    """Share one store per owner, without touching disk during registration."""
    lock = threading.Lock()
    store: JobStore | None = None

    def get_store() -> JobStore:
        nonlocal store
        with lock:
            if store is None:
                store = factory()
            return store

    return get_store


class JobStore:
    def __init__(self, path: Path | None = None, *, initialize: bool = True) -> None:
        self.path = path or SETTINGS.job_db
        require_existing_preview(self.path)
        self.unified_authority = is_preview_path(self.path)
        if self.unified_authority:
            with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as preview:
                require_preview(preview)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.output_dir = self.path.parent / "jobs"
        self.output_dir.mkdir(exist_ok=True)
        if initialize:
            self._initialize_schema()

    @property
    def resource_authority_path(self) -> Path:
        return self.path if self.unified_authority else self.path.parent / "workflows.sqlite3"

    def _initialize_schema(self) -> None:
        with closing(self.connect()) as db:
            db.execute("PRAGMA busy_timeout=10000")
            for attempt in range(50):
                try:
                    db.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" not in str(exc).casefold() or attempt == 49:
                        raise
                    time.sleep(0.05)
            db.execute("BEGIN IMMEDIATE")
            try:
                current = component_version(db, self.path, "jobs", JOB_SCHEMA_VERSION)
                if self.unified_authority:
                    db.commit()
                    return
                if current > JOB_SCHEMA_VERSION:
                    raise RuntimeError(
                        f"Job database schema {current} is newer than supported schema {JOB_SCHEMA_VERSION}."
                    )
                db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL, fingerprint TEXT NOT NULL,
                    spec TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1, queue_deadline REAL,
                    launch_token TEXT, launch_started REAL,
                    worker_pid INTEGER, worker_created REAL, pid INTEGER, pid_created REAL,
                    exit_code INTEGER, cancel_requested INTEGER NOT NULL DEFAULT 0, error TEXT,
                    dispatch_phase TEXT NOT NULL DEFAULT 'pending'
                )""")
                columns = {str(row[1]) for row in db.execute("PRAGMA table_info(jobs)")}
                if "version" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
                if "queue_deadline" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN queue_deadline REAL")
                if "launch_token" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN launch_token TEXT")
                if "launch_started" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN launch_started REAL")
                if "dispatch_phase" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN dispatch_phase TEXT NOT NULL DEFAULT 'legacy'")
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_jobs_status_launch_queue "
                    "ON jobs(status, launch_token, created, id)"
                )
                # The rowid suffix of this index provides insertion order when
                # Windows wall-clock timestamps coincide.
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_jobs_status_launch_order ON jobs(status,launch_token,created)"
                )
                db.execute(f"PRAGMA user_version={JOB_SCHEMA_VERSION}")
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def connect(self) -> sqlite3.Connection:
        target = self.path.resolve().as_uri() + "?mode=rw" if self.unified_authority else self.path
        db = sqlite3.connect(target, timeout=10, uri=self.unified_authority)
        db.row_factory = sqlite3.Row
        if self.unified_authority:
            try:
                component_version(db, self.path, "jobs", JOB_SCHEMA_VERSION)
                db.execute("PRAGMA foreign_keys=ON")
            except BaseException:
                db.close()
                raise
        return db

    @invocation_trace()
    def submit(
        self,
        command: list[str],
        cwd: Path,
        timeout_sec: float,
        request_key: str,
        encoding: str = "utf-8",
        *,
        queue_timeout_sec: float | None = None,
        _resource_capability: str | None = None,
        _retention_retry: bool = False,
        parallel_resources: tuple[ResourceClaim, ...] | None = None,
        workspace_default: bool = False,
    ) -> dict[str, Any]:
        if not command or not command[0] or not cwd.is_dir():
            raise ValueError("An executable and existing working directory are required.")
        if timeout_sec <= 0:
            raise ValueError("Execution timeout must be positive.")
        if queue_timeout_sec is not None and queue_timeout_sec <= 0:
            raise ValueError("Queue timeout must be positive when provided.")
        if _resource_capability is not None:
            from core.resource_claims import RESOURCE_CAPABILITY_MAX_LENGTH

            if not _resource_capability or len(_resource_capability) > RESOURCE_CAPABILITY_MAX_LENGTH:
                raise ValueError("Internal resource capability exceeds its supported size or is empty.")
        codecs.lookup(encoding)
        spec_data: dict[str, Any] = {
            "command": command,
            "cwd": str(cwd.resolve()),
            "timeout_sec": timeout_sec,
            "encoding": encoding,
        }
        if workspace_default and parallel_resources is not None:
            raise ValueError("Implicit workspace claims and explicit resources are mutually exclusive.")
        if queue_timeout_sec is not None:
            spec_data["queue_timeout_sec"] = queue_timeout_sec
        # Older callers omitted execution_mode and persisted host-exclusive specs.
        # An identical retry after the default changes must return that job,
        # not create a replacement or reinterpret its resource ownership.
        legacy_fingerprint = hashlib.sha256(json.dumps(spec_data, sort_keys=True).encode()).hexdigest()
        effective_resources = (
            (path_claim(cwd, "write", scope="subtree"),)
            if workspace_default else parallel_resources
        )
        if effective_resources is not None:
            if not 1 <= len(effective_resources) <= 32 or any(
                claim.kind != "fs" or not Path(claim.key).is_absolute()
                for claim in effective_resources
            ):
                raise ValueError("Parallel jobs require 1..32 absolute filesystem resource claims.")
            declared = canonical_claims(tuple(
                path_claim(claim.key, claim.mode, scope=claim.scope) for claim in effective_resources
            ))
            spec_data["parallel_resources"] = [claim.public() for claim in declared]
        fingerprint_spec = json.dumps(spec_data, sort_keys=True)
        fingerprint = hashlib.sha256(fingerprint_spec.encode()).hexdigest()
        if _resource_capability is not None:
            spec_data["_resource_capability"] = _resource_capability
        if trace := current_trace_metadata():
            spec_data["_trace"] = trace
        spec = json.dumps(spec_data, sort_keys=True)
        job_id = uuid.uuid4().hex
        now = time.time()
        queue_deadline = None if queue_timeout_sec is None else now + queue_timeout_sec
        with closing(self.connect()) as db, db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO jobs "
                "(id,request_key,fingerprint,spec,status,created,updated,version,queue_deadline,dispatch_phase) "
                "VALUES (?,?,?,?,?,?,?,?,?,'pending')",
                (job_id, request_key, fingerprint, spec, "queued", now, now, 1, queue_deadline),
            ).rowcount
            existing = db.execute("SELECT id,fingerprint FROM jobs WHERE request_key=?", (request_key,)).fetchone()
        if not inserted:
            if existing["fingerprint"] != fingerprint and not (
                workspace_default and existing["fingerprint"] == legacy_fingerprint
            ):
                raise ToolError("idempotency_conflict", "This request key already belongs to a different command.")
            try:
                result = self.get(existing["id"])
            except ToolError as exc:
                if exc.code != "job_not_found" or _retention_retry or _resource_capability is not None:
                    raise
                # Terminal-history retention may delete the row after the
                # idempotency transaction commits but before the follow-up
                # status read. Retry once: if the history row is truly gone,
                # the same request key is now eligible to create a fresh job.
                return self.submit(
                    command,
                    cwd,
                    timeout_sec,
                    request_key,
                    encoding,
                    queue_timeout_sec=queue_timeout_sec,
                    _resource_capability=_resource_capability,
                    _retention_retry=True,
                    parallel_resources=parallel_resources,
                    workspace_default=workspace_default,
                )
            if result["status"] == "queued":
                from core.job_scheduler import ensure_job_scheduler
                ensure_job_scheduler(self)
            return {"ok": True, "deduplicated": True, **result}
        directory = self.output_dir / job_id
        # A concurrent idempotent submit may already have kicked the scheduler,
        # which creates the output directory before this inserter reaches it.
        directory.mkdir(exist_ok=True)
        (directory / "stdout.bin").touch(exist_ok=True)
        (directory / "stderr.bin").touch(exist_ok=True)
        from core.job_scheduler import ensure_job_scheduler
        ensure_job_scheduler(self)
        return {"ok": True, "deduplicated": False, **self.get(job_id)}

    def update(self, job_id: str, **values: Any) -> None:
        if not values or not values.keys() <= JOB_MUTABLE_COLUMNS:
            raise ValueError("Unsupported job update.")
        values["updated"] = time.time()
        assignment = ",".join(f"{key}=?" for key in values)
        with closing(self.connect()) as db, db:
            db.execute(
                f"UPDATE jobs SET {assignment},version=version+1 WHERE id=?",
                (*values.values(), job_id),
            )

    def raw(self, job_id: str) -> dict[str, Any]:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ToolError("job_not_found", "Unknown job_id.")
        return dict(row)

    def trace_metadata(self, job_id: str) -> dict[str, Any]:
        try:
            spec = json.loads(self.raw(job_id)["spec"])
            return validated_trace_metadata(spec.get("_trace")) if isinstance(spec, dict) else {}
        except Exception:
            return {}

    def _status_raw(self, job_id: str) -> dict[str, Any]:
        with closing(self.connect()) as db:
            row = db.execute(f"SELECT {JOB_STATUS_COLUMNS} FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ToolError("job_not_found", "Unknown job_id.")
        return dict(row)

    def _reconcile(
        self,
        rows: list[dict[str, Any]],
        *,
        db: sqlite3.Connection | None = None,
    ) -> list[dict[str, Any]]:
        """Check active processes outside the DB lock, then reconcile in one transaction."""
        now = time.time()
        changes: list[tuple[str, str | None, float, str, str, int]] = []
        for row in rows:
            if row["status"] == "running" and _process_identity_alive(row["worker_pid"], row["worker_created"]) is False:
                child = _process_identity_alive(row["pid"], row["pid_created"])
                status = "interrupted" if child is False else "orphaned"
                changes.append((status, None, now, row["id"], "running", row["version"]))
            elif row["status"] == "orphaned" and _process_identity_alive(row["pid"], row["pid_created"]) is False:
                changes.append(("interrupted", None, now, row["id"], "orphaned", row["version"]))
            elif (
                row["status"] == "queued"
                and row["queue_deadline"] is not None
                and now >= float(row["queue_deadline"])
            ):
                changes.append(("timed_out", QUEUE_TIMEOUT_ERROR, now, row["id"], "queued", row["version"]))
        if not changes:
            return rows

        def apply(connection: sqlite3.Connection) -> list[dict[str, Any]]:
            with connection:
                connection.executemany(
                    "UPDATE jobs SET status=?,error=?,updated=?,version=version+1 WHERE id=? AND status=? AND version=?",
                    changes,
                )
                ids = [change[3] for change in changes]
                refreshed: dict[str, dict[str, Any]] = {}
                for start in range(0, len(ids), 500):
                    batch = ids[start:start + 500]
                    placeholders = ",".join("?" for _ in batch)
                    refreshed.update({row["id"]: dict(row) for row in connection.execute(
                        f"SELECT {JOB_STATUS_COLUMNS} FROM jobs WHERE id IN ({placeholders})", batch,
                    )})
            # Keep metadata supplied by full-row callers (notably output's
            # encoding spec), while authoritative status wins after races.
            return [{**row, **refreshed.get(row["id"], {})} for row in rows]

        if db is not None:
            return apply(db)
        with closing(self.connect()) as connection:
            return apply(connection)

    @staticmethod
    def _public(row: dict[str, Any]) -> dict[str, Any]:
        return {"job_id": row["id"], **{key: row[key] for key in
                ("status", "created", "updated", "version", "queue_deadline", "pid", "exit_code", "cancel_requested", "error")}}

    def _reconcile_active_rows(self, db: sqlite3.Connection) -> None:
        rows = [dict(row) for row in db.execute(
            f"SELECT {JOB_STATUS_COLUMNS} FROM jobs WHERE status IN (?,?)",
            ACTIVE_JOB_STATUSES,
        )]
        self._reconcile(rows, db=db)

    def _recover_stale_launch_reservations(self, db: sqlite3.Connection) -> None:
        now = time.time()
        rows = [dict(row) for row in db.execute(
            "SELECT id,launch_token,launch_started,worker_pid,worker_created,version FROM jobs "
            "WHERE status='queued' AND launch_token IS NOT NULL"
        )]
        stale: list[tuple[float, str, str, int]] = []
        for row in rows:
            started = row["launch_started"]
            if _process_identity_alive(row["worker_pid"], row["worker_created"]) is not False:
                continue
            if started is None or now - float(started) >= LAUNCH_RESERVATION_STALE_SEC:
                stale.append((now, row["id"], row["launch_token"], row["version"]))
        if stale:
            with db:
                db.executemany(
                    "UPDATE jobs SET launch_token=NULL,launch_started=NULL,worker_pid=NULL,worker_created=NULL,"
                    "updated=?,version=version+1 WHERE id=? AND status='queued' AND launch_token=? AND version=?",
                    stale,
                )

    def _live_external_claims(self) -> list[tuple[ResourceClaim, ...]]:
        """Advisory snapshot of live external holders and pending contenders; worker admission stays authoritative.

        Ignore unverifiable/stale owners and inaccessible databases so authoritative
        admission can reconcile or report them. Read before the jobs write transaction
        to avoid holding one database's write lock while inspecting another.
        """
        if os.getenv(RESOURCE_CAPABILITY_ENV):
            # A nested scheduler may legitimately share its parent's authority.
            return []
        authority_path = self.resource_authority_path
        try:
            if not authority_path.is_file():
                return []
            with closing(sqlite3.connect(authority_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
                rows = db.execute(
                    "SELECT r.request_id,r.owner_token,c.resource_kind,c.resource_key,c.mode,c.scope,"
                    "CASE WHEN r.category='workflow_step' AND w.state='running' AND l.expires_at>? "
                    "THEN 1 ELSE 0 END AS leased "
                    "FROM workflow_resource_requests r JOIN workflow_resource_claims c ON r.request_id=c.request_id "
                    "LEFT JOIN workflows w ON w.workflow_id=r.workflow_id "
                    "LEFT JOIN workflow_leases l ON l.workflow_id=r.workflow_id "
                    "WHERE r.state IN ('active','pending') AND r.category<>'native.job' "
                    "AND (r.owner_token LIKE 'native-owner-%' OR r.category='workflow_step')",
                    (datetime.now(timezone.utc).isoformat(timespec="milliseconds"),),
                ).fetchall()
            owners: dict[str, bool] = {}
            groups: dict[str, list[ResourceClaim]] = {}
            for request_id, owner, kind, key, mode, scope, leased in rows:
                if not leased and owner not in owners:
                    owners[owner] = native_resource_owner_alive(owner) is True
                if leased or owners.get(owner, False):
                    groups.setdefault(request_id, []).append(ResourceClaim(kind, key, mode, scope))
            return [tuple(claims) for claims in groups.values()]
        except (sqlite3.Error, OSError, ValueError):
            return []

    def reserve_worker_launches(
        self,
        *,
        max_running: int,
        db: sqlite3.Connection | None = None,
        pressure: HostPressureSample | None = None,
    ) -> tuple[list[tuple[str, str]], int]:
        """Reserve queued jobs for worker launch without exceeding active capacity."""
        if max_running < 1:
            raise ValueError("max_running must be positive.")
        if db is None:
            with closing(self.connect()) as connection:
                return self.reserve_worker_launches(max_running=max_running, db=connection, pressure=pressure)

        self._recover_stale_launch_reservations(db)
        self._reconcile_active_rows(db)
        external = self._live_external_claims()
        db.execute("BEGIN IMMEDIATE")
        try:
            if pressure is not None:
                max_running = apply_adaptive_capacity(db, max_running, pressure)
            now = time.time()
            db.execute(
                "UPDATE jobs SET status='cancelled',launch_token=NULL,launch_started=NULL,updated=?,version=version+1 "
                "WHERE status='queued' AND cancel_requested=1",
                (now,),
            )
            db.execute(
                "UPDATE jobs SET status='timed_out',error=?,launch_token=NULL,launch_started=NULL,"
                "updated=?,version=version+1 WHERE status='queued' AND queue_deadline IS NOT NULL "
                "AND queue_deadline<=?",
                (QUEUE_TIMEOUT_ERROR, now, now),
            )
            active_count = int(db.execute(
                "SELECT count(*) FROM jobs WHERE status IN (?,?)",
                ACTIVE_JOB_STATUSES,
            ).fetchone()[0])
            reserved_count = int(db.execute(
                "SELECT count(*) FROM jobs WHERE status='queued' AND launch_token IS NOT NULL",
            ).fetchone()[0])
            available = max(max_running - active_count - reserved_count, 0)
            reservations: list[tuple[str, str]] = []
            if available:
                # Do not waste worker slots on jobs that are already known to
                # conflict with launched/running jobs. This also allows a later
                # independent job to pass an earlier resource-blocked one.
                occupying = [
                    job_resource_claims(json.loads(row[0]))
                    for row in db.execute(
                        "SELECT spec FROM jobs WHERE status IN ('running','orphaned') "
                        "OR (status='queued' AND launch_token IS NOT NULL)"
                    )
                ]
                # Traverse the queue in bounded pages, not just its first
                # N entries: a large prefix of blocked jobs must not starve a
                # later independent job indefinitely. Keyset paging avoids
                # materializing the whole queue under the SQLite write lock.
                if not any(
                    claim.kind == "coordination" and claim.mode == "write"
                    for held in occupying for claim in held
                ):
                    cursor: tuple[float, int] | None = None
                    oldest_waiter: tuple[ResourceClaim, ...] | None = None
                    while len(reservations) < available:
                        query = (
                            "SELECT id,created,spec,rowid AS queue_order FROM jobs WHERE status='queued' "
                            "AND launch_token IS NULL AND cancel_requested=0 "
                            "AND (queue_deadline IS NULL OR queue_deadline>?)"
                        )
                        params: tuple[Any, ...] = (now,)
                        if cursor is not None:
                            query += " AND (created,rowid)>(?,?)"
                            params = (now, *cursor)
                        rows = list(db.execute(query + " ORDER BY created,rowid LIMIT 128", params))
                        if not rows:
                            break
                        for row in rows:
                            job_id = str(row["id"])
                            cursor = (float(row["created"]), int(row["queue_order"]))
                            spec = json.loads(row["spec"])
                            wanted = job_resource_claims(spec)
                            if _known_job_conflict(spec, wanted, occupying, external):
                                if oldest_waiter is None and _eligible_scoped_waiter(spec, wanted):
                                    oldest_waiter = wanted
                                continue
                            if (
                                oldest_waiter is not None and not spec.get("_resource_capability")
                                and claim_sets_conflict(wanted, oldest_waiter)
                            ):
                                continue
                            token = uuid.uuid4().hex
                            claimed = db.execute(
                                "UPDATE jobs SET launch_token=?,launch_started=?,updated=?,version=version+1 "
                                "WHERE id=? AND status='queued' AND launch_token IS NULL AND cancel_requested=0 "
                                "AND (queue_deadline IS NULL OR queue_deadline>?)",
                                (token, now, now, job_id, now),
                            ).rowcount
                            if claimed:
                                reservations.append((job_id, token))
                                occupying.append(wanted)
                            if len(reservations) >= available:
                                break
                        if len(rows) < 128:
                            break
            queued_remaining = int(db.execute(
                "SELECT count(*) FROM jobs WHERE status='queued'",
            ).fetchone()[0])
            db.commit()
            return reservations, queued_remaining
        except BaseException:
            db.rollback()
            raise

    def record_worker_launch(
        self,
        job_id: str,
        launch_token: str,
        *,
        worker_pid: int,
        worker_created: float | None,
    ) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE jobs SET worker_pid=?,worker_created=?,updated=?,version=version+1 "
                "WHERE id=? AND status='queued' AND launch_token=?",
                (worker_pid, worker_created, time.time(), job_id, launch_token),
            )

    def fail_worker_launch(self, job_id: str, launch_token: str, error: str) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE jobs SET status='failed',error=?,launch_token=NULL,launch_started=NULL,updated=?,"
                "version=version+1 WHERE id=? AND status='queued' AND launch_token=?",
                (error, time.time(), job_id, launch_token),
            )

    def has_queued_jobs(self) -> bool:
        with closing(self.connect()) as db:
            return bool(db.execute("SELECT 1 FROM jobs WHERE status='queued' LIMIT 1").fetchone())

    def claim_for_execution(
        self,
        job_id: str,
        *,
        worker_pid: int,
        worker_created: float,
        max_running: int,
        launch_token: str | None = None,
        db: sqlite3.Connection | None = None,
    ) -> ClaimResult:
        """Atomically claim one queued job without exceeding active-job capacity."""
        if max_running < 1:
            raise ValueError("max_running must be positive.")
        if db is None:
            with closing(self.connect()) as connection:
                return self.claim_for_execution(
                    job_id,
                    worker_pid=worker_pid,
                    worker_created=worker_created,
                    max_running=max_running,
                    launch_token=launch_token,
                    db=connection,
                )
        self._reconcile_active_rows(db)
        db.execute("BEGIN IMMEDIATE")
        try:
            result = self._claim_for_execution_locked(
                db, job_id, worker_pid=worker_pid, worker_created=worker_created,
                max_running=max_running, launch_token=launch_token,
            )
            db.commit()
            return result
        except BaseException:
            db.rollback()
            raise

    def _claim_for_execution_locked(
        self, db: sqlite3.Connection, job_id: str, *, worker_pid: int, worker_created: float,
        max_running: int, launch_token: str | None, reserve: Callable[[], bool] | None = None,
    ) -> ClaimResult:
        if not db.in_transaction or max_running < 1:
            raise RuntimeError("Job admission requires a caller-owned write transaction and positive capacity.")
        now = time.time()
        row = db.execute(
            "SELECT status,cancel_requested,queue_deadline,launch_token FROM jobs WHERE id=?",
            (job_id,),
        ).fetchone()
        if row is None:
            raise ToolError("job_not_found", "Unknown job_id.")
        if row["status"] != "queued" or row["launch_token"] != launch_token:
            return "terminal"
        if row["cancel_requested"]:
            db.execute(
                "UPDATE jobs SET status='cancelled',launch_token=NULL,launch_started=NULL,"
                "updated=?,version=version+1 WHERE id=? AND status='queued'",
                (now, job_id),
            )
            return "terminal"
        queue_deadline = row["queue_deadline"]
        if queue_deadline is not None and now >= float(queue_deadline):
            db.execute(
                "UPDATE jobs SET status='timed_out',error=?,launch_token=NULL,launch_started=NULL,"
                "updated=?,version=version+1 WHERE id=? AND status='queued'",
                (QUEUE_TIMEOUT_ERROR, now, job_id),
            )
            return "terminal"
        active_count = int(db.execute(
            "SELECT count(*) FROM jobs WHERE status IN (?,?)",
            ACTIVE_JOB_STATUSES,
        ).fetchone()[0])
        if active_count >= max_running:
            return "wait"
        if reserve is not None and not reserve():
            return "wait"
        claim_time = time.time()
        claimed = db.execute(
            "UPDATE jobs SET status='running',dispatch_phase='pending',launch_token=NULL,launch_started=NULL,worker_pid=?,"
            "worker_created=?,updated=?,version=version+1 WHERE id=? AND status='queued' "
            "AND launch_token IS ? AND cancel_requested=0 "
            "AND (queue_deadline IS NULL OR queue_deadline>?)",
            (worker_pid, worker_created, claim_time, job_id, launch_token, claim_time),
        ).rowcount
        if claimed:
            return "claimed"
        expired = db.execute(
            "UPDATE jobs SET status='timed_out',error=?,launch_token=NULL,launch_started=NULL,"
            "updated=?,version=version+1 WHERE id=? AND status='queued' AND launch_token IS ? "
            "AND queue_deadline IS NOT NULL AND queue_deadline<=?",
            (QUEUE_TIMEOUT_ERROR, claim_time, job_id, launch_token, claim_time),
        ).rowcount
        return "terminal" if expired else "wait"
    def mark_may_dispatch(
        self, job_id: str, *, worker_pid: int, worker_created: float, db: sqlite3.Connection | None = None,
    ) -> bool:
        """Serialize the last no-effect boundary with cancellation and queue expiry."""
        if self.unified_authority:
            raise ToolError("unified_dispatch_required", "Unified jobs require the atomic resource dispatch barrier.")
        if db is None:
            with closing(self.connect()) as connection:
                return self.mark_may_dispatch(job_id, worker_pid=worker_pid, worker_created=worker_created, db=connection)
        with db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            return self._mark_may_dispatch_locked(db, job_id, worker_pid=worker_pid, worker_created=worker_created)

    def _mark_may_dispatch_locked(
        self, db: sqlite3.Connection, job_id: str, *, worker_pid: int, worker_created: float,
    ) -> bool:
        if not db.in_transaction:
            raise RuntimeError("Job dispatch requires a caller-owned write transaction.")
        now = time.time()
        admitted = db.execute(
            "UPDATE jobs SET dispatch_phase='may_dispatch',updated=?,version=version+1 "
            "WHERE id=? AND status='running' AND cancel_requested=0 AND dispatch_phase='pending' "
            "AND worker_pid=? AND worker_created=? AND (queue_deadline IS NULL OR queue_deadline>?)",
            (now, job_id, worker_pid, worker_created, now),
        ).rowcount == 1
        if not admitted:
            db.execute(
                "UPDATE jobs SET status='cancelled',updated=?,version=version+1 "
                "WHERE id=? AND worker_pid=? AND worker_created=? AND status='running' "
                "AND dispatch_phase='pending' AND cancel_requested=1",
                (now, job_id, worker_pid, worker_created),
            )
            db.execute(
                "UPDATE jobs SET status='timed_out',error=?,updated=?,version=version+1 "
                "WHERE id=? AND worker_pid=? AND worker_created=? AND status='running' "
                "AND dispatch_phase='pending' AND queue_deadline IS NOT NULL AND queue_deadline<=?",
                (QUEUE_TIMEOUT_ERROR, now, job_id, worker_pid, worker_created, now),
            )
        return admitted

    def resource_waiting_ids(self, job_ids: Sequence[str]) -> set[str]:
        """Best-effort view of resource conflicts and oldest scoped-waiter priority.

        The authoritative status remains 'queued'. These advisory labels do not
        create new persisted states or consume worker slots.
        """
        if not job_ids:
            return set()
        external = self._live_external_claims()
        with closing(self.connect()) as db:
            held = [
                job_resource_claims(json.loads(row[0]))
                for row in db.execute(
                    "SELECT spec FROM jobs WHERE status IN ('running','orphaned') "
                    "OR (status='queued' AND launch_token IS NOT NULL)"
                )
            ]
            placeholders = ",".join("?" for _ in job_ids)
            if not held and not external:
                return set()
            now = time.time()
            targets = list(db.execute(
                f"SELECT id,created,spec,rowid AS queue_order FROM jobs WHERE status='queued' AND launch_token IS NULL "
                f"AND cancel_requested=0 AND (queue_deadline IS NULL OR queue_deadline>?) "
                f"AND id IN ({placeholders}) ORDER BY created,rowid",
                (now, *job_ids),
            ))
            if not targets:
                return set()
            last = targets[-1]
            rows = db.execute(
                "SELECT id,created,spec,rowid AS queue_order FROM jobs WHERE status='queued' AND launch_token IS NULL "
                "AND cancel_requested=0 AND (queue_deadline IS NULL OR queue_deadline>?) "
                "AND (created,rowid)<=(?,?) ORDER BY created,rowid",
                (now, last["created"], last["queue_order"]),
            )
            oldest_waiter: tuple[ResourceClaim, ...] | None = None
            oldest_key: tuple[float, int] | None = None
            for row in rows:
                spec = json.loads(row["spec"])
                wanted = job_resource_claims(spec)
                if _eligible_scoped_waiter(spec, wanted) and _known_job_conflict(spec, wanted, held, external):
                    oldest_waiter = wanted
                    oldest_key = (float(row["created"]), int(row["queue_order"]))
                    break
            blocked: set[str] = set()
            for row in targets:
                spec = json.loads(row["spec"])
                wanted = job_resource_claims(spec)
                if _known_job_conflict(spec, wanted, held, external) or (
                    oldest_waiter is not None and oldest_key is not None
                    and (float(row["created"]), int(row["queue_order"])) > oldest_key
                    and not spec.get("_resource_capability")
                    and claim_sets_conflict(wanted, oldest_waiter)
                ):
                    blocked.add(str(row["id"]))
            return blocked

    def get(self, job_id: str) -> dict[str, Any]:
        return self._public(self._reconcile([self._status_raw(job_id)])[0])

    def get_by_request_key(self, request_key: str) -> dict[str, Any]:
        """Read the authoritative job state by durable idempotency identity."""

        with closing(self.connect()) as db:
            row = db.execute(
                f"SELECT {JOB_STATUS_COLUMNS} FROM jobs WHERE request_key=?",
                (request_key,),
            ).fetchone()
        if row is None:
            raise ToolError("job_request_key_not_found", "No retained job exists for this request key.")
        return self._public(self._reconcile([dict(row)])[0])

    @staticmethod
    def _progress_chunk(
        path: Path,
        *,
        encoding: str,
        offset: int,
        max_bytes: int,
        final: bool,
    ) -> dict[str, Any]:
        try:
            source = path.open("rb")
        except FileNotFoundError:
            if offset:
                raise ValueError("output cursor is non-zero but the output stream does not exist.") from None
            return {
                "text": "",
                "bytes": 0,
                "total_bytes": 0,
                "since_byte": 0,
                "next_byte": 0,
                "has_more": False,
                "final": final,
                "encoding": encoding,
                "missing": True,
            }
        with source:
            total = source.seek(0, 2)
            if offset < 0 or offset > total:
                raise ValueError(f"output cursor must be between 0 and {total}.")
            source.seek(offset)
            payload = source.read(min(max_bytes, total - offset))
        decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        text = decoder.decode(payload, final=final and offset + len(payload) == total)
        pending = decoder.getstate()[0]
        consumed = len(payload) - len(pending)
        next_byte = offset + consumed
        return {
            "text": text,
            "bytes": consumed,
            "total_bytes": total,
            "since_byte": offset,
            "next_byte": next_byte,
            "has_more": next_byte < total,
            "final": final,
            "encoding": encoding,
            "missing": False,
        }

    def progress(
        self,
        job_id: str,
        *,
        stdout_since_byte: int = 0,
        stderr_since_byte: int = 0,
        max_bytes: int = JOB_PROGRESS_CHUNK_BYTES,
    ) -> dict[str, Any]:
        """Return bounded incremental stdout/stderr chunks and resumable byte cursors."""

        if stdout_since_byte < 0 or stderr_since_byte < 0:
            raise ValueError("output cursors must be non-negative.")
        if max_bytes < 16 or max_bytes > MAX_JOB_PROGRESS_CHUNK_BYTES:
            raise ValueError(
                f"max_bytes must be between 16 and {MAX_JOB_PROGRESS_CHUNK_BYTES}."
            )
        directory = self.output_dir / job_id
        stdout = directory / "stdout.bin"
        stderr = directory / "stderr.bin"
        with RESOURCE_LOCKS.sync(stdout, stderr):
            raw = self._reconcile([self.raw(job_id)])[0]
            encoding = str(json.loads(raw["spec"])["encoding"])
            status = str(raw["status"])
            final = status not in {"queued", "running", "orphaned"}
            return {
                "stdout": self._progress_chunk(
                    stdout,
                    encoding=encoding,
                    offset=stdout_since_byte,
                    max_bytes=max_bytes,
                    final=final,
                ),
                "stderr": self._progress_chunk(
                    stderr,
                    encoding=encoding,
                    offset=stderr_since_byte,
                    max_bytes=max_bytes,
                    final=final,
                ),
            }

    def wait(self, job_id: str, after_version: int, timeout: float) -> dict[str, Any]:
        """Long-poll one job until its authoritative version advances or timeout expires."""
        if after_version < 0:
            raise ValueError("after_version must be non-negative.")
        if not math.isfinite(timeout) or timeout < 0 or timeout > MAX_JOB_WAIT_SEC:
            raise ValueError(f"timeout must be between 0 and {MAX_JOB_WAIT_SEC:g} seconds.")
        started = time.monotonic()
        deadline = started + timeout
        with closing(self.connect()) as db:
            while True:
                row = db.execute(
                    f"SELECT {JOB_STATUS_COLUMNS} FROM jobs WHERE id=?",
                    (job_id,),
                ).fetchone()
                if row is None:
                    raise ToolError("job_not_found", "Unknown job_id.")
                current = self._reconcile([dict(row)], db=db)[0]
                version = int(current["version"])
                if after_version > version:
                    raise ToolError(
                        "job_version_ahead",
                        f"after_version {after_version} is newer than current job version {version}.",
                        hint="Refresh job_status and retry with the returned version.",
                    )
                if version > after_version:
                    return {
                        "ok": True,
                        "changed": True,
                        "timed_out": False,
                        "after_version": after_version,
                        **self._public(current),
                    }
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {
                        "ok": True,
                        "changed": False,
                        "timed_out": True,
                        "after_version": after_version,
                        **self._public(current),
                    }
                elapsed = time.monotonic() - started
                time.sleep(min(_job_wait_poll_interval(elapsed), remaining))

    def list(self, offset: int, limit: int) -> dict[str, Any]:
        with closing(self.connect()) as db:
            total = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
            rows = [dict(row) for row in db.execute(
                f"SELECT {JOB_STATUS_COLUMNS} FROM jobs ORDER BY created DESC, id DESC LIMIT ? OFFSET ?", (limit, offset),
            )]
        return {"ok": True, "items": [self._public(row) for row in self._reconcile(rows)], "total_count": total,
                "offset": offset, "truncated": offset + len(rows) < total}

    def cancel(self, job_id: str) -> dict[str, Any]:
        orphan: tuple[int | None, float | None] | None = None
        now = time.time()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT status,pid,pid_created FROM jobs WHERE id=?",
                    (job_id,),
                ).fetchone()
                if row is None:
                    raise ToolError("job_not_found", "Unknown job_id.")
                status = str(row["status"])
                if status == "queued":
                    db.execute(
                        "UPDATE jobs SET status='cancelled',cancel_requested=1,updated=?,version=version+1 "
                        "WHERE id=? AND status='queued'",
                        (now, job_id),
                    )
                elif status == "running":
                    db.execute(
                        "UPDATE jobs SET cancel_requested=1,updated=?,version=version+1 "
                        "WHERE id=? AND status='running'",
                        (now, job_id),
                    )
                elif status == "orphaned":
                    db.execute(
                        "UPDATE jobs SET cancel_requested=1,updated=?,version=version+1 "
                        "WHERE id=? AND status='orphaned'",
                        (now, job_id),
                    )
                    orphan = (row["pid"], row["pid_created"])
                db.commit()
            except BaseException:
                db.rollback()
                raise

        if orphan is not None:
            pid, created = orphan
            identity = _process_identity_alive(pid, created)
            if identity is None:
                raise ToolError("process_identity_unavailable", "Cannot verify orphaned job identity; cancellation remains requested.")
            if identity is True:
                from core.executor import terminate_process_tree
                assert pid is not None
                assert created is not None
                cleanup = terminate_process_tree(pid, force=True, expected_created=created)
                if cleanup.get("alive_pids"):
                    raise ToolError("process_cleanup_incomplete", "Orphaned job termination is incomplete; cancellation remains requested.")
            with closing(self.connect()) as db, db:
                db.execute(
                    "UPDATE jobs SET status='cancelled',updated=?,version=version+1 "
                    "WHERE id=? AND cancel_requested=1 AND status IN ('orphaned','interrupted')",
                    (time.time(), job_id),
                )
        return {"ok": True, **self.get(job_id)}

    def output(self, job_id: str, since_byte: int = 0, stderr_since_byte: int = 0,
               delivery: Delivery = "inline") -> dict[str, Any]:
        directory = self.output_dir / job_id
        stdout = directory / "stdout.bin"
        stderr = directory / "stderr.bin"
        # Retention takes the same locks before deleting a terminal row/output
        # pair, closing the row-read -> directory-delete race for job_output.
        with RESOURCE_LOCKS.sync(stdout, stderr):
            raw = self._reconcile([self.raw(job_id)])[0]
            row = self._public(raw)
            encoding = json.loads(raw["spec"])["encoding"]
            final = row["status"] not in {"queued", "running", "orphaned"}
            return {"ok": True, **row,
                    "stdout": deliver_file(stdout, encoding=encoding,
                                           offset=since_byte, delivery=delivery, final=final),
                    "stderr": deliver_file(stderr, encoding=encoding,
                                           offset=stderr_since_byte, delivery=delivery, final=final)}

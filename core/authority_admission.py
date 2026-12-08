"""Joint resource admission and terminal settlement for fresh unified jobs.

The worker still owns the operating-system side effect. SQLite commits only
the durable claim and evidence boundaries; it cannot transact external effects.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from core.authority_schema import require_preview
from core.errors import ToolError
from core.jobs import QUEUE_TIMEOUT_ERROR, ClaimResult, JobStore, job_resource_claims
from core.resource_claims import (
    _claim_covers,
    _parse_resource_capability,
    make_resource_capability,
    native_resource_owner_alive,
    resource_capability,
)
from core.windows_job import NativeOwnershipRequiredError
from core.workflow_store import _RESOURCE_CAPABILITY_SQL, WorkflowStore, _now, _runtime_policy_fingerprint


class UnifiedJobAdmission:
    """One fresh worker's request; never release an inherited parent capability."""

    def __init__(
        self, jobs: JobStore, resources: WorkflowStore, job_id: str, worker_pid: int, worker_created: float,
    ) -> None:
        if not jobs.unified_authority or jobs.path.resolve() != resources.path.resolve():
            raise ValueError("Unified admission requires one prepared authority.")
        self.jobs = jobs
        self.resources = resources
        self.job_id = job_id
        self.worker_pid = worker_pid
        self.worker_created = worker_created
        self.request_id = f"native-resource-{uuid.uuid4().hex}"
        self.owner_token = f"native-owner-{worker_pid}-{worker_created:.6f}-{uuid.uuid4().hex}"
        self.capability = make_resource_capability(self.request_id, self.owner_token, jobs.path)
        self.wait_started: float | None = None

    def _begin(self, db: sqlite3.Connection) -> None:
        main = next(row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main")
        if not main or Path(main).resolve() != self.jobs.path.resolve() or db.in_transaction:
            raise RuntimeError("Unified admission requires its own idle database connection.")
        require_preview(db)
        db.execute("BEGIN IMMEDIATE")

    def _release(self, db: sqlite3.Connection) -> bool:
        return self.resources._release_resource_request_locked(db, self.request_id, owner_token=self.owner_token)


    def _reserve(self, db: sqlite3.Connection, spec: dict[str, Any], limit: int) -> dict[str, Any]:
        previous = db.execute(
            "SELECT a.request_id,a.owner_token,r.state FROM authority_job_admissions a "
            "JOIN workflow_resource_requests r ON r.request_id=a.request_id WHERE a.job_id=?",
            (self.job_id,),
        ).fetchone()
        if previous is not None and previous["request_id"] != self.request_id:
            state = previous["state"]
            if state == "pending" and native_resource_owner_alive(previous["owner_token"]) is False:
                if self.resources._release_resource_request_locked(
                    db, previous["request_id"], owner_token=previous["owner_token"],
                ):
                    state = "released"
                else:
                    state = "quarantined"
            if state != "released":
                return {"admitted": False, "reason": "resource_quarantined" if state != "pending" else "resource_conflict"}
            db.execute("DELETE FROM authority_job_admissions WHERE job_id=?", (self.job_id,))
        result = self.resources._reserve_resource_claims(
            db, request_id=self.request_id, owner_token=self.owner_token,
            claims=job_resource_claims(spec), category="native.job", active_job_limit=limit,
        )
        db.execute(
            "INSERT INTO authority_job_admissions(job_id,request_id,owner_token,worker_pid,worker_created) "
            "VALUES (?,?,?,?,?) ON CONFLICT(job_id) DO NOTHING",
            (self.job_id, self.request_id, self.owner_token, self.worker_pid, self.worker_created),
        )
        return result

    def claim(self, db: sqlite3.Connection, *, launch_token: str | None, limit: int) -> ClaimResult:
        self.jobs._reconcile_active_rows(db)
        self._begin(db)
        try:
            row = db.execute("SELECT spec,queue_deadline FROM jobs WHERE id=?", (self.job_id,)).fetchone()
            if row is None:
                raise ToolError("job_not_found", "Unknown job_id.")
            spec = json.loads(row["spec"])
            if spec.get("_resource_capability"):
                raise ToolError("unified_admission_inherited", "Fresh admission cannot own a parent resource.")
            decision: dict[str, Any] = {}

            def reserve() -> bool:
                nonlocal decision
                if self.wait_started is None:
                    self.wait_started = time.monotonic()
                decision = self._reserve(db, spec, limit)
                return decision["admitted"] is True

            result = self.jobs._claim_for_execution_locked(
                db, self.job_id, worker_pid=self.worker_pid, worker_created=self.worker_created,
                max_running=limit, launch_token=launch_token, reserve=reserve,
            )
            if result == "terminal":
                self._release(db)
            elif result == "wait":
                # A failed claim after an admitted reservation cannot leave an
                # active resource while its job is queued.
                if decision.get("admitted") is True:
                    self._release(db)
                    raise RuntimeError("Joint claim did not commit")
                if decision and self._should_stop(spec, decision):
                    result = self._stop_wait(db, row, launch_token, decision)
            db.commit()
            return result
        except BaseException:
            db.rollback()
            raise

    def _should_stop(self, spec: dict[str, Any], decision: dict[str, Any]) -> bool:
        return decision.get("reason") in {
            "resource_quarantined", "resource_policy_incompatible", "resource_request_terminal",
        } or (self.wait_started is not None and time.monotonic() - self.wait_started >= float(spec["timeout_sec"]))

    def _stop_wait(
        self, db: sqlite3.Connection, row: sqlite3.Row, launch_token: str | None, decision: dict[str, Any],
    ) -> ClaimResult:
        reason = decision.get("reason") or "resource_admission_timeout"
        now = time.time()
        expired = row["queue_deadline"] is not None and now >= float(row["queue_deadline"])
        db.execute(
            "UPDATE jobs SET status=?,error=?,launch_token=NULL,launch_started=NULL,updated=?,version=version+1 "
            "WHERE id=? AND status='queued' AND launch_token IS ?",
            ("timed_out" if expired else "failed", QUEUE_TIMEOUT_ERROR if expired else reason, now, self.job_id, launch_token),
        )
        self._release(db)
        return "terminal"

    @contextmanager
    def context(self) -> Iterator[str]:
        # On normal exit the caller must settle the terminal state and resource
        # together. On ambiguous failure retain quarantine, never release it.
        with resource_capability(self.capability):
            try:
                yield self.capability
            except NativeOwnershipRequiredError:
                raise
            except BaseException:
                self.resources.quarantine_resource_request(
                    self.request_id, owner_token=self.owner_token, reason="managed_effect_or_cleanup_unresolved",
                )
                raise

    def finish(
        self, db: sqlite3.Connection, *, status: str, exit_code: int | None = None, error: str | None = None,
    ) -> None:
        if status not in {"succeeded", "failed", "cancelled", "timed_out"}:
            raise ValueError("Invalid unified job terminal status.")
        self._begin(db)
        try:
            row = db.execute(
                "SELECT status,worker_pid,worker_created,dispatch_phase FROM jobs WHERE id=?", (self.job_id,),
            ).fetchone()
            if (
                row is None or row["worker_pid"] != self.worker_pid or row["worker_created"] != self.worker_created
                or (row["status"] != "running" and not (
                    row["status"] == status and status in {"cancelled", "timed_out"} and row["dispatch_phase"] == "pending"
                ))
            ):
                raise ToolError("unified_job_owner_mismatch", "The worker no longer owns this job.")
            if db.execute(
                "SELECT 1 FROM authority_job_admissions WHERE job_id=? AND request_id=? AND owner_token=? "
                "AND worker_pid=? AND worker_created=?",
                (self.job_id, self.request_id, self.owner_token, self.worker_pid, self.worker_created),
            ).fetchone() is None:
                raise ToolError("unified_job_owner_mismatch", "The worker no longer owns the linked resource.")
            released = self._release(db)
            if not released:
                status = "failed"
                error = error or "Resource ownership remains unresolved."
            db.execute(
                "UPDATE jobs SET status=?,exit_code=?,error=?,updated=?,version=version+1 WHERE id=?",
                (status, exit_code, error, time.time(), self.job_id),
            )
            db.commit()
        except BaseException:
            db.rollback()
            raise

def claim_inherited_job(
    jobs: JobStore, resources: WorkflowStore, db: sqlite3.Connection, job_id: str, *,
    worker_pid: int, worker_created: float, launch_token: str | None, limit: int,
) -> ClaimResult:
    """Check a persisted parent's grant and claim the child in one transaction."""
    main = next(row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main")
    if not jobs.unified_authority or not main or not (
        Path(main).resolve() == jobs.path.resolve() == resources.path.resolve()
    ) or db.in_transaction:
        raise RuntimeError("Inherited admission requires the shared idle authority.")
    require_preview(db)
    jobs._reconcile_active_rows(db)
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT spec FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ToolError("job_not_found", "Unknown job_id.")
        spec = json.loads(row["spec"])
        rejected = False

        def reserve() -> bool:
            nonlocal rejected
            try:
                request, owner, path = _parse_resource_capability(spec["_resource_capability"])
                if path.resolve() != jobs.path.resolve() or (
                    owner.startswith("native-owner-") and native_resource_owner_alive(owner) is not True
                ):
                    rejected = True
                    return False
                active = db.execute(
                    _RESOURCE_CAPABILITY_SQL, (request, owner, _runtime_policy_fingerprint(), _now()),
                ).fetchone()
                parents = resources._resource_claims_for_request(db, request) if active is not None else ()
                rejected = not all(
                    any(_claim_covers(parent, child) for parent in parents) for child in job_resource_claims(spec)
                )
                return not rejected
            except (KeyError, TypeError, ValueError, ToolError):
                rejected = True
                return False

        result = jobs._claim_for_execution_locked(
            db, job_id, worker_pid=worker_pid, worker_created=worker_created, max_running=limit,
            launch_token=launch_token, reserve=reserve,
        )
        if result == "wait" and rejected:
            db.execute(
                "UPDATE jobs SET status='failed',error='resource_capability_invalid',"
                "launch_token=NULL,launch_started=NULL,updated=?,version=version+1 "
                "WHERE id=? AND status='queued' AND launch_token IS ?",
                (time.time(), job_id, launch_token),
            )
            result = "terminal"
        db.commit()
        return result
    except BaseException:
        db.rollback()
        raise

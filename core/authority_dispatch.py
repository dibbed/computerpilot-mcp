"""Atomic job/resource dispatch boundary for the explicit shared-file preview."""
from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path

from core.authority_schema import require_preview
from core.errors import ToolError
from core.jobs import JobStore
from core.resource_claims import DispatchAttempt, _parse_resource_capability, native_resource_owner_alive
from core.workflow_store import WorkflowStore


def begin_unified_job_dispatch(
    store: JobStore, authority: WorkflowStore, db: sqlite3.Connection, job_id: str,
    *, capability: str, worker_pid: int, worker_created: float,
) -> tuple[bool, DispatchAttempt | None]:
    request, owner, path = _parse_resource_capability(capability)
    main = next(row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main")
    if (
        not store.unified_authority or not main
        or not (store.path.resolve() == authority.path.resolve() == path.resolve() == Path(main).resolve())
    ):
        raise ToolError("unified_authority_mismatch", "Job and resource dispatch must share one prepared authority.")
    require_preview(db)
    if db.in_transaction:
        raise RuntimeError("Unified dispatch requires an idle connection.")
    dispatch_id = uuid.uuid4().hex
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT spec FROM jobs WHERE id=?", (job_id,)).fetchone()
        inherited = json.loads(row["spec"]).get("_resource_capability") if row else None
        owned = not inherited
        if owned:
            binding = db.execute(
                "SELECT 1 FROM authority_job_admissions WHERE job_id=? AND request_id=? AND owner_token=? "
                "AND worker_pid=? AND worker_created=?",
                (job_id, request, owner, worker_pid, worker_created),
            ).fetchone()
            if binding is None:
                raise ToolError("unified_job_owner_mismatch", "Dispatch requires its exact linked resource.")
        elif inherited != capability:
            raise ToolError("unified_job_owner_mismatch", "Dispatch requires the persisted parent capability.")
        admitted = store._mark_may_dispatch_locked(db, job_id, worker_pid=worker_pid, worker_created=worker_created)
        if not admitted:
            terminal = db.execute(
                "SELECT 1 FROM jobs WHERE id=? AND worker_pid=? AND worker_created=? "
                "AND status IN ('cancelled','timed_out') AND dispatch_phase='pending'",
                (job_id, worker_pid, worker_created),
            ).fetchone()
            if owned and terminal is not None:
                authority._release_resource_request_locked(db, request, owner_token=owner)
            db.commit()
            return False, None
        if owner.startswith("native-owner-") and native_resource_owner_alive(owner) is not True:
            raise ToolError("resource_capability_invalid", "Dispatch owner identity is no longer live.")
        if not authority._begin_resource_dispatch_locked(db, request, owner_token=owner, dispatch_id=dispatch_id):
            raise ToolError("resource_dispatch_record_failed", "Unified dispatch could not persist current ownership evidence.")
        db.commit()
        return True, DispatchAttempt(authority, request, owner, dispatch_id)
    except BaseException:
        db.rollback()
        raise

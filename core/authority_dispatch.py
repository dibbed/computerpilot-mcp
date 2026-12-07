"""Atomic job/resource dispatch boundary for the explicit shared-file preview."""
from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

from core.authority_schema import require_preview
from core.errors import ToolError
from core.jobs import JobStore
from core.resource_claims import DispatchAttempt, _parse_resource_capability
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
        admitted = store._mark_may_dispatch_locked(db, job_id, worker_pid=worker_pid, worker_created=worker_created)
        if not admitted:
            db.commit()
            return False, None
        if not authority._begin_resource_dispatch_locked(db, request, owner_token=owner, dispatch_id=dispatch_id):
            raise ToolError("resource_dispatch_record_failed", "Unified dispatch could not persist current ownership evidence.")
        db.commit()
        return True, DispatchAttempt(authority, request, owner, dispatch_id)
    except BaseException:
        db.rollback()
        raise

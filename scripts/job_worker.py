"""One durable job worker; never replays an already claimed job."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Any

import psutil

from core.audit import audit_action
from core.authority_admission import UnifiedJobAdmission, claim_inherited_job
from core.authority_dispatch import begin_unified_job_dispatch
from core.config import SETTINGS
from core.errors import ToolError
from core.executor import _creation_flags
from core.jobs import QUEUE_TIMEOUT_ERROR, JobStore, job_resource_claims
from core.process_ownership import OwnedProcess, spawn_owned_process, wait_for_owned_process
from core.resource_claims import (
    RESOURCE_CAPABILITY_ENV,
    DispatchAttempt,
    _parse_resource_capability,
    begin_owned_dispatch,
    managed_resource_claims,
    resource_capability,
    resource_requires_native_ownership,
    validate_resource_capability,
)
from core.timings import invocation_trace, timing_span
from core.windows_job import NativeOwnershipRequiredError
from core.workflow_store import WorkflowStore


def _poll_interval(elapsed: float) -> float:
    """Poll cancellation frequently at first, then back off for long jobs."""
    if elapsed < 2.0:
        return 0.2
    if elapsed < 30.0:
        return 0.5
    return 1.0


def _admission_poll_interval(attempt: int) -> float:
    """Back off queued workers cheaply while keeping slot handoff responsive."""
    return min(0.1 * (2 ** min(attempt, 3)), 1.0)


def _capacity_process_identities(pid: int, created: float | None) -> list[tuple[int, float]]:
    if created is None:
        return []
    identities = [(pid, created)]
    try:
        parent = psutil.Process(pid)
        if abs(parent.create_time() - created) >= 0.01:
            return []
        for child in parent.children(recursive=True):
            try:
                identities.append((child.pid, child.create_time()))
            except psutil.Error:
                continue
    except (psutil.Error, OSError):
        pass
    return identities


def _kick_successor(store: JobStore) -> None:
    try:
        from core.job_scheduler import ensure_job_scheduler
        from core.jobs import JobStore as SchedulerStore
        ensure_job_scheduler(SchedulerStore(store.path, initialize=False))
    except Exception:
        pass


class _DbCancellationEvent(threading.Event):
    """Read a durable cancellation flag during resource-admission waits."""

    def __init__(self, db: sqlite3.Connection, job_id: str) -> None:
        super().__init__()
        self._db = db
        self._job_id = job_id

    def is_set(self) -> bool:
        row = self._db.execute("SELECT cancel_requested FROM jobs WHERE id=?", (self._job_id,)).fetchone()
        return row is None or bool(row[0])


def _row(db: sqlite3.Connection, job_id: str) -> dict[str, Any]:
    row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise RuntimeError("Durable job disappeared while its worker was running.")
    return dict(row)


def _update(db: sqlite3.Connection, job_id: str, **values: Any) -> None:
    values["updated"] = time.time()
    assignment = ",".join(f"{key}=?" for key in values)
    with db:
        db.execute(
            f"UPDATE jobs SET {assignment},version=version+1 WHERE id=?",
            (*values.values(), job_id),
        )


def _begin_job_dispatch(
    store: JobStore, authority: WorkflowStore, db: sqlite3.Connection, job_id: str,
    capability: str, worker_created: float,
) -> tuple[bool, DispatchAttempt | None]:
    if store.unified_authority:
        return begin_unified_job_dispatch(
            store, authority, db, job_id, capability=capability,
            worker_pid=os.getpid(), worker_created=worker_created,
        )
    dispatch = begin_owned_dispatch(authority)
    admitted = store.mark_may_dispatch(job_id, worker_pid=os.getpid(), worker_created=worker_created, db=db)
    return admitted, dispatch


def _claim_job(
    store: JobStore, db: sqlite3.Connection, job_id: str, launch_token: str | None, worker_created: float,
) -> tuple[bool, UnifiedJobAdmission | None]:
    reservation = None
    inherited_authority = None
    if store.unified_authority:
        authority = WorkflowStore(store.resource_authority_path, recover=False)
        if json.loads(_row(db, job_id)["spec"]).get("_resource_capability"):
            inherited_authority = authority
        else:
            os.environ.pop(RESOURCE_CAPABILITY_ENV, None)
            reservation = UnifiedJobAdmission(store, authority, job_id, os.getpid(), worker_created)
    attempt = 0
    while True:
        if reservation is not None:
            claim = reservation.claim(db, launch_token=launch_token, limit=SETTINGS.max_running_jobs)
        elif inherited_authority is not None:
            claim = claim_inherited_job(
                store, inherited_authority, db, job_id, worker_pid=os.getpid(), worker_created=worker_created,
                launch_token=launch_token, limit=SETTINGS.max_running_jobs,
            )
        else:
            claim = store.claim_for_execution(
                job_id, worker_pid=os.getpid(), worker_created=worker_created,
                max_running=SETTINGS.max_running_jobs, launch_token=launch_token, db=db,
            )
        if claim == "claimed":
            return True, reservation
        if claim == "terminal":
            return False, None
        time.sleep(_admission_poll_interval(attempt))
        attempt += 1


def _finish_job(
    db: sqlite3.Connection, job_id: str, reservation: UnifiedJobAdmission | None, *,
    status: str, exit_code: int | None = None, error: str | None = None,
) -> None:
    if reservation is not None:
        reservation.finish(db, status=status, exit_code=exit_code, error=error)
    else:
        _update(db, job_id, status=status, exit_code=exit_code, error=error)


def _enter_job_resources(
    stack: ExitStack, reservation: UnifiedJobAdmission | None, store: JobStore, db: sqlite3.Connection,
    job_id: str, spec: dict[str, Any], admission_timeout: float,
) -> str:
    if reservation is not None:
        return stack.enter_context(reservation.context())
    return stack.enter_context(managed_resource_claims(
        job_resource_claims(spec), category="native.job", timeout_sec=admission_timeout,
        db_path=store.resource_authority_path, quarantine_on_error=True,
        cancel_event=_DbCancellationEvent(db, job_id), active_job_limit=SETTINGS.max_running_jobs,
    ))


def _finish_rejected_dispatch(
    db: sqlite3.Connection, job_id: str, reservation: UnifiedJobAdmission | None,
) -> None:
    if reservation is None:
        return
    row = _row(db, job_id)
    if row["status"] not in {"cancelled", "timed_out"}:
        raise ToolError("unified_dispatch_rejected", "Unified dispatch rejected without a terminal boundary.")
    # The barrier committed release (or quarantine) with the terminal state.


def run(path: Path, job_id: str, launch_token: str | None = None) -> None:
    store = JobStore(path, initialize=False)
    process: OwnedProcess | None = None
    # The worker owns one SQLite connection for its lifetime. Short transactions
    # keep WAL readers/writers independent while avoiding a connection per poll.
    with closing(store.connect()) as db, ExitStack() as tracing:
        try:
            metadata = json.loads(_row(db, job_id)["spec"]).get("_trace")
        except Exception:
            metadata = None
        tracing.enter_context(invocation_trace(metadata, new=True))
        tracing.enter_context(timing_span("job_worker", metadata={"job_id": job_id}))
        worker_created = psutil.Process().create_time()
        claimed, reservation = _claim_job(store, db, job_id, launch_token, worker_created)
        if not claimed:
            _kick_successor(store)
            return
        resource_stack: ExitStack | None = None
        queue_limited_admission = False
        try:
            row = _row(db, job_id)
            if row["cancel_requested"]:
                _finish_job(db, job_id, reservation, status="cancelled")
                _kick_successor(store)
                return
            spec = json.loads(row["spec"])
            resource_stack = ExitStack()
            inherited_capability = spec.get("_resource_capability")
            if inherited_capability is not None:
                if not isinstance(inherited_capability, str) or not inherited_capability:
                    raise ToolError("resource_capability_invalid", "Internal resource capability is malformed.")
                resource_stack.enter_context(resource_capability(inherited_capability))
            admission_timeout = float(spec["timeout_sec"])
            if row["queue_deadline"] is not None:
                remaining = float(row["queue_deadline"]) - time.time()
                queue_limited_admission = remaining <= admission_timeout
                admission_timeout = max(0.001, min(admission_timeout, remaining))
            capability = _enter_job_resources(
                resource_stack, reservation, store, db, job_id, spec, admission_timeout,
            )
            resource_authority = validate_resource_capability(capability, ())
            directory = store.output_dir / job_id
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = spec["encoding"]
            env[RESOURCE_CAPABILITY_ENV] = capability
            require_native = resource_requires_native_ownership(capability, resource_authority)
            with (directory / "stdout.bin").open("ab") as stdout, (directory / "stderr.bin").open("ab") as stderr:
                # Preflight precedes the final no-effect boundary. In the
                # shared-file preview the job phase and resource ledger commit
                # together; the split layout keeps its established ordering.
                admitted, dispatch = _begin_job_dispatch(
                    store, resource_authority, db, job_id, capability, worker_created,
                )
                if not admitted:
                    if dispatch is not None:
                        dispatch.settle()
                    resource_stack.close()
                    resource_stack = None
                    _finish_rejected_dispatch(db, job_id, reservation)
                    _kick_successor(store)
                    return
                started = time.monotonic()
                deadline = started + float(spec["timeout_sec"])
                try:
                    with timing_span("process_spawn", metadata={"job_id": job_id}):
                        process = spawn_owned_process(
                            spec["command"],
                            cwd=spec["cwd"],
                            env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=stdout,
                            stderr=stderr,
                            creationflags=_creation_flags(),
                            require_native=require_native,
                        )
                except (FileNotFoundError, NativeOwnershipRequiredError):
                    # These spawn failures precede execution of user code.
                    # Other failures retain the unresolved dispatch evidence.
                    if dispatch is not None:
                        dispatch.settle()
                    resource_stack.close()
                    resource_stack = None
                    raise
                if dispatch is not None:
                    dispatch.record(process)
                try:
                    created = psutil.Process(process.pid).create_time()
                    # Popen still identifies the original child. If it exited
                    # during lookup, psutil may have observed a reused PID.
                    if process.poll() is not None:
                        created = None
                except (psutil.Error, OSError):
                    created = None
                _update(db, job_id, pid=process.pid, pid_created=created)
                status = "succeeded"
                capacity_identities = [(process.pid, created)] if created is not None else []

                def cancelled() -> bool:
                    row = db.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
                    if row is None:
                        raise RuntimeError("Durable job disappeared while its worker was running.")
                    return bool(row[0])

                with timing_span("process_execution", metadata={"job_id": job_id}):
                    code, reason = wait_for_owned_process(
                        process, started=started, deadline=deadline,
                        is_cancelled=cancelled, poll_interval=_poll_interval, clock=time.monotonic,
                    )
                    if reason is not None:
                        status = reason
                        audit_action(
                            "job_terminate_process_tree",
                            target=str(process.pid),
                            details={"job_id": job_id, "reason": status},
                        )
                        capacity_identities = _capacity_process_identities(process.pid, created)
                        cleanup = process.terminate_tree(force=True)
                        if cleanup.get("alive_pids"):
                            raise ToolError("process_cleanup_incomplete", "Process-tree cleanup did not stop every child.")
                        code = process.wait(timeout=5)
                if status == "succeeded" and code != 0:
                    status = "failed"
                process.close_ownership()
                if dispatch is not None:
                    dispatch.settle()
                for capacity_pid, capacity_created in capacity_identities:
                    resource_authority.release_process_capacity(capacity_pid, capacity_created)
                resource_id, resource_owner, _ = _parse_resource_capability(capability)
                resource_authority.settle_owned_descendant_dispatches(
                    resource_id, owner_token=resource_owner, identities=capacity_identities,
                )
                resource_authority.release_dead_resource_capacity(
                    resource_id,
                    owner_token=resource_owner,
                    settle_timeout_sec=1.5 if getattr(process, "ownership_backend", None) == "windows_job" else 0.0,
                )
            stack, resource_stack = resource_stack, None
            stack.close()
            _finish_job(db, job_id, reservation, status=status, exit_code=code)
        except BaseException as exc:
            error = exc.message if isinstance(exc, ToolError) else type(exc).__name__
            if resource_stack is not None:
                stack, resource_stack = resource_stack, None
                try:
                    stack.__exit__(type(exc), exc, exc.__traceback__)
                except Exception as resource_error:
                    error += f"; resource quarantine failed ({type(resource_error).__name__})"
            if process is not None:
                try:
                    if process.poll() is None:
                        audit_action(
                            "job_terminate_process_tree",
                            target=str(process.pid),
                            details={"job_id": job_id, "reason": "worker_error"},
                        )
                        process.terminate_tree(force=True)
                except Exception as cleanup_error:
                    error += f"; termination cleanup failed ({type(cleanup_error).__name__})"
                try:
                    process.close_ownership()
                except Exception as cleanup_error:
                    error += f"; ownership cleanup failed ({type(cleanup_error).__name__})"
            try:
                cancelled_during_admission = isinstance(exc, ToolError) and exc.code == "resource_admission_cancelled"
                expired_during_admission = (
                    queue_limited_admission and isinstance(exc, ToolError) and exc.code == "resource_admission_timeout"
                )
                status = "cancelled" if cancelled_during_admission else "timed_out" if expired_during_admission else "failed"
                _finish_job(
                    db, job_id, reservation, status=status,
                    error=None if cancelled_during_admission else QUEUE_TIMEOUT_ERROR if expired_during_admission else error,
                )
            except sqlite3.Error:
                # Recovery path only: a broken worker connection must still make
                # the terminal state visible if the database itself is reachable.
                if reservation is None:
                    store.update(job_id, status="failed", error=error)
                else:
                    raise
        finally:
            if resource_stack is not None:
                resource_stack.close()
    _kick_successor(store)


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)

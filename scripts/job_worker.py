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
from core.config import SETTINGS
from core.errors import ToolError
from core.executor import _creation_flags
from core.jobs import QUEUE_TIMEOUT_ERROR, JobStore, job_resource_claims
from core.process_ownership import OwnedProcess, spawn_owned_process
from core.resource_claims import (
    RESOURCE_CAPABILITY_ENV,
    _parse_resource_capability,
    current_resource_capability,
    managed_resource_claims,
    resource_capability,
    resource_requires_native_ownership,
    validate_resource_capability,
)
from core.timings import invocation_trace, timing_span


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
        admission_attempt = 0
        while True:
            claim = store.claim_for_execution(
                job_id,
                worker_pid=os.getpid(),
                worker_created=worker_created,
                max_running=SETTINGS.max_running_jobs,
                launch_token=launch_token,
                db=db,
            )
            if claim == "claimed":
                break
            if claim == "terminal":
                _kick_successor(store)
                return
            time.sleep(_admission_poll_interval(admission_attempt))
            admission_attempt += 1
        resource_stack: ExitStack | None = None
        queue_limited_admission = False
        try:
            row = _row(db, job_id)
            if row["cancel_requested"]:
                _update(db, job_id, status="cancelled")
                _kick_successor(store)
                return
            spec = json.loads(row["spec"])
            resource_stack = ExitStack()
            inherited_capability = spec.get("_resource_capability")
            if inherited_capability is not None:
                if not isinstance(inherited_capability, str) or not inherited_capability:
                    raise ToolError("resource_capability_invalid", "Internal resource capability is malformed.")
                resource_stack.enter_context(resource_capability(inherited_capability))
            has_parent_capability = current_resource_capability() is not None
            admission_timeout = float(spec["timeout_sec"])
            if row["queue_deadline"] is not None:
                remaining = float(row["queue_deadline"]) - time.time()
                queue_limited_admission = remaining <= admission_timeout
                admission_timeout = max(0.001, min(admission_timeout, remaining))
            capability = resource_stack.enter_context(
                managed_resource_claims(
                    job_resource_claims(spec),
                    category="native.job",
                    timeout_sec=admission_timeout,
                    db_path=path.parent / "workflows.sqlite3",
                    quarantine_on_error=True,
                    cancel_event=_DbCancellationEvent(db, job_id),
                )
            )
            resource_authority = validate_resource_capability(capability, ())
            directory = store.output_dir / job_id
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = spec["encoding"]
            env[RESOURCE_CAPABILITY_ENV] = capability
            if not store.mark_may_dispatch(job_id, worker_pid=os.getpid(), worker_created=worker_created, db=db):
                resource_stack.close()
                resource_stack = None
                _kick_successor(store)
                return
            with (directory / "stdout.bin").open("ab") as stdout, (directory / "stderr.bin").open("ab") as stderr:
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
                            require_native=resource_requires_native_ownership(capability, resource_authority),
                        )
                except FileNotFoundError:
                    # Popen rejected the executable before creating a child: no
                    # external effect is possible and the fresh job claim must not
                    # quarantine unrelated writers. Other spawn failures stay fenced.
                    resource_stack.close()
                    resource_stack = None
                    raise
                try:
                    created = psutil.Process(process.pid).create_time()
                    # Popen still identifies the original child. If it exited
                    # during lookup, psutil may have observed a reused PID.
                    if process.poll() is not None:
                        created = None
                except (psutil.Error, OSError):
                    created = None
                # A fresh native job owns its claim and its process tree. Keep
                # the recovery marker in the resource store as well as the job
                # row. Never overwrite a parent capability's dispatch identity.
                if not has_parent_capability and created is not None:
                    resource_id, resource_owner, _ = _parse_resource_capability(capability)
                    if not resource_authority.record_resource_dispatch(
                        resource_id, owner_token=resource_owner, process_pid=process.pid, process_created=created,
                    ):
                        raise ToolError("resource_dispatch_record_failed", "Could not persist native job dispatch identity.")
                _update(db, job_id, pid=process.pid, pid_created=created)
                started = time.monotonic()
                deadline = started + spec["timeout_sec"]
                status = "succeeded"
                capacity_identities = [(process.pid, created)] if created is not None else []
                code: int | None = None
                with timing_span("process_execution", metadata={"job_id": job_id}):
                    while code is None:
                        now = time.monotonic()
                        row = db.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
                        if row is None:
                            raise RuntimeError("Durable job disappeared while its worker was running.")
                        cancelled = bool(row[0])
                        if cancelled or now >= deadline:
                            status = "cancelled" if cancelled else "timed_out"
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
                            break
                        wait_for = min(_poll_interval(now - started), max(deadline - now, 0.001))
                        try:
                            code = process.wait(timeout=wait_for)
                        except subprocess.TimeoutExpired:
                            code = None
                if status == "succeeded" and code != 0:
                    status = "failed"
                process.close_ownership()
                for capacity_pid, capacity_created in capacity_identities:
                    resource_authority.release_process_capacity(capacity_pid, capacity_created)
                resource_id, resource_owner, _ = _parse_resource_capability(capability)
                resource_authority.release_dead_resource_capacity(
                    resource_id,
                    owner_token=resource_owner,
                    settle_timeout_sec=1.5 if getattr(process, "ownership_backend", None) == "windows_job" else 0.0,
                )
            stack, resource_stack = resource_stack, None
            stack.close()
            _update(db, job_id, status=status, exit_code=code)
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
                _update(
                    db, job_id, status=status,
                    error=None if cancelled_during_admission else QUEUE_TIMEOUT_ERROR if expired_during_admission else error,
                )
            except sqlite3.Error:
                # Recovery path only: a broken worker connection must still make
                # the terminal state visible if the database itself is reachable.
                store.update(job_id, status="failed", error=error)
        finally:
            if resource_stack is not None:
                resource_stack.close()
    _kick_successor(store)


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)

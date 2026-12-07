"""Subprocess execution with optional output limits and disk-backed capture."""

from __future__ import annotations

import atexit
import copy
import io
import locale
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Literal, cast

import psutil

from core.artifacts import Delivery, deliver_stream
from core.errors import ToolError
from core.process_ownership import OwnedProcess, spawn_owned_process, wait_for_owned_process
from core.resource_claims import (
    RESOURCE_CAPABILITY_ENV,
    DispatchAttempt,
    ResourceClaim,
    begin_owned_dispatch,
    current_resource_capability,
    managed_resource_claims,
    resource_requires_native_ownership,
    settle_owned_child_capacity,
)
from core.timings import timing_span
from core.windows_job import NativeOwnershipRequiredError

OutputMode = Literal["head", "tail", "both"]
SPOOL_MEMORY_BYTES = 1_048_576


class OutputCapture:
    """Thread-safe capture with optional limits and a 1 MiB memory spool."""

    def __init__(self, limit: int | None, mode: OutputMode) -> None:
        self.limit = max(limit, 0) if limit is not None else None
        self.mode = mode
        self.total = 0
        self._head = bytearray()
        self._tail = bytearray()
        self._spool: tempfile.SpooledTemporaryFile[bytes] | None = (
            tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES, mode="w+b") if self.limit is None else None
        )
        self._closed = False
        self.read_error: str | None = None
        self._deliveries: dict[tuple, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        with self._lock:
            if self._closed:
                return
            self.total += len(chunk)
            if self.limit is None:
                assert self._spool is not None
                self._spool.write(chunk)
                return
            if self.limit == 0:
                return
            if self.mode == "head":
                remaining = self.limit - len(self._head)
                if remaining > 0:
                    self._head.extend(chunk[:remaining])
                return
            if self.mode == "tail":
                self._tail.extend(chunk)
                if len(self._tail) > self.limit:
                    del self._tail[: len(self._tail) - self.limit]
                return
            head_limit = self.limit // 2
            tail_limit = self.limit - head_limit
            remaining = head_limit - len(self._head)
            if remaining > 0:
                self._head.extend(chunk[:remaining])
            self._tail.extend(chunk)
            if len(self._tail) > tail_limit:
                del self._tail[: len(self._tail) - tail_limit]

    def result(self, encoding: str, *, since_byte: int | None = None, delivery: Delivery = "inline", final: bool = True) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("Output capture is closed.")
            if self.limit is None:
                assert self._spool is not None
                key = (
                    self.total,
                    since_byte or 0,
                    encoding,
                    delivery,
                    final,
                    os.getenv("MCP_INLINE_SOFT_LIMIT_BYTES"),
                    os.getenv("MCP_INLINE_HARD_LIMIT_BYTES"),
                    os.getenv("MCP_PREVIEW_BYTES"),
                )
                cached = self._deliveries.get(key)
                if cached is not None and Path(cached["path"]).is_file():
                    return copy.deepcopy(cached)
                try:
                    result = deliver_stream(
                        cast(BinaryIO, self._spool),
                        encoding=encoding,
                        total=self.total,
                        offset=since_byte or 0,
                        delivery=delivery,
                        final=final,
                    )
                    if "path" in result:
                        if len(self._deliveries) >= 8:
                            self._deliveries.pop(next(iter(self._deliveries)))
                        self._deliveries[key] = result
                    return copy.deepcopy(result)
                finally:
                    self._spool.seek(0, os.SEEK_END)
            elif since_byte is not None:
                raise ToolError("cursor_requires_full_capture", "since_byte requires capture_limit=null.")
            elif self.mode == "head":
                payload = bytes(self._head)
            elif self.mode == "tail":
                payload = bytes(self._tail)
            elif self.total <= self.limit:
                overlap = max(len(self._head) + len(self._tail) - self.total, 0)
                payload = bytes(self._head + self._tail[overlap:])
            else:
                marker = b"\n...<truncated>...\n"
                if self.limit <= len(marker):
                    payload = marker[: self.limit]
                else:
                    content_limit = self.limit - len(marker)
                    head_limit = content_limit // 2
                    tail_limit = content_limit - head_limit
                    tail = self._tail[-tail_limit:] if tail_limit else b""
                    payload = bytes(self._head[:head_limit]) + marker + bytes(tail)
            total = self.total
        result = deliver_stream(io.BytesIO(payload), encoding=encoding, total=len(payload), delivery=delivery)
        result.update(total_bytes=total, truncated=self.limit is not None and total > self.limit)
        return result

    @property
    def spooled_to_disk(self) -> bool:
        with self._lock:
            return bool(self._spool is not None and getattr(self._spool, "_rolled", False))

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._spool is not None:
                self._spool.close()


def _read_pipe(pipe: BinaryIO | None, capture: OutputCapture) -> None:
    if pipe is None:
        return
    try:
        read_available = getattr(pipe, "read1", pipe.read)
        while True:
            chunk = read_available(65_536)
            if not chunk:
                break
            capture.feed(chunk)
    except Exception as exc:
        capture.read_error = f"{type(exc).__name__}: {exc}"
    finally:
        pipe.close()


def _creation_flags() -> int:
    if os.name != "nt":
        return 0
    return int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) | int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _process_env(extra: dict[str, str] | None) -> dict[str, str]:
    env = os.environ.copy()
    if extra:
        env.update({
            str(key): str(value) for key, value in extra.items()
            if str(key).casefold() != RESOURCE_CAPABILITY_ENV.casefold()
        })
    capability = current_resource_capability()
    if capability is not None:
        env[RESOURCE_CAPABILITY_ENV] = capability
    return env


def terminate_process_tree(
    pid: int, *, force: bool, include_children: bool = True, expected_created: float | None = None,
) -> dict[str, Any]:
    """Terminate one process tree and report exactly which PIDs were affected."""

    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess as exc:
        raise ToolError("process_not_found", f"Process {pid} does not exist.") from exc
    if expected_created is not None:
        try:
            if abs(parent.create_time() - expected_created) >= 0.01 or not parent.is_running():
                return {"targeted_pids": [], "terminated_pids": [], "alive_pids": []}
        except psutil.NoSuchProcess:
            return {"targeted_pids": [], "terminated_pids": [], "alive_pids": []}
        except psutil.Error as exc:
            raise ToolError("process_identity_unavailable", f"Cannot verify process {pid} before termination.") from exc
    processes = parent.children(recursive=True) if include_children else []
    processes.append(parent)
    targeted = [process.pid for process in processes]
    for process in reversed(processes):
        try:
            process.kill() if force else process.terminate()
        except psutil.NoSuchProcess:
            pass
    gone, alive = psutil.wait_procs(processes, timeout=3.0)
    if alive and not force:
        for process in alive:
            try:
                process.kill()
            except psutil.NoSuchProcess:
                pass
        gone_after, alive = psutil.wait_procs(alive, timeout=2.0)
        gone.extend(gone_after)
    return {
        "targeted_pids": targeted,
        "terminated_pids": sorted({process.pid for process in gone}),
        "alive_pids": sorted({process.pid for process in alive}),
    }


def run_bounded(
    command: Sequence[str],
    *,
    cwd: Path,
    timeout_sec: float,
    stdout_limit: int | None = None,
    stderr_limit: int | None = None,
    output_mode: OutputMode = "tail",
    env: dict[str, str] | None = None,
    stdin_text: str | None = None,
    encoding: str | None = None,
    delivery: Delivery = "inline",
    require_native: bool = False,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Execute without shell expansion and optionally limit each output stream.

    ``cancel_event`` lets an owner (for example a cancelled MCP request) stop the
    owned process tree without waiting for the command timeout to expire.
    """

    if not command or not command[0]:
        raise ToolError("invalid_command", "An executable is required.")
    if not cwd.is_dir():
        raise ToolError("invalid_cwd", f"Working directory does not exist: {cwd}")
    if cancel_event is not None and cancel_event.is_set():
        raise ToolError("command_cancelled", "The command was cancelled before dispatch.")
    chosen_encoding = encoding or locale.getpreferredencoding(False) or "utf-8"
    stdout = OutputCapture(stdout_limit, output_mode)
    stderr = OutputCapture(stderr_limit, output_mode)
    process: OwnedProcess | None = None
    dispatch: DispatchAttempt | None = None
    try:
        started = time.perf_counter()
        execution_started = time.monotonic()
        deadline = execution_started + timeout_sec
        native_required = resource_requires_native_ownership() or require_native
        dispatch = begin_owned_dispatch()
        try:
            if cancel_event is not None and cancel_event.is_set():
                if dispatch is not None:
                    dispatch.settle()
                raise ToolError("command_cancelled", "The command was cancelled before dispatch.")
            with timing_span("process_spawn"):
                process = spawn_owned_process(
                    command,
                    cwd=cwd,
                    env=_process_env(env),
                    stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=_creation_flags(),
                    require_native=native_required,
                )
        except (FileNotFoundError, NativeOwnershipRequiredError):
            if dispatch is not None:
                dispatch.settle()
            raise
        if dispatch is not None:
            dispatch.record(process)
        stdout_thread = threading.Thread(target=_read_pipe, args=(process.stdout, stdout), daemon=True)
        stderr_thread = threading.Thread(target=_read_pipe, args=(process.stderr, stderr), daemon=True)
        stdout_thread.start()
        stderr_thread.start()
        stdin_thread = None
        stdin_failed = False
        if stdin_text is not None and (pipe := process.stdin) is not None:
            data = stdin_text.encode(chosen_encoding, errors="replace")

            def write_stdin() -> None:
                nonlocal stdin_failed
                try:
                    with pipe:
                        pipe.write(data)
                except BrokenPipeError:
                    pass
                except OSError:
                    stdin_failed = True

            # A child can leave the input pipe full. Keep enforcing the deadline while it writes.
            stdin_thread = threading.Thread(target=write_stdin, daemon=True)
            stdin_thread.start()
        with timing_span("process_execution"):
            exit_code, reason = wait_for_owned_process(
                process, started=execution_started, deadline=deadline,
                is_cancelled=lambda: cancel_event is not None and cancel_event.is_set(),
                poll_interval=lambda _: 0.1,
            )
            if reason is not None:
                cleanup = process.terminate_tree(force=True)
                if cleanup.get("alive_pids"):
                    raise ToolError("process_cleanup_incomplete", "Process-tree cleanup did not stop every child.")
                exit_code = process.wait(timeout=5.0)
        timed_out = reason == "timed_out"
        cancelled = reason == "cancelled"
        # Releasing platform ownership reaps descendants that outlived the root
        # and releases inherited pipe handles before drain.
        process.close_ownership()
        if dispatch is not None:
            dispatch.settle()
        settle_owned_child_capacity(ownership_backend=process.ownership_backend)
        with timing_span("process_drain"):
            stdout_thread.join(timeout=2.0)
            stderr_thread.join(timeout=2.0)
            if stdin_thread is not None:
                stdin_thread.join(timeout=2.0)
                if stdin_thread.is_alive() or stdin_failed:
                    raise ToolError("command_input_incomplete", "The command input pipe did not finish cleanly.")
        capture_complete = not (stdout_thread.is_alive() or stderr_thread.is_alive() or stdout.read_error or stderr.read_error)
        if cancelled:
            raise ToolError("command_cancelled", "The command was cancelled before completion.")
        with timing_span("output_delivery"):
            stdout_result = stdout.result(chosen_encoding, delivery=delivery, final=capture_complete)
            stderr_result = stderr.result(chosen_encoding, delivery=delivery, final=capture_complete)
        return {
            "ok": exit_code == 0 and not timed_out and capture_complete,
            "capture_complete": capture_complete,
            **(
                {"capture_error": stdout.read_error or stderr.read_error or "Output pipes did not drain before deadline."}
                if not capture_complete
                else {}
            ),
            "pid": process.pid,
            "exit_code": exit_code,
            "timed_out": timed_out,
            "process_ownership": process.ownership_backend,
            "duration_ms": round((time.perf_counter() - started) * 1_000, 1),
            "stdout": stdout_result,
            "stderr": stderr_result,
        }
    finally:
        try:
            if process is not None:
                process.close_ownership()
        finally:
            stdout.close()
            stderr.close()


@dataclass(slots=True)
class BackgroundRecord:
    process: OwnedProcess
    stdout: OutputCapture
    stderr: OutputCapture
    stdout_thread: threading.Thread
    stderr_thread: threading.Thread
    ownership_thread: threading.Thread
    started_at: str
    cwd: str
    executable: str
    encoding: str
    settlement: Future[None]
    claim_thread: threading.Thread | None = None
    coordination_error: str | None = None


_BACKGROUND: dict[int, BackgroundRecord] = {}
_BACKGROUND_LOCK = threading.Lock()
_BACKGROUND_PENDING: set[threading.Event] = set()


def _release_background_ownership(
    process: OwnedProcess, settlement: Future[None], dispatch: DispatchAttempt | None,
) -> None:
    """Settle ownership before the resource-lifetime owner releases claims."""
    try:
        try:
            process.wait()
        finally:
            process.close_ownership()
        if dispatch is not None:
            dispatch.settle()
    except BaseException as exc:
        settlement.set_exception(exc)
    else:
        settlement.set_result(None)


def start_background(
    command: Sequence[str],
    *,
    cwd: Path,
    capture_limit: int | None = None,
    output_mode: OutputMode,
    env: dict[str, str] | None = None,
    encoding: str | None = None,
    claims: Sequence[ResourceClaim] | None = None,
    admission_timeout_sec: float = 10.0,
    resource_db: Path | None = None,
) -> dict[str, Any]:
    """Start session-owned work; managed claims last until ownership settles."""
    if not command or not command[0]:
        raise ToolError("invalid_command", "An executable is required.")
    if not cwd.is_dir():
        raise ToolError("invalid_cwd", f"Working directory does not exist: {cwd}")
    if current_resource_capability() is not None:
        raise ToolError(
            "background_nested_unsupported",
            "Background work cannot outlive an inherited resource capability; use a durable job.",
        )
    if claims is None:
        result, _ = _start_background(
            command, cwd=cwd, capture_limit=capture_limit, output_mode=output_mode, env=env, encoding=encoding,
        )
        return result

    ready: Future[dict[str, Any]] = Future()
    requested = tuple(claims)
    cancelled = threading.Event()
    with _BACKGROUND_LOCK:
        _BACKGROUND_PENDING.add(cancelled)

    def lifecycle() -> None:
        record: BackgroundRecord | None = None
        launch_error: Exception | None = None
        try:
            with managed_resource_claims(
                requested, category="native.background", timeout_sec=admission_timeout_sec,
                db_path=resource_db, quarantine_on_error=True, cancel_event=cancelled,
            ):
                try:
                    result, record = _start_background(
                        command, cwd=cwd, capture_limit=capture_limit, output_mode=output_mode,
                        env=env, encoding=encoding, claim_thread=threading.current_thread(), cancel_event=cancelled,
                    )
                except FileNotFoundError as exc:
                    # No executable was spawned. Publish the error only after
                    # the no-effect claim has actually been released.
                    launch_error = exc
                except ToolError as exc:
                    if exc.code not in {"background_start_cancelled", "invalid_command", "invalid_cwd"}:
                        raise
                    launch_error = exc
                else:
                    ready.set_result(result)
                    record.settlement.result()
                    settle_owned_child_capacity(ownership_backend=record.process.ownership_backend)
            if launch_error is not None:
                ready.set_exception(launch_error)
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
            elif record is not None:
                record.coordination_error = getattr(exc, "code", "background_cleanup_unresolved")
        finally:
            with _BACKGROUND_LOCK:
                _BACKGROUND_PENDING.discard(cancelled)

    thread = threading.Thread(target=lifecycle, name="managed-background", daemon=True)
    try:
        thread.start()
    except BaseException:
        with _BACKGROUND_LOCK:
            _BACKGROUND_PENDING.discard(cancelled)
        raise
    return ready.result()


def _start_background(
    command: Sequence[str], *, cwd: Path, capture_limit: int | None, output_mode: OutputMode,
    env: dict[str, str] | None, encoding: str | None, claim_thread: threading.Thread | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[str, Any], BackgroundRecord]:
    if not command or not command[0]:
        raise ToolError("invalid_command", "An executable is required.")
    if not cwd.is_dir():
        raise ToolError("invalid_cwd", f"Working directory does not exist: {cwd}")
    if cancel_event is not None and cancel_event.is_set():
        raise ToolError("background_start_cancelled", "Background start was cancelled before dispatch.")
    chosen_encoding = encoding or locale.getpreferredencoding(False) or "utf-8"
    stdout = OutputCapture(capture_limit, output_mode)
    stderr = OutputCapture(capture_limit, output_mode)
    process: OwnedProcess | None = None
    dispatch: DispatchAttempt | None = None
    try:
        native_required = resource_requires_native_ownership()
        dispatch = begin_owned_dispatch()
        try:
            if cancel_event is not None and cancel_event.is_set():
                if dispatch is not None:
                    dispatch.settle()
                raise ToolError("background_start_cancelled", "Background start was cancelled before dispatch.")
            with timing_span("process_spawn"):
                process = spawn_owned_process(
                    command,
                    cwd=cwd,
                    env=_process_env(env),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=_creation_flags(),
                    require_native=native_required,
                )
        except (FileNotFoundError, NativeOwnershipRequiredError):
            if dispatch is not None:
                dispatch.settle()
            raise
        if dispatch is not None:
            dispatch.record(process)
    except BaseException:
        try:
            if process is not None:
                process.close_ownership()
        finally:
            stdout.close()
            stderr.close()
        raise
    settlement: Future[None] = Future()
    stdout_thread = threading.Thread(target=_read_pipe, args=(process.stdout, stdout), daemon=True)
    stderr_thread = threading.Thread(target=_read_pipe, args=(process.stderr, stderr), daemon=True)
    ownership_thread = threading.Thread(
        target=_release_background_ownership, args=(process, settlement, dispatch), daemon=True,
    )
    started_threads: list[threading.Thread] = []
    try:
        for thread in (stdout_thread, stderr_thread, ownership_thread):
            thread.start()
            started_threads.append(thread)
    except BaseException:
        try:
            process.close_ownership()
            if dispatch is not None and process.poll() is not None:
                dispatch.settle()
        finally:
            for thread in started_threads:
                thread.join(timeout=0.5)
            # A pipe whose reader failed to start has no thread to close it.
            for pipe, reader in ((process.stdout, stdout_thread), (process.stderr, stderr_thread)):
                if pipe is not None and reader not in started_threads:
                    pipe.close()
            stdout.close()
            stderr.close()
        raise
    record = BackgroundRecord(
        process=process,
        stdout=stdout,
        stderr=stderr,
        stdout_thread=stdout_thread,
        stderr_thread=stderr_thread,
        ownership_thread=ownership_thread,
        started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        cwd=str(cwd),
        executable=str(command[0]),
        encoding=chosen_encoding,
        settlement=settlement,
        claim_thread=claim_thread,
    )
    retired: list[BackgroundRecord] = []
    with _BACKGROUND_LOCK:
        cancelled_start = cancel_event is not None and cancel_event.is_set()
        if not cancelled_start:
            previous = _BACKGROUND.get(process.pid)
            _BACKGROUND[process.pid] = record
            finished = [pid for pid, item in _BACKGROUND.items() if item.process.poll() is not None]
            retired = [previous] if previous is not None else []
            for old_pid in finished[:-50]:
                old_record = _BACKGROUND.pop(old_pid, None)
                if old_record is not None:
                    retired.append(old_record)
    if cancelled_start:
        _close_background_record(record)
        record.settlement.result(timeout=5)
        raise ToolError("background_start_cancelled", "Background start was cancelled during dispatch; owned process cleaned up.")
    for old_record in retired:
        _close_background_record(old_record)
    return {
        "ok": True,
        "pid": process.pid,
        "running": True,
        "started_at": record.started_at,
        "cwd": record.cwd,
        "executable": record.executable,
        "capture_limit": capture_limit,
        "process_ownership": process.ownership_backend,
    }, record


def background_output(
    pid: int, *, since_byte: int | None = None, stderr_since_byte: int | None = None, delivery: Delivery = "inline"
) -> dict[str, Any]:
    with _BACKGROUND_LOCK:
        record = _BACKGROUND.get(pid)
    if record is None:
        raise ToolError(
            "output_unavailable",
            f"PID {pid} was not started by this MCP server session.",
            hint="Use process_info for external processes.",
        )
    exit_code = record.process.poll()
    if exit_code is not None:
        record.process.close_ownership()
        record.stdout_thread.join(timeout=0.5)
        record.stderr_thread.join(timeout=0.5)
    with timing_span("output_delivery"):
        stdout_result = record.stdout.result(
            record.encoding,
            since_byte=since_byte,
            delivery=delivery,
            final=not record.stdout_thread.is_alive() and record.stdout.read_error is None,
        )
        stderr_result = record.stderr.result(
            record.encoding,
            since_byte=stderr_since_byte,
            delivery=delivery,
            final=not record.stderr_thread.is_alive() and record.stderr.read_error is None,
        )
    capture_error = record.stdout.read_error or record.stderr.read_error
    if record.coordination_error:
        capture_error = record.coordination_error
    return {
        "ok": capture_error is None,
        **({"capture_error": capture_error} if capture_error else {}),
        "pid": pid,
        "running": exit_code is None,
        "exit_code": exit_code,
        "started_at": record.started_at,
        "process_ownership": record.process.ownership_backend,
        "stdout": stdout_result,
        "stderr": stderr_result,
    }


def _close_background_record(record: BackgroundRecord) -> None:
    try:
        record.process.close_ownership()
    finally:
        record.ownership_thread.join(timeout=0.5)
        if record.claim_thread is not None and record.claim_thread is not threading.current_thread():
            record.claim_thread.join(timeout=5.0)
        record.stdout_thread.join(timeout=0.5)
        record.stderr_thread.join(timeout=0.5)
        record.stdout.close()
        record.stderr.close()


def background_stats() -> dict[str, int]:
    """Return process-local background execution usage without changing ownership."""

    with _BACKGROUND_LOCK:
        records = list(_BACKGROUND.values())
    running = sum(record.process.poll() is None for record in records)
    return {
        "tracked": len(records),
        "running": running,
        "finished_retained": len(records) - running,
    }


def close_background_captures() -> None:
    """Release every spool retained for background-process output."""

    with _BACKGROUND_LOCK:
        for pending in _BACKGROUND_PENDING:
            pending.set()
        records = list(_BACKGROUND.values())
        _BACKGROUND.clear()
    failed: list[BackgroundRecord] = []
    for record in records:
        try:
            _close_background_record(record)
        except Exception:
            record.coordination_error = "background_cleanup_unresolved"
            failed.append(record)
    if failed:
        # Keep unresolved ownership visible; do not overwrite a newer PID record.
        with _BACKGROUND_LOCK:
            for record in failed:
                _BACKGROUND.setdefault(record.process.pid, record)
        raise ToolError("process_cleanup_incomplete", f"Background cleanup failed for {len(failed)} process record(s).")


atexit.register(close_background_captures)

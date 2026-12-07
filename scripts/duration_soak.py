"""Repeat recovery cycles on disposable state with an fsynced, resumable report."""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import subprocess
import time
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

MILESTONES = (3600, 86400, 259200)
SCHEMA = 3


@dataclass(frozen=True)
class Progress:
    cycles: int = 0
    elapsed_sec: float = 0.0
    sessions: int = 0
    peak_rss_growth_bytes: int = 0
    milestones: frozenset[int] = frozenset()
    workflow_rows: int = 0
    job_rows: int = 0


def _record(path: Path, payload: dict[str, object]) -> None:
    encoded = json.dumps(payload, sort_keys=True, allow_nan=False)
    with path.open("a", encoding="utf-8") as output:
        output.write(encoded + "\n")
        output.flush()
        os.fsync(output.fileno())
    print(encoded, flush=True)


def _read_record(line: str) -> dict[str, Any]:
    if len(line) > 1024 * 1024 or not line.endswith("\n"):
        raise ValueError("Incomplete or oversized duration journal record")
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ValueError("Invalid duration journal record")
    return value


def read_progress(report: Path, source: str, duration: float, interval: float, authority_mode: str = "split") -> Progress:
    """Only resume at a fully recorded cycle boundary, never replay a partial cycle."""
    with report.open(encoding="utf-8") as stream:
        first = _read_record(stream.readline())
        if (
            first.get("event") != "duration_started" or first.get("schema_version") != SCHEMA
            or first.get("source_commit") != source or first.get("duration_sec") != duration
            or first.get("interval_sec") != interval or first.get("authority_mode") != authority_mode
        ):
            raise ValueError("Duration journal source, parameters or schema do not match")
        progress = Progress()
        pending = False
        paused = False
        for line in stream:
            record = _read_record(line)
            event = record.get("event")
            if event == "session_started":
                if pending or record.get("session") != progress.sessions + 1 or record.get("cycles") != progress.cycles:
                    raise ValueError("Invalid session boundary")
                if record.get("elapsed_sec") != progress.elapsed_sec:
                    raise ValueError("Session elapsed accounting mismatch")
                progress = replace(progress, sessions=progress.sessions + 1)
                paused = False
            elif event == "cycle_started":
                if (pending or paused or progress.sessions == 0 or record.get("cycle") != progress.cycles + 1
                        or record.get("session") != progress.sessions):
                    raise ValueError("Invalid cycle boundary")
                pending = True
            elif event == "cycle_completed":
                elapsed = record.get("elapsed_sec")
                peak = record.get("peak_sampled_rss_growth_bytes")
                if (
                    not pending or record.get("cycle") != progress.cycles + 1 or record.get("session") != progress.sessions
                    or not isinstance(elapsed, (int, float)) or not math.isfinite(elapsed)
                    or elapsed < progress.elapsed_sec or not isinstance(peak, int) or peak < progress.peak_rss_growth_bytes
                    or not isinstance(record.get("result"), dict) or record["result"].get("ok") is not True
                    or record["result"].get("authority_mode") != authority_mode
                ):
                    raise ValueError("Invalid completed cycle")
                result = record["result"]
                jobs = record.get("job_retention")
                workflows = result.get("workflow_total_after_cleanup")
                job_rows = jobs.get("remaining_terminal_rows") if isinstance(jobs, dict) else None
                if (
                    not isinstance(workflows, int) or not 0 <= workflows <= 50
                    or not isinstance(job_rows, int) or not 0 <= job_rows <= 100
                    or result.get("leaked_leases") != 0 or result.get("orphan_events") != 0
                    or result.get("orphan_operations") != 0
                ):
                    raise ValueError("Invalid completed cycle invariants")
                progress = replace(progress, cycles=progress.cycles + 1, elapsed_sec=float(elapsed),
                                   peak_rss_growth_bytes=peak, workflow_rows=workflows, job_rows=job_rows)
                pending = False
            elif event == "milestone_completed":
                seconds = record.get("seconds")
                if (
                    pending or paused or not isinstance(seconds, int) or seconds not in MILESTONES or seconds in progress.milestones
                    or seconds > duration or seconds > progress.elapsed_sec
                    or record.get("source_commit") != source or record.get("cycles") != progress.cycles
                ):
                    raise ValueError("Invalid milestone")
                progress = replace(progress, milestones=progress.milestones | {seconds})
            elif event == "session_paused":
                if (
                    pending or paused or progress.sessions == 0 or record.get("session") != progress.sessions
                    or record.get("cycles") != progress.cycles or record.get("elapsed_sec") != progress.elapsed_sec
                ):
                    raise ValueError("Invalid completed pause boundary")
                paused = True
            elif event == "duration_completed":
                raise ValueError("Duration run already completed")
            else:
                raise ValueError("Unknown duration journal event")
        if pending:
            raise ValueError("A cycle was interrupted; preserve state for inspection, do not replay automatically")
        return progress


def verify_resume_state(root: Path, progress: Progress, authority_mode: str = "split") -> None:
    """Compare the persisted synthetic database state with the last completed cycle."""
    from core.state_paths import unlinked_regular_file

    if progress.cycles == 0:
        if any(path.name not in {".duration.lock", "duration-report.jsonl"} for path in root.iterdir()):
            raise ValueError("Unrecorded state exists before first completed cycle")
        return
    state = root / "authority" if authority_mode == "unified-preview" else root
    from core.authority_schema import state_database

    checks = (
        ("workflows", "workflows", progress.workflow_rows, (
            "SELECT 1 FROM workflows WHERE state IN ('queued','running','cancelling','uncertain','reconciling')",
            "SELECT 1 FROM workflow_leases",
            "SELECT 1 FROM workflow_resource_requests WHERE state IN ('pending','active','quarantined')",
            "SELECT 1 FROM runtime_capacity_requests WHERE state IN ('pending','active','quarantined')",
            "SELECT 1 FROM workflow_operations WHERE state IN ('running','uncertain','reconciling','unresolvable')",
        )),
        ("jobs", "jobs", progress.job_rows, (
            "SELECT 1 FROM jobs WHERE status NOT IN ('succeeded','failed','cancelled','timed_out','interrupted')",
            "SELECT 1 FROM jobs WHERE launch_token IS NOT NULL",
        )),
    )
    for component, table, count, statements in checks:
        path = state_database(state, authority_mode, component)
        if not unlinked_regular_file(path):
            raise ValueError("Completed-cycle database is missing or unsafe")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("Resume database integrity check failed")
            if db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] != count:
                raise ValueError("Resume database row count differs from the completed cycle")
            if any(db.execute(statement + " LIMIT 1").fetchone() is not None for statement in statements):
                raise ValueError("Resume database contains active or unresolved state")


def _clean_source() -> str:
    checkout = Path(__file__).resolve().parent.parent
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=normal"], cwd=checkout,
        check=True, capture_output=True, text=True, timeout=15,
    ).stdout
    if status.strip():
        raise ValueError("Duration soak requires a clean source checkout, including untracked files")
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=checkout, check=True, capture_output=True, text=True, timeout=15,
    ).stdout.strip()


def _prepare_environment(root: Path, authority_mode: str) -> None:
    for name in list(os.environ):
        if name.startswith(("MCP_", "COMPUTERPILOT_")):
            os.environ.pop(name, None)
    state = root / "authority" if authority_mode == "unified-preview" else root
    os.environ.update(MCP_RUNTIME_STATE_DIR=str(state), MCP_RUNTIME_MEMORY_DIR=str(state / "memory"),
                      MCP_STATE_DIR=str(state / "tunnel-state"), MCP_AUTHORITY_MODE=authority_mode)


def _run_session(
    root: Path, source: str, duration: float, interval: float, *,
    resume: bool, authority_mode: str = "split", segment_sec: float | None = None,
) -> None:
    import psutil

    from core.authority_schema import state_database
    from core.job_retention import JobHistoryPolicy, cleanup_job_history
    from scripts.workflow_soak import _run_soak_cycle

    report = root / "duration-report.jsonl"
    state = root / "authority" if authority_mode == "unified-preview" else root
    if resume:
        progress = read_progress(report, source, duration, interval, authority_mode)
        verify_resume_state(root, progress, authority_mode)
    else:
        if any(path.name != ".duration.lock" for path in root.iterdir()):
            raise ValueError("Duration soak requires a dedicated empty root")
        with report.open("x", encoding="utf-8"):
            pass
        progress = Progress()
        if authority_mode == "unified-preview":
            from scripts.prepare_unified_authority import prepare_empty

            prepare_empty(state)
        _record(report, {"event": "duration_started", "schema_version": SCHEMA, "source_commit": source,
                         "duration_sec": duration, "interval_sec": interval, "authority_mode": authority_mode, "started_unix": time.time()})
    cycle = progress.cycles
    elapsed = progress.elapsed_sec
    session = progress.sessions + 1
    _record(report, {"event": "session_started", "session": session, "cycles": cycle, "elapsed_sec": elapsed,
                     "started_unix": time.time(), "mode": "cumulative" if session > 1 else "single_session"})
    milestones = [seconds for seconds in MILESTONES if seconds <= duration and seconds not in progress.milestones]
    started = time.monotonic()
    process = psutil.Process()
    initial_rss = process.memory_info().rss
    peak_rss = initial_rss
    peak_growth = progress.peak_rss_growth_bytes

    def record_milestones() -> None:
        while milestones and elapsed >= milestones[0]:
            _record(report, {"event": "milestone_completed", "seconds": milestones.pop(0), "elapsed_sec": elapsed,
                             "cycles": cycle, "source_commit": source, "sessions": session})

    record_milestones()
    target = min(duration, progress.elapsed_sec + segment_sec) if segment_sec is not None else duration
    while elapsed < target:
        _record(report, {"event": "cycle_started", "cycle": cycle + 1, "session": session})
        result = _run_soak_cycle(state, workflows=30, failures=4, uncertain=4, restarts=2, durable_jobs=8,
                                 cycle=cycle, close_failed_fixtures=True, authority_mode=authority_mode)
        if result["workflow_total_after_cleanup"] > 50:
            raise RuntimeError("Synthetic workflow history exceeded its retention bound")
        cleanup = cleanup_job_history(state_database(state, authority_mode, "jobs"), state / "jobs",
                                      JobHistoryPolicy(0, 100, 64 * 1024 * 1024, 1))
        if cleanup.errors or not cleanup.quota_satisfied or cleanup.remaining_terminal_rows > 100:
            raise RuntimeError("Job history retention failed during duration soak")
        peak_rss = max(peak_rss, process.memory_info().rss)
        peak_growth = max(peak_growth, peak_rss - initial_rss)
        if peak_growth > 256 * 1024 * 1024:
            raise RuntimeError("Duration soak RSS growth exceeded 256 MiB")
        cycle += 1
        elapsed = progress.elapsed_sec + time.monotonic() - started
        _record(report, {"event": "cycle_completed", "cycle": cycle, "session": session, "elapsed_sec": elapsed,
                         "result": result, "job_retention": cleanup.to_dict(),
                         "peak_sampled_rss_growth_bytes": peak_growth,
                         "segment_peak_sampled_rss_growth_bytes": peak_rss - initial_rss})
        record_milestones()
        if elapsed < target:
            time.sleep(min(interval, target - elapsed))
    if elapsed < duration:
        _record(report, {"event": "session_paused", "cycles": cycle, "session": session, "elapsed_sec": elapsed})
        return
    _record(report, {"ok": True, "event": "duration_completed", "cycles": cycle, "source_commit": source,
                     "duration_sec": duration, "elapsed_sec": elapsed, "sessions": session,
                     "continuous": session == 1, "authority_mode": authority_mode})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--duration-sec", required=True, type=float)
    parser.add_argument("--interval-sec", default=5.0, type=float)
    parser.add_argument("--resume", action="store_true", help="Resume cumulative time at a completed cycle boundary")
    parser.add_argument("--authority-mode", choices=("split", "unified-preview"), default="split")
    parser.add_argument("--segment-sec", type=float, help="Pause at a completed cycle after this session duration")
    args = parser.parse_args()
    if not math.isfinite(args.duration_sec) or not 0 < args.duration_sec <= 72 * 3600:
        parser.error("duration must be in (0, 259200] seconds")
    if not math.isfinite(args.interval_sec) or not 0 <= args.interval_sec <= 60:
        parser.error("interval must be in [0, 60] seconds")
    if args.segment_sec is not None and (not math.isfinite(args.segment_sec) or not 0 < args.segment_sec <= args.duration_sec):
        parser.error("segment must be positive and no longer than the duration target")
    try:
        source = _clean_source()
        root = args.root.resolve()
        if not args.resume and root.exists() and any(path.name != ".duration.lock" for path in root.iterdir()):
            raise ValueError("Duration soak requires a dedicated empty root")
        root.mkdir(parents=True, exist_ok=True)
        _prepare_environment(root, args.authority_mode)
        from core.file_lock import exclusive_file_lock
        from core.state_paths import unlinked_regular_file

        lock = root / ".duration.lock"
        report = root / "duration-report.jsonl"
        if lock.exists() and not unlinked_regular_file(lock):
            raise ValueError("Unsafe duration lock path")
        if args.resume and not unlinked_regular_file(report):
            raise ValueError("Resume requires an existing regular duration report")
        with exclusive_file_lock(lock, timeout_sec=0):
            _run_session(root, source, args.duration_sec, args.interval_sec, resume=args.resume,
                         authority_mode=args.authority_mode, segment_sec=args.segment_sec)
    except (ValueError, OSError, subprocess.SubprocessError, TimeoutError, sqlite3.Error) as exc:
        parser.exit(1, f"Duration soak refused or interrupted: {type(exc).__name__}: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

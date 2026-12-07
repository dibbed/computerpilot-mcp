"""Run repeated workflow recovery cycles on one disposable state root."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import time
from pathlib import Path


def _record(path: Path, payload: dict[str, object]) -> None:
    encoded = json.dumps(payload, sort_keys=True)
    with path.open("a", encoding="utf-8") as output:
        output.write(encoded + "\n")
        output.flush()
        os.fsync(output.fileno())
    print(encoded, flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--duration-sec", required=True, type=float)
    parser.add_argument("--interval-sec", default=5.0, type=float)
    args = parser.parse_args()
    if not math.isfinite(args.duration_sec) or not 0 < args.duration_sec <= 72 * 3600:
        parser.error("duration must be in (0, 259200] seconds")
    if not math.isfinite(args.interval_sec) or not 0 <= args.interval_sec <= 60:
        parser.error("interval must be in [0, 60] seconds")
    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        parser.error("duration soak requires a dedicated empty root")

    # A durable parent may export a capability for live state. Do not inherit
    # any runtime configuration into this isolated verification process.
    for name in list(os.environ):
        if name.startswith(("MCP_", "COMPUTERPILOT_")):
            os.environ.pop(name, None)
    os.environ["MCP_RUNTIME_STATE_DIR"] = str(root)
    os.environ["MCP_RUNTIME_MEMORY_DIR"] = str(root / "memory")
    os.environ["MCP_STATE_DIR"] = str(root / "tunnel-state")

    import psutil

    from core.job_retention import JobHistoryPolicy, cleanup_job_history
    from scripts.workflow_soak import _run_soak_cycle

    checkout = Path(__file__).resolve().parent.parent
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=normal"], cwd=checkout,
        check=True, capture_output=True, text=True, timeout=15,
    ).stdout
    if status.strip():
        parser.error("duration soak requires a clean source checkout, including untracked files")
    source = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=checkout,
        check=True, capture_output=True, text=True, timeout=15,
    ).stdout.strip()
    report = root / "duration-report.jsonl"
    with report.open("x", encoding="utf-8"):
        pass
    started = time.monotonic()
    _record(report, {
        "event": "duration_started", "source_commit": source,
        "duration_sec": args.duration_sec, "started_unix": time.time(),
    })
    milestones = [seconds for seconds in (3600, 86400, 259200) if seconds <= args.duration_sec]
    process = psutil.Process()
    initial_rss = process.memory_info().rss
    peak_rss = initial_rss
    cycle = 0
    while True:
        result = _run_soak_cycle(
            root, workflows=30, failures=4, uncertain=4,
            restarts=2, durable_jobs=8, cycle=cycle, close_failed_fixtures=True,
        )
        if result["workflow_total_after_cleanup"] > 50:
            raise RuntimeError("Synthetic workflow history exceeded its retention bound")
        cleanup = cleanup_job_history(
            root / "jobs.sqlite3", root / "jobs",
            JobHistoryPolicy(0, 100, 64 * 1024 * 1024, 1),
        )
        if cleanup.errors or not cleanup.quota_satisfied or cleanup.remaining_terminal_rows > 100:
            raise RuntimeError("job history retention failed during duration soak")
        peak_rss = max(peak_rss, process.memory_info().rss)
        if peak_rss - initial_rss > 256 * 1024 * 1024:
            raise RuntimeError("duration soak RSS growth exceeded 256 MiB")
        cycle += 1
        elapsed = time.monotonic() - started
        _record(report, {
            "event": "cycle_completed", "cycle": cycle, "elapsed_sec": elapsed,
            "result": result, "job_retention": cleanup.to_dict(),
            "peak_sampled_rss_growth_bytes": peak_rss - initial_rss,
        })
        while milestones and elapsed >= milestones[0]:
            _record(report, {
                "event": "milestone_completed", "seconds": milestones.pop(0),
                "elapsed_sec": elapsed, "cycles": cycle, "source_commit": source,
            })
        if elapsed >= args.duration_sec:
            break
        time.sleep(min(args.interval_sec, max(0, args.duration_sec - elapsed)))

    _record(report, {
        "ok": True, "event": "duration_completed", "cycles": cycle,
        "source_commit": source, "duration_sec": args.duration_sec,
        "elapsed_sec": time.monotonic() - started,
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

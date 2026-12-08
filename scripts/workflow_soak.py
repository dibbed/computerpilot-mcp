"""Deterministic local soak gate for durable workflow correctness."""

from __future__ import annotations

import argparse
import gc
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

from core.authority_schema import state_database
from core.jobs import JobStore, same_process
from core.resource_claims import path_claim
from core.workflow_models import OperationState
from core.workflow_reconciliation import reconcile_operation
from core.workflow_retention import WorkflowHistoryPolicy, cleanup_workflow_history
from core.workflows import NATIVE_ONLY_ROUTING, StepDefinition, WorkflowDefinition, WorkflowExecutor, WorkflowState, WorkflowStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_TERMINAL_JOBS = {"succeeded", "failed", "cancelled", "timed_out", "interrupted"}


def _storage_breakdown(database: Path) -> dict[str, int]:
    paths = {
        "main": database,
        "wal": Path(f"{database}-wal"),
        "shm": Path(f"{database}-shm"),
    }
    sizes: dict[str, int] = {}
    for name, path in paths.items():
        try:
            sizes[name] = path.stat().st_size if path.is_file() else 0
        except OSError:
            sizes[name] = 0
    sizes["total"] = sum(sizes.values())
    return sizes


def _storage_bytes(database: Path) -> int:
    return _storage_breakdown(database)["total"]


def _expire_lease(database: Path, workflow_id: str) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE workflow_leases SET expires_at = '2000-01-01T00:00:00.000+00:00' WHERE workflow_id = ?",
            (workflow_id,),
        )


def _process_reopen(database: Path) -> int:
    code = (
        "import sys; from pathlib import Path; "
        "from core.workflows import WorkflowStore; "
        "print(WorkflowStore(Path(sys.argv[1])).health_summary()['workflow_total'])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(database)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "workflow reopen subprocess failed")
    return int(result.stdout.strip().splitlines()[-1])


def _process_mcp_restart(state_root: Path) -> dict[str, Any]:
    state_root.mkdir(parents=True, exist_ok=True)
    code = """
import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path

import core.config as config

state_root = Path(sys.argv[1])
settings = replace(config.SETTINGS, state_dir=state_root, memory_dir=state_root / "memory", tool_profile="full")
config.SETTINGS = settings

import core.heartbeat as heartbeat
import core.resource_health as resource_health

heartbeat.SETTINGS = settings
resource_health.SETTINGS = settings

import core.registry as registry
from mcp import Client

registry.SETTINGS = settings

async def run():
    async with Client(registry.create_server()) as client:
        response = await client.call_tool("server_health", {})
        if response.is_error:
            raise RuntimeError("server_health failed during soak restart")
        payload = response.structured_content or {}
        print(json.dumps({
            "tool_count": payload.get("tool_count"),
            "unique_tool_names": payload.get("unique_tool_names"),
            "health_status": payload.get("health_status"),
            "workflow_total": payload.get("workflow_total"),
        }, separators=(",", ":")))

asyncio.run(run())
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(state_root)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "MCP restart smoke failed")
    try:
        payload = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise RuntimeError("MCP restart smoke returned invalid output") from exc
    tool_count = payload.get("tool_count")
    if not isinstance(tool_count, int) or tool_count <= 0:
        raise RuntimeError(f"MCP restart returned invalid tool count: {tool_count!r}")
    if payload.get("unique_tool_names") is not True:
        raise RuntimeError("MCP restart registered duplicate tool names")
    if os.name == "nt" and tool_count != 157:
        raise RuntimeError(f"MCP restart registered {tool_count} tools instead of 157 on Windows")
    return payload


def _run_jobs(root: Path, count: int, *, cycle: int = 0, authority_mode: str = "split") -> dict[str, Any]:
    if count <= 0:
        return {"submitted": 0, "succeeded": 0, "active": 0}
    store = JobStore(state_database(root, authority_mode, "jobs"))
    jobs: list[dict[str, Any]] = []
    markers = [root / f"result-{cycle}-{index}.txt" for index in range(count)]
    for index, marker in enumerate(markers):
        jobs.append(
            store.submit(
                [sys.executable, "-c", "from pathlib import Path;import sys;Path(sys.argv[1]).open('x').write('ok')", str(marker)],
                root,
                30,
                f"workflow-soak-{cycle}-{index}",
                "utf-8",
                queue_timeout_sec=max(60, count * 5),
                parallel_resources=(path_claim(marker, "write"),),
            )
        )
    succeeded = 0
    deadline = time.monotonic() + max(90, count * 10)
    ids = [str(job["job_id"]) for job in jobs]
    try:
        for job in jobs:
            current = job
            job_id = str(current["job_id"])
            while str(current["status"]) not in _TERMINAL_JOBS:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("Soak durable job deadline expired")
                current = store.wait(job_id, int(current["version"]), min(5, remaining))
            if current["status"] == "succeeded":
                succeeded += 1
        # Terminal DB state may precede the worker's final bookkeeping.
        while time.monotonic() < deadline:
            rows = [store.raw(job_id) for job_id in ids]
            if all(not same_process(row["worker_pid"], row["worker_created"]) for row in rows):
                break
            time.sleep(.05)
        else:
            raise RuntimeError("Soak durable workers did not settle")
        health = WorkflowStore(state_database(root, authority_mode, "workflows"), recover=False).health_summary()
        if any(health[key] for key in ("active_resource_request_count", "pending_resource_request_count",
                                       "quarantined_resource_request_count")):
            raise RuntimeError("Soak left unresolved resource claims")
    finally:
        for job_id in ids:
            if store.get(job_id)["status"] not in _TERMINAL_JOBS:
                store.cancel(job_id)
    if succeeded == count:
        if any(not marker.is_file() or marker.read_text(encoding="utf-8") != "ok" for marker in markers):
            raise RuntimeError("Soak durable job effect verification failed")
        for marker in markers:
            marker.unlink()
    with sqlite3.connect(store.path) as connection:
        active = int(
            connection.execute(
                "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running','orphaned')"
            ).fetchone()[0]
        )
    return {"submitted": count, "succeeded": succeeded, "active": active}


def run_soak(
    root: Path,
    *,
    workflows: int = 300,
    failures: int = 30,
    uncertain: int = 10,
    restarts: int = 3,
    durable_jobs: int = 5,
) -> dict[str, Any]:
    if workflows < 10:
        raise ValueError("workflows must be at least 10")
    if failures < 0 or uncertain < 0 or failures + uncertain >= workflows:
        raise ValueError("failures and uncertain counts must leave at least one successful workflow")
    if restarts < 1:
        raise ValueError("restarts must be positive")

    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("Soak requires a dedicated empty root; existing state will not be modified.")
    return _run_soak_cycle(
        root, workflows=workflows, failures=failures, uncertain=uncertain,
        restarts=restarts, durable_jobs=durable_jobs, cycle=0,
    )


def _run_soak_cycle(
    root: Path, *, workflows: int, failures: int, uncertain: int,
    restarts: int, durable_jobs: int, cycle: int, close_failed_fixtures: bool = False, authority_mode: str = "split",
) -> dict[str, Any]:
    """Internal cycle; callers must own a dedicated disposable root."""
    database = state_database(root, authority_mode, "workflows")

    process = psutil.Process()
    rss_before = process.memory_info().rss
    store = WorkflowStore(database)
    prior_count = store.health_summary()["workflow_total"]
    expected_count = prior_count + workflows
    success_target = root / "ready.txt"
    success_target.write_text("ready\n", encoding="utf-8")
    success_count = workflows - failures - uncertain

    success_definition = WorkflowDefinition(
        "soak-success",
        (StepDefinition("check", "check_file", {"path": str(success_target)}),),
    )
    for index in range(success_count):
        created = store.create(
            success_definition,
            idempotency_key=f"soak-success-{cycle}-{index}",
            initial_state=WorkflowState.QUEUED,
        )
        result = WorkflowExecutor(store, route_planner=NATIVE_ONLY_ROUTING).execute(
            str(created["workflow_id"]),
            owner_id=f"soak-success-{index}",
        )
        if result["state"] != "completed":
            raise RuntimeError(f"success workflow ended as {result['state']}")

    failed_fixtures_closed = 0
    for index in range(failures):
        missing = root / f"missing-{index}.txt"
        created = store.create(
            WorkflowDefinition(
                "soak-failure",
                (StepDefinition("check", "check_file", {"path": str(missing), "exists": True}),),
            ),
            idempotency_key=f"soak-failure-{cycle}-{index}",
            initial_state=WorkflowState.QUEUED,
        )
        result = WorkflowExecutor(store, route_planner=NATIVE_ONLY_ROUTING).execute(
            str(created["workflow_id"]),
            owner_id=f"soak-failure-{index}",
        )
        if result["state"] != "failed":
            raise RuntimeError(f"failure workflow ended as {result['state']}")
        if close_failed_fixtures:
            # Only synthetic failed workflows created by this cycle are closed.
            # Real failed workflows are resumable and must not be pruned implicitly.
            closed = store.request_cancel(
                str(created["workflow_id"]), int(result["version"]),
                reason="Synthetic soak failure verified; no further retry requested.",
            )
            if closed["state"] != "cancelled":
                raise RuntimeError("Synthetic failure did not close")
            failed_fixtures_closed += 1

    reconciled = 0
    for index in range(uncertain):
        created = store.create(
            WorkflowDefinition(
                "soak-uncertain",
                (
                    StepDefinition(
                        "check",
                        "check_file",
                        {"path": str(success_target)},
                        postcondition={
                            "kind": "file_exists",
                            "expected": {"path": str(success_target)},
                        },
                    ),
                ),
            ),
            idempotency_key=f"soak-uncertain-{cycle}-{index}",
            initial_state=WorkflowState.QUEUED,
        )
        workflow_id = str(created["workflow_id"])
        lease = store.acquire_lease(workflow_id, f"soak-crash-{index}", 30)
        running = store.transition(
            workflow_id,
            int(created["version"]),
            WorkflowState.RUNNING,
            lease_token=lease.lease_token,
        )
        operation = store.list_operations(workflow_id)["items"][0]
        store.checkpoint_operation(
            str(operation["operation_id"]),
            OperationState.RUNNING,
            lease_token=lease.lease_token,
            increment_attempt=True,
        )
        store.checkpoint_step(
            workflow_id,
            0,
            "running",
            increment_attempt=True,
            lease_token=lease.lease_token,
        )
        if running["state"] != "running":
            raise RuntimeError("failed to establish crash-window workflow")
        _expire_lease(database, workflow_id)
        store = WorkflowStore(database)
        operation = store.list_operations(workflow_id)["items"][0]
        if operation["state"] != "uncertain":
            raise RuntimeError("restart did not convert interrupted operation to uncertain")
        resolved = reconcile_operation(
            store,
            str(operation["operation_id"]),
            expected_version=int(operation["version"]),
        )
        if resolved["workflow"]["state"] != "completed":
            raise RuntimeError("uncertain workflow did not reconcile to completed")
        reconciled += 1

    reopen_counts = [_process_reopen(database) for _ in range(restarts)]
    # Restart the actual MCP runtime against the same disposable workflow
    # authority, not a new empty database that only tests the catalog.
    mcp_restart_checks = [_process_mcp_restart(root) for _ in range(restarts)]
    if any(count != expected_count for count in reopen_counts) or any(
        check["workflow_total"] != expected_count for check in mcp_restart_checks
    ):
        raise RuntimeError("MCP restart did not observe the retained workflow database")
    store = WorkflowStore(database)
    before_cleanup = store.health_summary()
    storage_before_cleanup = _storage_breakdown(database)
    bytes_before_cleanup = storage_before_cleanup["total"]
    cleanup = cleanup_workflow_history(
        database,
        WorkflowHistoryPolicy(
            max_age_days=0,
            max_count=max(50, workflows // 3),
            cleanup_interval_sec=1,
        ),
        now=datetime.now(timezone.utc),
    )
    store = WorkflowStore(database)
    after_cleanup = store.health_summary()
    with sqlite3.connect(database) as connection:
        leaked_leases = int(connection.execute("SELECT COUNT(*) FROM workflow_leases").fetchone()[0])
        orphan_operations = int(
            connection.execute(
                "SELECT COUNT(*) FROM workflow_operations "
                "WHERE workflow_id NOT IN (SELECT workflow_id FROM workflows)"
            ).fetchone()[0]
        )
        orphan_events = int(
            connection.execute(
                "SELECT COUNT(*) FROM workflow_events "
                "WHERE workflow_id NOT IN (SELECT workflow_id FROM workflows)"
            ).fetchone()[0]
        )
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    job_result = _run_jobs(root, durable_jobs, cycle=cycle, authority_mode=authority_mode)
    gc.collect()
    rss_after = process.memory_info().rss
    rss_growth = max(rss_after - rss_before, 0)
    storage_after_cleanup = _storage_breakdown(database)
    bytes_after_cleanup = storage_after_cleanup["total"]

    if cleanup.errors:
        raise RuntimeError("workflow history retention failed during soak")
    if before_cleanup["unresolved_operation_count"] != 0:
        raise RuntimeError("soak left unresolved workflow operations")
    if leaked_leases != 0:
        raise RuntimeError(f"soak leaked {leaked_leases} workflow leases")
    if orphan_operations or orphan_events:
        raise RuntimeError("soak created orphan workflow rows")
    if job_result["active"] != 0 or job_result["succeeded"] != job_result["submitted"]:
        raise RuntimeError("soak left active/failed durable jobs")
    if rss_growth > 256 * 1_048_576:
        raise RuntimeError("soak RSS growth exceeded the 256 MiB safety gate")

    return {
        "ok": True,
        "authority_mode": authority_mode,
        "workflows_requested": workflows,
        "completed": success_count + reconciled,
        "failed": failures,
        "failed_fixtures_closed": failed_fixtures_closed,
        "uncertain_reconciled": reconciled,
        "process_restarts": restarts,
        "reopen_counts": reopen_counts,
        "mcp_restart_checks": mcp_restart_checks,
        "cleanup": cleanup.to_dict(),
        "workflow_total_before_cleanup": before_cleanup["workflow_total"],
        "workflow_total_after_cleanup": after_cleanup["workflow_total"],
        "workflow_db_bytes_before_cleanup": bytes_before_cleanup,
        "workflow_db_bytes_after_cleanup": bytes_after_cleanup,
        "workflow_main_db_bytes_before_cleanup": storage_before_cleanup["main"],
        "workflow_wal_bytes_before_cleanup": storage_before_cleanup["wal"],
        "workflow_shm_bytes_before_cleanup": storage_before_cleanup["shm"],
        "workflow_main_db_bytes_after_cleanup": storage_after_cleanup["main"],
        "workflow_wal_bytes_after_cleanup": storage_after_cleanup["wal"],
        "workflow_shm_bytes_after_cleanup": storage_after_cleanup["shm"],
        "workflow_wal_bytes_delta": storage_after_cleanup["wal"] - storage_before_cleanup["wal"],
        "workflow_db_bytes_per_created_workflow": round(bytes_before_cleanup / expected_count, 3),
        "leaked_leases": leaked_leases,
        "orphan_operations": orphan_operations,
        "orphan_events": orphan_events,
        "durable_jobs": job_result,
        "rss_before_mb": round(rss_before / 1_048_576, 3),
        "rss_after_mb": round(rss_after / 1_048_576, 3),
        "rss_growth_mb": round(rss_growth / 1_048_576, 3),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--workflows", type=int, default=300)
    parser.add_argument("--failures", type=int, default=30)
    parser.add_argument("--uncertain", type=int, default=10)
    parser.add_argument("--restarts", type=int, default=3)
    parser.add_argument("--durable-jobs", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.root is not None:
        result = run_soak(
            args.root,
            workflows=args.workflows,
            failures=args.failures,
            uncertain=args.uncertain,
            restarts=args.restarts,
            durable_jobs=args.durable_jobs,
        )
    else:
        with tempfile.TemporaryDirectory(prefix="workflow-soak-", ignore_cleanup_errors=True) as temporary:
            result = run_soak(
                Path(temporary),
                workflows=args.workflows,
                failures=args.failures,
                uncertain=args.uncertain,
                restarts=args.restarts,
                durable_jobs=args.durable_jobs,
            )
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":") if args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import asyncio
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import psutil
import pytest

from core.authority_dispatch import begin_unified_job_dispatch
from core.authority_schema import UNIFIED_SCHEMA_VERSION
from core.jobs import JobStore
from core.resource_claims import coordination_claim, make_resource_capability, path_claim
from core.workflows import NATIVE_ONLY_ROUTING, StepDefinition, WorkflowDefinition, WorkflowExecutor, WorkflowState, WorkflowStore
from scripts.prepare_unified_authority import prepare_empty


def _seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[JobStore, WorkflowStore, str, str]:
    path = prepare_empty(tmp_path / "preview")
    store = JobStore(path)
    authority = WorkflowStore(path, recover=False)
    monkeypatch.setattr("core.job_scheduler.ensure_job_scheduler", lambda store: None)
    submitted = store.submit([sys.executable, "-c", "print('preview')"], tmp_path, 20, "preview-job", workspace_default=True)
    job_id = submitted["job_id"]
    assert store.claim_for_execution(job_id, worker_pid=os.getpid(), worker_created=psutil.Process().create_time(),
                                     max_running=4) == "claimed"
    request, owner = "test-request", "test-owner"
    assert authority.reserve_resource_claims(request_id=request, owner_token=owner, category="native.job",
                                             claims=(coordination_claim(), path_claim(tmp_path, "write", scope="subtree")))["admitted"]
    return store, authority, job_id, make_resource_capability(request, owner, path)


def test_atomic_dispatch_commits_both_markers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, authority, job, capability = _seed(tmp_path, monkeypatch)
    with closing(store.connect()) as db:
        ok, dispatch = begin_unified_job_dispatch(store, authority, db, job, capability=capability,
                                                  worker_pid=os.getpid(), worker_created=psutil.Process().create_time())
        assert ok and dispatch is not None
        assert db.execute("SELECT dispatch_phase FROM jobs WHERE id=?", (job,)).fetchone()[0] == "may_dispatch"
        assert db.execute("SELECT state FROM resource_dispatch_attempts").fetchone()[0] == "pending"
    assert store.raw(job)["dispatch_phase"] == "may_dispatch"


def test_atomic_dispatch_rolls_back_job_phase_on_ledger_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, authority, job, capability = _seed(tmp_path, monkeypatch)
    with closing(store.connect()) as db, db:
        db.execute("""CREATE TRIGGER reject_dispatch BEFORE INSERT ON resource_dispatch_attempts
                      BEGIN SELECT RAISE(ABORT,'injected ledger failure'); END""")
    with closing(store.connect()) as db:
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            begin_unified_job_dispatch(store, authority, db, job, capability=capability,
                                       worker_pid=os.getpid(), worker_created=psutil.Process().create_time())
        assert not db.in_transaction
        assert db.execute("SELECT COUNT(*) FROM resource_dispatch_attempts").fetchone()[0] == 0
    assert store.raw(job)["dispatch_phase"] == "pending"


def test_cancellation_cannot_leave_uncommitted_dispatch_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, authority, job, capability = _seed(tmp_path, monkeypatch)
    store.cancel(job)
    with closing(store.connect()) as db:
        assert begin_unified_job_dispatch(store, authority, db, job, capability=capability,
                                          worker_pid=os.getpid(), worker_created=psutil.Process().create_time()) == (False, None)
        assert db.execute("SELECT COUNT(*) FROM resource_dispatch_attempts").fetchone()[0] == 0
    assert store.raw(job)["status"] == "cancelled"


def test_real_job_worker_and_workflow_use_one_prepared_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = prepare_empty(tmp_path / "preview")
    store = JobStore(path)
    authority = WorkflowStore(path)
    monkeypatch.setattr("core.job_scheduler.ensure_job_scheduler", lambda store: None)
    fixture = tmp_path / "result.txt"
    submitted = store.submit(
        [sys.executable, "-c", "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('one effect')", str(fixture)],
        tmp_path, 20, "real-preview", workspace_default=True,
    )
    job = submitted["job_id"]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_"))}
    env.update(MCP_RUNTIME_STATE_DIR=str(path.parent), MCP_RUNTIME_MEMORY_DIR=str(path.parent / "memory"))
    subprocess.run([sys.executable, "-m", "scripts.job_worker", str(path), job],
                   cwd=Path(__file__).resolve().parents[1], env=env, check=True, timeout=30)
    assert store.raw(job)["status"] == "succeeded"
    assert fixture.read_text() == "one effect"
    workflow = authority.create(
        WorkflowDefinition("verify-preview", (StepDefinition("check", "check_file", {"path": str(fixture)}),)),
        initial_state=WorkflowState.QUEUED,
    )
    result = WorkflowExecutor(authority, route_planner=NATIVE_ONLY_ROUTING).execute(workflow["workflow_id"], owner_id="test")
    assert result["state"] == "completed"
    health = authority.health_summary()
    assert health["workflow_schema_compatible"] is True
    assert health["active_resource_request_count"] == 0 and health["quarantined_resource_request_count"] == 0
    assert not (path.parent / "jobs.sqlite3").exists()
    assert not (path.parent / "workflows.sqlite3").exists()
    with closing(store.connect()) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == UNIFIED_SCHEMA_VERSION
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM workflows").fetchone()[0] == 1


def test_preview_never_initializes_an_unprepared_authority(tmp_path: Path) -> None:
    path = tmp_path / "authority.sqlite3"
    with pytest.raises(RuntimeError, match="prepared"):
        JobStore(path, initialize=False)
    with pytest.raises(RuntimeError, match="prepared"):
        WorkflowStore(path)
    assert not path.exists()

def test_stdio_preview_uses_shared_authority_for_real_tools(tmp_path: Path) -> None:
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    path = prepare_empty(tmp_path / "stdio-state")
    fixture = tmp_path / "stdio-result.txt"
    checkout = Path(__file__).resolve().parents[1]
    env = {
        "MCP_AUTHORITY_MODE": "unified-preview", "MCP_RUNTIME_STATE_DIR": str(path.parent),
        "MCP_RUNTIME_MEMORY_DIR": str(path.parent / "memory"), "MCP_TOOL_PROFILE": "full",
        "MCP_EXTENSIONS_ENABLED": "0", "MCP_NATIVE_READ_BATCH_ENABLED": "0",
    }

    async def exercise() -> None:
        parameters = StdioServerParameters(command=sys.executable, args=[str(checkout / "main.py")], cwd=checkout, env=env)
        async with Client(stdio_client(parameters), read_timeout_seconds=30) as client:
            response = await client.call_tool("submit_job", {
                "executable": sys.executable, "cwd": str(tmp_path), "idempotency_key": "stdio-preview",
                "args": ["-c", "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('stdio')", str(fixture)],
                "timeout_sec": 20,
            })
            assert not response.is_error, response
            job = response.structured_content["job_id"]
            for _ in range(120):
                status = (await client.call_tool("job_status", {"job_id": job})).structured_content
                if status["status"] in {"succeeded", "failed", "cancelled", "interrupted", "timed_out"}:
                    break
                await asyncio.sleep(.2)
            else:
                pytest.fail("Job did not settle")
            assert status["status"] == "succeeded", status
            assert fixture.read_text() == "stdio"
            created = await client.call_tool("workflow_start", {"definition": {
                "name": "stdio-preview", "steps": [{"name": "check", "action": "check_file", "arguments": {"path": str(fixture)}}],
            }})
            assert not created.is_error, created
            workflow = created.structured_content
            finished = await client.call_tool("workflow_execute", {
                "workflow_id": workflow["workflow_id"], "expected_version": workflow["version"],
            })
            assert not finished.is_error and finished.structured_content["state"] == "completed", finished

    asyncio.run(exercise())
    assert not (path.parent / "jobs.sqlite3").exists()
    assert not (path.parent / "workflows.sqlite3").exists()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM jobs WHERE status='succeeded'").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM workflows WHERE state='completed'").fetchone()[0] == 1
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_preview_rejects_mixed_database_layout(tmp_path: Path) -> None:
    path = prepare_empty(tmp_path / "state")
    with pytest.raises(RuntimeError, match="Split authority"):
        JobStore(path.parent / "jobs.sqlite3")
    with pytest.raises(RuntimeError, match="Split authority"):
        WorkflowStore(path.parent / "workflows.sqlite3")
    (path.parent / "jobs.sqlite3").touch()
    with pytest.raises(RuntimeError, match="Unified authority"):
        JobStore(path)

@pytest.mark.parametrize("commit", [False, True])
def test_real_process_exit_preserves_atomic_barrier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commit: bool) -> None:
    store, _, job, capability = _seed(tmp_path, monkeypatch)
    code = """
import os,sys
from pathlib import Path
from core.jobs import JobStore
from core.resource_claims import _parse_resource_capability
from core.workflow_store import WorkflowStore
from core.authority_dispatch import begin_unified_job_dispatch
path,job,cap,pid,created,commit=sys.argv[1:]
store=JobStore(Path(path),initialize=False)
authority=WorkflowStore(Path(path),recover=False)
db=store.connect()
if commit=='True':
    ok,dispatch=begin_unified_job_dispatch(store,authority,db,job,capability=cap,worker_pid=int(pid),worker_created=float(created))
    assert ok and dispatch is not None
else:
    request,owner,_=_parse_resource_capability(cap)
    db.execute('BEGIN IMMEDIATE')
    assert store._mark_may_dispatch_locked(db,job,worker_pid=int(pid),worker_created=float(created))
    assert authority._begin_resource_dispatch_locked(db,request,owner_token=owner,dispatch_id='crash-before-commit')
os._exit(79)
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(store.path), job, capability, str(os.getpid()),
         str(psutil.Process().create_time()), str(commit)],
        cwd=Path(__file__).resolve().parents[1], timeout=20, check=False,
    )
    assert result.returncode == 79
    assert store.raw(job)["dispatch_phase"] == ("may_dispatch" if commit else "pending")
    with closing(store.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM resource_dispatch_attempts").fetchone()[0] == int(commit)
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

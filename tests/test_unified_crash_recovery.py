from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from core.job_retention import JobHistoryPolicy, cleanup_job_history
from core.jobs import JobStore
from core.workflow_store import WorkflowStore
from scripts.prepare_unified_authority import prepare_empty


@pytest.mark.parametrize("cross_barrier", [False, True])
@pytest.mark.parametrize("resource_first", [False, True])
def test_dead_worker_reconciles_job_and_resource_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cross_barrier: bool, resource_first: bool,
) -> None:
    path = prepare_empty(tmp_path / "authority")
    jobs = JobStore(path)
    monkeypatch.setattr("core.job_scheduler.ensure_job_scheduler", lambda store: None)
    job = jobs.submit([sys.executable, "-c", "pass"], tmp_path, 20, "crash", workspace_default=True)["job_id"]
    code = """
import os,sys,psutil
from contextlib import closing
from pathlib import Path
from core.jobs import JobStore
from core.workflow_store import WorkflowStore
from core.authority_admission import UnifiedJobAdmission
from core.authority_dispatch import begin_unified_job_dispatch
path=Path(sys.argv[1])
jobs=JobStore(path)
resources=WorkflowStore(path,recover=False)
pid,created=os.getpid(),psutil.Process().create_time()
admission=UnifiedJobAdmission(jobs,resources,sys.argv[2],pid,created)
with closing(jobs.connect()) as db:
    assert admission.claim(db,launch_token=None,limit=4)=='claimed'
    if sys.argv[3]=='1':
        assert begin_unified_job_dispatch(jobs,resources,db,sys.argv[2],capability=admission.capability,
                                          worker_pid=pid,worker_created=created)[0]
os._exit(17)
"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_"))}
    env.update(MCP_AUTHORITY_MODE="unified-preview", MCP_RUNTIME_STATE_DIR=str(path.parent),
               MCP_RUNTIME_MEMORY_DIR=str(path.parent / "memory"))
    child = subprocess.run([sys.executable, "-c", code, str(path), job, str(int(cross_barrier))],
                           cwd=Path(__file__).resolve().parents[1], env=env, timeout=30)
    assert child.returncode == 17
    if resource_first:
        WorkflowStore(path, recover=False).recover_interrupted()
    assert jobs.get(job)["status"] == "interrupted"
    with closing(jobs.connect()) as db:
        state = db.execute("SELECT state FROM workflow_resource_requests").fetchone()[0]
        assert state == ("quarantined" if cross_barrier else "released")
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None
    if cross_barrier:
        newest = jobs.submit([sys.executable, "-c", "pass"], tmp_path, 20, "newest",
                             workspace_default=True)["job_id"]
        with closing(jobs.connect()) as db, db:
            db.execute("UPDATE jobs SET status='succeeded',updated=? WHERE id=?", (time.time()+1, newest))
        cleanup_job_history(path, jobs.output_dir, JobHistoryPolicy(0, 1, 0, 1))
        assert jobs.raw(job)["status"] == "interrupted"
        assert (jobs.output_dir / job / "stdout.bin").exists()
        resources = WorkflowStore(path, recover=False)
        assert resources.health_summary()["quarantined_resource_request_count"] == 1
        with closing(jobs.connect()) as db:
            request, owner = db.execute("SELECT request_id,owner_token FROM authority_job_admissions WHERE job_id=?", (job,)).fetchone()
        resources.resolve_quarantined_resource_request(
            request, owner_token=owner, resolution="released", evidence="Synthetic fixture exited before spawn.",
        )
        cleanup_job_history(path, jobs.output_dir, JobHistoryPolicy(0, 1, 0, 1))
        with closing(jobs.connect()) as db:
            assert db.execute("SELECT COUNT(*) FROM jobs WHERE id=?", (job,)).fetchone()[0] == 0
            assert db.execute("PRAGMA foreign_key_check").fetchone() is None

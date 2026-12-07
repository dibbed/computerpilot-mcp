from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import psutil
import pytest

from core.authority_admission import UnifiedJobAdmission
from core.jobs import JobStore
from core.resource_claims import coordination_claim, managed_resource_claims, path_claim
from core.workflow_store import WorkflowStore
from scripts.prepare_unified_authority import prepare_empty


def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[JobStore, WorkflowStore, str]:
    path = prepare_empty(tmp_path / "authority")
    jobs = JobStore(path)
    resources = WorkflowStore(path, recover=False)
    monkeypatch.setattr("core.job_scheduler.ensure_job_scheduler", lambda store: None)
    job = jobs.submit([sys.executable, "-c", "pass"], tmp_path, 20, "atomic-admission", workspace_default=True)
    return jobs, resources, job["job_id"]


def test_blocked_admission_keeps_job_queued_then_commits_both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jobs, resources, job = setup(tmp_path, monkeypatch)
    assert resources.reserve_resource_claims(
        request_id="blocker", owner_token="blocker", category="test",
        claims=(coordination_claim(), path_claim(tmp_path, "write", scope="subtree")),
    )["admitted"]
    with closing(jobs.connect()) as db:
        admission = UnifiedJobAdmission(jobs, resources, job, os.getpid(), psutil.Process().create_time())
        assert admission.claim(db, launch_token=None, limit=4) == "wait"
        assert jobs.raw(job)["status"] == "queued"
        assert resources.resource_request(admission.request_id)["state"] == "pending"
        assert resources.release_resource_request("blocker", owner_token="blocker")
        assert admission.claim(db, launch_token=None, limit=4) == "claimed"
        assert jobs.raw(job)["status"] == "running"
        assert resources.resource_request(admission.request_id)["state"] == "active"


def test_failed_job_claim_rolls_back_resource_reservation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jobs, resources, job = setup(tmp_path, monkeypatch)
    with closing(jobs.connect()) as db:
        db.execute("""CREATE TRIGGER reject_claim BEFORE UPDATE OF status ON jobs
                    WHEN NEW.status='running' BEGIN SELECT RAISE(ABORT,'injected claim failure'); END""")
        db.commit()
        admission = UnifiedJobAdmission(jobs, resources, job, os.getpid(), psutil.Process().create_time())
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            admission.claim(db, launch_token=None, limit=4)
        assert jobs.raw(job)["status"] == "queued"
        assert db.execute("SELECT COUNT(*) FROM workflow_resource_requests").fetchone()[0] == 0


def test_pending_cancel_releases_request_in_same_transaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jobs, resources, job = setup(tmp_path, monkeypatch)
    assert resources.reserve_resource_claims(
        request_id="blocker", owner_token="blocker", category="test",
        claims=(coordination_claim(), path_claim(tmp_path, "write", scope="subtree")),
    )["admitted"]
    with closing(jobs.connect()) as db:
        admission = UnifiedJobAdmission(jobs, resources, job, os.getpid(), psutil.Process().create_time())
        assert admission.claim(db, launch_token=None, limit=4) == "wait"
        jobs.cancel(job)
        assert resources.resource_request(admission.request_id)["state"] == "released"
        assert admission.claim(db, launch_token=None, limit=4) == "terminal"
        assert jobs.raw(job)["status"] == "cancelled"
        assert resources.resource_request(admission.request_id)["state"] == "released"


def test_settlement_failure_rolls_back_release_and_terminal_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jobs, resources, job = setup(tmp_path, monkeypatch)
    with closing(jobs.connect()) as db:
        admission = UnifiedJobAdmission(jobs, resources, job, os.getpid(), psutil.Process().create_time())
        assert admission.claim(db, launch_token=None, limit=4) == "claimed"
        db.execute("""CREATE TRIGGER reject_finish BEFORE UPDATE OF status ON jobs
                    WHEN NEW.status='succeeded' BEGIN SELECT RAISE(ABORT,'injected finish failure'); END""")
        db.commit()
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            admission.finish(db, status="succeeded", exit_code=0)
        assert jobs.raw(job)["status"] == "running"
        assert resources.resource_request(admission.request_id)["state"] == "active"
        db.execute("DROP TRIGGER reject_finish")
        db.commit()
        admission.finish(db, status="succeeded", exit_code=0)
        assert jobs.raw(job)["status"] == "succeeded"
        assert resources.resource_request(admission.request_id)["state"] == "released"

@pytest.mark.parametrize("valid", [True, False])
def test_inherited_job_validates_parent_without_releasing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, valid: bool,
) -> None:
    path = prepare_empty(tmp_path / "authority")
    jobs = JobStore(path)
    resources = WorkflowStore(path, recover=False)
    monkeypatch.setattr("core.job_scheduler.ensure_job_scheduler", lambda store: None)
    marker = tmp_path / "nested.txt"
    with managed_resource_claims(
        (coordination_claim(exclusive=True), path_claim(tmp_path, "write", scope="subtree")),
        category="parent", store=resources,
    ) as capability:
        job = jobs.submit(
            [sys.executable, "-c", "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('nested')", str(marker)],
            tmp_path, 15, "nested-job", _resource_capability=capability,
        )
        if not valid:
            with closing(jobs.connect()) as db, db:
                db.execute("CREATE TABLE observed_running (job_id TEXT)")
                db.execute("""CREATE TRIGGER observe_running AFTER UPDATE OF status ON jobs
                              WHEN NEW.status='running' BEGIN INSERT INTO observed_running VALUES(NEW.id); END""")
                db.execute(
                    "UPDATE workflow_resource_requests SET policy_fingerprint='wrong' WHERE category='parent'",
                )
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_"))}
        env.update(MCP_AUTHORITY_MODE="unified-preview", MCP_RUNTIME_STATE_DIR=str(path.parent),
                   MCP_RUNTIME_MEMORY_DIR=str(path.parent / "memory"))
        subprocess.run(
            [sys.executable, "-m", "scripts.job_worker", str(path), job["job_id"]],
            cwd=Path(__file__).resolve().parents[1], env=env, check=True, timeout=30,
        )
        assert jobs.raw(job["job_id"])["status"] == ("succeeded" if valid else "failed")
        assert marker.exists() is valid
        with closing(jobs.connect()) as db:
            assert db.execute("SELECT state FROM workflow_resource_requests WHERE category='parent'").fetchone()[0] == "active"
            assert db.execute("SELECT COUNT(*) FROM authority_job_admissions").fetchone()[0] == 0
            if not valid:
                assert db.execute("SELECT COUNT(*) FROM observed_running").fetchone()[0] == 0
    assert resources.health_summary()["active_resource_request_count"] == 0

def test_two_real_workers_never_overlap_conflicting_effects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = prepare_empty(tmp_path / "authority")
    jobs = JobStore(path)
    resources = WorkflowStore(path, recover=False)
    monkeypatch.setattr("core.job_scheduler.ensure_job_scheduler", lambda store: None)
    marker = tmp_path / "exclusive-effect"
    script = (
        "from pathlib import Path; import sys,time; "
        "p=Path(sys.argv[1]); f=p.open('x'); f.write('owned'); f.close(); "
        "time.sleep(.4); p.unlink(); print('completed')"
    )
    ids = [
        jobs.submit([sys.executable, "-c", script, str(marker)], tmp_path, 15, f"contender-{i}",
                    workspace_default=True)["job_id"] for i in range(2)
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MCP_", "COMPUTERPILOT_"))}
    env.update(MCP_AUTHORITY_MODE="unified-preview", MCP_RUNTIME_STATE_DIR=str(path.parent),
               MCP_RUNTIME_MEMORY_DIR=str(path.parent / "memory"))
    tokens = [f"test-launch-{i}" for i in range(len(ids))]
    with closing(jobs.connect()) as db, db:
        db.executemany("UPDATE jobs SET launch_token=?,launch_started=? WHERE id=?",
                       [(token, time.time(), job) for job, token in zip(ids, tokens, strict=True)])
    workers = [
        subprocess.Popen([sys.executable, "-m", "scripts.job_worker", str(path), job, token],
                         cwd=Path(__file__).resolve().parents[1], env=env)
        for job, token in zip(ids, tokens, strict=True)
    ]
    try:
        assert all(worker.wait(timeout=30) == 0 for worker in workers)
    finally:
        for worker in workers:
            if worker.poll() is None:
                for child in reversed(psutil.Process(worker.pid).children(recursive=True)):
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                worker.kill()
                worker.wait(timeout=5)
    assert not marker.exists()
    assert [jobs.raw(job)["status"] for job in ids] == ["succeeded", "succeeded"]
    assert resources.health_summary()["active_resource_request_count"] == 0
    with closing(jobs.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM authority_job_admissions").fetchone()[0] == 2
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None

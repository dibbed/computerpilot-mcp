"""Actual owner process termination after an externally visible side effect."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

from core.workflow_reconciliation import reconcile_operation
from core.workflows import WorkflowStore

ROOT = Path(__file__).resolve().parents[1]
CHILD = """
import json, os, sys, time
from pathlib import Path
from core.workflow_models import OperationState
from core.workflows import StepDefinition, WorkflowDefinition, WorkflowState, WorkflowStore
root = Path(sys.argv[1])
target = root / 'effect.txt'
store = WorkflowStore(root / 'workflows.sqlite3')
workflow = store.create(WorkflowDefinition('actual-crash', (StepDefinition(
    'check', 'check_file', {'path': str(target)},
    postcondition={'kind': 'file_exists', 'expected': {'path': str(target)}},
),)), initial_state=WorkflowState.QUEUED)
wid = workflow['workflow_id']
lease = store.acquire_lease(wid, 'disposable-child', 5)
store.transition(wid, workflow['version'], WorkflowState.RUNNING, lease_token=lease.lease_token)
oid = store.list_operations(wid)['items'][0]['operation_id']
store.checkpoint_operation(oid, OperationState.RUNNING, lease_token=lease.lease_token, increment_attempt=True)
store.checkpoint_step(wid, 0, 'running', increment_attempt=True, lease_token=lease.lease_token)
with target.open('x') as out:
    out.write('one effect')
    out.flush()
    os.fsync(out.fileno())
import psutil
ready = root / 'owner-ready.tmp'
with ready.open('x') as out:
    json.dump({'workflow_id': wid, 'operation_id': oid, 'pid': os.getpid(),
               'created': psutil.Process().create_time()}, out)
    out.flush()
    os.fsync(out.fileno())
ready.replace(root / 'owner.json')
time.sleep(120)
"""


def test_killed_owner_leaves_uncertain_effect_then_reconciles(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith(("MCP_", "COMPUTERPILOT_"))}
    env.update(MCP_RUNTIME_STATE_DIR=str(tmp_path), MCP_RUNTIME_MEMORY_DIR=str(tmp_path / "memory"))
    ready = tmp_path / "owner.json"
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(tmp_path)], cwd=ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    launcher = psutil.Process(child.pid)
    owner: psutil.Process | None = None
    try:
        deadline = time.monotonic() + 30
        while not ready.is_file() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert child.poll() is None and ready.is_file(), "Owner failed to reach checkpoint"
        ids = json.loads(ready.read_text(encoding="utf-8"))
        # Windows venv Python can launch a separate interpreter. Kill the
        # actual checkpoint owner, not merely the redirector process.
        owned = {launcher.pid: launcher, **{p.pid: p for p in launcher.children(recursive=True)}}
        owner = owned[ids["pid"]]
        assert abs(owner.create_time() - ids["created"]) < 0.01
        assert owner.is_running()
        assert (tmp_path / "effect.txt").read_text() == "one effect"
        if owner.pid == child.pid:
            # Popen must reap its own POSIX child; psutil.wait would consume
            # the exit status before Popen can observe it.
            child.kill()
            child.wait(timeout=10)
        else:
            owner.kill()
            owner.wait(timeout=10)
        assert not owner.is_running(), "Checkpoint owner survived termination"
    finally:
        if child.poll() is None:
            for process in reversed(launcher.children(recursive=True)):
                try:
                    process.kill()
                    process.wait(timeout=5)
                except psutil.NoSuchProcess:
                    pass
            child.kill()
        child.wait(timeout=10)
    assert child.returncode != 0
    # Allow actual lease expiry; no direct SQL mutation or fake clock.
    time.sleep(5.1)
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    operation = store.list_operations(ids["workflow_id"])["items"][0]
    assert operation["state"] == "uncertain"
    result = reconcile_operation(store, ids["operation_id"], expected_version=int(operation["version"]))
    assert result["workflow"]["state"] == "completed"
    assert (tmp_path / "effect.txt").read_text() == "one effect"

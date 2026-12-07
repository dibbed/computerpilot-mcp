from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from tools.testing import verification


@pytest.fixture(autouse=True)
def _isolated_runtime_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core import config

    settings = replace(config.SETTINGS, state_dir=tmp_path / "runtime-state")
    monkeypatch.setattr(config, "SETTINGS", settings)
    monkeypatch.setattr(verification, "SETTINGS", settings)


@pytest.mark.parametrize("storage_failure", [False, True])
def test_cleanup_denial_fences_parent_even_if_quarantine_storage_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, storage_failure: bool,
) -> None:
    from core.errors import ToolError
    from core.resource_claims import managed_resource_claims, path_claim
    from core.runtime_capacity import acquire_runtime_capacity
    from core.workflow_store import WorkflowStore

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    claim = path_claim(tmp_path / "target", "write")

    def deny_quarantine(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError("disk unavailable")

    if storage_failure:
        monkeypatch.setattr(store, "quarantine_capacity", deny_quarantine, raising=False)
    with pytest.raises(ToolError) as cleanup, managed_resource_claims((claim,), category="parent", store=store):
        permit = acquire_runtime_capacity(
            store.path, category="analyzer", limit=1, deadline=time.monotonic() + 1, store=store,
        )
        assert permit is not None
        with pytest.raises((ToolError, sqlite3.OperationalError)), permit:
            raise ToolError("process_cleanup_incomplete", "cleanup denied")
    assert cleanup.value.code == "process_cleanup_incomplete"

    result = store.reserve_resource_claims(request_id="other", owner_token="other", category="test", claims=(claim,))
    assert result["admitted"] is False
    assert result["reason"] == "resource_quarantined"
    counts = store.health_summary()["runtime_capacity_counts"]
    assert counts["analyzer:active" if storage_failure else "analyzer:quarantined"] == 1


def test_capacity_admitted_after_deadline_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from typing import Any

    from core import runtime_capacity
    from core.workflow_store import WorkflowStore

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    now = [0.0]
    monkeypatch.setattr(runtime_capacity, "time", SimpleNamespace(
        monotonic=lambda: now[0], sleep=time.sleep,
    ))
    original = store.reserve_capacity

    def delayed(**kwargs: Any) -> Any:
        result = original(**kwargs)
        assert result["admitted"] is True
        now[0] = 2.0
        return result

    monkeypatch.setattr(store, "reserve_capacity", delayed)
    permit = runtime_capacity.acquire_runtime_capacity(
        store.path, category="analyzer", limit=1, deadline=1, store=store,
    )
    assert permit is None
    assert store.health_summary()["active_analyzer_capacity_weight"] == 0


def test_parent_cannot_release_while_analyzer_permit_is_still_active(tmp_path: Path) -> None:
    from core.errors import ToolError
    from core.resource_claims import managed_resource_claims, path_claim
    from core.runtime_capacity import acquire_runtime_capacity
    from core.workflow_store import WorkflowStore

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    claim = path_claim(tmp_path / "target", "write")
    with pytest.raises(ToolError) as cleanup, managed_resource_claims((claim,), category="parent", store=store):
        permit = acquire_runtime_capacity(
            store.path, category="analyzer", limit=1, deadline=time.monotonic() + 1, store=store,
        )
        assert permit is not None
    assert cleanup.value.code == "process_cleanup_incomplete"
    assert store.reserve_resource_claims(
        request_id="other", owner_token="other", category="test", claims=(claim,),
    )["admitted"] is False
    with sqlite3.connect(store.path) as db:
        request_id, owner = db.execute(
            "SELECT request_id, owner_token FROM workflow_resource_requests WHERE state='quarantined'",
        ).fetchone()
    with pytest.raises(ToolError) as raised:
        store.resolve_quarantined_resource_request(request_id, owner_token=owner, resolution="released", evidence="operator ack")
    assert raised.value.code == "resource_children_unresolved"
    assert permit is not None
    permit.release()
    assert store.health_summary()["quarantined_resource_request_count"] == 1
    store.resolve_quarantined_resource_request(
        request_id, owner_token=owner, resolution="released", evidence="child permit settled; fixture has no effects",
    )
    assert store.reserve_resource_claims(
        request_id="other", owner_token="other", category="test", claims=(claim,),
    )["admitted"] is True


def test_process_capacity_cleanup_fences_reused_pid(tmp_path: Path) -> None:
    import os

    import psutil

    from core.runtime_capacity import acquire_runtime_capacity

    permit = acquire_runtime_capacity(
        tmp_path / "workflows.sqlite3", category="analyzer", limit=1, deadline=time.monotonic() + 1,
    )
    assert permit is not None
    with permit:
        created = psutil.Process().create_time()
        assert permit.store.release_process_capacity(os.getpid(), created + 1) == 0
        assert permit.store.health_summary()["active_analyzer_capacity_weight"] == 1
        assert permit.store.release_process_capacity(os.getpid(), created) == 1
        assert permit.store.release_process_capacity(os.getpid(), created) == 0


def test_quarantined_child_capacity_requires_owned_exit_then_operator_resolution(tmp_path: Path) -> None:
    from core.errors import ToolError
    from core.executor import run_bounded
    from core.resource_claims import managed_resource_claims, path_claim
    from core.workflow_store import WorkflowStore

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    code = """
import json,os,psutil,time
from pathlib import Path
from core.errors import ToolError
from core.runtime_capacity import acquire_runtime_capacity
permit=acquire_runtime_capacity(Path('unused.sqlite3'),category='analyzer',limit=1,deadline=time.monotonic()+2)
assert permit is not None
try:
    with permit:
        raise ToolError('process_cleanup_incomplete','fixture denied cleanup before owned exit')
except ToolError:
    pass
print(json.dumps({'pid':os.getpid(),'created':psutil.Process().create_time()}))
"""
    with (
        pytest.raises(ToolError) as cleanup,
        managed_resource_claims((path_claim(tmp_path, "write", scope="subtree"),), category="parent", store=store),
    ):
        result = run_bounded([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], timeout_sec=10)
        assert result["ok"] is True
        identity = json.loads(result["stdout"]["text"])
    assert cleanup.value.code == "process_cleanup_incomplete"
    assert store.health_summary()["runtime_capacity_counts"]["analyzer:quarantined"] == 1
    assert store.release_process_capacity(identity["pid"], identity["created"]) == 1
    assert store.health_summary()["quarantined_resource_request_count"] == 1
    with sqlite3.connect(store.path) as db:
        request_id, owner = db.execute("SELECT request_id, owner_token FROM workflow_resource_requests").fetchone()
    store.resolve_quarantined_resource_request(
        request_id, owner_token=owner, resolution="released", evidence="owned child exited; fixture only changed admission metadata",
    )
    assert store.health_summary()["quarantined_resource_request_count"] == 0


@pytest.mark.parametrize("kind", ["terminal", "background"])
def test_owned_process_reclaims_dead_active_child_permit(
    tmp_path: Path, kind: str,
) -> None:
    from core.executor import background_output, close_background_captures, run_bounded, start_background
    from core.resource_claims import managed_resource_claims, path_claim
    from core.workflow_store import WorkflowStore

    store = WorkflowStore(tmp_path / "workflows.sqlite3", recover=False)
    repo = Path(__file__).resolve().parents[1]
    command = [sys.executable, "-c", """
import os,time
from pathlib import Path
from core.runtime_capacity import acquire_runtime_capacity
permit=acquire_runtime_capacity(Path('unused.sqlite3'),category='analyzer',limit=1,deadline=time.monotonic()+5)
assert permit is not None
os._exit(0)
"""]
    claims = (path_claim(tmp_path / "target", "write"),)
    if kind == "terminal":
        with managed_resource_claims(claims, category="parent", store=store):
            assert run_bounded(command, cwd=repo, timeout_sec=15)["ok"]
            assert store.health_summary()["active_analyzer_capacity_weight"] == 0
    else:
        result = start_background(command, cwd=repo, output_mode="tail", claims=claims, resource_db=store.path)
        try:
            deadline = time.monotonic() + 15
            while store.health_summary()["active_resource_request_count"] and time.monotonic() < deadline:
                time.sleep(.02)
            assert background_output(result["pid"])["exit_code"] == 0
        finally:
            close_background_captures()
    health = store.health_summary()
    assert health["active_analyzer_capacity_weight"] == 0
    assert health["active_resource_request_count"] == 0
    assert health["quarantined_resource_request_count"] == 0


def test_analyzer_capacity_uses_parent_resource_authority(tmp_path: Path) -> None:
    from core.resource_claims import managed_resource_claims, path_claim
    from core.runtime_capacity import acquire_runtime_capacity
    from core.workflow_store import WorkflowStore

    parent = WorkflowStore(tmp_path / "parent" / "workflows.sqlite3", recover=False)
    unrelated = tmp_path / "unrelated" / "workflows.sqlite3"
    with managed_resource_claims(
        (path_claim(tmp_path, "write", scope="subtree"),), category="parent", store=parent,
    ):
        permit = acquire_runtime_capacity(unrelated, category="analyzer", limit=1, deadline=time.monotonic() + 1)
        assert permit is not None
        with permit:
            assert parent.health_summary()["active_analyzer_capacity_weight"] == 1
        assert parent.health_summary()["active_analyzer_capacity_weight"] == 0
    assert not unrelated.exists()


def test_parallel_analyzers_inherit_parent_resource_capability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core.resource_claims import current_resource_capability, managed_resource_claims, path_claim
    from core.workflow_store import WorkflowStore

    (tmp_path / "a.py").write_text("value = 1\n", encoding="utf-8")
    inherited: list[str | None] = []

    def runner(*args: object, **kwargs: object) -> dict[str, object]:
        inherited.append(current_resource_capability())
        return {"ok": True, "exit_code": 0, "diagnostics": []}

    monkeypatch.setattr(verification, "run_ruff_summary", runner)
    monkeypatch.setattr(verification, "run_mypy_summary", runner)
    monkeypatch.setattr(verification, "run_pytest_summary", runner)
    with managed_resource_claims(
        (path_claim(tmp_path, "write", scope="subtree"),), category="parent",
        store=WorkflowStore(tmp_path / "workflows.sqlite3", recover=False),
    ) as capability:
        result = verification.verify_changed_repository(
            tmp_path, changed_paths=["a.py"], checks=["ruff", "mypy", "pytest"],
            affected_only=False, fail_fast=False, max_parallel_checks=3,
        )
    assert result["ok"] is True
    assert inherited == [capability] * 3


def test_parallel_verifications_share_durable_analyzer_capacity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repos = [tmp_path / "first", tmp_path / "second"]
    for repo in repos:
        repo.mkdir()
        (repo / "a.py").write_text("value = 1\n", encoding="utf-8")
    capacity_db = tmp_path / "capacity.sqlite3"
    lock = threading.Lock()
    active = 0
    peak = 0

    def fake_runner(*args: object, **kwargs: object) -> dict[str, object]:
        nonlocal active, peak
        del args, kwargs
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.05)
            return {
                "ok": True,
                "exit_code": 0,
                "timed_out": False,
                "summary": "ok",
                "diagnostics": [],
            }
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(verification, "run_ruff_summary", fake_runner)
    monkeypatch.setattr(verification, "run_mypy_summary", fake_runner)
    monkeypatch.setattr(verification, "run_pytest_summary", fake_runner)

    def run_one(repo: Path) -> dict[str, object]:
        return verification.verify_changed_repository(
            repo,
            changed_paths=["a.py"],
            checks=["ruff"],
            affected_only=False,
            fail_fast=False,
            total_timeout_sec=5,
            analyzer_capacity_db=capacity_db,
            analyzer_capacity_limit=1,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(run_one, repos))

    assert first["ok"] is True
    assert second["ok"] is True
    assert peak == 1


def test_analyzer_capacity_is_enforced_across_os_processes(tmp_path: Path) -> None:
    db_path = tmp_path / "capacity.sqlite3"
    release_marker = tmp_path / "release.marker"
    repo_root = Path(__file__).resolve().parents[1]
    script = r'''
import json
import sys
import time
from pathlib import Path
from core.workflow_store import WorkflowStore

store = WorkflowStore(Path(sys.argv[1]), recover=False)
admission_id, owner_token = sys.argv[2], sys.argv[3]
release_marker = Path(sys.argv[4])
wait_for_release = sys.argv[5] == "wait"
result = store.reserve_capacity(
    admission_id=admission_id,
    category="analyzer",
    owner_token=owner_token,
    weight=1,
    limit=1,
)
print(json.dumps(result), flush=True)
if result["admitted"]:
    if wait_for_release:
        deadline = time.monotonic() + 10
        while not release_marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
    store.release_capacity(admission_id, owner_token=owner_token)
'''

    first = subprocess.Popen(
        [sys.executable, "-c", script, str(db_path), "analyzer-1", "owner-1", str(release_marker), "wait"],
        cwd=repo_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert first.stdout is not None
    assert json.loads(first.stdout.readline())["admitted"] is True

    second = subprocess.run(
        [sys.executable, "-c", script, str(db_path), "analyzer-2", "owner-2", str(release_marker), "nowait"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    second_result = json.loads(second.stdout.strip())
    assert second_result["admitted"] is False
    assert second_result["reason"] == "capacity_exhausted"

    release_marker.write_text("release", encoding="utf-8")
    assert first.wait(timeout=10) == 0
    third = subprocess.run(
        [sys.executable, "-c", script, str(db_path), "analyzer-2", "owner-2", str(release_marker), "nowait"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert json.loads(third.stdout.strip())["admitted"] is True

"""Concurrent callers share the store object, never their durable claim."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from core import resource_claims
from core.resource_claims import managed_resource_claims, path_claim
from core.workflow_store import WorkflowStore


def test_overlapping_native_claims_initialize_one_authority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "workflow.db"
    original = WorkflowStore._initialize
    initialized = 0

    def initialize(store: WorkflowStore) -> None:
        nonlocal initialized
        initialized += 1
        original(store)

    monkeypatch.setattr(WorkflowStore, "_initialize", initialize)
    # Both claims are independent. Hold them concurrently until both have
    # successfully entered. The original implementation initializes twice.
    release = threading.Event()
    entered = threading.Barrier(2, action=release.set)

    def work(index: int) -> str:
        with managed_resource_claims((path_claim(tmp_path / str(index), "write"),),
                                     category="fixture", db_path=db) as token:
            entered.wait(timeout=10)
            assert release.wait(timeout=10)
            return token

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(work, i) for i in range(2)]
        tokens = [future.result(timeout=12) for future in futures]
    assert tokens[0] != tokens[1]
    assert initialized == 1
    assert not resource_claims._native_store_users
    with managed_resource_claims((path_claim(tmp_path / "later", "write"),),
                                 category="fixture", db_path=db):
        pass
    assert initialized == 2


def test_store_borrow_is_not_reused_after_error(tmp_path: Path) -> None:
    db = tmp_path / "workflow.db"
    with pytest.raises(RuntimeError, match="fixture"):
        with managed_resource_claims((path_claim(tmp_path / "target", "write"),), category="fixture", db_path=db):
            raise RuntimeError("fixture")
    assert not resource_claims._native_store_users
    with managed_resource_claims((path_claim(tmp_path / "target", "write"),), category="fixture", db_path=db):
        pass
    assert not resource_claims._native_store_users

def test_initialization_of_one_database_does_not_block_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    slow = tmp_path / "slow.db"
    fast = tmp_path / "fast.db"
    original = WorkflowStore._initialize
    initializing = threading.Event()
    release = threading.Event()

    def initialize(store: WorkflowStore) -> None:
        if store.path == slow.resolve():
            initializing.set()
            assert release.wait(timeout=10)
        original(store)

    monkeypatch.setattr(WorkflowStore, "_initialize", initialize)

    def use(db: Path) -> None:
        with managed_resource_claims((path_claim(db.with_suffix(".txt"), "write"),),
                                     category="fixture", db_path=db):
            pass

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(use, slow)
        try:
            assert initializing.wait(timeout=5)
            second = pool.submit(use, fast)
            second.result(timeout=3)
        finally:
            release.set()
        first.result(timeout=10)
    assert not resource_claims._native_store_users

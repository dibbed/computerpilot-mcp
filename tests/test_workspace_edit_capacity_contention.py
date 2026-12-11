from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from core import recovery
from core.errors import ToolError
from core.recovery import OperationRecoveryJournal


def test_mutation_capacity_distinguishes_contention_from_full_journal(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal()
    journal.configure(tmp_path / "recovery.jsonl", "capacity-test")
    started = threading.Event()

    def check() -> None:
        started.set()
        journal.ensure_workspace_edit_capacity()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with journal._lock:
            future = pool.submit(check)
            assert started.wait(timeout=5)
            with pytest.raises(TimeoutError):
                future.result(timeout=0.1)
        future.result(timeout=5)
    assert journal.has_workspace_edit_capacity()


def test_capacity_timeout_does_not_report_full_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    journal = OperationRecoveryJournal()
    journal.configure(tmp_path / "recovery.jsonl", "capacity-timeout")
    monkeypatch.setattr(recovery, "_JOURNAL_LOCK_WAIT_SEC", 0.1)
    with ThreadPoolExecutor(max_workers=1) as pool, journal._lock:
        assert not pool.submit(journal.has_workspace_edit_capacity).result(timeout=5)
        with pytest.raises(ToolError) as error:
            pool.submit(journal.ensure_workspace_edit_capacity).result(timeout=5)
        assert error.value.code == "operation_journal_unavailable"


def test_full_capacity_still_fails_closed(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal(max_unresolved_workspace=0)
    journal.configure(tmp_path / "recovery.jsonl", "capacity-full")
    assert not journal.has_workspace_edit_capacity()
    with pytest.raises(ToolError) as error:
        journal.ensure_workspace_edit_capacity()
    assert error.value.code == "workspace_edit_limit"

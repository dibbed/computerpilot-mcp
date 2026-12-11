"""The existing journal must prevent repeat native effects after restart."""
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from core import recovery
from core.errors import ToolError
from core.recovery import OperationRecoveryJournal

KEY = ("fixture", "a" * 32)


def test_durable_identity_survives_compaction_and_restart(tmp_path: Path) -> None:
    path = tmp_path / "recovery.jsonl"
    journal = OperationRecoveryJournal()
    journal.configure(path, "old")
    handle = journal.begin("interaction_browser_action", interaction_request=KEY)
    assert handle is not None
    journal.finish(handle, known_result="verified")
    journal.compact()
    restarted = OperationRecoveryJournal()
    restarted.configure(path, "new")
    assert restarted.inspect(handle.operation_id)["state"] == "succeeded"
    with pytest.raises(ToolError, match="already"):
        restarted.begin("interaction_browser_action", interaction_request=KEY)
    assert restarted.begin("interaction_browser_action", interaction_request=("other", KEY[1])) is not None


def test_unsettled_identity_cannot_be_replayed(tmp_path: Path) -> None:
    path = tmp_path / "recovery.jsonl"
    command = """
import os, sys
from pathlib import Path
from core.recovery import OperationRecoveryJournal
journal = OperationRecoveryJournal()
journal.configure(Path(sys.argv[1]), "old")
journal.begin("interaction_browser_action", interaction_request=("fixture", "a"*32))
os._exit(23)
"""
    completed = subprocess.run([sys.executable, "-c", command, str(path)], timeout=30, capture_output=True)
    assert completed.returncode == 23, completed.stderr
    restarted = OperationRecoveryJournal()
    restarted.configure(path, "new")
    assert restarted.interaction_status(*KEY)["state"] == "uncertain"
    with pytest.raises(ToolError, match="already"):
        restarted.begin("interaction_browser_action", interaction_request=KEY)


def test_parallel_journal_instances_reserve_once(tmp_path: Path) -> None:
    path = tmp_path / "recovery.jsonl"
    journals = [OperationRecoveryJournal(), OperationRecoveryJournal()]
    for journal in journals:
        journal.configure(path, "same")

    def reserve(journal: OperationRecoveryJournal) -> str:
        try:
            assert journal.begin("interaction_browser_action", interaction_request=KEY) is not None
            return "reserved"
        except ToolError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reserve, journals)) == ["interaction_request_exists", "reserved"]


def test_status_is_owner_bound_and_survives_restart(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "old")
    handle = journal.begin("interaction_browser_action", interaction_request=KEY)
    assert handle is not None
    journal.finish(handle, known_result="verified")
    journal.compact()
    restarted = OperationRecoveryJournal()
    restarted.configure(path, "new")
    status = restarted.interaction_status(*KEY)
    assert status["operation_id"] == handle.operation_id
    assert status["state"] == "succeeded"
    with pytest.raises(ToolError, match="No durable receipt"):
        restarted.interaction_status("another", KEY[1])
    assert KEY[1] not in path.read_text(encoding="utf-8")


def test_capacity_never_evicts_duplicate_protection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recovery, "MAX_INTERACTION_REQUESTS", 1)
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "old")
    handle = journal.begin("interaction_browser_action", interaction_request=KEY)
    assert handle is not None
    journal.finish(handle, known_result="verified")
    journal.compact()
    with pytest.raises(ToolError, match="capacity"):
        journal.begin("interaction_browser_action", interaction_request=("fixture", "b" * 32))
    with pytest.raises(ToolError, match="already"):
        journal.begin("interaction_browser_action", interaction_request=KEY)


def test_corrupt_storage_blocks_new_admission(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "old")
    handle = journal.begin("interaction_browser_action", interaction_request=KEY)
    assert handle is not None
    with path.open("ab") as stream:
        stream.write(b'{"broken":')
    with pytest.raises(ToolError, match="invalid record"):
        journal.begin("interaction_browser_action", interaction_request=("fixture", "b" * 32))


def test_same_generation_crashed_process_is_uncertain(tmp_path: Path) -> None:
    path = tmp_path / "recovery.jsonl"
    command = """
import os, sys
from pathlib import Path
from core.recovery import OperationRecoveryJournal
journal = OperationRecoveryJournal()
journal.configure(Path(sys.argv[1]), "same")
journal.begin("interaction_browser_action", interaction_request=("fixture", "a" * 32))
os._exit(23)
"""
    completed = subprocess.run([sys.executable, "-c", command, str(path)], timeout=30, capture_output=True)
    assert completed.returncode == 23, completed.stderr
    journal = OperationRecoveryJournal()
    journal.configure(path, "same")
    assert journal.interaction_status(*KEY)["state"] == "uncertain"
    with pytest.raises(ToolError, match="already"):
        journal.begin("interaction_browser_action", interaction_request=KEY)

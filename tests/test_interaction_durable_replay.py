"""Crash-safe identity and dispatch evidence; no action data in the journal."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from core.errors import ToolError
from core.recovery import OperationRecoveryJournal

KEY = ("fixture", "c" * 32)
PAYLOAD = b'{"value":"private-synthetic-value","target":"synthetic"}'


def test_exact_durable_identity_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "recovery.jsonl"
    journal = OperationRecoveryJournal()
    journal.configure(path, "old")
    handle = journal.begin("interaction_browser_action", interaction_request=KEY, interaction_payload=PAYLOAD)
    assert handle is not None
    journal.checkpoint_interaction_browser(handle)
    journal.finish(handle, known_result="verified", interaction_elapsed_ms=12.5)
    journal.compact()
    restarted = OperationRecoveryJournal()
    restarted.configure(path, "new")
    found = restarted.interaction_replay(*KEY, PAYLOAD)
    assert found is not None
    assert found["state"] == "succeeded"
    assert found["known_result"] == "verified"
    assert found["dispatch_stage"] == "may_dispatch"
    assert found["elapsed_ms"] == 12.5
    assert len(found["digest"]) == 64
    with pytest.raises(ToolError, match="different action"):
        restarted.interaction_replay(*KEY, b"different")
    assert restarted.interaction_replay("other", KEY[1], PAYLOAD) is None
    assert "private-synthetic-value" not in path.read_text(encoding="utf-8")
    assert KEY[1] not in path.read_text(encoding="utf-8")


def test_correlated_finish_requires_checkpoint_and_live_journal(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "old")
    handle = journal.begin("interaction_browser_action", interaction_request=KEY, interaction_payload=PAYLOAD)
    assert handle is not None
    with pytest.raises(ToolError, match="dispatch checkpoint"):
        journal.finish(handle, known_result="verified", interaction_elapsed_ms=1)
    journal.checkpoint_interaction_browser(handle)
    journal.configure(None, None)
    with pytest.raises(ToolError, match="journal"):
        journal.finish(handle, known_result="verified", interaction_elapsed_ms=1)


def test_different_generation_cannot_settle_a_live_writer(tmp_path: Path) -> None:
    path = tmp_path / "recovery.jsonl"
    first = OperationRecoveryJournal()
    first.configure(path, "old")
    handle = first.begin("interaction_browser_action", interaction_request=KEY, interaction_payload=PAYLOAD)
    assert handle is not None
    first.checkpoint_interaction_browser(handle)
    second = OperationRecoveryJournal()
    second.configure(path, "new")
    assert second.interaction_status(*KEY)["state"] == "running"
    first.finish(handle, known_result="verified", interaction_elapsed_ms=1)
    assert second.interaction_status(*KEY)["state"] == "succeeded"


@pytest.mark.parametrize("dispatched", [False, True])
def test_actual_crash_before_and_after_dispatch_checkpoint(tmp_path: Path, dispatched: bool) -> None:
    path = tmp_path / "recovery.jsonl"
    command = """
import os, sys
from pathlib import Path
from core.recovery import OperationRecoveryJournal
journal = OperationRecoveryJournal()
journal.configure(Path(sys.argv[1]), "old")
handle = journal.begin("interaction_browser_action", interaction_request=("fixture", "c"*32),
                       interaction_payload=b'{"value":"private-synthetic-value","target":"synthetic"}')
if sys.argv[2] == "True":
    journal.checkpoint_interaction_browser(handle)
os._exit(23)
"""
    completed = subprocess.run([sys.executable, "-c", command, str(path), str(dispatched)], timeout=30, capture_output=True)
    assert completed.returncode == 23, completed.stderr
    journal = OperationRecoveryJournal()
    journal.configure(path, "new")
    view = journal.interaction_replay(*KEY, PAYLOAD)
    assert view is not None
    assert view["state"] == ("uncertain" if dispatched else "failed")
    assert view["dispatch_stage"] == ("may_dispatch" if dispatched else "prepared")


def test_key_loss_cannot_turn_existing_receipt_into_new_admission(tmp_path: Path) -> None:
    path = tmp_path / "recovery.jsonl"
    journal = OperationRecoveryJournal()
    journal.configure(path, "old")
    handle = journal.begin("interaction_browser_action", interaction_request=KEY, interaction_payload=PAYLOAD)
    assert handle is not None
    journal.checkpoint_interaction_browser(handle)
    journal.finish(handle, known_result="verified", interaction_elapsed_ms=1)
    path.with_name(path.name + ".interaction-key").unlink()
    with pytest.raises(ToolError, match="identity key"):
        journal.interaction_replay(*KEY, PAYLOAD)
    with pytest.raises(ToolError, match="identity key"):
        journal.begin("interaction_browser_action", interaction_request=("fixture", "d" * 32), interaction_payload=PAYLOAD)

@pytest.mark.parametrize("dispatched", [False, True])
def test_workflow_receipt_recovers_dead_writer_without_restart(tmp_path: Path, dispatched: bool) -> None:
    path = tmp_path / "recovery.jsonl"
    observer = OperationRecoveryJournal()
    observer.configure(path, "parent")
    digest = observer.interaction_binding_digest(*KEY, PAYLOAD)
    code = """
import os, sys
from pathlib import Path
from core.recovery import OperationRecoveryJournal
journal = OperationRecoveryJournal()
journal.configure(Path(sys.argv[1]), "child")
handle = journal.begin("interaction_browser_action", interaction_request=("fixture", "c"*32),
                       interaction_payload=b'{"value":"private-synthetic-value","target":"synthetic"}')
if sys.argv[2] == "True":
    journal.checkpoint_interaction_browser(handle)
os._exit(23)
"""
    completed = subprocess.run([sys.executable, "-c", code, str(path), str(dispatched)], timeout=30, capture_output=True)
    assert completed.returncode == 23
    with pytest.raises(ToolError, match="does not match"):
        observer.interaction_receipt_evidence(*KEY, "0"*64)
    assert observer.interaction_status(*KEY)["state"] == "running"
    result = observer.interaction_receipt_evidence(*KEY, digest)
    assert result["state"] == ("uncertain" if dispatched else "failed")
    assert result["conclusive"] is not dispatched
    assert not result["satisfied"]
    assert observer.interaction_receipt_evidence(*KEY, digest) == result

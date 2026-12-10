from dataclasses import replace
from pathlib import Path

import pytest

from core.errors import ToolError
from core.recovery import OperationRecoveryJournal
from core.recovery_models import NativeUIATarget

OWNER = ("fixture", "e"*32)
PAYLOAD = b"fixture bounded action"
TARGET = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))


@pytest.mark.parametrize("operation", ["mark", "finish", "checkpoint"])
def test_correlated_operation_rejects_downgraded_handle(tmp_path: Path, operation: str) -> None:
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "old")
    handle = journal.begin("ui_set_value", native_uia_protocol=True, interaction_request=OWNER, interaction_payload=PAYLOAD)
    assert handle is not None
    journal.checkpoint_native_uia(handle, TARGET, stage="prepared")
    forged = replace(handle, interaction_protocol=0)
    before = path.read_bytes()
    with pytest.raises(ToolError, match=r"interaction|Interaction"):
        if operation == "mark":
            journal.mark_uncertain(forged, "fixture")
        elif operation == "finish":
            journal.finish(forged, known_result="returned")
        else:
            journal.checkpoint_native_uia(forged, TARGET, stage="may_dispatch")
    assert path.read_bytes() == before
    assert journal.interaction_status(*OWNER)["state"] == "running"


def test_uncertain_requires_active_generation_and_clean_storage(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "old")
    handle = journal.begin("interaction_browser_action", interaction_request=OWNER, interaction_payload=PAYLOAD)
    assert handle is not None
    journal.checkpoint_interaction_browser(handle)
    other = OperationRecoveryJournal()
    other.configure(path, "new")
    before = path.read_bytes()
    with pytest.raises(ToolError, match="active"):
        other.mark_uncertain(handle, "fixture")
    assert path.read_bytes() == before
    with path.open("ab") as stream:
        stream.write(b"{broken\n")
    corrupt = path.read_bytes()
    with pytest.raises(ToolError, match="invalid record"):
        journal.mark_uncertain(handle, "fixture")
    assert path.read_bytes() == corrupt
    path.write_bytes(before)
    journal.mark_uncertain(handle, "fixture")
    settled = path.read_bytes()
    journal.mark_uncertain(handle, "fixture")
    assert path.read_bytes() == settled
    replay = journal.interaction_replay(*OWNER, PAYLOAD)
    assert replay is not None and replay["state"] == "uncertain"
    with pytest.raises(ToolError):
        journal.finish(handle, known_result="verified", interaction_elapsed_ms=1)


def test_native_correlated_dispatch_barrier_is_single_use(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "same-generation")
    handle = journal.begin("ui_set_value", native_uia_protocol=True, interaction_request=OWNER, interaction_payload=PAYLOAD)
    assert handle is not None
    journal.checkpoint_native_uia(handle, TARGET, stage="prepared")
    journal.checkpoint_native_uia(handle, TARGET, stage="prepared")
    journal.checkpoint_native_uia(handle, TARGET, stage="may_dispatch")
    before = path.read_bytes()
    with pytest.raises(ToolError, match="already crossed"):
        journal.checkpoint_native_uia(handle, TARGET, stage="may_dispatch")
    assert path.read_bytes() == before
    journal.finish(handle, known_result="verified", interaction_elapsed_ms=1)
    replay = journal.interaction_replay(*OWNER, PAYLOAD)
    assert replay is not None and replay["known_result"] == "verified"


def test_correlated_writer_cannot_settle_with_another_start_identity(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "same-generation")
    handle = journal.begin("interaction_browser_action", interaction_request=OWNER, interaction_payload=PAYLOAD)
    assert handle is not None
    forged = replace(handle, started_at="2000-01-01T00:00:00+00:00")
    before = path.read_bytes()
    with pytest.raises(ToolError, match="active journal"):
        journal.checkpoint_interaction_browser(forged)
    assert path.read_bytes() == before
    journal.checkpoint_interaction_browser(handle)
    with pytest.raises(ToolError, match="active journal"):
        journal.finish(forged, known_result="verified", interaction_elapsed_ms=1)
    journal.finish(handle, known_result="verified", interaction_elapsed_ms=1)


@pytest.mark.parametrize("change", ["pid", "pid_created"])
def test_same_generation_does_not_authorize_another_process(tmp_path: Path, change: str) -> None:
    import json
    import os

    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "same-generation")
    handle = journal.begin("interaction_browser_action", interaction_request=OWNER, interaction_payload=PAYLOAD)
    assert handle is not None
    begin = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    begin[change] = os.getpid() + 1 if change == "pid" else 1.0
    with pytest.raises(ToolError, match=r"active journal|writer identity"):
        journal._check_interaction_handle(handle, {"begin": begin})

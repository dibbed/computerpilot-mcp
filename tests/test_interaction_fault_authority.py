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


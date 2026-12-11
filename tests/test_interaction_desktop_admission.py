from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from core import config
from core.errors import ToolError
from core.interaction.engine import NotDispatched
from core.workflow_store import WorkflowStore
from tools.desktop import admission


@pytest.mark.parametrize("code", ["resource_quarantined", "resource_admission_timeout", "resource_admission_cancelled"])
def test_admission_denial_before_yield_is_not_dispatched(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def denied(**kwargs: float) -> Iterator[None]:
        raise ToolError(code, "Synthetic refusal")
        yield

    monkeypatch.setattr(admission, "desktop_input_admission", denied)
    with pytest.raises(NotDispatched) as exc, admission.interaction_desktop_admission(timeout_sec=1):
        pytest.fail("Native effect must not be reached")
    assert exc.value.code == code


def test_error_after_admission_is_never_downgraded(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def admitted(**kwargs: float) -> Iterator[None]:
        yield

    monkeypatch.setattr(admission, "desktop_input_admission", admitted)
    with pytest.raises(ToolError) as exc, admission.interaction_desktop_admission(timeout_sec=1):
        raise ToolError("resource_quarantined", "Possible effect")
    assert not isinstance(exc.value, NotDispatched)


def test_desktop_admission_quarantines_cleanup_failure_and_blocks_followup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config, "SETTINGS", replace(config.SETTINGS, state_dir=tmp_path))
    db = config.SETTINGS.workflow_db

    with pytest.raises(ToolError) as err, admission.interaction_desktop_admission(timeout_sec=1.0):
        raise ToolError("process_cleanup_incomplete", "Physical cleanup unresolved")
    assert not isinstance(err.value, NotDispatched)
    assert err.value.code == "process_cleanup_incomplete"
    assert WorkflowStore(db, recover=False).health_summary()["quarantined_resource_request_count"] == 1

    with pytest.raises(NotDispatched) as blocked, admission.interaction_desktop_admission(timeout_sec=0.2):
        pytest.fail("Quarantined desktop claim must refuse subsequent admission")
    assert blocked.value.code == "resource_quarantined"

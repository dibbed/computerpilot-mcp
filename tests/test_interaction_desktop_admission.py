from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from core.errors import ToolError
from core.interaction.engine import NotDispatched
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

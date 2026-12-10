from __future__ import annotations

import pytest

from core.interaction.engine import NotDispatched
from tools.desktop import interaction_deadline as budget


def test_worker_uses_parent_clock_not_fresh_action_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr(budget.time, "monotonic", lambda: now)
    parent = 115.0
    cutoff = budget.worker_cutoff(parent)
    now = 103.0  # startup and import time already consumed
    with budget.worker_budget(str(cutoff)):
        assert budget.action_deadline(15) == 114.5
        assert budget.remaining_budget(budget.action_deadline(15)) == 11.5
        assert budget.action_deadline(2) == 105.0
        now = 114.5
        with pytest.raises(NotDispatched):
            budget.action_deadline(15)
    assert budget.action_deadline(15) == 129.5


@pytest.mark.parametrize("raw", ["", "-1", "nan", "123.4", "0", "9" * 21])
def test_bad_or_expired_worker_budget_never_enters(raw: str) -> None:
    with pytest.raises(NotDispatched), budget.worker_budget(raw):
        pytest.fail("Expired or invalid budget must not dispatch")


def test_parent_refuses_insufficient_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(budget.time, "monotonic", lambda: 100.0)
    with pytest.raises(NotDispatched):
        budget.worker_cutoff(100.4)

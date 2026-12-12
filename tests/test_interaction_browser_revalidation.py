"""Regression for one-roundtrip exact DOM identity and bounded verification polling."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.interaction.engine import NotDispatched
from core.interaction.models import UINode
from tools.browser import interaction_adapter as adapter


@pytest.mark.parametrize(("probe", "visible", "enabled", "kind", "expected"), [
    ([[], True], True, True, "text", None),
    ([[], False], True, True, "text", "interaction_stale_target"),
    ([[], True], False, True, "text", "interaction_stale_target"),
    ([[], True], True, False, "text", "interaction_stale_target"),
    ([[], True], True, True, "password", "interaction_sensitive_target"),
])
def test_exact_revalidation_uses_one_locator_probe(
    monkeypatch: pytest.MonkeyPatch, probe: list[object], visible: bool,
    enabled: bool, kind: str, expected: str | None,
) -> None:
    page = object()
    manager = SimpleNamespace(semantic_generation=lambda sid: 1)
    driver = adapter.BrowserInteractionDriver(manager)  # type: ignore[arg-type]
    binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
    handle = SimpleNamespace(is_visible=AsyncMock(return_value=visible),
                             is_enabled=AsyncMock(return_value=enabled),
                             get_attribute=AsyncMock(return_value=kind))
    prepared = adapter.BrowserPrepared(handle, 1, page)
    node = UINode(ref="n1", role="textbox", name="Fixture", provenance="dom")
    locator = SimpleNamespace(evaluate_all=AsyncMock(return_value=probe))
    monkeypatch.setattr(adapter, "_locator", lambda *args: locator)
    monkeypatch.setattr(driver, "_page", lambda value: page)
    monkeypatch.setattr(driver, "_scope", AsyncMock(return_value=page))
    monkeypatch.setattr(driver, "_live_locator", AsyncMock(side_effect=AssertionError("redundant exact lookup")))
    if expected is None:
        assert asyncio.run(driver._revalidate(binding, prepared, node)) is page
    else:
        with pytest.raises(NotDispatched) as exc:
            asyncio.run(driver._revalidate(binding, prepared, node))
        assert exc.value.code == expected
    locator.evaluate_all.assert_awaited_once()
    assert locator.evaluate_all.await_args.args[1] is handle


def test_false_predicate_polls_are_bounded_without_shortening_stability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = adapter.BrowserInteractionDriver()
    page = object()
    binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
    request = SimpleNamespace(expected=SimpleNamespace(locator=SimpleNamespace(frame=None)))
    values = iter([False, False, False, False, True, True])
    sleeps: list[float] = []
    now = [0.0]

    async def sleep(delay: float) -> None:
        sleeps.append(delay)
        now[0] += delay

    monkeypatch.setattr(adapter, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(adapter, "asyncio", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(driver, "_page", lambda value: page)
    monkeypatch.setattr(driver, "_scope", AsyncMock(return_value=page))
    monkeypatch.setattr(adapter, "_matches_expected", AsyncMock(side_effect=lambda *args: next(values)))
    asyncio.run(driver._verify_transition(binding, page, request, 10.0))  # type: ignore[arg-type]
    assert sleeps == [.01, .01, .01, .05, .05]


def test_predispatch_read_timeout_is_not_dispatched(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.interaction.actions import Expectation
    from core.interaction.models import Locator

    driver = adapter.BrowserInteractionDriver()
    page = object()
    binding = adapter.BrowserBinding("session", "scope", ("http", "127.0.0.1", 80), page)
    request = SimpleNamespace(expected=Expectation(
        locator=Locator(role="button", name="Fixture"), property="in_viewport", equals="true",
    ))
    monkeypatch.setattr(driver, "_scope", AsyncMock(return_value=page))
    monkeypatch.setattr(adapter, "_matches_expected", AsyncMock(side_effect=TimeoutError("synthetic private value")))
    with pytest.raises(NotDispatched) as exc:
        asyncio.run(driver._check_precondition(binding, page, request, 10.0))  # type: ignore[arg-type]
    assert exc.value.code == "interaction_precondition_failed"
    assert "synthetic private value" not in str(exc.value)

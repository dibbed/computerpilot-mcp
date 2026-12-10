"""CacheRequest contract tests, written for deferred qualification."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from core.errors import ToolError
from tools.desktop.uia import _cached_semantic_reader


def fake_automation(cached: Any) -> tuple[SimpleNamespace, SimpleNamespace, list[int], list[Any]]:
    added: list[int] = []
    calls: list[Any] = []
    request = SimpleNamespace(TreeScope=None, TreeFilter=None, AutomationElementMode=None, AddProperty=added.append)
    raw_view = object()
    client = SimpleNamespace(CreateCacheRequest=lambda: request, RawViewCondition=raw_view)
    automation = SimpleNamespace(
        _AutomationClient=SimpleNamespace(instance=lambda: SimpleNamespace(IUIAutomation=client)),
        PropertyId=SimpleNamespace(NameProperty=1, AutomationIdProperty=2, ControlTypeProperty=3,
                                   IsEnabledProperty=4, IsPasswordProperty=5, IsOffscreenProperty=6),
        ControlTypeNames={50000: "ButtonControl"},
    )

    def build(cache: Any) -> Any:
        calls.append(cache)
        return cached

    element = SimpleNamespace(Element=SimpleNamespace(BuildUpdatedCache=build))
    return automation, element, added, calls


def test_cache_request_is_element_only_and_never_returns_com_object() -> None:
    cached = SimpleNamespace(CachedIsPassword=False, CachedIsOffscreen=False, CachedName="Fixture",
                             CachedAutomationId="id", CachedControlType=50000, CachedIsEnabled=True)
    auto, element, added, calls = fake_automation(cached)
    reader = _cached_semantic_reader(auto)
    result = reader(element)
    assert added == [1, 2, 3, 4, 5, 6]
    assert len(calls) == 1
    assert calls[0].TreeScope == 1 and calls[0].AutomationElementMode == 0
    assert calls[0].TreeFilter is auto._AutomationClient.instance().IUIAutomation.RawViewCondition
    assert result == {"name": "Fixture", "automation_id": "id", "control_type": "ButtonControl", "enabled": True,
                      "_cached_password": False, "_cached_offscreen": False}


def test_password_name_is_masked_in_cache_projection() -> None:
    cached = SimpleNamespace(CachedIsPassword=True, CachedIsOffscreen=False, CachedName="not for output",
                             CachedAutomationId="id", CachedControlType=50000, CachedIsEnabled=True)
    auto, element, _, _ = fake_automation(cached)
    assert _cached_semantic_reader(auto)(element)["name"] == ""


def test_missing_cache_is_failure_not_fallback() -> None:
    auto, element, _, _ = fake_automation(None)
    with pytest.raises(ToolError, match="cache could not be established"):
        _cached_semantic_reader(auto)(element)

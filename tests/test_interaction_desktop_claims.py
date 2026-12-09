"""Legacy raw input and new semantic UIA share the existing resource authority."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_desktop_uia import FakeBackend, Node

from tools.desktop import native
from tools.desktop.uia import ElementLocator, UIAutomationService, WindowLocator


def test_legacy_raw_input_waits_for_semantic_mutation(monkeypatch: pytest.MonkeyPatch) -> None:
    entered = threading.Event()
    release = threading.Event()
    raw_started = threading.Event()
    raw_effect = threading.Event()

    class HeldBackend(FakeBackend):
        def invoke(self, element: Node) -> None:
            entered.set()
            assert release.wait(5)
            super().invoke(element)

    backend = HeldBackend()
    service = UIAutomationService(backend)
    monkeypatch.setattr(native, "require_windows", lambda: None)
    monkeypatch.setattr(native, "_send_key", lambda *args, **kwargs: raw_effect.set())

    def raw() -> None:
        raw_started.set()
        native.send_hotkey(["ctrl", "s"], 0)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(service.invoke, WindowLocator(handle=10), ElementLocator(automation_id="save"))
        try:
            assert entered.wait(5)
            second = pool.submit(raw)
            assert raw_started.wait(2)
            assert not raw_effect.wait(0.3)
        finally:
            release.set()
        assert first.result(timeout=5)["ok"]
        second.result(timeout=5)
        assert raw_effect.is_set()

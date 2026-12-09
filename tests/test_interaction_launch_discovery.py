from __future__ import annotations

import os
from typing import Any

import pytest

from tools.desktop.interaction_adapter import DesktopInteractionDriver


@pytest.mark.skipif(os.name != "nt", reason="Windows HWND discovery")
def test_launch_discovery_never_starts_uia_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    import win32gui
    import win32process

    from tools.desktop import interaction_worker

    def unexpected(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Launch polling must not start a UIA worker")

    monkeypatch.setattr(interaction_worker, "call_worker", unexpected)
    monkeypatch.setattr(win32gui, "EnumWindows", lambda callback, _: [callback(h, None) for h in (1, 2, 3, 4)])
    monkeypatch.setattr(win32process, "GetWindowThreadProcessId", lambda h: (1, 42 if h != 1 else 99))
    monkeypatch.setattr(win32gui, "IsWindow", lambda h: True)
    monkeypatch.setattr(win32gui, "GetAncestor", lambda h, _: h)
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda h: h != 3)
    monkeypatch.setattr(win32gui, "GetWindowText", lambda h: "Fixture" if h in (1, 2, 3) else "Other")
    driver = DesktopInteractionDriver()
    assert driver._launch_windows(42, "Fixture", 1.0) == {"total_count": 1, "items": [{"handle": 2}]}
    monkeypatch.setattr(win32gui, "GetWindowText", lambda h: "Fixture")
    assert driver._launch_windows(42, "Fixture", 1.0)["total_count"] == 2

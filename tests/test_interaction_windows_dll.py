"""The shared Windows DLL boundary must preserve platform admission."""
from __future__ import annotations

import pytest

from core.errors import ToolError
from tools.desktop import native


def test_windows_dll_requires_platform_before_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied() -> None:
        raise ToolError("windows_only", "Windows required")

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("DLL loader called without Windows admission")

    monkeypatch.setattr(native, "require_windows", denied)
    monkeypatch.setattr(native.ctypes, "WinDLL", unexpected, raising=False)
    with pytest.raises(ToolError, match="Windows required"):
        native._windows_dll("user32")


def test_windows_dll_preserves_last_error_and_missing_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()

    def load(name: str, *, use_last_error: bool) -> object:
        assert name == "user32" and use_last_error
        return sentinel

    monkeypatch.setattr(native, "require_windows", lambda: None)
    monkeypatch.setattr(native.ctypes, "WinDLL", load, raising=False)
    assert native._windows_dll("user32") is sentinel
    monkeypatch.delattr(native.ctypes, "WinDLL")
    with pytest.raises(OSError, match="unavailable"):
        native._windows_dll("user32")

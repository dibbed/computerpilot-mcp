from __future__ import annotations

import asyncio
import os
from typing import Any, cast

import psutil
import pytest

from core.errors import ToolError
from core.interaction.models import DesktopAttach
from tools.desktop import interaction_adapter
from tools.desktop.interaction_adapter import DesktopInteractionDriver, verify_window
from tools.desktop.uia import UIAutomationService, WindowLocator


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


def test_verify_window_and_attach_reject_pid_reuse_and_wrong_session(monkeypatch: pytest.MonkeyPatch) -> None:
    created_times = [1234.5]
    sessions = {42: 2, os.getpid(): 2}
    verified: list[WindowLocator] = []

    class FakeProc:
        def create_time(self) -> float:
            if created_times[0] < 0:
                raise psutil.NoSuchProcess(42)
            return created_times[0]

    class FakeService:
        def __init__(self, *, mutate_created: float | None = None) -> None:
            self.mutate_created = mutate_created

        def interaction_verify_window(self, locator: WindowLocator) -> None:
            verified.append(locator)
            if self.mutate_created is not None:
                created_times[0] = self.mutate_created

    monkeypatch.setattr(interaction_adapter, "require_windows", lambda: None)
    monkeypatch.setattr(interaction_adapter.psutil, "Process", lambda pid: FakeProc())
    monkeypatch.setattr(interaction_adapter, "windows_session_id", lambda pid: sessions[pid])

    attach = DesktopAttach(pid=42, process_created=1234.5, handle=9001, session_id=2, modal_parent_handle=7000)
    driver = DesktopInteractionDriver(service=cast(UIAutomationService, FakeService()))
    binding = asyncio.run(driver.open(attach))
    assert binding.window == attach
    assert verified == [WindowLocator(pid=42, handle=9001, modal_parent_handle=7000)]

    # Pre-verify PID reuse must fail before invoking UIA verification.
    verified.clear()
    created_times[0] = 9999.0
    with pytest.raises(ToolError) as pre_err:
        verify_window(attach, cast(UIAutomationService, FakeService()))
    assert pre_err.value.code == "interaction_stale_surface"
    assert not verified

    # Missing process refuses attach cleanly.
    created_times[0] = -1.0
    with pytest.raises(ToolError) as gone_err:
        verify_window(attach, cast(UIAutomationService, FakeService()))
    assert gone_err.value.code == "interaction_stale_surface"

    # Session zero or mismatched caller/target sessions are rejected.
    created_times[0] = 1234.5
    for bad_attach, caller_sess, target_sess in (
        (attach.model_copy(update={"session_id": 0}), 2, 2),
        (attach, 2, 3),
        (attach, 3, 2),
    ):
        sessions[os.getpid()] = caller_sess
        sessions[42] = target_sess
        with pytest.raises(ToolError) as sess_err:
            verify_window(bad_attach, cast(UIAutomationService, FakeService()))
        assert sess_err.value.code == "interaction_wrong_session"

    # Post-verify TOCTOU PID reuse detected immediately after UIA window verification.
    sessions[os.getpid()] = 2
    sessions[42] = 2
    with pytest.raises(ToolError) as toctou_err:
        verify_window(attach, cast(UIAutomationService, FakeService(mutate_created=5678.0)))
    assert toctou_err.value.code == "interaction_stale_surface"
    assert verified == [WindowLocator(pid=42, handle=9001, modal_parent_handle=7000)]

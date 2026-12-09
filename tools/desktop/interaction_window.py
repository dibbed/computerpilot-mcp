"""Exact owned HWND state, without global cursor or keyboard input."""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from typing import Any

import psutil

from core.errors import ToolError
from core.interaction.engine import NotDispatched
from core.interaction.models import DesktopAttach
from tools.desktop.native import _windows_dll

OWNED_WINDOW_ID = "__cp_owned_window__"


def window_state(binding: DesktopAttach) -> str:
    if os.name != "nt":
        raise NotDispatched("interaction_window_scope", "Windows window operations require Windows.")
    import win32gui
    import win32process

    from tools.desktop.interaction_adapter import windows_session_id

    try:
        if (
            psutil.Process(binding.pid).create_time() != binding.process_created
            or not win32gui.IsWindow(binding.handle)
            or win32process.GetWindowThreadProcessId(binding.handle)[1] != binding.pid
            or windows_session_id(binding.pid) != binding.session_id
            or windows_session_id(os.getpid()) != binding.session_id
            or not win32gui.IsWindowVisible(binding.handle)
        ):
            raise NotDispatched("interaction_window_scope", "Owned window identity or session changed.")
    except psutil.Error:
        raise NotDispatched("interaction_window_scope", "Owned window process is unavailable.") from None
    if win32gui.IsIconic(binding.handle):
        return "minimized"
    if win32gui.GetWindowPlacement(binding.handle)[1] == 3:
        return "maximized"
    return "normal"


def set_window_state(binding: DesktopAttach, desired: str) -> None:
    if desired not in {"normal", "minimized"}:
        raise ValueError("Unsupported window state")
    window_state(binding)
    user = _windows_dll("user32")
    fn = user.ShowWindowAsync
    fn.argtypes = [wintypes.HWND, ctypes.c_int]
    fn.restype = wintypes.BOOL
    if not fn(binding.handle, 6 if desired == "minimized" else 9):
        raise RuntimeError("Owned window state request failed.")

def discover_owned_windows(pid: int, title: str, remaining: float) -> dict[str, Any]:
    """Cheap bounded polling of exact visible top-level windows for a launched PID.

    No UIA calls against unrelated processes. The caller still verifies the
    selected window through its normal isolated UIA worker.
    """
    import win32gui
    import win32process

    deadline = time.monotonic() + min(remaining, 2.0)
    matches: list[dict[str, int]] = []
    visited = 0

    def inspect(hwnd: int, _: object) -> bool:
        nonlocal visited
        visited += 1
        if visited > 10000 or time.monotonic() >= deadline:
            raise ToolError("interaction_window_discovery_budget", "Owned window discovery exceeded its budget.")
        if (
            win32process.GetWindowThreadProcessId(hwnd)[1] == pid
            and win32gui.IsWindow(hwnd) and win32gui.GetAncestor(hwnd, 2) == hwnd
            and win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == title
        ):
            matches.append({"handle": hwnd})
        return True

    try:
        win32gui.EnumWindows(inspect, None)
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError("interaction_window_discovery_failed", "Could not enumerate the owned window safely.") from exc
    return {"total_count": len(matches), "items": matches[:2]}

def verify_modal_owner(pid: int, hwnd: int, parent: int) -> None:
    """Exact same-process modal ownership and disabled parent, no title guess."""
    import win32gui
    import win32process

    try:
        if (
            hwnd == parent or not win32gui.IsWindow(hwnd) or not win32gui.IsWindow(parent)
            or win32gui.GetAncestor(hwnd, 2) != hwnd or win32gui.GetAncestor(parent, 2) != parent
            or win32process.GetWindowThreadProcessId(hwnd)[1] != pid
            or win32process.GetWindowThreadProcessId(parent)[1] != pid
            or win32gui.GetWindow(hwnd, 4) != parent
            or not win32gui.IsWindowVisible(hwnd) or not win32gui.IsWindowEnabled(hwnd)
            or win32gui.IsWindowEnabled(parent)
        ):
            raise NotDispatched("interaction_modal_scope", "Exact owned modal relationship changed.")
    except NotDispatched:
        raise
    except Exception as exc:
        raise NotDispatched("interaction_modal_scope", "Owned modal relationship is unavailable.") from exc

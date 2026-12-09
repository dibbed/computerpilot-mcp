"""Explicit owned focused edit pilot. Only bounded edit keys; no arbitrary hotkey or cursor movement.

This pilot requires a real default input desktop, equal medium integrity,
and the exact focused native edit HWND. It is not a tenant sandbox.
"""
from __future__ import annotations

import ctypes
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from typing import Any

import psutil

from core.errors import ToolError
from core.interaction.engine import NotDispatched
from core.recovery_models import NativeUIATarget
from tools.desktop.native import (
    INPUT,
    INPUT_KEYBOARD,
    KEYBDINPUT,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    _user32,
    _windows_dll,
    foreground_identity,
)


class _GUIThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        *[(name, wintypes.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")],
        ("rect", wintypes.RECT),
    ]


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _desktop_name(user: Any, handle: int) -> str:
    fn = user.GetUserObjectInformationW
    fn.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    fn.restype = wintypes.BOOL
    text, size = ctypes.create_unicode_buffer(128), wintypes.DWORD()
    if not handle or not fn(handle, 2, text, ctypes.sizeof(text), ctypes.byref(size)):
        raise NotDispatched("interaction_input_desktop", "Input desktop identity is unavailable.")
    return text.value


def require_default_desktop() -> None:
    user = _user32()
    kernel = _windows_dll("kernel32")
    user.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user.OpenInputDesktop.restype = wintypes.HANDLE
    user.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user.GetThreadDesktop.restype = wintypes.HANDLE
    user.CloseDesktop.argtypes = [wintypes.HANDLE]
    user.CloseDesktop.restype = wintypes.BOOL
    active = user.OpenInputDesktop(0, False, 1)
    if not active:
        raise NotDispatched("interaction_input_desktop", "Input desktop cannot be opened.")
    try:
        if _desktop_name(user, active) != "Default" or _desktop_name(user, user.GetThreadDesktop(kernel.GetCurrentThreadId())) != "Default":
            raise NotDispatched("interaction_input_desktop", "Secure, locked or nondefault input desktop is not supported.")
    finally:
        user.CloseDesktop(active)


def integrity(pid: int) -> int:
    import win32api
    import win32con
    import win32security

    process = win32api.OpenProcess(0x1000, False, pid)
    try:
        token = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
        try:
            sid, _ = win32security.GetTokenInformation(token, win32security.TokenIntegrityLevel)
            return int(sid.GetSubAuthority(sid.GetSubAuthorityCount()-1))
        finally:
            token.Close()
    finally:
        process.Close()


def last_input_tick() -> int:
    user = _user32()
    info = _LastInput(ctypes.sizeof(_LastInput), 0)
    user.GetLastInputInfo.argtypes = [ctypes.POINTER(_LastInput)]
    user.GetLastInputInfo.restype = wintypes.BOOL
    if not user.GetLastInputInfo(ctypes.byref(info)):
        raise NotDispatched("interaction_input_state", "Cannot establish input activity state.")
    return int(info.dwTime)


def require_focus(target: NativeUIATarget) -> None:
    import win32gui
    import win32process

    from tools.desktop.interaction_adapter import windows_session_id

    require_default_desktop()
    if not target.pid or not target.window_handle or not target.element_handle or not target.process_created:
        raise NotDispatched("interaction_input_scope", "An exact native edit HWND is required.")
    try:
        if (
            psutil.Process(target.pid).create_time() != target.process_created
            or windows_session_id(target.pid) != windows_session_id(os.getpid())
            or foreground_identity() != (target.window_handle, target.pid)
            or not win32gui.IsWindow(target.element_handle) or not win32gui.IsWindowEnabled(target.element_handle)
            or win32gui.GetAncestor(target.element_handle, 2) != target.window_handle
            or win32process.GetWindowThreadProcessId(target.element_handle)[1] != target.pid
        ):
            raise NotDispatched("interaction_foreground_changed", "Exact owned foreground edit identity required.")
        user = _user32()
        thread_id = win32process.GetWindowThreadProcessId(target.window_handle)[0]
        info = _GUIThreadInfo()
        info.cbSize = ctypes.sizeof(info)
        user.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUIThreadInfo)]
        user.GetGUIThreadInfo.restype = wintypes.BOOL
        if (
            not user.GetGUIThreadInfo(thread_id, ctypes.byref(info)) or info.active != target.window_handle
            or info.focus != target.element_handle or info.capture or info.menu or info.move or info.flags & 0x1e
        ):
            raise NotDispatched("interaction_foreground_changed", "Native keyboard focus or window interaction state changed.")
    except (OSError, psutil.Error):
        raise NotDispatched("interaction_foreground_changed", "Native focus could not be established.") from None


def require_idle_keys() -> None:
    user = _user32()
    user.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user.GetAsyncKeyState.restype = ctypes.c_short
    if any(user.GetAsyncKeyState(key) & 0x8000 for key in range(1, 255)):
        raise NotDispatched("interaction_user_input", "A physical key or button is currently held.")


def require_edit_scope(target: NativeUIATarget) -> int:
    require_focus(target)
    assert target.pid is not None
    if integrity(os.getpid()) != 8192 or integrity(target.pid) != 8192:
        raise NotDispatched("interaction_integrity", "Pilot requires equal medium-integrity processes.")
    require_idle_keys()
    return last_input_tick()


def _send_batch(entries: list[INPUT], releases: list[INPUT]) -> None:
    user = _user32()
    batch = (INPUT * len(entries))(*entries)
    if user.SendInput(len(batch), batch, ctypes.sizeof(INPUT)) != len(batch):
        # Partial insertion is uncertain. Only release the attempted keys.
        cleanup = (INPUT * len(releases))(*releases)
        if user.SendInput(len(cleanup), cleanup, ctypes.sizeof(INPUT)) != len(cleanup):
            raise ToolError("process_cleanup_incomplete", "Physical key release could not be confirmed.")
        raise RuntimeError("Physical input insertion was incomplete.")


def _key(vk: int, flags: int = 0, unit: int = 0) -> INPUT:
    return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, unit, flags, 0, 0))


def key_guarded(target: NativeUIATarget, verb: str, value: str, deadline: float) -> None:
    """One bounded keyboard batch. The caller owns the durable dispatch barrier."""
    if verb == "physical_press" and value in {"Backspace", "Delete"}:
        vk = 0x08 if value == "Backspace" else 0x2E
        flags = 0 if value == "Backspace" else 0x0001  # KEYEVENTF_EXTENDEDKEY
        up = _key(vk, flags | KEYEVENTF_KEYUP)
        entries, releases = [_key(vk, flags), up], [up]
    elif verb == "physical_hotkey" and value == "Ctrl+Z":
        ctrl_up, z_up = _key(0x11, KEYEVENTF_KEYUP), _key(0x5A, KEYEVENTF_KEYUP)
        entries, releases = [_key(0x11), _key(0x5A), z_up, ctrl_up], [z_up, ctrl_up]
    else:
        raise ValueError("Unsupported physical edit key")
    require_focus(target)
    require_idle_keys()
    if time.monotonic() >= deadline:
        raise TimeoutError("Physical edit deadline expired.")
    _send_batch(entries, releases)


def type_guarded(target: NativeUIATarget, text: str, deadline: float) -> None:
    raw = text.encode("utf-16-le")
    for offset in range(0, len(raw), 2):
        require_focus(target)
        require_idle_keys()
        if time.monotonic() >= deadline:
            raise TimeoutError("Physical edit deadline expired.")
        unit = int.from_bytes(raw[offset:offset+2], "little")
        up = _key(0, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, unit)
        _send_batch([_key(0, KEYEVENTF_UNICODE, unit), up], [up])


@contextmanager
def empty_clipboard_lease(hwnd: int, text: str) -> Iterator[Callable[[], None]]:
    """Only use an already-empty clipboard. Never read or overwrite user data."""
    import win32clipboard

    if not win32clipboard.GetClipboardSequenceNumber():
        raise NotDispatched("interaction_clipboard_unavailable", "Clipboard sequence is unavailable.")
    sequence = None
    try:
        win32clipboard.OpenClipboard(hwnd)
        try:
            if win32clipboard.CountClipboardFormats() != 0:
                raise NotDispatched("interaction_clipboard_busy", "Existing clipboard content will not be overwritten.")
            win32clipboard.EmptyClipboard()
            try:
                win32clipboard.SetClipboardText(text, 13)  # CF_UNICODETEXT
            finally:
                sequence = win32clipboard.GetClipboardSequenceNumber()
                if not sequence:
                    raise ToolError("process_cleanup_incomplete", "Clipboard ownership could not be established.")
        finally:
            win32clipboard.CloseClipboard()

        def verify() -> None:
            if not sequence or win32clipboard.GetClipboardSequenceNumber() != sequence:
                raise RuntimeError("Clipboard ownership changed.")

        verify()
        yield verify
    finally:
        if sequence:
            try:
                win32clipboard.OpenClipboard(hwnd)
                try:
                    if win32clipboard.GetClipboardSequenceNumber() != sequence:
                        raise ToolError("process_cleanup_incomplete", "Clipboard changed; foreign content was preserved.")
                    win32clipboard.EmptyClipboard()
                    if win32clipboard.CountClipboardFormats() != 0:
                        raise ToolError("process_cleanup_incomplete", "Clipboard cleanup was not confirmed.")
                finally:
                    win32clipboard.CloseClipboard()
            except Exception as exc:
                raise ToolError("process_cleanup_incomplete", "Clipboard cleanup could not be proven.") from exc


@contextmanager
def paste_guarded(target: NativeUIATarget, text: str, deadline: float) -> Iterator[Callable[[], None]]:
    assert target.window_handle is not None
    with empty_clipboard_lease(target.window_handle, text) as verify:
        require_focus(target)
        require_idle_keys()
        verify()
        if time.monotonic() >= deadline:
            raise TimeoutError("Clipboard paste deadline expired.")
        ctrl_up, v_up = _key(0x11, KEYEVENTF_KEYUP), _key(0x56, KEYEVENTF_KEYUP)
        _send_batch([_key(0x11), _key(0x56), v_up, ctrl_up], [v_up, ctrl_up])
        # Ensure the queued paste has settled before clearing our text.
        # The caller verifies the exact value while the lease is still live.
        yield verify
        verify()

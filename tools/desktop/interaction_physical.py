"""Explicit owned foreground input pilot. No arbitrary hotkeys or caller-supplied pointer coordinates.

This pilot requires a real default input desktop, equal medium integrity,
and an exact owned native child HWND (keyboard focus for edits). It is not a tenant sandbox.
"""
from __future__ import annotations

import ctypes
import logging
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
    INPUT_MOUSE,
    KEYBDINPUT,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    MOUSEINPUT,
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


def _require_foreground_target(target: NativeUIATarget, *, keyboard: bool, settling_drag: bool = False) -> bool:
    import win32gui
    import win32process

    from tools.desktop.interaction_adapter import windows_session_id

    require_default_desktop()
    if not target.pid or not target.window_handle or not target.element_handle or not target.process_created:
        raise NotDispatched("interaction_input_scope", "An exact native target HWND is required.")
    try:
        reason = None
        if psutil.Process(target.pid).create_time() != target.process_created:
            reason = "process_created"
        elif windows_session_id(target.pid) != windows_session_id(os.getpid()):
            reason = "session"
        elif foreground_identity() != (target.window_handle, target.pid):
            reason = "foreground"
        elif not win32gui.IsWindow(target.element_handle):
            reason = "window"
        elif not win32gui.IsWindowEnabled(target.element_handle):
            reason = "enabled"
        elif not win32gui.IsWindowVisible(target.element_handle):
            reason = "visible"
        elif win32gui.GetAncestor(target.element_handle, 2) != target.window_handle:
            reason = "root"
        elif win32process.GetWindowThreadProcessId(target.element_handle)[1] != target.pid:
            reason = "owner"
        if reason is not None:
            logging.getLogger(__name__).warning("Native foreground predicate rejected: %s", reason)
            raise NotDispatched("interaction_foreground_changed", "Exact owned foreground target identity required.")
        user = _user32()
        thread_id = win32process.GetWindowThreadProcessId(target.window_handle)[0]
        info = _GUIThreadInfo()
        info.cbSize = ctypes.sizeof(info)
        user.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUIThreadInfo)]
        user.GetGUIThreadInfo.restype = wintypes.BOOL
        if not user.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
            reason = "thread_info"
        elif info.active != target.window_handle:
            reason = "active"
        elif keyboard and info.focus != target.element_handle:
            reason = "keyboard_focus"
        elif info.menu or info.move or info.flags & 0x1e:
            reason = "menu_or_move"
        elif info.capture:
            if not settling_drag:
                reason = "source_capture" if info.capture == target.element_handle else "other_capture"
            elif not win32gui.IsWindow(info.capture):
                # GetGUIThreadInfo can return a stale HWND during a GUI
                # transition. Defer read-only settlement, never treat it as
                # idle or as authority to inject input.
                logging.getLogger(__name__).warning("Native drag settlement: stale capture handle")
            elif win32gui.GetAncestor(info.capture, 2) != target.window_handle:
                reason = "settlement_capture_other_root"
            elif win32process.GetWindowThreadProcessId(info.capture) != (thread_id, target.pid):
                reason = "settlement_capture_other_thread_or_pid"
        if reason is not None:
            logging.getLogger(__name__).warning("Native foreground predicate rejected: %s", reason)
            raise NotDispatched("interaction_foreground_changed", "Native keyboard focus or window interaction state changed.")
        return not info.capture
    except (OSError, psutil.Error):
        logging.getLogger(__name__).warning("Native foreground predicate rejected: os_query")
        raise NotDispatched("interaction_foreground_changed", "Native focus could not be established.") from None


class DragCapturePending(RuntimeError):
    """Owned capture has not settled; only the read-only verification loop may wait."""


def drag_capture_released(source: NativeUIATarget) -> bool:
    """Observe the bound root's transient capture after the complete input batch.

    Never inject input or tolerate a foreign root, process, thread or foreground change.
    The caller must still revalidate both endpoints once capture is released.
    """
    return _require_foreground_target(source, keyboard=False, settling_drag=True)


def require_focus(target: NativeUIATarget) -> None:
    _require_foreground_target(target, keyboard=True)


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
    inserted = user.SendInput(len(batch), batch, ctypes.sizeof(INPUT))
    if inserted != len(batch):
        # A zero-insertion result needs no release. Injecting releases in
        # that case could affect keys held by another input source.
        if inserted:
            cleanup = (INPUT * len(releases))(*releases)
            if user.SendInput(len(cleanup), cleanup, ctypes.sizeof(INPUT)) != len(cleanup):
                raise ToolError("process_cleanup_incomplete", "Physical input release could not be confirmed.")
        # The enclosing action barrier is already durable: never retry.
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


@contextmanager
def pointer_coordinates() -> Iterator[None]:
    """The pilot accepts physical coordinates only in an explicit PMv2 context."""
    user = _user32()
    awareness = user.SetThreadDpiAwarenessContext
    awareness.argtypes = [ctypes.c_void_p]
    awareness.restype = ctypes.c_void_p
    previous = awareness(ctypes.c_void_p(-4))
    if not previous:
        raise NotDispatched("interaction_input_geometry", "Physical pointer coordinates are unavailable.")
    try:
        yield
    finally:
        if not awareness(previous):
            raise ToolError("process_cleanup_incomplete", "Pointer DPI context could not be restored.")


def require_pointer_target(target: NativeUIATarget, *, settling_drag: bool = False) -> tuple[int, int]:
    import win32gui

    if settling_drag:
        if not drag_capture_released(target):
            raise DragCapturePending("Owned drag capture is still active")
    else:
        _require_foreground_target(target, keyboard=False)
    assert target.pid is not None and target.window_handle is not None and target.element_handle is not None
    if target.window_handle == target.element_handle or integrity(os.getpid()) != 8192 or integrity(target.pid) != 8192:
        raise NotDispatched("interaction_input_scope", "Pointer pilot requires an exact native child and medium integrity.")
    require_idle_keys()
    dpi = _user32().GetDpiForWindow
    dpi.argtypes = [wintypes.HWND]
    dpi.restype = wintypes.UINT
    if dpi(target.window_handle) != 96 or dpi(target.element_handle) != 96:
        raise NotDispatched("interaction_input_geometry", "Pointer pilot is limited to 96 DPI.")
    left, top, right, bottom = win32gui.GetClientRect(target.element_handle)
    if not (0 <= left < right <= 8192 and 0 <= top < bottom <= 8192):
        raise NotDispatched("interaction_input_geometry", "Native control client rectangle is invalid.")
    client_points = ((left, top), (right - 1, top), (left, bottom - 1), (right - 1, bottom - 1),
                     ((left + right) // 2, (top + bottom) // 2))
    points = tuple(win32gui.ClientToScreen(target.element_handle, point) for point in client_points)
    if any(win32gui.WindowFromPoint(point) != target.element_handle for point in points):
        raise NotDispatched("interaction_input_hit_test", "Native button is occluded or its hit identity changed.")
    return int(points[-1][0]), int(points[-1][1])


def click_guarded(target: NativeUIATarget, point: tuple[int, int], tick: int, deadline: float) -> None:
    """Move once to the live native button center, then revalidate before a single click."""
    import win32gui

    if require_pointer_target(target) != point or last_input_tick() != tick:
        raise RuntimeError("Physical pointer target or input activity changed.")
    if time.monotonic() >= deadline:
        raise TimeoutError("Physical pointer deadline expired.")
    if not _user32().SetCursorPos(*point):
        raise RuntimeError("Physical cursor move failed.")
    if require_pointer_target(target) != point or tuple(win32gui.GetCursorPos()) != point:
        raise RuntimeError("Physical pointer geometry or cursor position changed.")
    if time.monotonic() >= deadline:
        raise TimeoutError("Physical pointer deadline expired before click.")
    down = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, 2, 0, 0))
    up = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, 4, 0, 0))
    _send_batch([down, up], [up])


def absolute_pointer(point: tuple[int, int], bounds: tuple[int, int, int, int]) -> tuple[int, int]:
    """Convert physical screen pixel center to bounded virtual-desktop input units."""
    x, y = point
    left, top, width, height = bounds
    if not (1 <= width <= 65536 and 1 <= height <= 65536 and left <= x < left + width and top <= y < top + height):
        raise ValueError("Pointer lies outside a representable virtual desktop")
    return ((x - left) * 65536 + 32768) // width, ((y - top) * 65536 + 32768) // height


def _virtual_bounds() -> tuple[int, int, int, int]:
    metrics = _user32().GetSystemMetrics
    metrics.argtypes = [ctypes.c_int]
    metrics.restype = ctypes.c_int
    return int(metrics(76)), int(metrics(77)), int(metrics(78)), int(metrics(79))


def require_drag_targets(
    source: NativeUIATarget, destination: NativeUIATarget, *, settling_drag: bool = False,
) -> tuple[tuple[int, int], tuple[int, int]]:
    import win32gui

    if (
        source.pid != destination.pid or source.process_created != destination.process_created
        or source.window_handle != destination.window_handle or source.element_handle == destination.element_handle
    ):
        raise NotDispatched("interaction_drag_scope", "Drag endpoints must be distinct native children of the same root.")
    start = require_pointer_target(source, settling_drag=settling_drag)
    end = require_pointer_target(destination, settling_drag=settling_drag)
    if start == end:
        raise NotDispatched("interaction_drag_scope", "Drag endpoints overlap.")
    # Sample the bounded segment, rejecting crossing another root or overlay.
    distance = max(abs(end[0] - start[0]), abs(end[1] - start[1]))
    if distance > 8192:
        raise NotDispatched("interaction_drag_scope", "Drag segment exceeds its geometry budget.")
    steps = max(1, (distance + 7) // 8)
    for index in range(steps + 1):
        point = tuple(a + (b - a) * index // steps for a, b in zip(start, end, strict=True))
        hit = win32gui.WindowFromPoint(point)
        if not hit or win32gui.GetAncestor(hit, 2) != source.window_handle:
            raise NotDispatched("interaction_input_hit_test", "Drag segment crosses another root or overlay.")
    return start, end


def drag_guarded(
    source: NativeUIATarget, destination: NativeUIATarget,
    points: tuple[tuple[int, int], tuple[int, int]], tick: int, deadline: float,
) -> None:
    """One bounded down/move/up batch; never hold a button across worker calls."""
    import win32gui

    if require_drag_targets(source, destination) != points or last_input_tick() != tick:
        raise RuntimeError("Physical drag geometry or activity changed.")
    if time.monotonic() >= deadline:
        raise TimeoutError("Physical drag deadline expired.")
    bounds = _virtual_bounds()
    start, end = points
    sx, sy = absolute_pointer(start, bounds)
    dx, dy = absolute_pointer(end, bounds)
    if not _user32().SetCursorPos(*start):
        raise RuntimeError("Physical drag cursor move failed.")
    if require_drag_targets(source, destination) != points or tuple(win32gui.GetCursorPos()) != start or _virtual_bounds() != bounds:
        raise RuntimeError("Physical drag endpoints changed before input.")
    if time.monotonic() >= deadline:
        raise TimeoutError("Physical drag deadline expired before input.")
    move_flags = 0xC001  # MOVE | ABSOLUTE | VIRTUALDESK
    down = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(sx, sy, 0, move_flags | 2, 0, 0))
    move = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dx, dy, 0, move_flags, 0, 0))
    up = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dx, dy, 0, move_flags | 4, 0, 0))
    # Cleanup releases only the button: no second pointer move or drag.
    release = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, 4, 0, 0))
    _send_batch([down, move, up], [release])


def type_guarded(target: NativeUIATarget, text: str, deadline: float) -> None:
    # Validate the entire input before dispatching any scalar. A non-BMP
    # scalar must use one batch, never split a UTF-16 surrogate pair across
    # separate focus checks or separate SendInput calls.
    text.encode("utf-16-le")
    for character in text:
        require_focus(target)
        require_idle_keys()
        if time.monotonic() >= deadline:
            raise TimeoutError("Physical edit deadline expired.")
        raw = character.encode("utf-16-le")
        entries: list[INPUT] = []
        releases: list[INPUT] = []
        for offset in range(0, len(raw), 2):
            unit = int.from_bytes(raw[offset:offset + 2], "little")
            up = _key(0, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, unit)
            entries.extend((_key(0, KEYEVENTF_UNICODE, unit), up))
            releases.append(up)
        _send_batch(entries, releases)


@contextmanager
def _clipboard_owner_window(target: int) -> Iterator[int]:
    """Use a fresh invisible window owned by this worker, not the target app."""
    import win32gui

    if not win32gui.IsWindow(target):
        raise NotDispatched("interaction_foreground_changed", "Clipboard target window is unavailable.")
    # HWND_MESSAGE: a private message-only window, never shown or focused.
    owner = win32gui.CreateWindowEx(0, "STATIC", "", 0, 0, 0, 0, 0, -3, 0, 0, None)
    if not owner:
        raise NotDispatched("interaction_clipboard_unavailable", "Clipboard owner window could not be created.")
    try:
        yield owner
    finally:
        try:
            win32gui.DestroyWindow(owner)
        except Exception as exc:
            raise ToolError("process_cleanup_incomplete", "Clipboard owner window cleanup failed.") from exc


@contextmanager
def empty_clipboard_lease(hwnd: int, text: str) -> Iterator[Callable[[], None]]:
    """Only use an already-empty clipboard. Never read or overwrite user data."""
    import win32clipboard as clip

    with _clipboard_owner_window(hwnd) as owner:
        sequence = None
        published = False

        def require_owned() -> None:
            if clip.GetClipboardOwner() != owner:
                raise ToolError("process_cleanup_incomplete", "Clipboard changed; foreign content was preserved.")

        try:
            clip.OpenClipboard(owner)
            try:
                # The pywin32 count wrapper raises on a valid zero.
                if clip.EnumClipboardFormats(0) != 0:
                    raise NotDispatched("interaction_clipboard_busy", "Existing clipboard content will not be overwritten.")
                clip.EmptyClipboard()
                if not clip.GetClipboardSequenceNumber() or clip.GetClipboardOwner() != owner:
                    raise NotDispatched("interaction_clipboard_unavailable", "Clipboard sequence is unavailable.")
                try:
                    clip.SetClipboardText(text, 13)  # CF_UNICODETEXT
                    published = True
                except BaseException:
                    # Still holding the original lock: only clear our own data.
                    try:
                        require_owned()
                        clip.EmptyClipboard()
                        if clip.EnumClipboardFormats(0) != 0:
                            raise ToolError("process_cleanup_incomplete", "Clipboard cleanup was not confirmed.")
                    except Exception as cleanup:
                        raise ToolError("process_cleanup_incomplete", "Clipboard publication cleanup failed.") from cleanup
                    raise
            finally:
                clip.CloseClipboard()

            # CloseClipboard can synthesize CF_TEXT, CF_OEMTEXT and CF_LOCALE
            # and advance the sequence. Reacquire the lock and authenticate the
            # fresh worker-owned window and bounded format metadata BEFORE
            # accepting the post-publication sequence. Never read payloads.
            clip.OpenClipboard(owner)
            try:
                require_owned()
                formats: set[int] = set()
                previous = 0
                for _ in range(5):
                    current = clip.EnumClipboardFormats(previous)
                    if current == 0:
                        break
                    if current not in {1, 7, 13, 16} or current in formats:
                        raise ToolError("process_cleanup_incomplete", "Unexpected clipboard formats; content was preserved.")
                    formats.add(current)
                    previous = current
                if 13 not in formats or not (sequence := clip.GetClipboardSequenceNumber()):
                    raise ToolError("process_cleanup_incomplete", "Clipboard ownership could not be established.")
            finally:
                clip.CloseClipboard()

            def verify() -> None:
                if clip.GetClipboardOwner() != owner or not sequence or clip.GetClipboardSequenceNumber() != sequence:
                    raise RuntimeError("Clipboard ownership changed.")

            verify()
            yield verify
        finally:
            if published:
                if not sequence:
                    raise ToolError("process_cleanup_incomplete", "Clipboard publication could not be authenticated; content preserved.")
                try:
                    clip.OpenClipboard(owner)
                    try:
                        require_owned()
                        if clip.GetClipboardSequenceNumber() != sequence:
                            raise ToolError("process_cleanup_incomplete", "Clipboard changed; foreign content was preserved.")
                        clip.EmptyClipboard()
                        if clip.EnumClipboardFormats(0) != 0:
                            raise ToolError("process_cleanup_incomplete", "Clipboard cleanup was not confirmed.")
                    finally:
                        clip.CloseClipboard()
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

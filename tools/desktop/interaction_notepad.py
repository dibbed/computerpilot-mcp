"""Restricted classic Notepad Save via the owned window's native menu command.

Only an existing explicit UTF-8 file from the exact process command line is
supported. Never sends physical keys or arbitrary window messages.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from core.interaction.engine import NotDispatched
from core.recovery_models import NativeUIATarget
from core.state_paths import unlinked_directory_tree, unlinked_regular_file
from tools.desktop.native import _windows_dll

_MAX_BYTES = 1024 * 1024


def _bytes(path: Path) -> bytes:
    if not unlinked_directory_tree(path.parent) or not unlinked_regular_file(path):
        raise NotDispatched("interaction_save_file_scope", "Save requires an existing nonlinked local file.")
    before = path.lstat()
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if before.st_nlink != 1 or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise NotDispatched("interaction_save_file_scope", "Save file identity is not unique.")
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES or data.startswith(b"\xef\xbb\xbf"):
        raise NotDispatched("interaction_save_encoding", "Only bounded UTF-8 files without BOM are supported.")
    try:
        data.decode("utf-8")
    except UnicodeError:
        raise NotDispatched("interaction_save_encoding", "Only bounded UTF-8 files are supported.") from None
    return data


def _menu_label(menu: int, index: int) -> str:
    user = _windows_dll("user32")
    fn = user.GetMenuStringW
    fn.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]
    fn.restype = ctypes.c_int
    text = ctypes.create_unicode_buffer(256)
    if not fn(menu, index, text, len(text), 0x400):
        return ""
    return text.value.split("\t", 1)[0].replace("&", "").strip()


def _save_command(hwnd: int) -> int:
    import win32gui

    root = win32gui.GetMenu(hwnd)
    if not root or not 1 <= win32gui.GetMenuItemCount(root) <= 32:
        raise NotDispatched("interaction_save_menu", "Classic native Notepad menu is unavailable.")
    file_menus = [win32gui.GetSubMenu(root, i) for i in range(win32gui.GetMenuItemCount(root)) if _menu_label(root, i) == "File"]
    if len(file_menus) != 1:
        raise NotDispatched("interaction_save_menu", "Exact English File menu is unavailable.")
    menu = file_menus[0]
    count = win32gui.GetMenuItemCount(menu)
    if not 1 <= count <= 32:
        raise NotDispatched("interaction_save_menu", "File menu is outside the bounded native scope.")
    items = [i for i in range(count) if _menu_label(menu, i) == "Save"]
    if len(items) != 1 or win32gui.GetMenuState(menu, items[0], 0x400) & 3:
        raise NotDispatched("interaction_save_menu", "Exact enabled Save command is unavailable.")
    command = win32gui.GetMenuItemID(menu, items[0])
    if not 0 < command <= 0xffff:
        raise NotDispatched("interaction_save_menu", "Save command identity is invalid.")
    return int(command)


def _process_image(pid: int) -> str:
    """Read the exact Win32 image path without NT-device path conversion."""
    api = _windows_dll("kernel32")
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    api.QueryFullProcessImageNameW.restype = wintypes.BOOL
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle.restype = wintypes.BOOL
    winerror = getattr(ctypes, "WinError", None)
    last_error = getattr(ctypes, "get_last_error", None)
    if winerror is None or last_error is None:
        raise OSError("Windows process query API unavailable.")
    handle = api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        raise winerror(last_error())
    try:
        # Windows extended path bound, including the terminating NUL.
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if not api.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            raise winerror(last_error())
        if not 0 < size.value < len(buffer) or len(buffer.value) != size.value:
            raise OSError("Invalid process image path length.")
        return buffer.value
    finally:
        if not api.CloseHandle(handle):
            raise winerror(last_error())


def _identity(target: NativeUIATarget) -> Path:
    import win32gui
    import win32process

    if target.pid is None or target.process_created is None or target.window_handle is None:
        raise NotDispatched("interaction_save_scope", "Complete owned Notepad identity is required.")
    stage = "process"
    try:
        process = psutil.Process(target.pid)
        stage = "system_exe"
        exe = (Path(os.environ["WINDIR"]) / "System32" / "notepad.exe").resolve(strict=True)
        stage = "cmdline"
        argv = process.cmdline()
        stage = "creation_time"
        created = process.create_time()
        if created != target.process_created:
            raise NotDispatched("interaction_save_scope", "Exact classic Notepad process identity is required.")
        stage = "process_exe"
        actual_exe = Path(_process_image(target.pid)).resolve(strict=True)
        stage = "window"
        if (
            actual_exe != exe or len(argv) != 2 or not win32gui.IsWindow(target.window_handle)
            or win32process.GetWindowThreadProcessId(target.window_handle)[1] != target.pid
            or psutil.Process(target.pid).create_time() != target.process_created
        ):
            raise NotDispatched("interaction_save_scope", "Exact classic Notepad process identity is required.")
        stage = "path"
        path = Path(argv[1])
        if not path.is_absolute() or len(path.drive) != 2 or path.suffix.casefold() != ".txt":
            raise NotDispatched("interaction_save_scope", "Notepad requires one explicit existing local text file.")
        stage = "title"
        title = win32gui.GetWindowText(target.window_handle)
        if title not in {path.name+" - Notepad", "*"+path.name+" - Notepad"}:
            raise NotDispatched("interaction_save_scope", "Notepad document title no longer matches its launch file.")
        return path
    except NotDispatched:
        raise
    except Exception as exc:
        # Fixed stage and bounded numeric OS error, never a path, command
        # line, private title or exception string. Do not substitute weaker
        # identity evidence when a required native read fails.
        winerror = getattr(exc, "winerror", None)
        if type(winerror) is int and 0 <= winerror <= 65535:
            reason = f"win{winerror}"
        elif isinstance(exc, (PermissionError, psutil.AccessDenied)):
            reason = "access_denied"
        elif isinstance(exc, psutil.NoSuchProcess):
            reason = "process_gone"
        else:
            reason = "failed"
        raise NotDispatched(f"interaction_save_identity_{stage}_{reason}",
                            f"Required Notepad identity read failed at {stage}.") from None



@dataclass(frozen=True)
class SaveBinding:
    target: NativeUIATarget
    path: Path
    command: int
    original_digest: str
    original_identity: tuple[int, int]
    expected_digest: str
    element: Any = field(repr=False, compare=False)

    def perform(self, deadline: float) -> None:
        import win32gui

        assert self.target.window_handle is not None
        before = self.path.lstat()
        if (
            (before.st_dev, before.st_ino) != self.original_identity
            or _identity(self.target) != self.path or _save_command(self.target.window_handle) != self.command
            or hashlib.sha256(_bytes(self.path)).hexdigest() != self.original_digest or time.monotonic() >= deadline
        ):
            raise RuntimeError("Notepad file or menu changed at dispatch.")
        # Re-read the same editor in its COM apartment at the dispatch barrier.
        # A previous matching observation is not permission to save changed text.
        _require_editor_digest(self.element, self.expected_digest)
        if time.monotonic() >= deadline:
            raise NotDispatched("interaction_deadline", "Save deadline expired at the dispatch barrier.")
        win32gui.SendMessageTimeout(self.target.window_handle, 0x111, self.command, 0, 0x3,
                                   max(1, int((deadline-time.monotonic())*1000)))
        while time.monotonic() < deadline:
            if _identity(self.target) != self.path:
                raise RuntimeError("Notepad document identity changed.")
            if hashlib.sha256(_bytes(self.path)).hexdigest() == self.expected_digest:
                return
            time.sleep(.05)
        raise TimeoutError("Notepad save effect was not verified.")


def _require_editor_digest(element: Any, expected_digest: str) -> None:
    actual = element.GetValuePattern().Value
    if not isinstance(actual, str) or len(actual.encode("utf-8")) > _MAX_BYTES:
        raise NotDispatched("interaction_save_encoding", "Editor content exceeds the bounded text contract.")
    if hashlib.sha256(actual.encode("utf-8")).hexdigest() != expected_digest:
        raise NotDispatched("interaction_save_digest", "Editor bytes do not match the explicitly approved digest.")


def prepare_save(target: NativeUIATarget, element: Any, expected_digest: str) -> SaveBinding:
    # Every operation in this block is read-only. Report failures as
    # not-dispatched, including OS/provider failures that are not ToolErrors.
    stage = "identity"
    try:
        path = _identity(target)
        assert target.window_handle is not None
        stage = "editor"
        _require_editor_digest(element, expected_digest)
        stage = "file"
        before = path.lstat()
        original = hashlib.sha256(_bytes(path)).hexdigest()
        after = path.lstat()
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
            raise NotDispatched("interaction_save_file_scope", "File identity changed during preparation.")
        if original == expected_digest:
            raise NotDispatched("interaction_expectation_already_true", "File already matches the expected digest.")
        stage = "menu"
        command = _save_command(target.window_handle)
    except NotDispatched:
        raise
    except Exception as exc:
        denied = isinstance(exc, (PermissionError, psutil.AccessDenied)) or getattr(exc, "winerror", None) == 5
        reason = "access_denied" if denied else "failed"
        raise NotDispatched(f"interaction_save_preflight_{stage}_{reason}",
                            f"Notepad Save preparation failed at {stage}; no command was sent.") from None
    return SaveBinding(target, path, command, original, (before.st_dev, before.st_ino), expected_digest, element)

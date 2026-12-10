"""Scoped, read-only Windows Explorer folder view, never an action backend.

The trusted host supplies an exact HWND/PID generation and local test folder.
No window is opened, navigated, focused or closed here. Shell COM is confined
to the existing watchdog-owned one-shot desktop worker.
"""
from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import psutil

from core.errors import ToolError
from core.interaction.models import DriverObservation, ExplorerAttach, UINode
from tools.desktop.native import require_windows

ROOT_MARKER = "__cp_explorer_test_root__"
ROOT_NAME = "Reviewed Explorer test folder"
MAX_SHELL_WINDOWS = 128
MAX_ENTRIES = 4999

T = TypeVar("T")
SHELL_WINDOWS_CLSID = "{9BA05972-F6A8-11CF-A442-00A0C90A8F39}"


def with_shell_windows(consume: Callable[[Any], T]) -> T:
    """Use the documented ShellWindows local-server class in an explicit STA.

    Unlike Shell.Application.Windows(), this avoids the extra automation
    wrapper. The consumer must return only Python data, never COM objects.
    All COM references are released before balancing this apartment entry.
    """
    import pythoncom
    from win32com.client import Dispatch

    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        interface = pythoncom.CoCreateInstance(
            SHELL_WINDOWS_CLSID, None, pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IDispatch,
        )
        try:
            windows = Dispatch(interface)
            try:
                return consume(windows)
            finally:
                del windows
        finally:
            del interface
    finally:
        pythoncom.CoUninitialize()


def _same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(str(left)) == os.path.normcase(str(right))


def entry_identifier(name: str) -> str:
    if not name or name in {".", ".."} or Path(name).name != name or any(ch in name for ch in ("\\", "/", "\x00")) or len(name) > 255:
        raise ToolError("interaction_explorer_scope", "Explorer entry name is outside its bounded local scope.")
    return "explorer-entry-" + hashlib.sha256(os.path.normcase(name).encode("utf-8")).hexdigest()


def _exact_view(windows: Any, hwnd: int, root: Path) -> Any:
    count = int(windows.Count)
    if not 0 <= count <= MAX_SHELL_WINDOWS:
        raise ToolError("interaction_explorer_budget", "Shell window inventory exceeds its bounded scope.")
    matches = []
    for index in range(count):
        window = windows.Item(index)
        if window is not None and int(window.HWND) == hwnd:
            matches.append(window)
    if len(matches) != 1:
        raise ToolError("interaction_explorer_scope", "Exact Explorer window/tab identity is ambiguous or unavailable.")
    view = matches[0]
    # Do not inspect other windows' paths, documents or contents.
    folder = Path(str(view.Document.Folder.Self.Path))
    if not folder.is_absolute() or not _same_path(folder, root):
        raise ToolError("interaction_explorer_scope", "Explorer no longer displays the exact reviewed test folder.")
    return view


def read_folder_view(windows: Any, hwnd: int, root: Path, limit: int) -> DriverObservation:
    if type(limit) is not int or not 1 <= limit <= 5000:
        raise ValueError("Invalid Explorer observation limit")
    view = _exact_view(windows, hwnd, root)
    items = view.Document.Folder.Items()
    count = int(items.Count)
    if not 0 <= count <= MAX_ENTRIES:
        raise ToolError("interaction_explorer_budget", "Reviewed folder contains too many entries.")
    nodes = [UINode(ref="explorer_root", role="text", identifier=ROOT_MARKER,
                    name=ROOT_NAME, text=ROOT_NAME, provenance="shell")]
    seen = set()
    for i in range(count):
        item = items.Item(i)
        if item is None:
            raise ToolError("interaction_explorer_scope", "Explorer item changed during observation.")
        entry = Path(str(item.Path))
        if not entry.is_absolute() or not _same_path(entry.parent, root):
            raise ToolError("interaction_explorer_scope", "Explorer item is outside the reviewed folder.")
        ident = entry_identifier(entry.name)
        if ident in seen:
            raise ToolError("interaction_explorer_scope", "Explorer item identity is ambiguous.")
        seen.add(ident)
        name = str(item.Name)
        if not name or len(name) > 2000 or "\x00" in name:
            raise ToolError("interaction_explorer_scope", "Explorer item name exceeds its bounded scope.")
        if len(nodes) < limit:
            nodes.append(UINode(ref=f"explorer_{i}", role="listitem", identifier=ident,
                                name=name, text=entry.name, provenance="shell"))
    # Reacquire the exact view after reading; no stale snapshot is returned
    # when the window moved to a different directory or ambiguous tab.
    _exact_view(windows, hwnd, root)
    return DriverObservation(nodes=tuple(nodes), truncated=count + 1 > limit)


def observe_explorer(scope: ExplorerAttach, limit: int) -> DriverObservation:
    require_windows()
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.interaction_window import window_state

    try:
        # The host must provide a canonical existing non-root local folder.
        root = Path(scope.test_root)
        canonical = root.resolve(strict=True)
        if not root.is_dir() or not _same_path(root, canonical) or canonical == Path(canonical.anchor):
            raise ToolError("interaction_explorer_scope", "A canonical reviewed local test folder is required.")
        process = psutil.Process(scope.window.pid)
        expected = Path(os.environ["WINDIR"]) / "explorer.exe"
        if not _same_path(Path(process.exe()).resolve(strict=True), expected.resolve(strict=True)):
            raise ToolError("interaction_explorer_scope", "Reviewed HWND does not belong to Windows Explorer.")
        if windows_session_id(scope.window.pid) != windows_session_id(os.getpid()) or window_state(scope.window) == "minimized":
            raise ToolError("interaction_explorer_scope", "Explorer is not in the current visible interactive session.")
        snapshot = with_shell_windows(lambda windows: read_folder_view(windows, scope.window.handle, canonical, limit))
        # Verify generation/HWND again after the COM read.
        if window_state(scope.window) == "minimized" or not _same_path(root.resolve(strict=True), canonical):
            raise ToolError("interaction_explorer_scope", "Explorer scope changed during observation.")
        return snapshot
    except ToolError:
        raise
    except Exception:
        # Never return COM errors containing local folder or account details.
        raise ToolError("interaction_explorer_unavailable", "Reviewed Explorer folder view is unavailable.") from None

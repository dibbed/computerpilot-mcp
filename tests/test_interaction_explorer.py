from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.models import DesktopAttach, ExplorerAttach, Locator
from tools.desktop import interaction_worker
from tools.desktop.interaction_adapter import DesktopInteractionDriver
from tools.desktop.interaction_explorer import ROOT_MARKER, SHELL_WINDOWS_CLSID, entry_identifier, read_folder_view, with_shell_windows


def collection(items: list[Any]) -> SimpleNamespace:
    return SimpleNamespace(Count=len(items), Item=items.__getitem__)


def folder_view(root: Path, names: list[str], hwnd: int = 20) -> SimpleNamespace:
    items = collection([SimpleNamespace(Path=str(root / name), Name=name) for name in names])
    folder = SimpleNamespace(Self=SimpleNamespace(Path=str(root)), Items=lambda: items)
    return SimpleNamespace(HWND=hwnd, Document=SimpleNamespace(Folder=folder))


def test_exact_reviewed_folder_view_only(tmp_path: Path) -> None:
    root = tmp_path / "test"
    view = folder_view(root, ["a.txt", "b.txt"])
    # Another window's document is deliberately unavailable. Only its HWND is read.
    other = SimpleNamespace(HWND=21)
    snapshot = read_folder_view(collection([other, view]), 20, root, 3)
    assert not snapshot.truncated
    assert snapshot.nodes[0].identifier == ROOT_MARKER
    assert [node.text for node in snapshot.nodes[1:]] == ["a.txt", "b.txt"]
    assert snapshot.nodes[1].identifier == entry_identifier("a.txt")
    assert all(node.provenance == "shell" for node in snapshot.nodes)
    assert str(root) not in snapshot.model_dump_json()
    assert read_folder_view(collection([view]), 20, root, 2).truncated


def test_wrong_directory_ambiguous_window_and_escape_rejected(tmp_path: Path) -> None:
    root = tmp_path / "test"
    view = folder_view(root, ["a.txt"])
    with pytest.raises(ToolError, match="exact reviewed test folder"):
        read_folder_view(collection([view]), 20, tmp_path / "other", 3)
    with pytest.raises(ToolError, match="ambiguous"):
        read_folder_view(collection([view, view]), 20, root, 3)
    with pytest.raises(ToolError, match="outside the reviewed folder"):
        read_folder_view(collection([folder_view(root, ["../other.txt"])]), 20, root, 3)


def test_explorer_attach_rejects_nonlocal_or_root_scope() -> None:
    from pydantic import ValidationError

    window = DesktopAttach(pid=10, process_created=1.0, handle=20, session_id=1)
    assert ExplorerAttach(window=window, test_root=r"C:\\Fixture\\reviewed").window == window
    for root in (r"C:\\", r"\\server\share\folder", r"C:\\Fixture\\..\\other", "relative"):
        with pytest.raises(ValidationError):
            ExplorerAttach(window=window, test_root=root)

def test_explorer_target_is_resolvable_but_never_actionable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scope = ExplorerAttach(window=DesktopAttach(pid=10, process_created=1.0, handle=20, session_id=1),
                           test_root=r"C:\Fixture\reviewed")
    view = folder_view(tmp_path, ["a.txt"])

    def call_worker(call: Any, **kwargs: Any) -> Any:
        assert isinstance(call, interaction_worker.ExplorerObserveCall)
        return read_folder_view(collection([view]), 20, tmp_path, call.limit).model_dump(mode="json")

    monkeypatch.setattr(interaction_worker, "call_worker", call_worker)

    async def exercise() -> None:
        engine = InteractionEngine({"desktop": DesktopInteractionDriver()})
        ref = await engine.open("fixture", scope)
        try:
            snapshot = await engine.observe("fixture", ref)
            locator = Locator(role="listitem", identifier=entry_identifier("a.txt"))
            assert (await engine.read_observed("fixture", ref, snapshot.snapshot_id, locator)).text == "a.txt"
            target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
            request = ActionRequest(request_id="1" * 32, target=target, verb="click",
                                    expected=Expectation(locator=locator, property="name", equals="unexpected"))
            with pytest.raises(ToolError, match="not prepared"):
                await engine.approve("fixture", request)
            with pytest.raises(ToolError, match="not prepared"):
                await engine.act("fixture", request)
        finally:
            assert await engine.close("fixture", ref)

    asyncio.run(exercise())

@pytest.mark.parametrize("fail", [False, True])
def test_shell_windows_uses_balanced_explicit_sta_and_direct_collection(
    monkeypatch: pytest.MonkeyPatch, fail: bool,
) -> None:
    events: list[str] = []
    interface = object()
    windows = object()

    def create(clsid: str, outer: object, context: int, iid: object) -> object:
        assert (clsid, outer, context, iid) == (SHELL_WINDOWS_CLSID, None, 4, "IDispatch")
        events.append("create")
        return interface

    def dispatch(value: object) -> object:
        assert value is interface
        events.append("dispatch")
        return windows

    def consume(value: object) -> int:
        assert value is windows
        events.append("read")
        if fail:
            raise RuntimeError("fixture failure")
        return 3

    pythoncom = SimpleNamespace(COINIT_APARTMENTTHREADED=2, CLSCTX_LOCAL_SERVER=4, IID_IDispatch="IDispatch",
                                CoInitializeEx=lambda mode: events.append(f"init:{mode}"),
                                CoCreateInstance=create, CoUninitialize=lambda: events.append("uninit"))
    monkeypatch.setitem(sys.modules, "pythoncom", pythoncom)
    monkeypatch.setitem(sys.modules, "win32com", SimpleNamespace(client=SimpleNamespace(Dispatch=dispatch)))
    monkeypatch.setitem(sys.modules, "win32com.client", SimpleNamespace(Dispatch=dispatch))
    if fail:
        with pytest.raises(RuntimeError, match="fixture failure"):
            with_shell_windows(consume)
    else:
        assert with_shell_windows(consume) == 3
    assert events == ["init:2", "create", "dispatch", "read", "uninit"]

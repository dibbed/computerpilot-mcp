from __future__ import annotations

import os
import sys
import time
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest

from core.errors import ToolError
from core.recovery_models import NativeUIATarget
from tools.desktop import interaction_physical as physical


@pytest.fixture(autouse=True)
def fake_private_clipboard_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(physical, "_clipboard_owner_window", lambda hwnd: nullcontext(hwnd))


class Clipboard:
    def __init__(self, *, occupied: bool = False) -> None:
        self.sequence = 7
        self.count = int(occupied)
        self.cleared = 0
        self.open = False
        self.owner = 0
        self.synthesize = False
        self.foreign_on_close = False
        self.formats: set[int] = {13} if occupied else set()

    def OpenClipboard(self, hwnd: int) -> None:
        assert hwnd == 10 and not self.open
        self.open = True

    def CloseClipboard(self) -> None:
        assert self.open
        self.open = False
        if self.synthesize and self.count == 1 and self.owner == 10:
            self.formats.update((1, 7, 16))
            self.sequence += 3
            self.synthesize = False
            if self.foreign_on_close:
                self.owner = 999
                self.sequence += 1

    def GetClipboardOwner(self) -> int:
        return self.owner

    def CountClipboardFormats(self) -> int:
        assert self.open
        # The real pywin32 wrapper raises on a zero count even when Win32
        # reports ERROR_SUCCESS. Reproduce the hosted paste-r1 failure.
        if self.count == 0:
            raise OSError(0, "CountClipboardFormats")
        return self.count

    def EnumClipboardFormats(self, previous: int = 0) -> int:
        assert self.open
        return next((f for f in sorted(self.formats) if f > previous), 0)

    def GetClipboardSequenceNumber(self) -> int:
        return self.sequence

    def EmptyClipboard(self) -> None:
        assert self.open
        self.cleared += 1
        self.count = 0
        self.formats.clear()
        self.owner = 10
        self.sequence += 1

    def SetClipboardText(self, text: str, kind: int) -> None:
        assert self.open and text == "fixture" and kind == 13
        self.count = 1
        self.formats = {13}
        self.sequence += 1


@pytest.mark.parametrize("scenario", ["empty", "occupied", "foreign"])
def test_clipboard_lease_never_overwrites_foreign_data(monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    fake = Clipboard(occupied=scenario == "occupied")
    monkeypatch.setitem(sys.modules, "win32clipboard", fake)
    if scenario == "occupied":
        with pytest.raises(ToolError, match="Existing clipboard"):
            with physical.empty_clipboard_lease(10,"fixture"):
                pytest.fail("Occupied clipboard admitted")
        assert fake.cleared == 0 and fake.count == 1
    elif scenario == "foreign":
        with pytest.raises(ToolError) as failure:
            with physical.empty_clipboard_lease(10,"fixture"):
                fake.sequence += 1
                fake.count = 3
        assert failure.value.code == "process_cleanup_incomplete"
        assert fake.cleared == 1 and fake.count == 3
    else:
        with physical.empty_clipboard_lease(10,"fixture") as verify:
            verify()
            assert fake.count == 1
        assert fake.cleared == 2 and fake.count == 0
    assert not fake.open


@pytest.mark.parametrize("scenario", ["fresh", "occupied", "unavailable"])
def test_zero_initial_clipboard_sequence_requires_locked_empty_proof(
    monkeypatch: pytest.MonkeyPatch, scenario: str,
) -> None:
    fake = Clipboard(occupied=scenario == "occupied")
    fake.sequence = 0
    monkeypatch.setitem(sys.modules, "win32clipboard", fake)
    if scenario == "unavailable":
        monkeypatch.setattr(fake, "GetClipboardSequenceNumber", lambda: 0)
    if scenario == "fresh":
        with physical.empty_clipboard_lease(10, "fixture") as verify:
            verify()
            assert fake.count == 1
        assert fake.count == 0 and fake.cleared == 2
    else:
        expected = "Existing clipboard" if scenario == "occupied" else "Clipboard sequence is unavailable"
        with pytest.raises(ToolError, match=expected):
            with physical.empty_clipboard_lease(10, "fixture"):
                pytest.fail("Unproven clipboard state admitted")
        assert fake.count == int(scenario == "occupied")
        assert fake.cleared == int(scenario == "unavailable")
    assert not fake.open


@pytest.mark.parametrize("foreign", [False, True])
def test_clipboard_close_synthesis_is_not_foreign_write(
    monkeypatch: pytest.MonkeyPatch, foreign: bool,
) -> None:
    fake = Clipboard()
    fake.synthesize = True
    fake.foreign_on_close = foreign
    monkeypatch.setitem(sys.modules, "win32clipboard", fake)
    if foreign:
        with pytest.raises(ToolError) as failure:
            with physical.empty_clipboard_lease(10, "fixture"):
                pytest.fail("Foreign clipboard was admitted")
        assert failure.value.code == "process_cleanup_incomplete"
        assert fake.count == 1 and fake.cleared == 1
    else:
        with physical.empty_clipboard_lease(10, "fixture") as verify:
            verify()
        assert fake.count == 0 and fake.cleared == 2


def test_clipboard_foreign_owner_with_same_sequence_is_never_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Clipboard()
    monkeypatch.setitem(sys.modules, "win32clipboard", fake)
    with pytest.raises(ToolError) as failure:
        with physical.empty_clipboard_lease(10, "fixture") as verify:
            fake.owner = 999
            with pytest.raises(RuntimeError, match="ownership changed"):
                verify()
    assert failure.value.code == "process_cleanup_incomplete"
    assert fake.count == 1 and fake.cleared == 1


def test_clipboard_unexpected_post_close_format_is_never_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Clipboard()
    original = fake.CloseClipboard

    def close() -> None:
        original()
        if fake.count == 1:
            fake.formats.add(2)

    monkeypatch.setattr(fake, "CloseClipboard", close)
    monkeypatch.setitem(sys.modules, "win32clipboard", fake)
    with pytest.raises(ToolError) as failure:
        with physical.empty_clipboard_lease(10, "fixture"):
            pytest.fail("Unexpected data admitted")
    assert failure.value.code == "process_cleanup_incomplete"
    assert fake.count == 1 and fake.cleared == 1


def test_clipboard_failed_write_cleans_while_lock_is_still_held(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Clipboard()
    original = fake.SetClipboardText

    def fail_after_write(text: str, kind: int) -> None:
        original(text, kind)
        raise OSError("write result lost")

    monkeypatch.setattr(fake, "SetClipboardText", fail_after_write)
    monkeypatch.setitem(sys.modules, "win32clipboard", fake)
    with pytest.raises(OSError, match="write result lost"):
        with physical.empty_clipboard_lease(10, "fixture"):
            pytest.fail("Failed publication admitted")
    assert fake.count == 0 and fake.cleared == 2 and not fake.open


def test_clipboard_enumeration_error_never_authorizes_paste(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Clipboard()

    def denied(previous: int = 0) -> int:
        assert fake.open and previous == 0
        raise OSError(5, "EnumClipboardFormats")

    monkeypatch.setattr(fake, "EnumClipboardFormats", denied)
    monkeypatch.setitem(sys.modules, "win32clipboard", fake)
    with pytest.raises(OSError, match="EnumClipboardFormats"):
        with physical.empty_clipboard_lease(10, "fixture"):
            pytest.fail("Unknown clipboard state admitted")
    assert fake.cleared == 0 and not fake.open


@pytest.mark.skipif(os.name != "nt", reason="Windows native input structure")
def test_physical_edit_stops_when_focus_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    target = NativeUIATarget(pid=10,process_created=1.0,window_handle=20,element_handle=21,element_runtime_id=(42,21))
    seen: list[tuple[int,int]] = []
    calls = 0
    def focus(_: NativeUIATarget) -> None:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise physical.NotDispatched("interaction_foreground_changed","Focus changed")
    def send(entries: list[Any], releases: list[Any]) -> None:
        seen.extend((entry.ki.wScan,entry.ki.dwFlags) for entry in entries)
        assert len(releases) == 1
    monkeypatch.setattr(physical,"require_focus",focus)
    monkeypatch.setattr(physical,"require_idle_keys",lambda:None)
    monkeypatch.setattr(physical,"_send_batch",send)
    with pytest.raises(ToolError, match="Focus changed"):
        physical.type_guarded(target,"ab",time.monotonic()+2)
    assert seen == [(ord("a"),4),(ord("a"),6)]


@pytest.mark.skipif(os.name != "nt", reason="Windows native input structure")
def test_partial_sendinput_releases_or_quarantines(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes = iter((1,0))
    monkeypatch.setattr(physical,"_user32",lambda:SimpleNamespace(SendInput=lambda *args:next(outcomes)))
    key = physical._key(0x41)
    up = physical._key(0x41,2)
    with pytest.raises(ToolError) as failure:
        physical._send_batch([key,up],[up])
    assert failure.value.code == "process_cleanup_incomplete"

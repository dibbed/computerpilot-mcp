"""Regression checks for bounded OCR and exact Notepad save effects."""
from __future__ import annotations

import hashlib
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core.errors import ToolError
from core.interaction import vision
from core.interaction.engine import NotDispatched
from core.recovery_models import NativeUIATarget
from tools.desktop import interaction_notepad as notepad


def test_ocr_preparation_cannot_spend_a_second_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    exe = tmp_path / "System32/WindowsPowerShell/v1.0/powershell.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    monkeypatch.setattr(vision, "os", SimpleNamespace(name="nt", environ={"WINDIR": str(tmp_path)}))
    monkeypatch.setattr(vision, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def crop(*args: Any) -> bytes:
        clock[0] = 2.0
        return b"fixture"

    def spawn(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("Expired OCR deadline must not start a worker.")

    monkeypatch.setattr(vision, "crop_redacted_png", crop)
    monkeypatch.setattr(vision, "spawn_owned_process", spawn)
    with pytest.raises(ToolError) as exc:
        vision.WindowsOCR._recognize(b"fixture", vision.PixelBox(x=0, y=0, width=1, height=1), "fixture", 1)
    assert exc.value.code == "interaction_vision_timeout"


def test_notepad_rechecks_editor_digest_at_send_barrier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "fixture.txt"
    output.write_bytes(b"original")
    editor = SimpleNamespace(Value="approved")
    element = SimpleNamespace(GetValuePattern=lambda: editor)
    target = NativeUIATarget(pid=10, process_created=10.0, window_handle=20)
    monkeypatch.setattr(notepad, "_identity", lambda target: output)
    monkeypatch.setattr(notepad, "_save_command", lambda hwnd: 100)
    calls: list[int] = []

    def send(*args: Any) -> None:
        calls.append(1)
        output.write_bytes(editor.Value.encode())

    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(SendMessageTimeout=send))
    binding = notepad.prepare_save(target, element, hashlib.sha256(b"approved").hexdigest())
    editor.Value = "changed after preparation"
    with pytest.raises(NotDispatched) as exc:
        binding.perform(time.monotonic() + 1)
    assert exc.value.code == "interaction_save_digest"
    assert not calls and output.read_bytes() == b"original"

def test_ocr_stage_never_returns_raw_error_text() -> None:
    assert vision._ocr_stage(b"private error text") == "startup"
    assert vision._ocr_stage(b"CP_OCR_STAGE:decode\r\nCP_OCR_STAGE:private\nCP_OCR_STAGE:recognize\nsecret") == "recognize"

@pytest.mark.parametrize("stage", ["identity", "editor", "file", "menu"])
def test_save_preflight_failure_reports_no_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    output = tmp_path / "fixture.txt"
    output.write_bytes(b"original")
    target = NativeUIATarget(pid=10, process_created=10.0, window_handle=20)
    element = SimpleNamespace(GetValuePattern=lambda: SimpleNamespace(Value="approved"))

    def fail(*args: Any) -> Any:
        raise PermissionError("private path must not appear in the error")

    monkeypatch.setattr(notepad, "_identity", fail if stage == "identity" else lambda target: output)
    monkeypatch.setattr(notepad, "_save_command", fail if stage == "menu" else lambda hwnd: 100)
    if stage == "editor":
        element.GetValuePattern = fail
    if stage == "file":
        monkeypatch.setattr(notepad, "_bytes", fail)
    with pytest.raises(NotDispatched) as exc:
        notepad.prepare_save(target, element, hashlib.sha256(b"approved").hexdigest())
    assert exc.value.code == "interaction_save_preflight_" + stage + "_access_denied"
    assert "private path" not in str(exc.value)
    assert output.read_bytes() == b"original"

@pytest.mark.parametrize("stage", ["cmdline", "process_exe", "system_exe", "creation_time"])
def test_save_identity_preserves_exact_failure_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    target = NativeUIATarget(pid=10, process_created=10.0, window_handle=20)
    system = tmp_path / "System32"
    system.mkdir()
    exe = system / "notepad.exe"
    exe.touch()
    output = tmp_path / "fixture.txt"
    output.write_bytes(b"original")
    monkeypatch.setattr(notepad, "os", SimpleNamespace(environ={"WINDIR": str(tmp_path)}))

    class PartialCopy(OSError):
        winerror = 299

    def fail() -> Any:
        raise PartialCopy("private diagnostic detail")

    process = SimpleNamespace(
        cmdline=fail if stage == "cmdline" else lambda: [str(exe), str(output)],
        exe=fail if stage == "process_exe" else lambda: str(exe),
        create_time=fail if stage == "creation_time" else lambda: 10.0,
    )
    monkeypatch.setattr(notepad.psutil, "Process", lambda pid: process)
    monkeypatch.setattr(notepad, "_process_image", lambda pid: process.exe())
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(IsWindow=lambda h: True,
                        GetWindowText=lambda h: "fixture.txt - Notepad"))
    monkeypatch.setitem(sys.modules, "win32process", SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, 10)))
    if stage == "system_exe":
        exe.unlink()
    with pytest.raises(NotDispatched) as exc:
        notepad._identity(target)
    assert exc.value.code.startswith("interaction_save_identity_" + stage + "_")
    assert "private diagnostic" not in str(exc.value)
    if stage != "system_exe":
        assert exc.value.code.endswith("_win299")

@pytest.mark.skipif(sys.platform != "win32", reason="Native process image API")
def test_native_process_image_matches_real_executable() -> None:
    import os

    import psutil

    assert Path(notepad._process_image(os.getpid())).resolve(strict=True) == Path(psutil.Process().exe()).resolve(strict=True)


def test_native_image_query_uses_limited_rights_and_closes_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    import ctypes

    opened: list[tuple[int, bool, int]] = []
    closed: list[int] = []

    class Function:
        def __init__(self, func: Any) -> None:
            self.func = func

        def __call__(self, *args: Any) -> Any:
            return self.func(*args)

    def open_process(rights: int, inherit: bool, pid: int) -> int:
        opened.append((rights, inherit, pid))
        return 42

    def query(handle: int, flags: int, buffer: Any, size: Any) -> bool:
        assert handle == 42 and flags == 0
        buffer.value = r"C:\\Windows\\System32\\notepad.exe"
        size._obj.value = len(buffer.value)
        return True

    def close(handle: int) -> bool:
        closed.append(handle)
        return True

    api = SimpleNamespace(OpenProcess=Function(open_process), QueryFullProcessImageNameW=Function(query),
                          CloseHandle=Function(close))
    monkeypatch.setattr(notepad, "_windows_dll", lambda name: api)
    # ctypes exposes these helpers natively only on Windows.
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(ctypes, "WinError", lambda code: OSError(code, "synthetic"), raising=False)
    assert notepad._process_image(10) == r"C:\\Windows\\System32\\notepad.exe"
    assert opened == [(0x1000, False, 10)] and closed == [42]
    api.QueryFullProcessImageNameW = Function(lambda *args: False)
    with pytest.raises(OSError):
        notepad._process_image(10)
    assert closed == [42, 42]

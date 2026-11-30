from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import native_acceleration
from core.extensions.transport import (
    BoundedByteFrameReader,
    FrameDepthExceededError,
    FrameEncodingError,
    FrameOversizeError,
)
from tools.filesystem.service import atomic_write


@pytest.fixture(autouse=True)
def clear_backend_cache() -> Iterator[None]:
    native_acceleration._load_native.cache_clear()
    native_acceleration._observed_states.clear()
    yield
    native_acceleration._load_native.cache_clear()
    native_acceleration._observed_states.clear()


def test_explicit_python_backend_does_not_import_native(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "python")

    def unexpected(name: str) -> None:
        raise AssertionError(f"Unexpected native import: {name}")

    monkeypatch.setattr(native_acceleration, "import_module", unexpected)
    assert native_acceleration.native_kernels() is None
    assert native_acceleration.native_backend_status() == {"mode": "python", "state": "disabled", "selected": "python"}


@pytest.mark.parametrize("setting", [None, "", "auto"])
def test_default_prefers_compatible_rust_only_on_execution(monkeypatch: pytest.MonkeyPatch, setting: str | None) -> None:
    if setting is None:
        monkeypatch.delenv("MCP_NATIVE_BACKEND", raising=False)
    else:
        monkeypatch.setenv("MCP_NATIVE_BACKEND", setting)
    calls: list[str] = []
    module = SimpleNamespace(API_VERSION=1, changed_bytes=lambda before, after: 1, scan_json_depth_utf8=lambda text, depth: 0)

    def load(name: str) -> SimpleNamespace:
        calls.append(name)
        return module

    monkeypatch.setattr(native_acceleration, "import_module", load)
    assert native_acceleration.native_backend_status() == {"mode": "auto", "state": "not_initialized", "selected": None}
    assert not calls
    assert native_acceleration.native_kernels() is module
    assert native_acceleration.native_kernels() is module
    assert calls == ["computerpilot_native"]
    assert native_acceleration.native_backend_status() == {"mode": "auto", "state": "active", "selected": "rust"}


@pytest.mark.parametrize("incompatible", [False, True])
def test_auto_falls_back_but_explicit_rust_rejects_missing_or_incompatible(
    monkeypatch: pytest.MonkeyPatch, incompatible: bool,
) -> None:
    def load(name: str) -> SimpleNamespace:
        if incompatible:
            return SimpleNamespace(API_VERSION=2)
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(native_acceleration, "import_module", load)
    monkeypatch.delenv("MCP_NATIVE_BACKEND", raising=False)
    assert native_acceleration.native_kernels() is None
    assert native_acceleration.native_backend_status() == {"mode": "auto", "state": "fallback", "selected": "python"}
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "rust")
    with pytest.raises(native_acceleration.NativeBackendUnavailable):
        native_acceleration.native_kernels()
    assert native_acceleration.native_backend_status() == {"mode": "rust", "state": "unavailable", "selected": None}


def test_native_health_redacts_invalid_setting_without_import(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "unexpected-secret-value")
    assert native_acceleration.native_backend_status() == {"mode": "invalid", "state": "invalid", "selected": None}
    with pytest.raises(native_acceleration.NativeBackendUnavailable, match="must be python, auto, or rust"):
        native_acceleration.native_kernels()


def test_native_frame_retains_size_encoding_and_depth_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bytes] = []

    def scan(text: bytes, max_depth: int) -> int:
        calls.append(text)
        if text.startswith(b"[["):
            raise ValueError(f"JSON structural depth 2 exceeds ceiling of {max_depth}")
        return 1

    module = SimpleNamespace(API_VERSION=1, changed_bytes=lambda before, after: 1, scan_json_depth_utf8=scan)
    monkeypatch.setattr(native_acceleration, "import_module", lambda name: module)
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "rust")
    reader = BoundedByteFrameReader(max_frame_bytes=32, max_json_depth=1)
    assert reader.feed_chunk(b"{}\n") == ["{}"]
    with pytest.raises(FrameDepthExceededError, match="exceeds ceiling"):
        reader.feed_chunk(b"[[1]]\n")
    with pytest.raises(FrameEncodingError):
        BoundedByteFrameReader().feed_chunk(b"\xff\n")
    with pytest.raises(FrameOversizeError):
        BoundedByteFrameReader(max_frame_bytes=2).feed_chunk(b"abc\n")
    assert calls == [b"{}", b"[[1]]"]


def test_native_failure_precedes_file_publication(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "target.txt"
    path.write_text("original", encoding="utf-8")
    calls: list[tuple[bytes, bytes]] = []

    def fail(before: bytes, after: bytes) -> int:
        calls.append((before, after))
        raise RuntimeError("kernel failed")

    module = SimpleNamespace(API_VERSION=1, changed_bytes=fail, scan_json_depth_utf8=lambda text, max_depth: 0)
    monkeypatch.setattr(native_acceleration, "import_module", lambda name: module)
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "rust")
    with pytest.raises(RuntimeError, match="kernel failed"):
        atomic_write(path, "replacement", encoding="utf-8", create_parents=False, backup=False, validate_python=False)
    assert path.read_text(encoding="utf-8") == "original"
    assert calls == [(b"original", b"replacement")]
    assert list(tmp_path.iterdir()) == [path]


def test_native_byte_span_is_reported_on_success(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "target.txt"
    path.write_text("abcde", encoding="utf-8")
    calls: list[tuple[bytes, bytes]] = []

    def changed(before: bytes, after: bytes) -> int:
        calls.append((before, after))
        return 3

    module = SimpleNamespace(API_VERSION=1, changed_bytes=changed, scan_json_depth_utf8=lambda text, max_depth: 0)
    monkeypatch.setattr(native_acceleration, "import_module", lambda name: module)
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "rust")
    result = atomic_write(path, "abXYZde", encoding="utf-8", create_parents=False, backup=False, validate_python=False)
    assert result["bytes_changed"] == 3
    assert path.read_text(encoding="utf-8") == "abXYZde"
    assert calls == [(b"abcde", b"abXYZde")]

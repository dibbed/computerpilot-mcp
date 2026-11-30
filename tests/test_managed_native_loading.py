from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from core import native_acceleration


@pytest.fixture(autouse=True)
def isolate_native(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in tuple(sys.modules):
        if name == "computerpilot_native" or name.startswith("computerpilot_native."):
            monkeypatch.delitem(sys.modules, name)
    native_acceleration._load_native.cache_clear()
    native_acceleration._observed_states.clear()
    yield
    native_acceleration._load_native.cache_clear()
    native_acceleration._observed_states.clear()
    for name in tuple(sys.modules):
        if name == "computerpilot_native" or name.startswith("computerpilot_native."):
            sys.modules.pop(name, None)


def _release(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    core = root / "core"
    core.mkdir()
    monkeypatch.setattr(native_acceleration, "__file__", str(core / "native_acceleration.py"))
    (root / "RELEASE-MANIFEST.json").touch()
    monkeypatch.setattr(native_acceleration, "import_module", lambda name: pytest.fail("unmanaged import"))


@pytest.mark.parametrize("selection", [None, "disabled"])
def test_release_without_compatible_selection_never_uses_stale_site_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, selection: str | None,
) -> None:
    _release(tmp_path, monkeypatch)
    if selection is None:
        monkeypatch.delenv("MCP_NATIVE_MANAGED_SHA", raising=False)
    else:
        monkeypatch.setenv("MCP_NATIVE_MANAGED_SHA", selection)
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "auto")
    assert native_acceleration.native_kernels() is None
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "rust")
    with pytest.raises(native_acceleration.NativeBackendUnavailable):
        native_acceleration.native_kernels()


def test_managed_load_is_lazy_and_does_not_modify_sys_path_or_write_bytecode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import native_wheel_bootstrap

    _release(tmp_path, monkeypatch)
    package = tmp_path / "computerpilot_native"
    package.mkdir()
    (package / "__init__.py").write_text(
        "API_VERSION = 1\ndef changed_bytes(before, after): return 7\ndef scan_json_depth_utf8(text, max_depth): return 0\n",
        encoding="utf-8",
    )
    calls: list[str] = []

    def verify(root: Path, *, project_version: str, digest: str) -> Path:
        calls.append(digest)
        assert root == tmp_path
        return package

    monkeypatch.setattr(native_wheel_bootstrap, "verified_managed_package", verify)
    monkeypatch.setenv("MCP_NATIVE_MANAGED_SHA", "a" * 64)
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "python")
    assert native_acceleration.native_kernels() is None
    assert not calls
    monkeypatch.delenv("MCP_NATIVE_BACKEND", raising=False)
    assert native_acceleration.native_backend_status()["state"] == "not_initialized"
    assert not calls
    before = list(sys.path)
    kernels = native_acceleration.native_kernels()
    assert native_acceleration.native_backend_status()["selected"] == "rust"
    assert kernels is not None and kernels.changed_bytes(b"a", b"b") == 7
    assert native_acceleration.native_kernels() is kernels
    assert calls == ["a" * 64] and sys.path == before
    assert not list(package.rglob("__pycache__"))


def test_managed_import_does_not_replace_preloaded_unmanaged_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = tmp_path / "computerpilot_native"
    package.mkdir()
    (package / "__init__.py").touch()
    foreign = ModuleType("computerpilot_native")
    foreign.__file__ = str(tmp_path / "unmanaged.py")
    monkeypatch.setitem(sys.modules, "computerpilot_native", foreign)
    with pytest.raises(ImportError, match="different native package"):
        native_acceleration._import_managed_package(package)
    assert sys.modules["computerpilot_native"] is foreign

"""Rust-preferred optional pure computation kernels.

The default selects a compatible installed native wheel on first execution.
Python remains the authoritative fallback. Discovery and health never load it.
"""

from __future__ import annotations

import os
import sys
import threading
from functools import cache
from importlib import import_module
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import CodeType, ModuleType
from typing import Protocol, cast


class NativeKernels(Protocol):
    def changed_bytes(self, before: bytes, after: bytes) -> int: ...

    def scan_json_depth_utf8(self, text: bytes, max_depth: int) -> int: ...


class NativeBackendUnavailable(RuntimeError):
    """An explicitly requested native backend cannot be used."""


_MANAGED_IMPORT_LOCK = threading.RLock()

# Observations are process-local; health never imports or verifies a wheel.
_observed_states: dict[str, str] = {}


def _backend_mode() -> str:
    return os.getenv("MCP_NATIVE_BACKEND", "auto").strip().casefold() or "auto"


def native_backend_status() -> dict[str, str | None]:
    """Report configured mode and observed selection without importing a wheel."""
    mode = _backend_mode()
    if mode == "python":
        return {"mode": mode, "state": "disabled", "selected": "python"}
    if mode not in {"auto", "rust"}:
        return {"mode": "invalid", "state": "invalid", "selected": None}
    state = _observed_states.get(mode, "not_initialized")
    selected = "rust" if state == "active" else "python" if state == "fallback" else None
    return {"mode": mode, "state": state, "selected": selected}


class _NoBytecodeLoader(SourceFileLoader):
    """Do not write or consume cached bytecode in the verified immutable install."""

    def get_code(self, fullname: str) -> CodeType:
        return self.source_to_code(self.get_data(self.path), self.path)


def _import_managed_package(package: Path) -> ModuleType:
    name = "computerpilot_native"
    init = package / "__init__.py"
    with _MANAGED_IMPORT_LOCK:
        existing = sys.modules.get(name)
        if existing is not None:
            if getattr(existing, "__file__", None) != str(init):
                raise ImportError("A different native package is already loaded")
            return existing
        if any(key.startswith(name + ".") for key in sys.modules):
            raise ImportError("A different native submodule is already loaded")
        spec = spec_from_file_location(
            name, init, loader=_NoBytecodeLoader(name, str(init)),
            submodule_search_locations=[str(package)],
        )
        if spec is None or spec.loader is None:
            raise ImportError("Cannot load the managed native package")
        module = module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            # Only remove modules that were absent before this import.
            for key in tuple(sys.modules):
                if key == name or key.startswith(name + "."):
                    sys.modules.pop(key, None)
            raise
        return module


def _import_native() -> ModuleType:
    root = Path(__file__).resolve().parents[1]
    manifest = root / "RELEASE-MANIFEST.json"
    selected = os.getenv("MCP_NATIVE_MANAGED_SHA")
    if not (manifest.exists() or manifest.is_symlink()):
        # Developer source checkouts retain explicit installed-wheel support.
        return import_module("computerpilot_native")
    if not selected or selected == "disabled":
        raise ImportError("No compatible managed native wheel selected")
    from core.config import SETTINGS
    from scripts.native_wheel_bootstrap import verified_managed_package

    try:
        package = verified_managed_package(root, project_version=SETTINGS.version, digest=selected)
    except (OSError, ValueError, RuntimeError) as exc:
        raise ImportError("Managed native wheel verification failed") from exc
    return _import_managed_package(package)


@cache
def _load_native(mode: str) -> NativeKernels | None:
    if mode == "python":
        return None
    if mode not in {"auto", "rust"}:
        raise NativeBackendUnavailable("MCP_NATIVE_BACKEND must be python, auto, or rust.")
    try:
        module = _import_native()
        if (
            getattr(module, "API_VERSION", None) != 1
            or not callable(getattr(module, "changed_bytes", None))
            or not callable(getattr(module, "scan_json_depth_utf8", None))
        ):
            raise ImportError("Incompatible native kernel API.")
    except (ImportError, OSError):
        if mode == "auto":
            _observed_states[mode] = "fallback"
            return None
        _observed_states[mode] = "unavailable"
        raise NativeBackendUnavailable(
            "The ComputerPilot native backend is unavailable or incompatible."
        ) from None
    _observed_states[mode] = "active"
    return cast(NativeKernels, module)


def native_kernels() -> NativeKernels | None:
    """Load only on an eligible execution path; cache until restart."""
    return _load_native(_backend_mode())

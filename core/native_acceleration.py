"""Rust-preferred optional pure computation kernels.

The default selects a compatible installed native wheel on first execution.
Python remains the authoritative fallback. Discovery and health never load it.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable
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


class NativeCandidateExecutionError(RuntimeError):
    """An explicit pure candidate failed; no alternate execution is attempted."""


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
    for key in tuple(_candidate_observations):
        if key[0] == mode:
            _candidate_observations.pop(key, None)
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

# Candidate capabilities are deliberately separate from the stable ABI v1
# loader. An old wheel remains compatible with its two existing kernels.
_INTERACTION_CANDIDATES = {
    "interaction_match_indices_v1": "INTERACTION_MATCH_REVISION",
    "interaction_reuse_indices_v1": "INTERACTION_REUSE_REVISION",
    "interaction_batch_indices_v1": "INTERACTION_BATCH_REVISION",
    "interaction_clip_rects_v1": "INTERACTION_CLIP_REVISION",
    "interaction_transform_rects_v1": "INTERACTION_TRANSFORM_REVISION",
    "interaction_redaction_mask_v1": "INTERACTION_REDACTION_REVISION",
}
_candidate_observations: dict[tuple[str, str], str] = {}


def interaction_candidate_status() -> dict[str, object]:
    """Report observed capabilities, never import or imply production activation."""
    backend = native_backend_status()
    mode = _backend_mode()
    state = backend["state"]
    return {
        "production_enabled": False,
        "api_revision": 1,
        "capabilities": {
            name: {
                "required_revision": 1,
                "state": (
                    "disabled" if mode == "python" else
                    "invalid" if state == "invalid" else
                    "backend_unavailable" if state in {"fallback", "unavailable"} else
                    _candidate_observations.get((mode, name), "not_probed") if state == "active" else
                    "not_initialized"
                ),
            }
            for name in _INTERACTION_CANDIDATES
        },
    }


def interaction_candidate_kernel(name: str) -> Callable[[bytes], object]:
    """Explicit qualification only: negotiate one symbol/revision, never fall back.

    This is not an environment switch for production interaction. The caller
    must use the authoritative Python path unless performing a reviewed experiment.
    """
    revision_name = _INTERACTION_CANDIDATES.get(name)
    if revision_name is None:
        raise ValueError("Unknown interaction candidate")
    mode = _backend_mode()
    kernels = native_kernels()
    if kernels is None:
        raise NativeBackendUnavailable("Explicit native interaction qualification requires a Rust wheel.")
    revision = getattr(kernels, revision_name, None)
    api = getattr(kernels, "INTERACTION_CANDIDATE_API", None)
    function = getattr(kernels, name, None)
    if type(api) is not int or api != 1 or type(revision) is not int or revision != 1 or not callable(function):
        _candidate_observations[(mode, name)] = "incompatible"
        raise NativeBackendUnavailable("Requested interaction candidate capability or revision is unavailable.")
    _candidate_observations[(mode, name)] = "available_for_qualification"
    selected = cast(Callable[[bytes], object], function)

    def invoke(packet: bytes) -> object:
        if type(packet) is not bytes or len(packet) > 16 * 1024 * 1024:
            raise ValueError("Invalid bounded interaction candidate packet.")
        try:
            return selected(packet)
        except ValueError:
            raise
        except BaseException as exc:
            # PyO3 panic exceptions are BaseException, not ordinary Exception.
            # Do not translate caller cancellation, exit or interrupts.
            if isinstance(exc, Exception) or (
                type(exc).__name__ == "PanicException" and type(exc).__module__ == "pyo3_runtime"
            ):
                raise NativeCandidateExecutionError("Native interaction candidate execution failed; no fallback.") from None
            raise

    return invoke

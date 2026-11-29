"""Rust-preferred optional pure computation kernels.

The default selects a compatible installed native wheel on first execution.
Python remains the authoritative fallback. Discovery and health never load it.
"""

from __future__ import annotations

import os
from functools import cache
from importlib import import_module
from typing import Protocol, cast


class NativeKernels(Protocol):
    def changed_bytes(self, before: bytes, after: bytes) -> int: ...

    def scan_json_depth_utf8(self, text: bytes, max_depth: int) -> int: ...


class NativeBackendUnavailable(RuntimeError):
    """An explicitly requested native backend cannot be used."""


# Only the two native-capable modes have observations. No probing on health.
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


@cache
def _load_native(mode: str) -> NativeKernels | None:
    if mode == "python":
        return None
    if mode not in {"auto", "rust"}:
        raise NativeBackendUnavailable("MCP_NATIVE_BACKEND must be python, auto, or rust.")
    try:
        module = import_module("computerpilot_native")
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

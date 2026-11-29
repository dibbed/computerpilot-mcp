"""Explicitly selected, optional pure native computation kernels.

Do not import or activate the extension during module import, discovery, or
health checks. The default remains the authoritative Python implementation.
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
    except ImportError:
        if mode == "auto":
            return None
        raise NativeBackendUnavailable(
            "The experimental ComputerPilot native backend is unavailable or incompatible."
        ) from None
    return cast(NativeKernels, module)


def native_kernels() -> NativeKernels | None:
    """Load only on an explicitly opted-in execution path; cache until restart."""
    mode = os.getenv("MCP_NATIVE_BACKEND", "python").strip().casefold() or "python"
    return _load_native(mode)

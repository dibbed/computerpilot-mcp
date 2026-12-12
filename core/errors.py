"""Compact, actionable tool errors."""

from __future__ import annotations

import re


class ToolError(RuntimeError):
    """Expected tool failure that is safe to show to the calling agent."""

    def __init__(self, code: str, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


_NATIVE_UIA_DIAGNOSTIC = re.compile(
    r"native_uia_(?:dispatch|verify|worker)_(?:timeout|com|os|tool|runtime|value|other)_hr_(?:none|[a-f0-9]{8})"
    r"|native_uia_worker_exit_[a-f0-9]{8}"
)


def valid_native_uia_diagnostic(value: object) -> bool:
    return isinstance(value, str) and _NATIVE_UIA_DIAGNOSTIC.fullmatch(value) is not None


class NativeUIAFailure(ToolError):
    """Fixed vocabulary only: never copy a provider message or its arguments."""

    def __init__(self, stage: str, error: Exception) -> None:
        if stage not in {"dispatch", "verify", "worker"}:
            stage = "worker"
        if isinstance(error, TimeoutError):
            category = "timeout"
        elif type(error).__name__ == "COMError":
            category = "com"
        elif isinstance(error, OSError):
            category = "os"
        elif isinstance(error, ToolError):
            category = "tool"
        elif isinstance(error, RuntimeError):
            category = "runtime"
        elif isinstance(error, ValueError):
            category = "value"
        else:
            category = "other"
        try:
            number = getattr(error, "hresult", None)
        except Exception:
            number = None
        hr = f"{number & 0xffffffff:08x}" if type(number) is int and -(2**31) <= number < 2**32 else "none"
        self.diagnostic = f"native_uia_{stage}_{category}_hr_{hr}"
        super().__init__("interaction_uia_worker_failed", "Native UIA worker stage failed.", hint=self.diagnostic)


def describe_error(exc: Exception) -> tuple[str, str, str | None]:
    """Map exceptions to stable, compact error fields."""

    if isinstance(exc, ToolError):
        return exc.code, exc.message, exc.hint
    if isinstance(exc, FileNotFoundError):
        return "not_found", str(exc), "Check the path and current working directory."
    if isinstance(exc, FileExistsError):
        return "already_exists", str(exc), "Use overwrite=true only when replacement is intended."
    if isinstance(exc, PermissionError):
        return "permission_denied", str(exc), "Run the server with the Windows privileges required by the target."
    if isinstance(exc, TimeoutError):
        return "timeout", str(exc), "Increase timeout_sec or narrow the operation."
    return type(exc).__name__.lower(), str(exc) or type(exc).__name__, None

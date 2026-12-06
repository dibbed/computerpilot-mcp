"""Workspace-local panel Stop intent shared by launchers and logon recovery."""

from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path

STOP_MARKER = "panel-stop.json"
# Windows boot-time observations can differ slightly across processes.
BOOT_TIME_TOLERANCE_SEC = 5.0


def _boot_time() -> float:
    # Bootstrap must import this module even in an incomplete virtualenv.
    import psutil

    try:
        return psutil.boot_time()
    except psutil.Error as exc:
        raise OSError("Boot time unavailable") from exc


def record_panel_stop(state_dir: Path) -> None:
    """Persist the intent before accepting the authenticated Stop request."""
    state_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".panel-stop-", dir=state_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"boot_time": _boot_time()}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, state_dir / STOP_MARKER)
    finally:
        Path(name).unlink(missing_ok=True)


def automatic_start_blocked(state_dir: Path) -> bool:
    """A same-boot Stop survives retries; unreadable evidence fails closed."""
    try:
        with (state_dir / STOP_MARKER).open(encoding="utf-8") as stream:
            payload = stream.read(4097)
    except FileNotFoundError:
        return False
    except (OSError, UnicodeError):
        return True
    try:
        if len(payload) > 4096:
            return True
        data = json.loads(payload)
        stopped_boot = float(data["boot_time"])
        current_boot = _boot_time()
        if not math.isfinite(stopped_boot) or stopped_boot <= 0 or not math.isfinite(current_boot):
            return True
        return current_boot <= stopped_boot + BOOT_TIME_TOLERANCE_SEC
    except (OSError, ValueError, TypeError, KeyError, ImportError):
        return True


def clear_panel_stop(state_dir: Path) -> None:
    """Only call after obtaining the workspace launch lock and validation."""
    (state_dir / STOP_MARKER).unlink(missing_ok=True)

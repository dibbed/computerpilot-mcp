"""Opt-in Windows Sandbox guest launcher; never execute guest script on the host."""

from __future__ import annotations

import base64
import os
import subprocess
import tempfile
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from core.errors import ToolError

_MAX_SCRIPT_BYTES = 12_000
_MAX_CONFIGS = 32
_LAUNCH_LOCK = threading.Lock()


def windows_sandbox_config(script: str) -> bytes:
    """Render fixed offline guest configuration, with no mapped host folders."""
    try:
        payload = script.encode("utf-16-le")
    except UnicodeError as exc:
        raise ToolError("sandbox_invalid_script", "Guest script must be valid Unicode.") from exc
    if not script.strip() or len(payload) > _MAX_SCRIPT_BYTES:
        raise ToolError("sandbox_invalid_script", "Guest script must contain 1..12000 UTF-16 bytes.")
    root = ET.Element("Configuration")
    for option in ("Networking", "vGPU", "ClipboardRedirection", "PrinterRedirection", "AudioInput", "VideoInput"):
        ET.SubElement(root, option).text = "Disable"
    ET.SubElement(root, "ProtectedClient").text = "Enable"
    logon = ET.SubElement(root, "LogonCommand")
    encoded = base64.b64encode(payload).decode("ascii")
    ET.SubElement(logon, "Command").text = f"powershell.exe -NoProfile -NoExit -EncodedCommand {encoded}"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _windows_launcher() -> Path | None:
    if os.name != "nt":
        return None
    root = os.getenv("SystemRoot")
    if not root:
        return None
    launcher = Path(root) / "System32" / "WindowsSandbox.exe"
    return launcher if launcher.is_file() else None


def sandbox_status() -> dict[str, Any]:
    """Report only backend presence, not guest boot or isolation attestation."""
    return {
        "ok": True, "backend": "windows_sandbox", "launcher_present": _windows_launcher() is not None,
        "guest_execution_verified": False, "host_fallback": False, "network": "disabled", "host_shares": False,
    }


def launch_windows_sandbox(script: str, *, state_dir: Path) -> dict[str, Any]:
    launcher = _windows_launcher()
    if launcher is None:
        raise ToolError("sandbox_backend_unavailable", "Windows Sandbox is unavailable; no host command was executed.")
    config = windows_sandbox_config(script)
    directory = state_dir / "sandbox-launches"
    with _LAUNCH_LOCK:
        directory.mkdir(parents=True, exist_ok=True)
        if sum(1 for _ in directory.glob("*.wsb")) >= _MAX_CONFIGS:
            raise ToolError("sandbox_launch_quota", "Remove old sandbox launch configurations as the local operator.")
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".wsb", delete=False) as handle:
            handle.write(config)
            path = Path(handle.name)
        try:
            process = subprocess.Popen(
                [str(launcher), str(path)], cwd=launcher.parent, shell=False,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            path.unlink(missing_ok=True)
            raise ToolError("sandbox_launch_failed", "Windows Sandbox launcher rejected the request.") from exc
        # The OS launcher may hand off to a separate guest session. A launcher
        # PID is not evidence that the guest booted, ran or finished the script.
        try:
            threading.Thread(target=process.wait, name="sandbox-launcher-reaper", daemon=True).start()
        except RuntimeError:
            pass
    return {
        **sandbox_status(), "launch_accepted": True, "launcher_pid": process.pid,
        "completion": "unverified", "output_available": False,
    }

"""Opt-in Windows logon recovery using the normal validated launcher."""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import psutil

from core.file_lock import exclusive_file_lock
from scripts.launch_intent import automatic_start_blocked

ROOT = Path(__file__).resolve().parents[1]


def panel_active() -> bool:
    # Treat any existing listener conservatively as occupied.
    try:
        with socket.create_connection(("127.0.0.1", 8766), timeout=0.5):
            return True
    except OSError:
        return False


def network_readiness(adapter: str | None) -> str:
    if adapter:
        try:
            active = any(
                name.casefold() == adapter.casefold() and stats.isup
                for name, stats in psutil.net_if_stats().items()
            )
        except OSError:
            return "waiting_adapter"
        if not active:
            return "waiting_adapter"
    # This is a startup hint, not proof of tunnel routing or upstream access.
    # Do not change DNS, send credentials, or bypass the configured network.
    try:
        addresses = socket.getaddrinfo("api.openai.com", 443, type=socket.SOCK_STREAM)
    except OSError:
        return "waiting_dns"
    return "ready" if addresses else "waiting_dns"


def run_launcher(root: Path) -> int:
    cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
    return subprocess.call(
        [str(cmd), "/d", "/c", "START_MCP.bat"],
        cwd=root,
        env={**os.environ, "MCP_AUTOMATIC_START": "1"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def recover(root: Path, adapter: str | None, logger: logging.Logger) -> int:
    delay = 5
    with exclusive_file_lock(
        root / ".agent_state" / "boot-recovery.lock", timeout_sec=0, label="boot recovery"
    ):
        while True:
            if automatic_start_blocked(root / ".agent_state"):
                logger.info("Panel Stop intent is active; automatic start suppressed.")
                return 0
            if panel_active():
                logger.info("Existing control panel detected; no duplicate launch.")
                return 0
            status = network_readiness(adapter)
            if status == "ready":
                break
            logger.info("Startup deferred: %s; next check in %ss", status, delay)
            time.sleep(delay)
            delay = min(delay * 2, 60)
        if automatic_start_blocked(root / ".agent_state"):
            logger.info("Panel Stop intent is active; automatic start suppressed.")
            return 0
        # Shared bootstrap lock covers the race with a manual launch and Stop.
        logger.info("Network startup hints satisfied; starting normal launcher.")
        result = run_launcher(root)
        logger.info("Launcher exited code=%s; no automatic relaunch after intentional stop.", result)
        return 0 if result in (0, 130, 18, -1073741510) else result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-adapter", help="Optional Windows adapter that must be up at logon.")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        return 1
    state = ROOT / ".agent_state"
    state.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("computerpilot.boot_recovery")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.handlers.RotatingFileHandler(
        state / "boot-recovery.log", maxBytes=256 * 1024, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    try:
        if not (ROOT / "START_MCP.bat").is_file() or not (
            ROOT / ".venv" / "Scripts" / "python.exe"
        ).is_file():
            logger.error("Foreground setup must complete before background recovery.")
            return 1
        return recover(ROOT, args.require_adapter, logger)
    except (OSError, KeyError) as exc:
        logger.error("Boot recovery stopped: %s", type(exc).__name__)
        return 1
    finally:
        logger.removeHandler(handler)
        handler.close()


if __name__ == "__main__":
    raise SystemExit(main())

"""Exercise the documented first-use path against an isolated loopback server."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from core.process_ownership import spawn_owned_process
from scripts.read_only_demo import run

ROOT = Path(__file__).resolve().parents[1]


def test_documented_observer_http_demo(tmp_path: Path) -> None:
    env = {**os.environ, "MCP_TOOL_PROFILE": "observer", "MCP_EXTENSIONS_ENABLED": "0",
           "MCP_RUNTIME_STATE_DIR": str(tmp_path / "state"), "MCP_RUNTIME_MEMORY_DIR": str(tmp_path / "memory")}
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with (tmp_path / "server.log").open("wb") as log:
        owned = spawn_owned_process(
            [sys.executable, str(ROOT / "main.py"), "--transport", "streamable-http",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=0, require_native=True,
        )
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                assert owned.process.poll() is None
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                raise RuntimeError("Observer HTTP server did not start")
            assert asyncio.run(run(port)) == {
                "ok": True, "content": "ComputerPilo", "truncated": True, "next_offset": 12,
            }
        finally:
            try:
                owned.terminate_tree(force=True)
            finally:
                owned.close_ownership()

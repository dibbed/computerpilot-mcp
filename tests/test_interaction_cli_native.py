"""Native browser CLI subprocess against an owned HTTP fixture, no MCP server."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        data = b"<!doctype html><title>CLI fixture</title><h1>CLI native fixture</h1>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_cli_native_browser_without_mcp(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        plan = tmp_path / "plan.json"
        plan.write_text(json.dumps({
            "surfaces": {"browser": {"kind": "browser", "url": f"http://127.0.0.1:{server.server_port}/"}},
            "plan": {"steps": [{
                "kind": "read", "surface": "browser",
                "locator": {"role": "heading", "name": "CLI native fixture"}, "output": "heading",
            }]},
        }), encoding="utf-8")
        # Verify the exact entry point and import independence in a fresh process.
        process = subprocess.run(
            [sys.executable, "-c",
             "import sys; from core.interaction.cli import main; "
             "code = main(sys.argv[1:]); "
             "assert not any(k == 'mcp' or k.startswith('mcp.') for k in sys.modules); "
             "raise SystemExit(code)", "run", str(plan)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        assert process.returncode == 0, (process.stdout, process.stderr)
        result = json.loads(process.stdout)
        assert result["outcome"] == "verified"
        assert result["completed_steps"] == 1
        assert result["reads"] == [{"output": "heading", "text": "CLI native fixture"}]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

"""Run real MCP demonstrations against disposable synthetic fixtures.

No personal files, external web sites, credentials or interactive desktop
targets are required. The optional desktop case creates its own Windows UI.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
PAGE = b"""<!doctype html><title>ComputerPilot fixture</title><label for="name">Name</label>
<input id="name"><button id="submit" onclick="document.getElementById('result').textContent =
 'Verified: ' + document.getElementById('name').value">Submit</button><p id="result"></p>"""


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, format: str, *args: Any) -> None:
        pass


async def call(client: Client, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    response = await client.call_tool(name, arguments)
    payload = response.structured_content
    if response.is_error or not isinstance(payload, dict) or payload.get("ok") is not True:
        error = payload.get("error", "unknown") if isinstance(payload, dict) else "invalid_response"
        raise RuntimeError(f"{name}: {error}")
    return payload


async def coding(client: Client, root: Path) -> dict[str, Any]:
    target = root / "calc.py"
    await call(client, "create_file", {"path": str(target), "content": "def add(a, b):\n    return a - b\n"})
    original = await call(client, "read_file", {"path": str(target)})
    if "return a - b" not in original["content"]:
        raise RuntimeError("Unexpected original code")
    await call(client, "replace_exact", {"path": str(target), "old": "return a - b", "new": "return a + b"})
    result = await call(client, "run_process", {
        "executable": sys.executable, "cwd": str(root),
        "args": ["-c", "from calc import add; assert add(2, 3) == 5; print('CODING_OK')"],
        "timeout_sec": 15, "stdout_limit": 1024,
    })
    if result["exit_code"] != 0 or "CODING_OK" not in result["stdout"]["text"]:
        raise RuntimeError("Edited code did not pass")
    return {"status": "pass", "tools": ["create_file", "read_file", "replace_exact", "run_process"], "assertion": "add(2, 3) == 5"}


async def document(client: Client, root: Path) -> dict[str, Any]:
    from docx import Document

    target = root / "sample.docx"
    await call(client, "docx_create", {"path": str(target), "paragraphs": ["Status: draft"]})
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    await call(client, "docx_replace_text", {
        "path": str(target), "old": "draft", "new": "verified", "expected_sha256": digest,
    })
    read = await call(client, "docx_read", {"path": str(target)})
    if "Status: verified" not in json.dumps(read) or Document(str(target)).paragraphs[0].text != "Status: verified":
        raise RuntimeError("Document round trip did not match")
    return {"status": "pass", "tools": ["docx_create", "docx_replace_text", "docx_read"], "assertion": "Status: verified"}


async def durable(client: Client, root: Path) -> dict[str, Any]:
    target = root / "job.txt"
    arguments = {
        "executable": sys.executable, "cwd": str(root), "timeout_sec": 20,
        "idempotency_key": "demo-" + uuid.uuid4().hex,
        "args": ["-c", "from pathlib import Path; import sys; f=Path(sys.argv[1]); f.open('x').close(); print('JOB_OK')", str(target)],
    }
    first = await call(client, "submit_job", arguments)
    job = first["job_id"]
    second = await call(client, "submit_job", arguments)
    if second["job_id"] != job:
        raise RuntimeError("Idempotency returned a different job")
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        status = await call(client, "job_status", {"job_id": job})
        if status["status"] in {"succeeded", "failed", "cancelled", "timed_out", "interrupted"}:
            break
        await asyncio.sleep(0.25)
    else:
        raise RuntimeError("Durable job did not settle")
    output = await call(client, "job_output", {"job_id": job, "delivery": "inline"})
    if status["status"] != "succeeded" or not target.is_file() or "JOB_OK" not in output["stdout"]["text"]:
        raise RuntimeError("Durable job did not produce expected evidence")
    return {"status": "pass", "tools": ["submit_job", "job_status", "job_output"], "idempotent_job_id": True, "terminal": "succeeded"}


async def browser(client: Client) -> dict[str, Any]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    session = "demo-" + uuid.uuid4().hex
    opened = False
    try:
        await call(client, "browser_open_page", {
            "url": f"http://127.0.0.1:{server.server_port}/", "session_id": session, "headless": True, "timeout_sec": 20,
        })
        opened = True
        await call(client, "browser_fill", {"session_id": session, "selector": "#name", "text": "synthetic"})
        await call(client, "browser_click", {"session_id": session, "selector": "#submit"})
        result = await call(client, "browser_extract", {"session_id": session, "mode": "text"})
        if "Verified: synthetic" not in json.dumps(result):
            raise RuntimeError("Browser fixture did not update")
        return {"status": "pass", "tools": ["browser_open_page", "browser_fill", "browser_click", "browser_extract", "browser_close"]}
    finally:
        try:
            if opened:
                await call(client, "browser_close", {"session_id": session})
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


async def desktop(client: Client) -> dict[str, Any]:
    if os.name != "nt":
        return {"status": "skipped", "reason": "Windows UI Automation only"}
    title = "ComputerPilot synthetic " + uuid.uuid4().hex
    code = "import sys,tkinter as tk; w=tk.Tk(); w.title(sys.argv[1]); tk.Label(w,text='Synthetic fixture').pack(); w.mainloop()"
    # On Windows the venv redirector can have a different PID from the
    # interpreter that owns Tk's window. Tk needs only the base interpreter.
    executable = Path(sys.base_prefix) / "python.exe"
    if not executable.is_file():
        raise RuntimeError("Base Windows Python interpreter is unavailable")
    process = subprocess.Popen([str(executable), "-c", code, title], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(20):
            if process.poll() is not None:
                raise RuntimeError("Synthetic Windows fixture exited")
            response = await client.call_tool("ui_list_windows", {"locator": {"title": title, "pid": process.pid}, "limit": 1})
            result = response.structured_content
            if response.is_error or not isinstance(result, dict) or not isinstance(result.get("items"), list):
                raise RuntimeError("UIA window listing failed")
            if any(item.get("name") == title and item.get("pid") == process.pid for item in result["items"]):
                return {"status": "pass", "tools": ["ui_list_windows"], "scope": "owned window discovery only"}
            await asyncio.sleep(0.5)
        raise RuntimeError("Synthetic window unavailable to UI Automation")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


async def run(include_browser: bool, include_desktop: bool) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="computerpilot-demo-") as directory:
        root = Path(directory)
        state = root / "state"
        env = {
            "MCP_RUNTIME_STATE_DIR": str(state), "MCP_RUNTIME_MEMORY_DIR": str(state / "memory"),
            "MCP_TOOL_PROFILE": "full", "MCP_EXTENSIONS_ENABLED": "0", "MCP_NATIVE_READ_BATCH_ENABLED": "0",
            "MCP_LSP_PERSISTENT_ENABLED": "0",
        }
        parameters = StdioServerParameters(command=sys.executable, args=[str(ROOT / "main.py")], cwd=ROOT, env=env)
        results: dict[str, Any] = {}
        async with Client(stdio_client(parameters), read_timeout_seconds=45) as client:
            for name, action in [("coding", coding), ("document", document), ("durable", durable)]:
                try:
                    results[name] = await action(client, root)
                except Exception as exc:
                    results[name] = {"status": "error", "error": str(exc)[:200]}
            for name, enabled, optional_action in [("browser", include_browser, browser), ("desktop", include_desktop, desktop)]:
                if not enabled:
                    results[name] = {"status": "skipped", "reason": "Explicit opt-in required"}
                    continue
                try:
                    results[name] = await optional_action(client)
                except Exception as exc:
                    results[name] = {"status": "error", "error": str(exc)[:200]}
        return {"transport": "stdio", "synthetic_fixtures": True, "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = asyncio.run(run(args.browser, args.desktop))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(json.dumps(report))
    return int(any(item["status"] == "error" for item in report["results"].values()))


if __name__ == "__main__":
    raise SystemExit(main())

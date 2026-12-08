"""Capture real Chromium frames using ComputerPilot MCP v0.11.0 and a synthetic local fixture."""

import argparse
import asyncio
import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

# ruff: noqa: E501
PAGE = b"""<!doctype html><meta charset="utf-8"><title>ComputerPilot MCP | synthetic browser fixture</title>
<style>body{margin:0;background:#101827;color:#e5e7eb;font:22px system-ui}main{max-width:680px;margin:80px auto;padding:32px;background:#1f2937;border-radius:20px}small{color:#93c5fd}h1{font-size:38px;margin:12px 0}label{display:block;margin:28px 0 8px}input,button{font:inherit;padding:12px;border-radius:8px}input{width:85%;border:1px solid #94a3b8}button{background:#2563eb;color:white;border:0;margin-top:18px}#result{color:#86efac;min-height:32px}</style>
<main><small>COMPUTERPILOT MCP v0.11.0 / LOCAL FIXTURE</small><h1>Browser automation</h1><p>Disposable page. No external website or account.</p><label for="name">Name</label><input id="name" placeholder="Enter synthetic text"><br><button id="submit" onclick="document.getElementById('result').textContent='Verified: '+document.getElementById('name').value">Submit</button><p id="result"></p></main>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args):
        pass


async def run(bundle, output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="computerpilot-browser-demo-") as directory:
        root = Path(directory)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        session = "browser-demo"
        env = {
            "MCP_RUNTIME_STATE_DIR": str(root / "state"),
            "MCP_RUNTIME_MEMORY_DIR": str(root / "memory"),
            "MCP_TOOL_PROFILE": "full",
            "MCP_EXTENSIONS_ENABLED": "0",
            "MCP_NATIVE_READ_BATCH_ENABLED": "0",
            "MCP_LSP_PERSISTENT_ENABLED": "0",
        }
        params = StdioServerParameters(command=sys.executable, args=[str(bundle / "main.py")], cwd=bundle, env=env)

        async def call(client, name, args):
            r = await client.call_tool(name, args)
            p = r.structured_content
            if r.is_error or not isinstance(p, dict) or not p.get("ok"):
                raise RuntimeError(name + " failed")
            print(name + ": OK", flush=True)
            return p

        frames = []
        try:
            async with Client(stdio_client(params), read_timeout_seconds=45) as client:
                await call(
                    client, "browser_open_page", {"session_id": session, "url": f"http://127.0.0.1:{server.server_port}/", "headless": True}
                )

                async def capture(i):
                    p = output / f"frame-{i}.png"
                    await call(client, "browser_screenshot", {"session_id": session, "path": str(p)})
                    frames.append(p)

                try:
                    await capture(1)
                    await call(client, "browser_fill", {"session_id": session, "selector": "#name", "text": "synthetic"})
                    await capture(2)
                    await call(client, "browser_click", {"session_id": session, "selector": "#submit"})
                    r = await call(client, "browser_extract", {"session_id": session, "mode": "text"})
                    assert "Verified: synthetic" in json.dumps(r)
                    await capture(3)
                finally:
                    await call(client, "browser_close", {"session_id": session})
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        images = []
        for f in frames:
            with Image.open(f) as im:
                im = im.convert("RGB")
                im.thumbnail((1000, 700))
                images.append(im.convert("P", palette=Image.Palette.ADAPTIVE))
        images[0].save(
            output / "browser-walkthrough.gif", save_all=True, append_images=images[1:], duration=[1500, 1500, 2500], loop=0, optimize=True
        )
        print("Verified: synthetic; screenshots captured from actual browser; GIF saved")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--bundle", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    asyncio.run(run(a.bundle.resolve(), a.output.resolve()))

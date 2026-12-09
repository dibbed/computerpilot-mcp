"""Native file input and download with independent byte/digest oracle."""
from __future__ import annotations

import asyncio
import hashlib
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY
from tools.browser.interaction_transfer import download_path

DATA = b"ComputerPilot fixture bytes\x00\xff"


class Handler(BaseHTTPRequestHandler):
    uploads: ClassVar[list[bytes]] = []
    downloads: ClassVar[int] = 0

    def do_GET(self) -> None:
        if self.path == "/download":
            type(self).downloads += 1
            data = DATA
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="fixture.bin"')
        else:
            data = b"""<label>File<input type="file" data-testid="file" onchange="
fetch('/upload',{method:'POST',body:this.files[0]}).then(()=>document.querySelector('p').textContent='Uploaded')"></label>
<a href="/download" download data-testid="download">Download</a><p data-testid="result">Waiting</p>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        type(self).uploads.append(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
@pytest.mark.parametrize("scenario", ["upload", "wrong-surface", "download", "wrong-digest"])
def test_real_digest_bound_transfer(tmp_path: Path, scenario: str) -> None:
    Handler.uploads.clear()
    Handler.downloads = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    paths: list[Path] = []

    async def run() -> None:
        url = f"http://127.0.0.1:{server.server_port}/"
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=url))
            if scenario in {"upload", "wrong-surface"}:
                with pytest.raises(ToolError, match="owner"):
                    await engine.stage_upload("other", ref, "fixture.bin", DATA)
                with pytest.raises(ToolError):
                    await engine.stage_upload("fixture", ref, "../bad", DATA)
                ticket = await engine.stage_upload("fixture", ref, "fixture.bin", DATA)
                if scenario == "wrong-surface":
                    ref = await engine.open("fixture", BrowserOpen(url=url))
                snap = await engine.observe("fixture", ref)
                assert "fixture.bin" not in snap.model_dump_json()
                target = await engine.find("fixture", ref, snap.snapshot_id, Locator(identifier="file"))
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="upload", value=ticket,
                    expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Uploaded"),
                )
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == ("verified" if scenario == "upload" else "not_dispatched"), result
                assert Handler.uploads == ([DATA] if scenario == "upload" else [])
                assert await engine.act("fixture", request) == result
            else:
                snap = await engine.observe("fixture", ref)
                locator = Locator(role="link", identifier="download")
                target = await engine.find("fixture", ref, snap.snapshot_id, locator)
                digest = hashlib.sha256(DATA).hexdigest() if scenario == "download" else "0"*64
                request = ActionRequest(request_id=uuid.uuid4().hex, target=target, verb="download", value=digest,
                                        expected=Expectation(locator=locator, property="file_sha256", equals=digest))
                path = download_path("fixture", request.request_id)
                paths.append(path)
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == ("verified" if scenario == "download" else "uncertain"), result
                assert Handler.downloads == 1
                if scenario == "download":
                    assert path.read_bytes() == DATA
                else:
                    assert not path.exists()
                assert await engine.act("fixture", request) == result
                assert Handler.downloads == 1

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        for path in paths:
            path.unlink(missing_ok=True)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

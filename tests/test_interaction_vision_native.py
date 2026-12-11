"""Real local OCR on a scoped native browser screenshot, never a click grant."""
from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core.errors import ToolError
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.interaction.vision import PixelBox, WindowsOCR


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        page = b"""<!doctype html><style>body{margin:0}canvas{display:block}</style>
<canvas id="canvas" width="600" height="180"></canvas><input value="PRIVATE DRAFT" style="font-size:36px">
<script>
const ctx=document.querySelector('canvas').getContext('2d');
ctx.fillStyle='white';ctx.fillRect(0,0,600,180);
ctx.font='36px Arial';ctx.fillStyle='black';ctx.fillText('APPLY FIXTURE',30,85);
</script>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires native Windows OCR and Chromium")
def test_canvas_ocr_grounding_is_scoped_read_only() -> None:
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{http.server_port}/"))
            snap = await engine.observe("fixture", ref)
            with pytest.raises(ToolError, match="No target"):
                await engine.find("fixture", ref, snap.snapshot_id, Locator(name="APPLY FIXTURE"))
            provider = WindowsOCR()
            region = PixelBox(x=0, y=0, width=600, height=180)
            result = await engine.ground("fixture", ref, snap.snapshot_id, region, "APPLY FIXTURE", provider)
            assert result.surface == ref and result.snapshot_id == snap.snapshot_id
            assert len(result.candidates) == 1, result
            box = result.candidates[0].box
            assert 20 <= box.x <= 50 and 40 <= box.y <= 90 and box.x + box.width < 400
            assert result.candidates[0].confidence is None
            assert not result.dispatch_allowed
            masked = await engine.ground(
                "fixture", ref, snap.snapshot_id, PixelBox(x=0, y=180, width=600, height=100), "PRIVATE DRAFT", provider,
            )
            assert not masked.candidates
            with pytest.raises(ToolError, match="owner"):
                await engine.ground("other", ref, snap.snapshot_id, region, "APPLY FIXTURE", provider)
            await engine.observe("fixture", ref)
            with pytest.raises(ToolError, match="snapshot"):
                await engine.ground("fixture", ref, snap.snapshot_id, region, "APPLY FIXTURE", provider)

    try:
        asyncio.run(run())
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)

@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires native Windows OCR and UIA")
def test_owned_desktop_canvas_ocr_grounding(tmp_path: Path) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures/interaction_vision.cs"
    executable = tmp_path / "vision.exe"
    subprocess.run(
        [str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
         f"/out:{executable}", str(source)], check=True, capture_output=True, timeout=30,
    )
    title = "CP vision " + uuid.uuid4().hex

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title,), window_title=title, timeout_sec=20))
            snap = await engine.observe("fixture", ref)
            with pytest.raises(ToolError, match="No target"):
                await engine.find("fixture", ref, snap.snapshot_id, Locator(name="APPLY FIXTURE"))
            provider = WindowsOCR()
            result = await engine.ground("fixture", ref, snap.snapshot_id, PixelBox(x=0, y=0, width=600, height=180),
                                         "APPLY FIXTURE", provider, timeout_sec=15)
            assert result.coordinate_space == "window_client_physical"
            assert len(result.candidates) == 1, result
            assert not result.dispatch_allowed
            masked = await engine.ground(
                "fixture", ref, snap.snapshot_id, PixelBox(x=0, y=180, width=600, height=100),
                "PRIVATE DRAFT", provider, timeout_sec=15,
            )
            assert not masked.candidates

    asyncio.run(run())

"""Native loopback-only OCR action; no global mouse input or remote model."""
from __future__ import annotations

import asyncio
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
from core.interaction.vision import PixelBox, WindowsOCR
from core.recovery import OPERATION_RECOVERY
from tools.browser.interaction_adapter import BrowserBinding


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []

    def do_GET(self) -> None:
        data = b"""<!doctype html><style>body{margin:0}canvas{display:block}</style>
<canvas data-testid="canvas" width="600" height="180"></canvas><p data-testid="result">Waiting</p>
<script>
const el=document.querySelector('canvas'), ctx=el.getContext('2d');
ctx.fillStyle='white';ctx.fillRect(0,0,600,180);
ctx.font='36px Arial';ctx.fillStyle='black';ctx.fillText('APPLY FIXTURE',30,85);
if(location.pathname==='/duplicate')ctx.fillText('APPLY FIXTURE',30,155);
el.addEventListener('click',e=>{
 if(e.offsetX>=25 && e.offsetX<=315 && e.offsetY>=45 && e.offsetY<=95) {
 fetch('/effect',{method:'POST',body:'hit'}).then(()=>document.querySelector('p').textContent='Applied');
 }
});
</script>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        type(self).events.append(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires native Chromium and OCR")
@pytest.mark.parametrize("scenario", ["verified", "changed", "overlay", "duplicate", "disabled"])
def test_scoped_visual_effect(tmp_path: Path, scenario: str) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path/"recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine(allow_visual_pilot=scenario != "disabled") as engine:
            url = f"http://127.0.0.1:{server.server_port}/" + ("duplicate" if scenario == "duplicate" else "")
            ref = await engine.open("fixture", BrowserOpen(url=url))
            snapshot = await engine.observe("fixture", ref)
            with pytest.raises(ToolError, match="No target"):
                await engine.find("fixture", ref, snapshot.snapshot_id, Locator(name="APPLY FIXTURE"))
            target = await engine.find("fixture", ref, snapshot.snapshot_id, Locator(identifier="canvas"))
            crop = PixelBox(x=0, y=0, width=600, height=180)
            provider = WindowsOCR()
            if scenario in {"duplicate", "disabled"}:
                with pytest.raises(ToolError) as denied:
                    await engine.stage_visual("fixture", target, crop, "APPLY FIXTURE", provider)
                assert denied.value.code == ("interaction_visual_disabled" if scenario == "disabled" else "interaction_visual_ambiguous")
                assert not Handler.events
                return
            with pytest.raises(ToolError, match="owner"):
                await engine.stage_visual("other", target, crop, "APPLY FIXTURE", provider)
            ticket, candidate = await engine.stage_visual("fixture", target, crop, "APPLY FIXTURE", provider)
            assert candidate.label == "APPLY FIXTURE"
            assert candidate.confidence is None
            request = ActionRequest(request_id=uuid.uuid4().hex, target=target, verb="visual_click", value=ticket,
                                    expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Applied"))
            with pytest.raises(ToolError, match="approval"):
                await engine.act("fixture", request)
            await engine.approve("fixture", request)
            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, BrowserBinding)
            if scenario == "changed":
                await binding.page.evaluate("() => {ctx.fillStyle='red';ctx.fillRect(35,40,300,70)}")
            elif scenario == "overlay":
                await binding.page.evaluate("""() => {
                    const overlay=document.createElement('div');
                    overlay.style.cssText='position:fixed;inset:0;z-index:99;background:transparent';
                    document.body.append(overlay);
                }""")
            result = await engine.act("fixture", request)
            assert result.outcome == ("verified" if scenario == "verified" else "not_dispatched"), result
            assert Handler.events == ([b"hit"] if scenario == "verified" else [])
            assert await engine.act("fixture", request) == result
            assert Handler.events == ([b"hit"] if scenario == "verified" else [])

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

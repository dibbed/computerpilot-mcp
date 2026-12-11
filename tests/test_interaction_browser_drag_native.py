"""Real HTML drag/drop, exact destination binding and independent effect."""
from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY
from tools.browser.interaction_adapter import BrowserBinding


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []

    def do_GET(self) -> None:
        data = b"""<button data-testid="source" draggable="true"
ondragstart="event.dataTransfer.setData('text/plain','fixture')">Drag</button>
<div role="group" data-testid="target" style="margin-left:240px;width:200px;height:80px;background:#ddd"
ondragover="event.preventDefault()" ondrop="event.preventDefault();
fetch('/effect',{method:'POST',body:event.dataTransfer.getData('text/plain')})
.then(()=>document.querySelector('p').textContent='Dropped')">Drop here</div>
<p data-testid="result">Waiting</p>"""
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


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
@pytest.mark.parametrize("changed", [False, True])
def test_native_drag_exact_destination(tmp_path: Path, changed: bool) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            snap = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snap.snapshot_id, Locator(identifier="source", role="button"))
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="drag", value="target",
                expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Dropped"),
            )
            await engine.approve("fixture", request)
            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, BrowserBinding)
            if changed:
                await binding.page.evaluate(
                    "() => {const e=document.querySelector('[data-testid=target]');e.replaceWith(e.cloneNode(true));}",
                )
            result = await engine.act("fixture", request)
            assert result.outcome == ("not_dispatched" if changed else "verified"), result
            assert Handler.events == ([] if changed else [b"fixture"])
            assert await engine.act("fixture", request) == result
            assert Handler.events == ([] if changed else [b"fixture"])

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

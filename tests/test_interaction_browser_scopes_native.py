"""Real same-origin named frame and open shadow tree interaction."""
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
from core.recovery import OPERATION_RECOVERY

ROOT = b"""<!doctype html><button>Apply</button>
<iframe data-testid="owned-frame" src="/frame"></iframe>
<div id="host"></div><div id="hidden" aria-hidden="true"></div>
<script>
const root = document.querySelector('#host').attachShadow({mode:'open'});
root.innerHTML = '<button data-testid="shadow-apply">Shadow apply</button><p data-testid="shadow-result">Waiting</p>';
root.querySelector('button').onclick=()=>fetch('/shadow',{method:'POST'}).then(()=>root.querySelector('p').textContent='Shadow done');
document.querySelector('#hidden').attachShadow({mode:'open'}).innerHTML='<p>hidden-shadow-secret</p>';
</script>"""
FRAME = b"""<!doctype html><button onclick="fetch('/frame-effect',{method:'POST'}).then(()=>
document.querySelector('p').textContent='Frame done')">Apply</button>
<p data-testid="frame-result">Waiting</p><textarea aria-label="Private draft">frame-secret</textarea>"""


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        payload = FRAME if self.path == "/frame" else ROOT
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        type(self).events.append(self.path)
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
def test_scoped_frame_and_shadow_targets(tmp_path: Path) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "frame-shadow")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            snapshot = await engine.observe("fixture", ref)
            assert "frame-secret" not in snapshot.model_dump_json()
            assert "hidden-shadow-secret" not in snapshot.model_dump_json()
            assert not snapshot.truncated
            with pytest.raises(ToolError, match="ambiguous"):
                await engine.find("fixture", ref, snapshot.snapshot_id, Locator(role="button", name="Apply"))

            async def click(locator: Locator, expected: Locator, text: str) -> None:
                snapshot = await engine.observe("fixture", ref)
                target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="click",
                    expected=Expectation(locator=expected, property="text", equals=text),
                )
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == "verified", result
                assert await engine.act("fixture", request) == result

            await click(Locator(role="button", name="Apply", frame="owned-frame"),
                        Locator(identifier="frame-result", frame="owned-frame"), "Frame done")
            await click(Locator(role="button", identifier="shadow-apply"),
                        Locator(identifier="shadow-result"), "Shadow done")
            assert Handler.events == ["/frame-effect", "/shadow"]

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

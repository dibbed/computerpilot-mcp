"""Exact confirmation-dialog decision with independent real browser effect oracle."""
from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from core.interaction.actions import ActionRequest, Expectation, Verb
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []

    def do_GET(self) -> None:
        data = b"""<button data-testid="ask" onclick="const accepted=confirm('Fixture only?');
fetch('/effect',{method:'POST',body:String(accepted)}).then(()=>document.querySelector('p').textContent=String(accepted))">
Review</button><p data-testid="result">Waiting</p>"""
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
@pytest.mark.parametrize("decision", ["accept", "dismiss", "wrong-message"])
def test_real_confirmation_is_exact_and_never_replayed(tmp_path: Path, decision: str) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            snap = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snap.snapshot_id, Locator(identifier="ask", role="button"))
            verb: Verb = "confirm_dismiss" if decision == "dismiss" else "confirm_accept"
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb=verb,
                value="Wrong message" if decision == "wrong-message" else "Fixture only?",
                expected=Expectation(locator=Locator(identifier="result"), property="text",
                                     equals="false" if decision == "dismiss" else "true"),
            )
            await engine.approve("fixture", request)
            result = await engine.act("fixture", request)
            assert result.outcome == ("uncertain" if decision == "wrong-message" else "verified"), result
            for _ in range(50):
                if Handler.events:
                    break
                await asyncio.sleep(.02)
            assert Handler.events == ([b"true"] if decision == "accept" else [b"false"])
            assert await engine.act("fixture", request) == result
            assert len(Handler.events) == 1
            evidence = OPERATION_RECOVERY.interaction_status("fixture", request.request_id)
            assert evidence["state"] == ("uncertain" if decision == "wrong-message" else "succeeded")

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

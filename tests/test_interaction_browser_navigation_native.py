"""Real browser typing, keyboard, viewport and same-origin navigation effects."""
from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar, cast

import pytest

from core.interaction.actions import ActionRequest, Expectation, Verb
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY

PAGE = b"""<!doctype html>
<script>function emit(e){return fetch('/'+e,{method:'POST'});}</script>
<label>Draft <input oninput="emit('type')" onkeydown="if(event.key==='Enter')emit('press').then(()=>
document.querySelector('[data-testid=key]').textContent='Pressed')"></label><p data-testid="key">Waiting</p>
<label><input name="r" type="radio" checked>First</label>
<label><input name="r" type="radio" onchange="emit('radio')">Second</label>
<a data-testid="forbidden" href="CROSS_URL">Outside</a>
<a data-testid="next" href="/next">Next</a>
<div style="height:3000px"></div><button data-testid="scroll-target">Far button</button>
<script>const observer=new IntersectionObserver(entries=>{
if(entries[0].isIntersecting){emit('scroll');observer.disconnect();}
});observer.observe(document.querySelector('[data-testid=scroll-target]'));</script>"""


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        if self.path in {"/next", "/forbidden"}:
            type(self).events.append(self.path)
        page = b'<h1 data-testid="destination">Destination</h1>' if self.path == "/next" else PAGE.replace(
            b"CROSS_URL", f"http://localhost:{cast(ThreadingHTTPServer, self.server).server_port}/forbidden".encode(),
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        type(self).events.append(self.path)
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
def test_real_browser_keyboard_scroll_and_navigation(tmp_path: Path) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "browser-nav")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=base + "/"))

            async def act(verb: Verb, locator: Locator, expected: Expectation, value: str | None = None,
                          blocked: bool = False) -> None:
                snapshot = await engine.observe("fixture", ref)
                target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb=verb, value=value, expected=expected,
                )
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == ("not_dispatched" if blocked else "verified"), result
                if blocked:
                    assert result.evidence == "interaction_origin_forbidden"

            draft = Locator(role="textbox", name="Draft")
            await act("type", draft, Expectation(locator=draft, property="value", equals="x"), "x")
            await act("press", draft, Expectation(locator=Locator(identifier="key"), property="text", equals="Pressed"), "Enter")
            radio = Locator(role="radio", name="Second")
            await act("toggle", radio, Expectation(locator=radio, property="checked", equals="true"), "true")
            await act("click", Locator(role="link", identifier="forbidden"),
                      Expectation(locator=Locator(identifier="destination"), property="url", equals=base + "/next"), blocked=True)
            far = Locator(role="button", identifier="scroll-target")
            await act("scroll", far, Expectation(locator=far, property="in_viewport", equals="true"))
            await act("click", Locator(role="link", identifier="next"),
                      Expectation(locator=Locator(identifier="destination"), property="url", equals=base + "/next"))
            assert Handler.events == ["/type", "/press", "/radio", "/scroll", "/next"]

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

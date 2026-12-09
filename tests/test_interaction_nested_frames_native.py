"""Nested frame scope must never inherit authority across hidden/foreign ancestors."""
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
from tools.browser.interaction_adapter import BrowserBinding


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        pages = {
            "/": b'<iframe data-testid="outer" src="/outer"></iframe>'
                 b'<iframe data-testid="hidden" hidden src="/hidden"></iframe>'
                 b'<iframe data-testid="foreign" src="CROSS/outer"></iframe>',
            "/outer": b'<iframe data-testid="inner" src="/inner"></iframe>',
            "/hidden": b'<iframe data-testid="inner" src="/secret"></iframe>',
            "/secret": b'<p data-testid="secret">hidden ancestor private</p>',
            "/inner": b'<button data-testid="apply" onclick="fetch(\'/effect\',{method:\'POST\'}).then(()=>'
                      b'document.querySelector(\'p\').textContent=\'Done\')">Apply</button>'
                      b'<p data-testid="result">Waiting</p>',
        }
        payload = pages.get(self.path, pages["/inner"]).replace(
            b"CROSS", f"http://localhost:{self.server.server_port}".encode(),  # type: ignore[attr-defined]
        )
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


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
@pytest.mark.parametrize("change", ["none", "ancestor-url", "ancestor-hidden"])
def test_nested_frame_scope(tmp_path: Path, change: str) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            snap = await engine.observe("fixture", ref)
            assert not snap.truncated
            assert "hidden ancestor private" not in snap.model_dump_json()
            assert not any(n.frame.startswith("foreign") for n in snap.nodes)
            locator = Locator(role="button", identifier="apply", frame="outer/inner")
            target = await engine.find("fixture", ref, snap.snapshot_id, locator)
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="click",
                expected=Expectation(locator=Locator(identifier="result", frame="outer/inner"), property="text", equals="Done"),
            )
            await engine.approve("fixture", request)
            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, BrowserBinding)
            if change == "ancestor-url":
                await binding.frames["outer"][0].evaluate("() => history.pushState({}, '', '/outer-changed')")
            elif change == "ancestor-hidden":
                await binding.page.evaluate("() => document.querySelector('[data-testid=outer]').setAttribute('aria-hidden','true')")
            result = await engine.act("fixture", request)
            if change == "none":
                assert result.outcome == "verified", result
                assert Handler.events == ["/effect"]
            else:
                assert result.outcome == "not_dispatched", result
                assert Handler.events == []
                assert await engine.act("fixture", request) == result
            with pytest.raises(ToolError):
                fresh = await engine.observe("fixture", ref)
                await engine.find("fixture", ref, fresh.snapshot_id, Locator(identifier="apply", frame="foreign/inner"))

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

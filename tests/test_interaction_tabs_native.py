"""Native browser popup/tab test, with independent fixture request evidence."""

from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest

from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY


class Handler(BaseHTTPRequestHandler):
    visited: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        self.visited.append(self.path)
        if self.path == "/child":
            body = b"<!doctype html><title>Child</title><h1>Owned child fixture</h1>"
        else:
            body = (
                b"<!doctype html><title>Parent</title><button onclick=\"window.open('/child');"
                b"document.querySelector('[data-testid=result]').textContent='Opened'\">Open child</button>"
                b"<p data-testid='result'></p>"
            )
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_real_owned_popup_and_logical_tab_selection(tmp_path: Path) -> None:
    async def run(url: str) -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=url))
            snapshot = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snapshot.snapshot_id, Locator(role="button", name="Open child"))
            action = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="click",
                expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Opened"),
            )
            await engine.approve("fixture", action)
            assert (await engine.act("fixture", action)).outcome == "verified"
            for _ in range(100):
                tabs = await engine.list_tabs("fixture", ref)
                if len(tabs) == 2:
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail("Owned popup was not observed")
            await engine.activate_tab("fixture", ref, next(tab.page_id for tab in tabs if not tab.active))
            for _ in range(100):
                observed = await engine.observe("fixture", ref)
                if any(node.name == "Owned child fixture" for node in observed.nodes):
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail("Child fixture heading was not observed")
            node = await engine.read_observed("fixture", ref, observed.snapshot_id, Locator(name="Owned child fixture"))
            assert node.name == "Owned child fixture"
            assert "/child" in Handler.visited
            assert await engine.close("fixture", ref)

    Handler.visited.clear()
    OPERATION_RECOVERY.configure(tmp_path / "operation-recovery.jsonl", uuid.uuid4().hex)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        asyncio.run(run(f"http://127.0.0.1:{server.server_port}/"))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        OPERATION_RECOVERY.configure(None, None)

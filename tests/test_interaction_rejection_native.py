"""Rejected native actions must have the same durable identity as effects."""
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


class Handler(BaseHTTPRequestHandler):
    effects: ClassVar[int] = 0

    def do_GET(self) -> None:
        page = b'<label>Draft<input value="seed" oninput="fetch(\'/effect\',{method:\'POST\'})"></label>'
        self.send_response(200)
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        type(self).effects += 1
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
def test_predispatch_rejection_survives_new_runtime(tmp_path: Path) -> None:
    Handler.effects = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    journal = tmp_path / "recovery.jsonl"
    OPERATION_RECOVERY.configure(journal, "first")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            locator = Locator(role="textbox", name="Draft")
            snapshot = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="click",
                expected=Expectation(locator=locator, property="value", equals="different"),
            )
            await engine.approve("fixture", request)
            result = await engine.act("fixture", request)
            assert result.outcome == "not_dispatched", result
            assert OPERATION_RECOVERY.interaction_status("fixture", request.request_id)["state"] == "failed"
            assert await engine.verify("fixture", request) == result
        OPERATION_RECOVERY.compact()
        OPERATION_RECOVERY.configure(journal, "second")
        async with native_engine() as restarted:
            assert await restarted.verify("fixture", request) == result
            assert await restarted.act("fixture", request) == result
            with pytest.raises(ToolError, match="different action"):
                await restarted.act("fixture", request.model_copy(update={"verb": "focus"}))
        assert Handler.effects == 0

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

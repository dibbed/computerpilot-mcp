"""Real cancellation at the two native dispatch boundaries."""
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
from tools.browser.interaction_adapter import BrowserInteractionDriver


class Handler(BaseHTTPRequestHandler):
    effects: ClassVar[int] = 0

    def do_GET(self) -> None:
        page = b"""<button onclick="fetch('/effect',{method:'POST'}).then(()=>
 document.querySelector('p').textContent='Done')">Apply</button>
<p data-testid="result">Waiting</p>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        type(self).effects += 1
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
@pytest.mark.parametrize("after_effect", [False, True])
def test_native_cancellation_receipt_survives_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after_effect: bool,
) -> None:
    Handler.effects = 0
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    journal = tmp_path / "recovery.jsonl"
    OPERATION_RECOVERY.configure(journal, "cancel-fixture")

    async def run() -> None:
        at_boundary = asyncio.Event()
        if after_effect:
            original = BrowserInteractionDriver._perform

            async def performed(*args: Any) -> None:
                await original(*args)
                for _ in range(100):
                    if Handler.effects == 1:
                        break
                    await asyncio.sleep(.01)
                assert Handler.effects == 1
                at_boundary.set()
                await asyncio.Event().wait()

            monkeypatch.setattr(BrowserInteractionDriver, "_perform", staticmethod(performed))
        else:
            revalidate = BrowserInteractionDriver._revalidate

            async def preflight(*args: Any) -> Any:
                await revalidate(*args)
                at_boundary.set()
                await asyncio.Event().wait()

            monkeypatch.setattr(BrowserInteractionDriver, "_revalidate", preflight)

        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{http.server_port}/"))
            snap = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snap.snapshot_id, Locator(role="button", name="Apply"))
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="click",
                expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Done"),
            )
            await engine.approve("fixture", request)
            task = asyncio.create_task(engine.act("fixture", request))
            await asyncio.wait_for(at_boundary.wait(), timeout=10)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            receipt = await engine.verify("fixture", request)
            assert receipt.outcome == ("uncertain" if after_effect else "not_dispatched"), receipt
            assert receipt.evidence == ("interaction_cancelled_after_dispatch" if after_effect else "interaction_cancelled_before_dispatch")
            assert await engine.act("fixture", request) == receipt
        OPERATION_RECOVERY.compact()
        OPERATION_RECOVERY.configure(journal, "restarted")
        async with native_engine() as restarted:
            assert await restarted.act("fixture", request) == receipt
        assert Handler.effects == int(after_effect)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)

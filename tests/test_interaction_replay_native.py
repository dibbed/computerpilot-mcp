"""Restart regression using separate processes and an independent HTTP effect oracle."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from core.recovery import OperationRecoveryJournal


class Handler(BaseHTTPRequestHandler):
    effects: ClassVar[int] = 0

    def do_GET(self) -> None:
        page = b"""<!doctype html><button onclick="fetch('/apply',{method:'POST'}).then(()=>{
          document.querySelector('[data-testid=result]').textContent='Applied';})">Apply</button>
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


CHILD = """
import asyncio, json, os, sys
from pathlib import Path
from core.errors import ToolError
from core.interaction.native import native_engine
from core.interaction.models import BrowserOpen, Locator
from core.interaction.actions import ActionRequest, Expectation
from core.recovery import OPERATION_RECOVERY
async def run():
    OPERATION_RECOVERY.configure(Path(sys.argv[1]), sys.argv[2])
    async with native_engine() as engine:
        evidence = Path(sys.argv[5])
        if sys.argv[4] in {"replay", "uncertain-replay"}:
            original = json.loads(evidence.read_text(encoding="utf-8"))
            request = ActionRequest.model_validate_json(original["request"])
            result = await engine.act("fixture", request)
            if sys.argv[4] == "replay":
                assert result.model_dump_json() == original["receipt"], result
            else:
                assert result.outcome == "uncertain", result
                assert result.evidence == "durable_effect_uncertain", result
        ref = await engine.open("fixture", BrowserOpen(url=sys.argv[3]))
        observed = await engine.observe("fixture", ref)
        target = await engine.find("fixture", ref, observed.snapshot_id, Locator(role="button", name="Apply"))
        request = ActionRequest(
            request_id="a"*32, target=target, verb="click",
            expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Applied"),
        )
        if sys.argv[4] in {"replay", "uncertain-replay"}:
            try:
                await engine.approve("fixture", request)
            except ToolError as exc:
                assert exc.code == "interaction_request_conflict", exc.code
            else:
                raise AssertionError("A different target reused a durable ID")
        else:
            await engine.approve("fixture", request)
            if sys.argv[4] == "lost-result":
                evidence.write_text(json.dumps({"request": request.model_dump_json()}), encoding="utf-8")
                # Fault injection at the verified effect / durable-result boundary.
                # Preserve the dispatch checkpoint, fail both terminal writes.
                def unavailable(*args, **kwargs):
                    raise OSError("injected terminal journal write failure")
                OPERATION_RECOVERY.finish = unavailable
                OPERATION_RECOVERY.mark_uncertain = unavailable
            result = await engine.act("fixture", request)
            if sys.argv[4] == "lost-result":
                assert result.outcome == "uncertain", result
                assert OPERATION_RECOVERY.interaction_status("fixture", request.request_id)["state"] == "running"
                return
            assert result.outcome == "verified", result
            evidence.write_text(json.dumps({"request": request.model_dump_json(), "receipt": result.model_dump_json()}), encoding="utf-8")
        expected_state = "uncertain" if sys.argv[4] == "uncertain-replay" else "succeeded"
        assert OPERATION_RECOVERY.interaction_status("fixture", request.request_id)["state"] == expected_state
asyncio.run(run())
if sys.argv[4] == "lost-result":
    # Exit after owned browser cleanup; no claim of an ungraceful browser kill.
    os._exit(23)
"""


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
@pytest.mark.parametrize("lose_result", [False, True])
def test_restart_duplicate_request_does_not_dispatch_again(tmp_path: Path, lose_result: bool) -> None:
    journal_path = tmp_path / "operation-recovery.jsonl"
    Handler.effects = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        first = "lost-result" if lose_result else "verified"
        second = "uncertain-replay" if lose_result else "replay"
        for generation, outcome in (("first", first), ("second", second)):
            child = subprocess.run(
                [sys.executable, "-c", CHILD, str(journal_path), generation, url, outcome, str(tmp_path / "receipt.json")],
                capture_output=True, text=True, timeout=40,
            )
            assert child.returncode == (23 if outcome == "lost-result" else 0), child.stderr
            assert Handler.effects == 1
            journal = OperationRecoveryJournal()
            journal.configure(journal_path, generation)
            journal.compact()
            assert journal.interaction_status("fixture", "a" * 32)["state"] == ("uncertain" if lose_result else "succeeded")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

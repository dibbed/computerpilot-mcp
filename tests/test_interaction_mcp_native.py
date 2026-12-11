"""Real SDK tool dispatch through the same engine, without self-approval."""
from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from mcp.types import CallToolResult

from core.client_auth import CURRENT_CLIENT, ClientIdentity
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import Locator, SurfaceRef, TargetRef
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY
from tools.interaction.registry import register


class Handler(BaseHTTPRequestHandler):
    effects: ClassVar[int] = 0

    def do_GET(self) -> None:
        page = b"""<h1>SDK fixture</h1><button onclick="fetch('/apply',{method:'POST'}).then(()=>
document.querySelector('p').textContent='Applied')">Apply</button><p data-testid="result">Waiting</p>"""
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


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
def test_mcp_sdk_native_action_requires_independent_approval(tmp_path: Path) -> None:
    Handler.effects = 0
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "sdk-native")

    async def run() -> None:
        async with native_engine() as engine:
            server = ExtensionMCPServer(name="interaction-native-sdk-test")
            register(server, lambda: engine)
            server.client_auth_required = True
            server.runtime_started = True

            async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
                response = await server.call_tool(name, args)
                assert isinstance(response, CallToolResult)
                assert response.structured_content is not None
                return response.structured_content

            identity = CURRENT_CLIENT.set(ClientIdentity("fixture", None))
            try:
                opened = await call("interaction_open", {"request": {"url": f"http://127.0.0.1:{http.server_port}/"}})
                assert opened["ok"], opened
                surface = SurfaceRef.model_validate(opened["surface"])
                plan = {
                    "steps": [{"kind": "read", "surface": "browser",
                               "locator": {"role": "heading", "name": "SDK fixture"}, "output": "heading"}],
                }
                read = await call("interaction_run", {"plan": plan, "surfaces": {"browser": opened["surface"]}})
                assert read["ok"] and read["result"]["reads"] == [{"output": "heading", "text": "SDK fixture"}], read
                observed = await call("interaction_observe", {"surface": opened["surface"]})
                found = await call("interaction_find", {
                    "surface": opened["surface"], "snapshot_id": observed["observation"]["snapshot_id"],
                    "locator": {"role": "button", "name": "Apply"},
                })
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=TargetRef.model_validate(found["target"]), verb="click",
                    expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Applied"),
                )
                args = {"request": request.model_dump(mode="json")}
                denied = await call("interaction_act", args)
                assert not denied["ok"] and denied["error"] == "interaction_approval_required", denied
                assert Handler.effects == 0
                # Trusted local host code, not an MCP approval or model claim.
                await engine.approve("fixture", request)
                result = await call("interaction_act", args)
                assert result["ok"] and result["receipt"]["outcome"] == "verified", result
                assert await call("interaction_verify", args) == result
                assert await call("interaction_act", args) == result
                other = CURRENT_CLIENT.set(ClientIdentity("other", None))
                try:
                    assert not (await call("interaction_verify", args))["ok"]
                finally:
                    CURRENT_CLIENT.reset(other)
                assert Handler.effects == 1
                assert await engine.close("fixture", surface)
            finally:
                CURRENT_CLIENT.reset(identity)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)

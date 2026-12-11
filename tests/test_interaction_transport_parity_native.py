"""Native Python/CLI/authenticated MCP HTTP transport parity, isolated loopback."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import pytest
import uvicorn
from interaction_fixture_http import browser_fixture_server
from test_interaction_mcp_native import Handler

from core.client_auth import ClientAuthMiddleware, ClientAuthPolicy
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest
from core.interaction.cli import CliPlan, execute
from core.interaction.models import BrowserOpen
from core.interaction.native import native_engine
from core.interaction.plan import run_plan
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore
from tools.interaction.registry import register


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_native_read_plan_python_cli_and_authenticated_http(tmp_path: Path) -> None:
    Handler.effects = 0
    fixture = browser_fixture_server(Handler)
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{fixture.server_port}/"
    spec = CliPlan.model_validate_json(json.dumps({
        "surfaces": {"page": {"kind": "browser", "url": url}},
        "plan": {"steps": [{"kind": "read", "surface": "page",
                            "locator": {"role": "heading", "name": "SDK fixture"}, "output": "heading"}]},
    }))
    path = tmp_path / "plan.json"
    path.write_text(spec.model_dump_json(), encoding="utf-8")
    config = tmp_path / "clients.json"
    config.write_text(json.dumps({"clients": [
        {"client_id": "fixture", "role": "owner", "token_sha256": hashlib.sha256(b"A"*43).hexdigest()},
        {"client_id": "other", "role": "owner", "token_sha256": hashlib.sha256(b"B"*43).hexdigest()},
        {"client_id": "observer", "role": "observer", "token_sha256": hashlib.sha256(b"C"*43).hexdigest()},
    ]}), encoding="utf-8")

    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    task_store = WorkflowStore(tmp_path / "tasks.sqlite3")
    approvals: list[str] = []
    approval_entered = asyncio.Event()
    approval_release = asyncio.Event()

    async def deny(_: ActionRequest) -> bool:
        return False

    async def host_approve(owner: str, request: ActionRequest) -> bool:
        assert owner == "fixture" and request.verb == "click"
        approvals.append(request.request_id)
        approval_entered.set()
        await approval_release.wait()
        return True

    async def run() -> None:
        async with native_engine() as engine:
            direct_ref = await engine.open("fixture", BrowserOpen(url=url))
            direct = await run_plan(engine, "fixture", spec.plan, {"page": direct_ref}, approve=deny)
            await engine.close("fixture", direct_ref)
            assert direct.outcome == "verified"
            cli = await asyncio.to_thread(subprocess.run, [
                sys.executable, "-m", "core.interaction.cli", "run", str(path),
            ], capture_output=True, text=True, timeout=30)
            assert cli.returncode == 0, (cli.stdout, cli.stderr)
            assert json.loads(cli.stdout) == direct.model_dump(mode="json")

            server = ExtensionMCPServer(name="interaction-parity")
            register(server, lambda: engine, task_store=task_store, host_approve=host_approve)
            server.client_auth_required = True
            server.runtime_started = True
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            app = ClientAuthMiddleware(server.streamable_http_app(
                host="127.0.0.1", streamable_http_path="/mcp", json_response=True, stateless_http=True,
            ), ClientAuthPolicy.load(config))
            host = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
            task = asyncio.create_task(host.serve(sockets=[listener]))
            try:
                for _ in range(100):
                    if host.started:
                        break
                    if task.done():
                        await task
                        raise AssertionError("MCP listener exited")
                    await asyncio.sleep(.05)
                assert host.started
                async def rpc(method: str, params: dict[str, Any], token: str = "A") -> dict[str, Any]:
                    request = Request(f"http://127.0.0.1:{port}/mcp", headers={
                        "authorization": "Bearer " + token*43, "accept": "application/json, text/event-stream",
                        "mcp-protocol-version": "2025-11-25", "content-type": "application/json",
                    }, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode())

                    def send() -> dict[str, Any]:
                        with urlopen(request, timeout=20) as response:
                            assert response.status == 200
                            return dict(json.loads(response.read()))

                    return await asyncio.to_thread(send)

                async def call(name: str, args: dict[str, Any], token: str = "A") -> dict[str, Any]:
                    response = await rpc("tools/call", {"name": name, "arguments": args}, token)
                    return response["result"]["structuredContent"]

                opened = await call("interaction_open", {"request": {"url": url}})
                assert opened["ok"], opened
                refs = {"page": opened["surface"]}
                args = {"plan": spec.plan.model_dump(mode="json"), "surfaces": refs}
                actual = await call("interaction_run", args)
                assert actual["result"] == direct.model_dump(mode="json")
                assert not (await call("interaction_run", args, "B"))["ok"]
                denied = await rpc("tools/list", {}, "C")
                assert not any(t["name"].startswith("interaction_") for t in denied["result"]["tools"])
                snapshot = await call("interaction_observe", {"surface": refs["page"]})
                page = await call("interaction_query", {"surface": refs["page"],
                    "snapshot_id": snapshot["observation"]["snapshot_id"], "locator": {"role": "heading"}})
                assert page["page"]["total_matches"] == 1
                assert page["page"]["nodes"][0]["name"] == "SDK fixture"
                task_args = {"task_id": uuid.uuid4().hex, "surfaces": refs, "plan": {
                    "steps": [*spec.plan.model_dump(mode="json")["steps"], {
                        "kind": "act", "surface": "page", "locator": {"role": "button", "name": "Apply"},
                        "verb": "click", "expected": {"locator": {"identifier": "result"},
                        "property": "text", "equals": {"kind": "literal", "text": "Applied"}},
                    }], "deadline_sec": 90.0,
                }}
                paused = await call("interaction_task_run", {**task_args, "pause_after": 1})
                assert paused["ok"] and paused["state"] == "paused", paused
                wid = paused["workflow_id"]
                assert not approvals and Handler.effects == 0
                # Every RPC uses a new HTTP connection: client reconnect
                # reads the persisted status rather than repeating an effect.
                assert (await call("interaction_task_status", {"workflow_id": wid}))["state"] == "paused"
                assert not (await call("interaction_task_status", {"workflow_id": wid}, "B"))["ok"]
                # A detached submission must return before the independent
                # approval can finish. A fresh HTTP connection polls the same
                # durable task; duplicate admission never repeats the effect.
                retry = await call("interaction_task_start", task_args)
                assert retry["state"] == "paused" and not retry["active"]
                resume_args = {**task_args, "resume_version": paused["version"]}
                submitted = await call("interaction_task_start", resume_args)
                assert submitted["ok"] and submitted["workflow_id"] == wid, submitted
                assert submitted["accepted"] is True
                await asyncio.wait_for(approval_entered.wait(), 10)
                assert Handler.effects == 0
                duplicate = await call("interaction_task_start", resume_args)
                assert duplicate["workflow_id"] == wid and duplicate["active"] is True
                assert not (await call("interaction_task_start", task_args, "B"))["ok"]
                approval_release.set()
                async with asyncio.timeout(30):
                    while True:
                        final = await call("interaction_task_status", {"workflow_id": wid})
                        if not final["active"]:
                            break
                        await asyncio.sleep(.05)
                assert final["state"] == "completed" and final["workflow_id"] == wid, final
                assert len(approvals) == Handler.effects == 1
                assert (await call("interaction_task_run", task_args))["state"] == "completed"
                assert len(approvals) == Handler.effects == 1
                assert not task_store.active_admissions(wid)
                assert (await call("interaction_close", {"surface": refs["page"]}))["ok"]
            finally:
                approval_release.set()
                host.should_exit = True
                await asyncio.wait_for(task, 10)
                listener.close()

    try:
        asyncio.run(run())
        assert Handler.effects == 1
    finally:
        OPERATION_RECOVERY.configure(None, None)
        fixture.shutdown()
        fixture.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_cli_action_adapter_uses_existing_durable_admission(tmp_path: Path) -> None:
    Handler.effects = 0
    fixture = browser_fixture_server(Handler)
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflows.sqlite3")
    spec = CliPlan.model_validate_json(json.dumps({
        "surfaces": {"page": {"kind": "browser", "url": f"http://127.0.0.1:{fixture.server_port}/"}},
        "plan": {"steps": [{"kind": "act", "surface": "page", "locator": {"role": "button", "name": "Apply"},
                           "verb": "click", "expected": {"locator": {"identifier": "result"},
                           "property": "text", "equals": {"kind": "literal", "text": "Applied"}}}]},
    }))

    async def run() -> None:
        approvals = []
        async def approve(request: ActionRequest) -> bool:
            approvals.append(request.request_id)
            return True

        async with native_engine() as engine:
            result = await execute(engine, spec, approve=approve, store=store)
            assert result.outcome == "verified", result
            assert len(approvals) == 1 and Handler.effects == 1
            receipt = result.receipts[0]
            assert receipt.request_id == approvals[0]
            assert OPERATION_RECOVERY.interaction_status(receipt.surface.owner, receipt.request_id)["state"] == "succeeded"
            workflows = store.list(limit=10)["items"]
            assert len(workflows) == 1 and workflows[0]["state"] == "completed"

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        fixture.shutdown()
        fixture.server_close()
        thread.join(timeout=5)

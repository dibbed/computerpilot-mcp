"""Real application-independent UI and authenticated client acceptance.

All application surfaces are owned synthetic fixtures. No personal app, account,
physical input, or external provider is used.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn
from interaction_fixture_http import browser_fixture_server
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult
from test_interaction_desktop_acceptance_trials import Trial
from test_interaction_extended_trials import _compile, _steps

from core.client_auth import ClientAuthMiddleware, ClientAuthPolicy
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest
from core.interaction.cli import CliPlan, execute
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator, SurfaceRef
from core.interaction.native import native_engine
from core.interaction.plan import PlanSpec, run_plan
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore
from tools.browser.manager import MANAGER
from tools.desktop.interaction_adapter import DesktopBinding
from tools.interaction.registry import register

CASES = ("desktop-app-navigation", "desktop-app-local-edit", "cross_app-client-reconnect")


def compile_app(root: Path) -> Path:
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    exe = root / "generic.exe"
    source = Path(__file__).parent / "fixtures/interaction_generic_app.cs"
    subprocess.run([str(framework / "csc.exe"), "/nologo", "/target:winexe",
                    "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", f"/out:{exe}", str(source)],
                   check=True, capture_output=True, timeout=30)
    return exe


def launch(exe: Path, output: Path, layout: str) -> DesktopLaunch:
    title = "CP generic " + uuid.uuid4().hex
    return DesktopLaunch(executable=str(exe), argv=(title, str(output), layout), window_title=title)


def owned_binding(engine: InteractionEngine, ref: SurfaceRef) -> DesktopBinding:
    binding = engine._surfaces[ref.surface_id].binding
    assert isinstance(binding, DesktopBinding) and binding.owned is not None
    return binding


async def desktop_trial(case: str, root: Path, seed: str, repeat: int, evidence: dict[str, Any]) -> None:
    exe = compile_app(root)
    output, decoy_output = root / "effect.txt", root / "decoy.txt"
    layout = "changed" if repeat == 3 else "original"
    evidence.update(app_version="WinForms-generic-v1-" + layout, fixture_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
                    snapshot_bytes=0, receipts=[])
    async with native_engine() as engine:
        decoy = await engine.open("fixture", launch(exe, decoy_output, "original"))
        ref = await engine.open("fixture", launch(exe, output, layout))
        target, other = owned_binding(engine, ref), owned_binding(engine, decoy)
        assert target.window.handle != other.window.handle and target.window.pid != other.window.pid
        assert not output.exists() and not decoy_output.exists()
        trial = Trial(engine, ref, evidence)
        if case == "desktop-app-navigation":
            await trial.action("click", Locator(role="button", name="Open settings"), "name", "Settings visible",
                               expectation=Locator(role="text", name="Settings visible"))
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["settings"]
        else:
            editor = Locator(role="textbox", name="Generic editor")
            await trial.action("fill", editor, "value", seed, seed)
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["edit:" + seed]
            await trial.action("clear", editor, "value", "")
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["edit:" + seed, "edit:"]
        observed = await engine.observe("fixture", decoy)
        assert not observed.truncated and any(n.name == "Home visible" for n in observed.nodes)
        assert not decoy_output.exists()
        evidence["artifact_sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
        assert await engine.close("fixture", ref)
        assert await engine.close("fixture", decoy)
        assert target.owned is not None and target.owned.poll() is not None
        assert other.owned is not None and other.owned.poll() is not None


@asynccontextmanager
async def sdk_session(url: str, token: str) -> AsyncIterator[ClientSession]:
    async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False, timeout=60) as http:
        async with streamable_http_client(url, http_client=http) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=60) as session:
                await session.initialize()
                yield session


async def call(session: ClientSession, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await session.call_tool(name, args)
    assert isinstance(result, CallToolResult) and result.structured_content is not None, result
    return result.structured_content


def assert_effects(output: Path, events: list[str], seed: str) -> None:
    assert output.read_text(encoding="utf-8-sig").splitlines() == [seed]
    assert events == ["Applied[1]: " + seed]


async def local_parity(engine: InteractionEngine, root: Path, exe: Path, url: str, plan: PlanSpec,
                       seed: str, events: list[str]) -> None:
    async def approve(request: ActionRequest) -> bool:
        return request.verb in {"fill", "click"}

    direct_out = root / "direct.txt"
    refs = {"browser": await engine.open("direct", BrowserOpen(url=url)),
            "desktop": await engine.open("direct", launch(exe, direct_out, "original"))}
    binding = owned_binding(engine, refs["desktop"])
    direct = await run_plan(engine, "direct", plan, refs, approve=approve)
    assert direct.outcome == "verified" and len(direct.receipts) == 4, direct
    assert_effects(direct_out, events, seed)
    for ref in refs.values():
        assert await engine.close("direct", ref)
    assert binding.owned is not None and binding.owned.poll() is not None
    events.clear()

    cli_out = root / "cli.txt"
    spec = CliPlan(surfaces={"browser": BrowserOpen(url=url), "desktop": launch(exe, cli_out, "changed")}, plan=plan)
    cli = await execute(engine, spec, approve=approve, allow_desktop=True, store=WorkflowStore(root / "cli.sqlite3"))
    assert cli.outcome == "verified" and cli.completed_steps == direct.completed_steps and cli.reads == direct.reads
    assert [r.outcome for r in cli.receipts] == [r.outcome for r in direct.receipts]
    assert_effects(cli_out, events, seed)
    events.clear()


async def http_parity(engine: InteractionEngine, root: Path, exe: Path, url: str, plan: PlanSpec,
                      seed: str, events: list[str], evidence: dict[str, Any]) -> None:
    output = root / "effect.txt"
    tokens = {name: secrets.token_urlsafe(32) for name in ("fixture", "other")}
    policy = root / "clients.json"
    policy.write_text(json.dumps({"clients": [
        {"client_id": name, "role": "owner", "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
        for name, token in tokens.items()
    ]}), encoding="utf-8")
    store = WorkflowStore(root / "http.sqlite3")
    approvals: list[str] = []
    admitted: set[SurfaceRef] = set()

    async def host_desktop(owner: str, profile: str) -> DesktopLaunch | None:
        return launch(exe, output, "original") if owner == "fixture" and profile == "generic" else None

    async def host_approve(owner: str, request: ActionRequest) -> bool:
        if owner != "fixture" or request.target.surface not in admitted or request.verb not in {"fill", "click"}:
            return False
        approvals.append(request.request_id)
        return True

    server = ExtensionMCPServer(name="generic-client-acceptance")
    register(server, lambda: engine, task_store=store, host_approve=host_approve, host_desktop=host_desktop)
    server.client_auth_required = True
    server.runtime_started = True
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    app = ClientAuthMiddleware(server.streamable_http_app(
        host="127.0.0.1", streamable_http_path="/mcp", json_response=True, stateless_http=True,
    ), ClientAuthPolicy.load(policy))
    host = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    serving = asyncio.create_task(host.serve(sockets=[listener]))
    endpoint = f"http://127.0.0.1:{port}/mcp"
    try:
        for _ in range(100):
            if host.started:
                break
            if serving.done():
                await serving
                raise AssertionError("MCP listener exited")
            await asyncio.sleep(.05)
        assert host.started
        async with sdk_session(endpoint, tokens["fixture"]) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"interaction_open", "interaction_desktop_open", "interaction_task_run", "interaction_task_status"} <= names
            browser = await call(client, "interaction_open", {"request": {"url": url}})
            desktop = await call(client, "interaction_desktop_open", {"profile": "generic"})
            assert browser["ok"] and desktop["ok"]
            refs = {"browser": browser["surface"], "desktop": desktop["surface"]}
            admitted.update(SurfaceRef.model_validate(ref) for ref in refs.values())
            binding = owned_binding(engine, SurfaceRef.model_validate(refs["desktop"]))
            args = {"task_id": uuid.uuid4().hex, "surfaces": refs, "plan": plan.model_dump(mode="json")}
            paused = await call(client, "interaction_task_run", {**args, "pause_after": 1})
            assert paused["ok"] and paused["state"] == "paused", paused
            assert not approvals and not events and not output.exists()
        wid = paused["workflow_id"]
        async with sdk_session(endpoint, tokens["other"]) as client:
            denied = await call(client, "interaction_task_status", {"workflow_id": wid})
            assert not denied["ok"]
        async with sdk_session(endpoint, tokens["fixture"]) as client:
            assert (await call(client, "interaction_task_lookup", {"task_id": args["task_id"]}))["workflow_id"] == wid
            status = await call(client, "interaction_task_status", {"workflow_id": wid})
            assert status["state"] == "paused" and status["version"] == paused["version"]
            final = await call(client, "interaction_task_run", {**args, "resume_version": status["version"]})
            assert final["ok"] and final["state"] == "completed" and final["workflow_id"] == wid, final
            assert len(approvals) == len(set(approvals)) == 4
            assert_effects(output, events, seed)
        async with sdk_session(endpoint, tokens["fixture"]) as client:
            assert (await call(client, "interaction_task_status", {"workflow_id": wid}))["state"] == "completed"
            repeated = await call(client, "interaction_task_run", args)
            assert repeated["workflow_id"] == wid and repeated["state"] == "completed"
            assert len(approvals) == 4 and not store.active_admissions(wid)
            assert_effects(output, events, seed)
            for ref in refs.values():
                assert (await call(client, "interaction_close", {"surface": ref}))["ok"]
            assert binding.owned is not None and binding.owned.poll() is not None
        evidence.update(client="MCP SDK authenticated Streamable HTTP", direct_python=True, cli_adapter=True,
                        reconnect_verified=True, approval_count=len(approvals),
                        artifact_sha256=hashlib.sha256(output.read_bytes()).hexdigest())
    finally:
        host.should_exit = True
        await asyncio.wait_for(serving, 10)
        listener.close()


async def cross_trial(root: Path, seed: str, evidence: dict[str, Any]) -> None:
    exe = _compile(root)
    events: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            data = f"""<p data-testid="source">{seed}</p>
<label>Draft<input data-testid="draft"></label>
<button data-testid="apply" onclick="fetch('/apply',{{method:'POST',body:document.querySelector('[data-testid=draft]').value}})
.then(()=>document.querySelector('[data-testid=result]').textContent='Applied: '+
document.querySelector('[data-testid=draft]').value)">Apply</button>
<p data-testid="result">Waiting</p>""".encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            assert self.path == "/apply"
            size = int(self.headers["Content-Length"])
            assert 0 < size < 1024
            events.append(self.rfile.read(size).decode())
            self.send_response(204)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    fixture = browser_fixture_server(Handler)
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{fixture.server_port}/"
    try:
        async with native_engine() as engine:
            plan = PlanSpec(steps=_steps(seed), deadline_sec=55)
            await local_parity(engine, root, exe, url, plan, seed, events)
            await http_parity(engine, root, exe, url, plan, seed, events, evidence)
            assert (await MANAGER.stats())["active_sessions"] == 0
    finally:
        fixture.shutdown()
        fixture.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()
    evidence.update(app_version="WPF-layout-v1", fixture_sha256=hashlib.sha256(exe.read_bytes()).hexdigest())


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real isolated Windows GUI")
@pytest.mark.parametrize("repeat", range(1, 4))
@pytest.mark.parametrize("case", CASES)
def test_independent_generic_trial(case: str, repeat: int, tmp_path: Path) -> None:
    seed = f"fixture-{case}-{repeat}"
    evidence: dict[str, Any] = {"case": case, "repeat": repeat, "seed": seed, "verdict": "failed", "cleanup": False}
    started = time.monotonic()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    try:
        if case == "cross_app-client-reconnect":
            asyncio.run(cross_trial(tmp_path, seed, evidence))
        else:
            asyncio.run(desktop_trial(case, tmp_path, seed, repeat, evidence))
        evidence["cleanup"] = True
        assert time.monotonic() - started <= (120 if case == "cross_app-client-reconnect" else 60)
        evidence["verdict"] = "passed"
    finally:
        OPERATION_RECOVERY.configure(None, None)
        evidence["wall_seconds"] = time.monotonic() - started
        (tmp_path / "trial.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")

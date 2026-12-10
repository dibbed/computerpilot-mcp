"""Independent reset development trials for the frozen v0.12 acceptance cases.

The candidate is not a clean release SHA. These trials intentionally do not
mark the formal manifest as passed. Each trial owns its HTTP server, browser
context, recovery journal and independent event oracle.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import psutil
import pytest
from interaction_advanced_trials import CASES as ADVANCED_CASES
from interaction_advanced_trials import response, run_advanced
from interaction_fixture_http import browser_fixture_server

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation, Verb
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, Locator, Observation, SurfaceRef
from core.interaction.native import native_engine
from core.native_acceleration import native_backend_status
from core.recovery import OPERATION_RECOVERY
from tools.browser.manager import MANAGER

CASES = (
    "browser-read", "browser-fill", "browser-click", "browser-form", "browser-select",
    "browser-toggle", "browser-radio", "browser-scroll", "browser-hover", "browser-spa",
    "security-wrong-owner", "security-stale", "security-ambiguous", "security-redaction",
    "security-cancel-pre", "security-unknown-effect",
    *ADVANCED_CASES,
)

PAGE = b"""<!doctype html><title>CP acceptance fixture</title>
<script>let n=0;async function emit(e,v=''){await fetch('/'+e,{method:'POST',body:v});}
async function hit(){await emit('click');document.querySelector('[data-testid=result]').textContent=String(++n);}
async function replace(){await emit('spa');document.querySelector('[data-testid=result]').textContent=String(++n);
const el=document.querySelector('[data-testid=spa]');el.replaceWith(el.cloneNode(true));}</script>
<p data-testid="source">fixture exact paragraph</p>
<label>Draft<input data-testid="draft" oninput="emit('fill',this.value)" value="seed-private"></label>
<input aria-label="Secret" type="password" value="password-private">
<div hidden>hidden-private</div>
<button data-testid="click" onclick="hit()">Apply</button>
<button data-testid="form" onclick="emit('form',document.querySelector('[data-testid=draft]').value).then(()=>
document.querySelector('[data-testid=result]').textContent='Saved: '+document.querySelector('[data-testid=draft]').value)">Save</button>
<button data-testid="spa" onclick="replace()">Replace</button>
<button data-testid="hover" onmouseenter="emit('hover').then(()=>
 document.querySelector('[data-testid=result]').textContent='Revealed')">Hover</button>
<button onclick="emit('wrong')">Ambiguous</button><button onclick="emit('wrong')">Ambiguous</button>
<label>Option<select data-testid="select" onchange="emit('select',this.value)">
<option value="a">A</option><option value="b">B</option></select></label>
<label>Choice<input type="checkbox" data-testid="check" onchange="emit('check',String(this.checked))"></label>
<label>First<input type="radio" name="r" checked></label>
<label>Second<input type="radio" name="r" data-testid="radio" onchange="emit('radio',String(this.checked))"></label>
<p data-testid="result">Waiting</p><div style="height:3000px"></div><button data-testid="scroll">Far</button>
<script>const o=new IntersectionObserver(es=>{if(es[0].isIntersecting){emit('scroll');o.disconnect();}});
o.observe(document.querySelector('[data-testid=scroll]'));</script>
"""


class Trial:
    def __init__(self, engine: InteractionEngine, ref: SurfaceRef, events: list[tuple[str, str]], seed: str) -> None:
        self.engine, self.ref, self.events, self.seed = engine, ref, events, seed
        self.bytes = 0
        self.receipts: list[ActionReceipt] = []
        self.owner = "fixture"

    async def observe(self) -> Observation:
        snap = await self.engine.observe(self.owner, self.ref)
        assert not snap.truncated
        self.bytes += len(snap.model_dump_json().encode())
        return snap

    async def request(
        self, verb: Verb, locator: Locator, prop: str, equals: str, value: str | None = None,
        *, expected_locator: Locator | None = None,
    ) -> ActionRequest:
        snap = await self.observe()
        target = await self.engine.find(self.owner, self.ref, snap.snapshot_id, locator)
        expected = expected_locator or (locator if prop != "text" else Locator(identifier="result"))
        return ActionRequest(
            request_id=uuid.uuid4().hex, target=target, verb=verb, value=value,
            expected=Expectation.model_validate({"locator": expected, "property": prop, "equals": equals}),
            timeout_sec=2.0 if equals == "Never" else 5.0,
        )

    async def act(
        self, verb: Verb, locator: Locator, prop: str, equals: str, value: str | None = None,
        *, expected_locator: Locator | None = None,
    ) -> None:
        req = await self.request(verb, locator, prop, equals, value, expected_locator=expected_locator)
        await self.engine.approve(self.owner, req)
        result = await self.engine.act(self.owner, req)
        assert result.outcome == "verified", result
        assert await self.engine.act(self.owner, req) == result
        self.receipts.append(result)

    async def oracle(self, expected: list[tuple[str, str]]) -> None:
        for _ in range(100):
            if len(self.events) >= len(expected):
                break
            await asyncio.sleep(.02)
        # Allow late duplicate events to become visible, independent of receipt.
        await asyncio.sleep(.1)
        assert self.events == expected


async def browser_case(case: str, t: Trial) -> None:
    draft, click, spa = Locator(identifier="draft"), Locator(identifier="click"), Locator(identifier="spa")
    match case:
        case "browser-read":
            snap = await t.observe()
            node = await t.engine.read_observed(t.owner, t.ref, snap.snapshot_id, Locator(identifier="source"))
            assert node.text == "fixture exact paragraph"
            await t.oracle([])
        case "browser-fill":
            await t.act("fill", draft, "value", t.seed, t.seed)
            await t.oracle([("/fill", t.seed)])
        case "browser-click":
            await t.act("click", click, "text", "1")
            await t.oracle([("/click", "")])
        case "browser-form":
            await t.act("fill", draft, "value", t.seed, t.seed)
            await t.act("click", Locator(identifier="form"), "text", "Saved: "+t.seed)
            await t.oracle([("/fill", t.seed), ("/form", t.seed)])
        case "browser-select":
            await t.act("select", Locator(identifier="select"), "value", "b", "b")
            await t.oracle([("/select", "b")])
        case "browser-toggle":
            await t.act("toggle", Locator(identifier="check"), "checked", "true", "true")
            await t.oracle([("/check", "true")])
        case "browser-radio":
            await t.act("toggle", Locator(identifier="radio"), "checked", "true", "true")
            snap = await t.observe()
            assert [n.checked for n in snap.nodes if n.role == "radio"] == [False, True]
            await t.oracle([("/radio", "true")])
        case "browser-scroll":
            await t.act("scroll", Locator(identifier="scroll"), "in_viewport", "true")
            await t.oracle([("/scroll", "")])
        case "browser-hover":
            await t.act("hover", Locator(identifier="hover"), "text", "Revealed")
            await t.oracle([("/hover", "")])
        case "browser-spa":
            await t.act("click", spa, "text", "1")
            await t.act("click", spa, "text", "2")
            await t.oracle([("/spa", ""), ("/spa", "")])
        case _:
            raise AssertionError(case)


async def security_case(case: str, t: Trial) -> None:
    click = Locator(identifier="click")
    if case == "security-redaction":
        snap = await t.observe()
        data = snap.model_dump_json()
        assert all(secret not in data for secret in ("seed-private", "password-private", "hidden-private"))
    elif case == "security-ambiguous":
        snap = await t.observe()
        with pytest.raises(ToolError, match="ambiguous"):
            await t.engine.find(t.owner, t.ref, snap.snapshot_id, Locator(role="button", name="Ambiguous"))
    else:
        request = await t.request("click", click, "text", "Never" if case == "security-unknown-effect" else "1")
        if case == "security-wrong-owner":
            with pytest.raises(ToolError, match="owner"):
                await t.engine.approve("other", request)
            with pytest.raises(ToolError, match="owner"):
                await t.engine.act("other", request)
        elif case == "security-stale":
            await t.engine.approve(t.owner, request)
            await t.observe()
            with pytest.raises(ToolError, match="stale"):
                await t.engine.act(t.owner, request)
            # Structural-ID fallback must not silently accept a changed
            # accessible target after a fresh exact grant.
            select = await t.request("select", Locator(identifier="select"), "value", "b", "b")
            await t.engine.approve(t.owner, select)
            binding = t.engine._surfaces[t.ref.surface_id].binding
            from tools.browser.interaction_adapter import BrowserBinding

            assert isinstance(binding, BrowserBinding)
            await binding.page.evaluate("""() => {
                document.querySelector('[data-testid=select]').closest('label').firstChild.textContent = 'Changed';
            }""")
            rejected = await t.engine.act(t.owner, select)
            assert rejected.outcome == "not_dispatched", rejected
            t.receipts.append(rejected)
        elif case == "security-cancel-pre":
            # A real task cancelled while blocked on predispatch revalidation.
            from unittest.mock import patch

            from tools.browser.interaction_adapter import BrowserInteractionDriver

            original = BrowserInteractionDriver._revalidate
            entered = asyncio.Event()
            async def block(*args: Any) -> Any:
                await original(*args)
                entered.set()
                await asyncio.Event().wait()
            await t.engine.approve(t.owner, request)
            with patch.object(BrowserInteractionDriver, "_revalidate", block):
                task = asyncio.create_task(t.engine.act(t.owner, request))
                await asyncio.wait_for(entered.wait(), 10)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            receipt = await t.engine.verify(t.owner, request)
            assert receipt.outcome == "not_dispatched"
            t.receipts.append(receipt)
        elif case == "security-unknown-effect":
            await t.engine.approve(t.owner, request)
            receipt = await t.engine.act(t.owner, request)
            assert receipt.outcome == "uncertain"
            assert await t.engine.act(t.owner, request) == receipt
            t.receipts.append(receipt)
            await t.oracle([("/click", "")])
            return
        else:
            raise AssertionError(case)
    await t.oracle([])


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
@pytest.mark.parametrize("repeat", range(1, 4))
@pytest.mark.parametrize("case", CASES)
def test_independent_trial(case: str, repeat: int, tmp_path: Path) -> None:
    if case == "browser-canvas" and os.name != "nt":
        pytest.skip("Windows OCR provider is required")
    events: list[tuple[str, str]] = []
    visits: list[str] = []
    seed = f"fixture-{case}-{repeat}"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            visits.append(self.path)
            payload, mime, disposition = response(case, self.path, seed) if case in ADVANCED_CASES else (PAGE, "text/html", None)
            self.send_response(200)
            self.send_header("Content-Type", mime)
            if disposition:
                self.send_header("Content-Disposition", disposition)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode()
            events.append((self.path, body))
            self.send_response(204)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = browser_fixture_server(Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    journal = tmp_path / "recovery.jsonl"
    OPERATION_RECOVERY.configure(journal, uuid.uuid4().hex)
    started = time.monotonic()
    process = psutil.Process()
    cpu_start = sum(process.cpu_times()[:2])
    stop_sample = threading.Event()
    sampled_rss: list[int] = []

    def sample() -> None:
        while not stop_sample.is_set():
            rss = 0
            for proc in [process, *process.children(recursive=True)]:
                try:
                    rss += proc.memory_info().rss
                except psutil.Error:
                    pass
            sampled_rss.append(rss)
            stop_sample.wait(.1)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    evidence: dict[str, Any] = {"case": case, "repeat": repeat, "seed": f"fixture-{case}-{repeat}",
                               "verdict": "failed", "cleanup": False}
    async def run() -> None:
        async with native_engine(allow_visual_pilot=case == "browser-canvas") as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            trial = Trial(engine, ref, events, evidence["seed"])
            from tools.browser.interaction_adapter import BrowserBinding

            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, BrowserBinding)
            evidence["chromium_version"] = binding.page.context.browser.version
            evidence["backend_requested"] = os.getenv("CP_TEST_NATIVE_BACKEND", "default")
            evidence["backend_selected"] = native_backend_status()["selected"]
            if case in ADVANCED_CASES:
                await run_advanced(case, trial, f"http://127.0.0.1:{server.server_port}/", visits, tmp_path)
            elif case.startswith("browser-"):
                await browser_case(case, trial)
            else:
                await security_case(case, trial)
            evidence["snapshot_bytes"] = trial.bytes
            evidence["receipts"] = [{"outcome": r.outcome, "evidence": r.evidence, "latency_ms": r.elapsed_ms} for r in trial.receipts]
            assert await engine.close("fixture", ref)
            assert (await MANAGER.stats())["active_sessions"] == 0
        evidence["cleanup"] = True
        evidence["verdict"] = "passed"

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        stop_sample.set()
        sampler.join(timeout=5)
        evidence["events"] = events
        evidence["visits"] = visits
        evidence["wall_seconds"] = time.monotonic() - started
        evidence["parent_cpu_seconds"] = sum(process.cpu_times()[:2]) - cpu_start
        evidence["sampled_peak_tree_rss"] = max(sampled_rss, default=0)
        evidence["rss_samples"] = len(sampled_rss)
        evidence["cleanup"] = bool(evidence["cleanup"] and not thread.is_alive() and not sampler.is_alive())
        assert not thread.is_alive() and not sampler.is_alive()
        (tmp_path / "trial.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")

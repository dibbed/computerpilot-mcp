"""Measure exact observation transport bytes over 30 independently verified native actions."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from interaction_local_model_fixture import local_model
from interaction_local_model_fixture import request as model_request

from core.interaction.actions import ActionRequest, Expectation
from core.interaction.delta import SnapshotDelta, apply_delta
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[int] = 0

    def do_GET(self) -> None:
        buttons = "".join(f'<button id="static-{i}">Fixture control {i}</button>' for i in range(120))
        page = ("""<button id="advance" onclick="fetch('/effect',{method:'POST'}).then(r=>r.text()).then(n=>
 document.querySelector('#count').textContent=n)">Advance</button><output id="count" role="status">0</output>""" + buttons).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        type(self).events += 1
        data = str(type(self).events).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_real_context_delta_30_pairs(tmp_path: Path) -> None:
    Handler.events = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "context-bench")

    tokenize = bool(os.getenv("CP_TEST_LOCAL_MODEL_SERVER"))
    full_payloads: list[str] = []
    delta_payloads: list[str] = []
    evidence: dict[str, Any] = {}

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            current = await engine.observe("fixture", ref)
            assert not current.truncated
            initial = len(current.model_dump_json().encode())
            if tokenize:
                full_payloads.append(current.model_dump_json())
                delta_payloads.append(current.model_dump_json())
            samples = []
            for i in range(1, 31):
                locator = Locator(role="button", name="Advance")
                target = await engine.find("fixture", ref, current.snapshot_id, locator)
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="click",
                    expected=Expectation(locator=Locator(role="status"), property="text", equals=str(i)), timeout_sec=5,
                )
                await engine.approve("fixture", request)
                receipt = await engine.act("fixture", request)
                assert receipt.outcome == "verified", receipt
                assert Handler.events == i
                start = time.perf_counter_ns()
                delta = await engine.observe_delta("fixture", ref, current.snapshot_id)
                captured_ns = time.perf_counter_ns() - start
                assert isinstance(delta, SnapshotDelta)
                start = time.perf_counter_ns()
                reconstructed = apply_delta(current, delta)
                apply_ns = time.perf_counter_ns() - start
                assert reconstructed == engine._surfaces[ref.surface_id].observation
                samples.append({
                    "index": i, "full_bytes": len(reconstructed.model_dump_json().encode()),
                    "delta_bytes": len(delta.model_dump_json().encode()),
                    "observe_delta_ns": captured_ns, "apply_delta_ns": apply_ns,
                })
                if tokenize:
                    full_payloads.append(reconstructed.model_dump_json())
                    delta_payloads.append(delta.model_dump_json())
                current = reconstructed
            full = initial + sum(s["full_bytes"] for s in samples)
            compact = initial + sum(s["delta_bytes"] for s in samples)
            evidence.update({
                "scenario": "one live Chromium fixture, 120 stable controls, 30 verified counter changes",
                "initial_bytes": initial, "full_bytes": full, "delta_bytes": compact,
                "byte_reduction": 1 - compact / full, "samples": samples,
                "limitations": "JSON bytes only; not token savings, formal acceptance resets, or end-to-end speedup",
            })
            assert 1 - compact / full >= 0.30
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    if tokenize:
        with local_model(tmp_path/"tokenizer") as (provider, info, key):
            def count(payload: str) -> int:
                response = model_request(provider.port, key, "/tokenize", {
                    "content": payload, "add_special": False, "with_pieces": False,
                }, timeout=10)
                tokens = response["tokens"]
                assert isinstance(tokens, list) and all(type(token) is int for token in tokens)
                return len(tokens)
            full_tokens = [count(payload) for payload in full_payloads]
            delta_tokens = [count(payload) for payload in delta_payloads]
            reduction = 1 - sum(delta_tokens)/sum(full_tokens)
            manifest_path = Path(__file__).resolve().parents[1] / "docs/development/interaction-v012-acceptance.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert reduction >= manifest["thresholds"]["context_reduction"]
            evidence.update(tokenizer=info, full_tokens=sum(full_tokens), delta_tokens=sum(delta_tokens),
                            token_reduction=reduction, token_samples=list(zip(full_tokens,delta_tokens,strict=True)),
                            limitations=("Actual pinned Qwen tokenizer on serialized synthetic observations; "
                                         "no chat template/model context overhead."))
        assert info["cleanup"]
    evidence["source_sha"] = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[1], text=True,
    ).strip()
    (tmp_path/"context-bench.json").write_text(json.dumps(evidence,indent=2),encoding="utf-8")

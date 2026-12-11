"""Paired real browser interaction benchmark on disposable loopback fixtures.

Measures legacy and unified paths within the same checkout; not a clean-commit
comparison. Reports raw samples, independent effect evidence and process-tree
RSS/CPU sampling. Does not report model tokens or infer native kernel speedups.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import statistics
import subprocess
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import psutil

ROOT = Path(__file__).resolve().parents[1]
PAGE = b"""<!doctype html><label>Name<input></label>
<button onclick="fetch('/effect',{method:'POST',body:document.querySelector('input').value}).then(
()=>document.querySelector('[data-testid=result]').textContent='Verified: '+document.querySelector('input').value)">Submit</button>
<p data-testid="result"></p>"""


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if self.path != "/effect" or not 0 <= length <= 128:
            self.send_error(400)
            return
        self.events.append(self.rfile.read(length))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass


class Resources:
    def __init__(self) -> None:
        self.process = psutil.Process()
        self.stop = threading.Event()
        self.peak_rss = 0
        self.cpu: dict[tuple[int, float], tuple[float, float]] = {}
        self.samples = 0
        self.thread = threading.Thread(target=self.sample, daemon=True)

    def sample(self) -> None:
        while not self.stop.is_set():
            rss = 0
            for process in [self.process, *self.process.children(recursive=True)]:
                try:
                    key = (process.pid, process.create_time())
                    cpu = process.cpu_times()
                    total = cpu.user + cpu.system
                    first, _ = self.cpu.get(key, (total, total))
                    self.cpu[key] = (first, total)
                    rss += process.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            self.peak_rss = max(self.peak_rss, rss)
            self.samples += 1
            self.stop.wait(.05)

    def __enter__(self) -> Resources:
        self.thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop.set()
        self.thread.join(timeout=3)
        if self.thread.is_alive():
            raise RuntimeError("Resource sampler did not stop")

    def report(self) -> dict[str, Any]:
        return {"peak_sampled_tree_rss_bytes": self.peak_rss,
                "sampled_tree_cpu_sec": sum(max(0, last-first) for first, last in self.cpu.values()),
                "resource_samples": self.samples}


async def legacy(url: str, value: str) -> dict[str, Any]:
    from tools.browser.manager import MANAGER
    from tools.browser.semantics import build_snapshot

    sid = "bench-" + uuid.uuid4().hex
    start = time.perf_counter()
    await MANAGER.open(sid, url, browser_name="chromium", headless=True, timeout_ms=20000, wait_until="domcontentloaded")
    try:
        async with MANAGER.session(sid):
            page = MANAGER.page(sid)
            snapshot = await build_snapshot(page, generation=0, page_id=sid, max_nodes=500, max_text_chars=64000)
            observed = time.perf_counter()
            await page.get_by_label("Name", exact=True).fill(value, timeout=5000)
            await page.get_by_role("button", name="Submit", exact=True).click(timeout=5000)
            await page.get_by_test_id("result").get_by_text("Verified: "+value, exact=True).wait_for(timeout=5000)
            acted = time.perf_counter()
        return {"open_observe_ms": (observed-start)*1000, "act_verify_ms": (acted-observed)*1000,
                "snapshot_bytes": len(json.dumps(snapshot, ensure_ascii=False).encode())}
    finally:
        await MANAGER.close(sid)


async def unified(engine: Any, url: str, value: str) -> dict[str, Any]:
    from core.interaction.actions import ActionRequest, Expectation
    from core.interaction.models import BrowserOpen, Locator

    start = time.perf_counter()
    ref = await engine.open("benchmark", BrowserOpen(url=url))
    try:
        snapshot = await engine.observe("benchmark", ref)
        observed = time.perf_counter()
        target = await engine.find("benchmark", ref, snapshot.snapshot_id, Locator(role="textbox", name="Name"))
        request = ActionRequest(
            request_id=uuid.uuid4().hex, target=target, verb="fill", value=value,
            expected=Expectation(locator=Locator(label="Name"), property="value", equals=value),
        )
        await engine.approve("benchmark", request)
        receipt = await engine.act("benchmark", request)
        assert receipt.outcome == "verified", receipt
        snapshot2 = await engine.observe("benchmark", ref)
        target = await engine.find("benchmark", ref, snapshot2.snapshot_id, Locator(role="button", name="Submit"))
        request = ActionRequest(
            request_id=uuid.uuid4().hex, target=target, verb="click",
            expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Verified: "+value),
        )
        await engine.approve("benchmark", request)
        receipt = await engine.act("benchmark", request)
        assert receipt.outcome == "verified", receipt
        acted = time.perf_counter()
        return {"open_observe_ms": (observed-start)*1000, "act_verify_ms": (acted-observed)*1000,
                "snapshot_bytes": len(snapshot.model_dump_json().encode())+len(snapshot2.model_dump_json().encode())}
    finally:
        await engine.close("benchmark", ref)


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result = {}
    for key in ("open_observe_ms", "act_verify_ms", "total_ms", "snapshot_bytes",
                "peak_sampled_tree_rss_bytes", "sampled_tree_cpu_sec"):
        numbers = sorted(row[key] for row in rows)
        result[key] = {"p50": statistics.median(numbers), "p95": numbers[math.ceil(.95*len(numbers))-1]}
    return result


async def run(root: Path, repetitions: int) -> dict[str, Any]:
    from core.interaction.native import native_engine
    from core.recovery import OPERATION_RECOVERY
    from tools.browser.manager import MANAGER

    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(root / "recovery.jsonl", uuid.uuid4().hex)
    rows: dict[str, list[dict[str, Any]]] = {"legacy": [], "unified": []}
    try:
        async with native_engine() as engine:
            url = f"http://127.0.0.1:{server.server_port}/"
            for index in range(repetitions+1):
                order = ("legacy", "unified") if index % 2 == 0 else ("unified", "legacy")
                for name in order:
                    value = "fixture-"+uuid.uuid4().hex
                    before = len(Handler.events)
                    start = time.perf_counter()
                    with Resources() as resources:
                        row = await (legacy(url, value) if name == "legacy" else unified(engine, url, value))
                    assert Handler.events[before:] == [value.encode()]
                    assert (await MANAGER.stats())["active_sessions"] == 0
                    rows[name].append({"pair": index, "warmup": index == 0, "effect_verified": True,
                                       "total_ms": (time.perf_counter()-start)*1000, **row, **resources.report()})
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    return {
        "scope": "same_checkout_legacy_vs_unified_browser_only",
        "repetitions": repetitions,
        "source_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "candidate_clean": False,
        "samples": rows, "summary": {name: summarize(group[1:]) for name, group in rows.items()},
        "limitations": ["First pair is warmup, shared browser pool may remain warm.",
                        "CPU/RSS are sampled; short-lived child processes can be missed.",
                        "Legacy path has less scope and recovery work; not equivalent security semantics.",
                        "No COM/FFI or model-token measurements."],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, choices=range(1, 101), default=30)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="cp-interaction-bench-") as raw:
        root = Path(raw)
        for key in list(os.environ):
            if key.startswith(("MCP_", "COMPUTERPILOT_")):
                del os.environ[key]
        os.environ.update(MCP_RUNTIME_STATE_DIR=str(root/"state"), MCP_RUNTIME_MEMORY_DIR=str(root/"memory"),
                          MCP_AUTHORITY_MODE="split", MCP_EXTENSIONS_ENABLED="0")
        report = asyncio.run(run(root, args.repetitions))
    report["script_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
    print(json.dumps(report["summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

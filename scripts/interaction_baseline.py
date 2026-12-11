"""Measure legacy direct BrowserManager and UIA operations on owned fixtures."""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import psutil

ROOT = Path(__file__).resolve().parents[1]


async def browser_trial(url: str) -> dict[str, Any]:
    from tools.browser.manager import MANAGER
    from tools.browser.semantics import build_snapshot

    sid = "baseline-" + uuid.uuid4().hex
    start = time.perf_counter()
    opened = False
    try:
        await MANAGER.open(sid, url, browser_name="chromium", headless=True, timeout_ms=20000, wait_until="domcontentloaded")
        opened = True
        async with MANAGER.session(sid):
            page = MANAGER.page(sid)
            snapshot = await build_snapshot(page, generation=0, page_id=sid, max_nodes=500, max_text_chars=64000)
            observed = time.perf_counter()
            await page.get_by_label("Name", exact=True).fill("baseline", timeout=5000)
            await page.get_by_role("button", name="Submit", exact=True).click(timeout=5000)
            assert await page.locator("#result").inner_text() == "Verified: baseline"
        return {
            "status": "pass",
            "open_observe_ms": round((observed - start) * 1000, 3),
            "act_verify_ms": round((time.perf_counter() - observed) * 1000, 3),
            "snapshot_bytes": len(json.dumps(snapshot, ensure_ascii=False).encode()),
        }
    finally:
        if opened:
            await MANAGER.close(sid)


def desktop_trial(directory: Path) -> dict[str, Any]:
    from tools.desktop.uia import UI_AUTOMATION, ElementLocator, WindowLocator

    if os.name != "nt":
        return {"status": "unavailable", "reason": "Windows interactive session required"}
    title = "CP baseline " + uuid.uuid4().hex
    output = directory / (title + ".txt")
    executable = directory / "fixture.exe"
    if not executable.exists():
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run(
            [
                str(compiler),
                "/nologo",
                "/target:winexe",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                f"/out:{executable}",
                str(ROOT / "tests/fixtures/interaction_winforms.cs"),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
    process = subprocess.Popen([str(executable), title, str(output)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    locator = WindowLocator(pid=process.pid, title=title)
    start = time.perf_counter()
    try:
        for _ in range(40):
            if process.poll() is not None:
                raise RuntimeError("Owned fixture exited before discovery")
            if UI_AUTOMATION.list_windows(locator, limit=1)["count"] == 1:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Owned fixture not available to UIA")
        tree = UI_AUTOMATION.find_elements(locator, ElementLocator(), limit=100)
        observed = time.perf_counter()
        UI_AUTOMATION.set_value(locator, ElementLocator(name="Fixture input"), "baseline")
        UI_AUTOMATION.invoke(locator, ElementLocator(name="Apply fixture", control_type="ButtonControl"))
        for _ in range(40):
            if output.exists() and output.read_text(encoding="utf-8-sig") == "baseline":
                break
            time.sleep(0.1)
        else:
            raise AssertionError("Independent WinForms event output was not observed")
        return {
            "status": "pass",
            "open_observe_ms": round((observed - start) * 1000, 3),
            "act_verify_ms": round((time.perf_counter() - observed) * 1000, 3),
            "snapshot_bytes": len(json.dumps(tree, ensure_ascii=False).encode()),
        }
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        if process.stderr:
            process.stderr.close()


async def run(root: Path, repetitions: int) -> dict[str, Any]:
    from scripts.product_demo import FixtureHandler
    from tools.browser.manager import MANAGER

    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    results: dict[str, list[dict[str, Any]]] = {"browser": [], "desktop": []}
    await MANAGER.start_lifespan()
    try:
        for _ in range(repetitions):
            try:
                results["browser"].append(await browser_trial(f"http://127.0.0.1:{server.server_port}/"))
            except Exception as exc:
                results["browser"].append({"status": "error", "reason": str(exc)[:1000]})
            try:
                results["desktop"].append(await asyncio.to_thread(desktop_trial, root))
            except Exception as exc:
                results["desktop"].append({"status": "error", "reason": str(exc)[:1000]})
    finally:
        await MANAGER.stop_lifespan()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    return {
        "source_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "python": sys.version.split()[0],
        "dependencies": {name: importlib.metadata.version(name) for name in ("mcp", "Pillow", "playwright", "uiautomation")},
        "harness_rss_bytes": psutil.Process().memory_info().rss,
        "runs": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, choices=range(1, 11), default=3)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="cp-interaction-baseline-") as raw:
        root = Path(raw)
        for key in list(os.environ):
            if key.startswith(("MCP_", "COMPUTERPILOT_")):
                del os.environ[key]
        os.environ.update(
            MCP_RUNTIME_STATE_DIR=str(root / "state"),
            MCP_RUNTIME_MEMORY_DIR=str(root / "memory"),
            MCP_AUTHORITY_MODE="split",
            MCP_EXTENSIONS_ENABLED="0",
        )
        report = asyncio.run(run(root, args.repetitions))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
    print(json.dumps(report))
    return int(any(r["status"] != "pass" for group in report["runs"].values() for r in group))


if __name__ == "__main__":
    raise SystemExit(main())

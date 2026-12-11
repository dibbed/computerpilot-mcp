"""Independent labeled corpus from real DOM and Windows UIA acquisitions."""
from __future__ import annotations

import asyncio
import html
import os
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.matching import exact_matches
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator, Observation
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY
from tools.browser.interaction_adapter import BrowserBinding

LABELS = ("ذخیره", "می‌روم", "ميروم", "Straße", "STRASSE", "a\u0301", "á", "حَرَکَت", "Save", "Save")
NATIVE = os.getenv("CP_RUN_NATIVE_INTERACTION") == "1"


def check_corpus(snapshot: Observation) -> None:
    assert not snapshot.truncated
    for g in range(10):
        for r, label in enumerate(LABELS):
            locator = Locator(role="button", identifier=f"row-{r}", ancestors=(f"group-{g}",), name=label)
            found = exact_matches(snapshot.nodes, locator)
            assert len(found) == 1, (g, r, found)
            assert found[0].enabled == (r != 9)
            assert found[0].ancestors == (f"group-{g}",)
            assert not exact_matches(snapshot.nodes, locator.model_copy(update={"name": label+"!"}))
    assert len(exact_matches(snapshot.nodes, Locator(role="button", identifier="row-0"))) == 10


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []

    def do_GET(self) -> None:
        content = ['<!doctype html><meta charset="utf-8"><p data-testid="result">Waiting</p>']
        for g in range(10):
            content.append(f'<section role="group" data-testid="group-{g}">')
            for r, label in enumerate(LABELS):
                disabled = "disabled" if r == 9 else ""
                content.append(
                    f'<button data-testid="row-{r}" {disabled} onclick="fetch(\'/effect\',{{method:\'POST\',body:\'{g}:{r}\'}})'
                    f'.then(()=>document.querySelector(\'p\').textContent=\'Done\')">{html.escape(label)}</button>'
                )
            content.append("</section>")
        content.append('<button hidden data-testid="private">hidden-private-fixture</button>')
        page = "".join(content).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        type(self).events.append(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(not NATIVE, reason="Requires real Chromium")
def test_real_browser_labeled_ancestor_corpus(tmp_path: Path) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            snap = await engine.observe("fixture", ref)
            check_corpus(snap)
            assert "hidden-private-fixture" not in snap.model_dump_json()
            with pytest.raises(ToolError, match="ambiguous"):
                await engine.find("fixture", ref, snap.snapshot_id, Locator(identifier="row-0"))
            target = await engine.find("fixture", ref, snap.snapshot_id,
                                       Locator(role="button", identifier="row-0", ancestors=("group-0",)))
            req = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="click",
                expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Done"),
            )
            await engine.approve("fixture", req)
            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, BrowserBinding)
            await binding.page.evaluate("""() => {
                const a=document.querySelector('[data-testid=group-0] [data-testid=row-0]');
                document.querySelector('[data-testid=group-1]').appendChild(a);
            }""")
            stale = await engine.act("fixture", req)
            assert stale.outcome == "not_dispatched" and not Handler.events, stale
            snap = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snap.snapshot_id,
                                       Locator(role="button", identifier="row-0", ancestors=("group-2",)))
            req = req.model_copy(update={"target": target, "request_id": uuid.uuid4().hex})
            await engine.approve("fixture", req)
            receipt = await engine.act("fixture", req)
            assert receipt.outcome == "verified", receipt
            assert Handler.events == [b"2:0"]
            small = await engine.observe("fixture", ref, max_nodes=10)
            assert small.truncated
            with pytest.raises(ToolError, match="truncated"):
                await engine.find("fixture", ref, small.snapshot_id, Locator(identifier="row-0"))

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(os.name != "nt" or not NATIVE, reason="Requires real WPF")
def test_real_desktop_labeled_ancestor_corpus(tmp_path: Path) -> None:
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    executable = tmp_path / "corpus.exe"
    source = Path(__file__).parent / "fixtures/interaction_wpf_corpus.cs"
    subprocess.run(
        [str(framework / "csc.exe"), "/nologo", "/codepage:65001", "/target:winexe", f"/r:{framework / 'System.Xaml.dll'}",
         *[f"/r:{framework / 'WPF' / dll}" for dll in ("WindowsBase.dll", "PresentationCore.dll", "PresentationFramework.dll")],
         f"/out:{executable}", str(source)], check=True, capture_output=True, timeout=30,
    )
    title = "CP corpus " + uuid.uuid4().hex
    output = tmp_path / "effects.txt"
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)),
                                                              window_title=title, timeout_sec=20))
            snap = await engine.observe("fixture", ref)
            check_corpus(snap)
            with pytest.raises(ToolError, match="ambiguous"):
                await engine.find("fixture", ref, snap.snapshot_id, Locator(identifier="row-0"))
            target = await engine.find("fixture", ref, snap.snapshot_id,
                                       Locator(role="button", identifier="row-0", ancestors=("group-2",)))
            req = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="click",
                expected=Expectation(locator=Locator(identifier="result"), property="text", equals="Done"), timeout_sec=15,
            )
            await engine.approve("fixture", req)
            result = await engine.act("fixture", req)
            assert result.outcome == "verified", result
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["2:0"]
            small = await engine.observe("fixture", ref, max_nodes=10)
            assert small.truncated
            with pytest.raises(ToolError, match="truncated"):
                await engine.find("fixture", ref, small.snapshot_id, Locator(identifier="row-0"))
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

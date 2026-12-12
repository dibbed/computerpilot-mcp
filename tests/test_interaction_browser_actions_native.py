"""Real browser capability coverage with independent event evidence."""

from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from core.interaction.actions import ActionRequest, Expectation, Verb
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY

PAGE = b"""<!doctype html>
<script>function emit(event){return fetch('/'+event,{method:'POST'});}</script>
<label for="draft">Draft</label><input id="draft" value="seed" oninput="emit('clear')">
<label for="choice">Choice</label><input id="choice" type="checkbox" onchange="emit('toggle-'+this.checked)">
<label for="select">Option</label><select id="select" onchange="emit('select')">
<option value="a">A</option><option value="b">B</option></select>
<button ondblclick="emit('double').then(()=>document.querySelector('[data-testid=double]').textContent='Done')">Double</button>
<p data-testid="double">Waiting</p>
<button oncontextmenu="event.preventDefault();emit('right').then(()=>
 document.querySelector('[data-testid=right]').textContent='Done')">Right</button>
<p data-testid="right">Waiting</p>
<button onmouseenter="emit('hover').then(()=>document.querySelector('[data-testid=hover]').textContent='Done')">Hover</button>
<p data-testid="hover">Waiting</p>
<label for="focus">Focus</label><input id="focus" onfocus="emit('focus')">
"""


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def do_POST(self) -> None:
        type(self).events.append(self.path)
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
def test_native_browser_capabilities(tmp_path: Path) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    journal = tmp_path / "recovery.jsonl"
    OPERATION_RECOVERY.configure(journal, "browser-capabilities")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))

            async def act(verb: Verb, locator: Locator, expected: Expectation, value: str | None = None, blocked: bool = False) -> None:
                snapshot = await engine.observe("fixture", ref)
                target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
                request = ActionRequest(
                    request_id=uuid.uuid4().hex,
                    target=target,
                    verb=verb,
                    expected=expected,
                    value=value,
                )
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == ("not_dispatched" if blocked else "verified"), result
                if blocked:
                    assert result.evidence == "interaction_unsupported"
                else:
                    assert OPERATION_RECOVERY.interaction_status("fixture", request.request_id)["state"] == "succeeded"

            draft = Locator(role="textbox", name="Draft")
            choice = Locator(role="checkbox", name="Choice")
            option = Locator(role="combobox", name="Option")
            focus = Locator(role="textbox", name="Focus")
            await act("click", draft, Expectation(locator=draft, property="value", equals="different"), blocked=True)
            await act("clear", draft, Expectation(locator=draft, property="value", equals=""))
            await act("toggle", choice, Expectation(locator=choice, property="checked", equals="true"), "true")
            await act("toggle", choice, Expectation(locator=choice, property="checked", equals="false"), "false")
            await act("select", option, Expectation(locator=option, property="value", equals="b"), "b")
            await act(
                "double_click",
                Locator(role="button", name="Double"),
                Expectation(locator=Locator(identifier="double"), property="text", equals="Done"),
            )
            await act(
                "right_click",
                Locator(role="button", name="Right"),
                Expectation(locator=Locator(identifier="right"), property="text", equals="Done"),
            )
            await act(
                "hover",
                Locator(role="button", name="Hover"),
                Expectation(locator=Locator(identifier="hover"), property="text", equals="Done"),
            )
            await act("focus", focus, Expectation(locator=focus, property="focused", equals="true"))
            for _ in range(50):
                if len(Handler.events) == 8:
                    break
                await asyncio.sleep(0.05)
            assert Handler.events == ["/clear", "/toggle-true", "/toggle-false", "/select", "/double", "/right", "/hover", "/focus"]

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
@pytest.mark.parametrize("change", ["replacement", "duplicate", "ancestry", "disabled", "password"])
def test_prepared_target_drift_never_dispatches(tmp_path: Path, change: str) -> None:
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "browser-identity")

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            locator = Locator(role="textbox", name="Draft")
            snapshot = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="fill", value="changed",
                expected=Expectation(locator=locator, property="value", equals="changed"),
            )
            await engine.approve("fixture", request)
            from tools.browser.interaction_adapter import BrowserBinding

            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, BrowserBinding)
            scripts = {
                "replacement": "el.replaceWith(el.cloneNode(true))",
                "duplicate": ("const twin=el.cloneNode(true); twin.removeAttribute('id'); "
                              "twin.setAttribute('aria-label','Draft'); el.parentElement.append(twin)"),
                "ancestry": "const box=document.createElement('div'); box.dataset.testid='new-parent'; el.replaceWith(box); box.append(el)",
                "disabled": "el.disabled=true",
                "password": "el.type='password'",
            }
            await binding.page.evaluate("() => {const el=document.querySelector('#draft'); " + scripts[change] + "}")
            if change == "duplicate":
                from tools.browser.interaction_adapter import _locator, _node_locator

                observed, = [node for node in snapshot.nodes if locator.matches(node)]
                assert await _locator(binding.page, _node_locator(observed)).count() == 2
            receipt = await engine.act("fixture", request)
            assert receipt.outcome == "not_dispatched" and not receipt.retry_allowed, receipt
            assert Handler.events == []
            assert await binding.page.locator("#draft").first.input_value() == "seed"

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
def test_fill_cannot_verify_a_replacement_element(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.browser.interaction_adapter import BrowserInteractionDriver, BrowserPrepared

    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "replacement-after-dispatch")
    original = BrowserInteractionDriver._perform

    async def perform(prepared: BrowserPrepared, request: ActionRequest, timeout_ms: int) -> None:
        await original(prepared, request, timeout_ms)
        # Exact same accessible identity and value, but not the approved DOM node.
        await prepared.handle.evaluate("(el) => {const twin=el.cloneNode(true); twin.value=el.value; el.replaceWith(twin)}")

    monkeypatch.setattr(BrowserInteractionDriver, "_perform", staticmethod(perform))

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            locator = Locator(role="textbox", name="Draft")
            snapshot = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="fill", value="changed", timeout_sec=3,
                expected=Expectation(locator=locator, property="value", equals="changed"),
            )
            await engine.approve("fixture", request)
            receipt = await engine.act("fixture", request)
            assert receipt.outcome == "uncertain" and not receipt.retry_allowed, receipt
            assert await engine.act("fixture", request) == receipt
            for _ in range(50):
                if Handler.events:
                    break
                await asyncio.sleep(.05)
            assert Handler.events == ["/clear"]

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
def test_read_timeout_before_dispatch_leaves_surface_reusable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typing import Any

    from tools.browser import interaction_adapter as adapter

    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", "precondition-timeout")
    original = adapter._matches_expected
    attempts = 0

    async def predicate(*args: Any, **kwargs: Any) -> bool:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError("synthetic private input")
        return await original(*args, **kwargs)

    monkeypatch.setattr(adapter, "_matches_expected", predicate)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            locator = Locator(role="textbox", name="Draft")
            for expected_outcome in ("not_dispatched", "verified"):
                snapshot = await engine.observe("fixture", ref)
                target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="fill", value="changed",
                    expected=Expectation(locator=locator, property="value", equals="changed"),
                )
                await engine.approve("fixture", request)
                receipt = await engine.act("fixture", request)
                assert receipt.outcome == expected_outcome, receipt
                assert await engine.act("fixture", request) == receipt
                if expected_outcome == "not_dispatched":
                    assert receipt.evidence == "interaction_precondition_failed"
                    assert not Handler.events
                    assert OPERATION_RECOVERY.interaction_status("fixture", request.request_id)["state"] == "failed"
            for _ in range(50):
                if Handler.events:
                    break
                await asyncio.sleep(.05)
            assert Handler.events == ["/clear"]

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

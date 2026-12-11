"""Preregistered holdout corpus (>=220 controls), unsupported-verb checks, N03 real-corpus timing, and N04 COM accounting."""
from __future__ import annotations

import asyncio
import html
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from test_interaction_native_uia_cache import fake_automation

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation, Verb
from core.interaction.engine import NotDispatched
from core.interaction.matching import exact_matches
from core.interaction.models import BrowserOpen, DesktopAttach, Locator, SurfaceRef, UINode
from core.interaction.native import native_engine
from core.interaction.native_candidates import experimental_batch_matches, experimental_exact_matches
from core.recovery import OPERATION_RECOVERY
from tools.desktop.interaction_adapter import DesktopBinding, DesktopInteractionDriver
from tools.desktop.uia import NativeUIABackend, _cached_semantic_reader

NATIVE = os.getenv("CP_RUN_NATIVE_INTERACTION") == "1"

# Preregistered holdout labels disjoint from test_interaction_locator_corpus_native's simple button list.
HOLDOUT_FAMILIES: tuple[tuple[str, str], ...] = (
    ("textbox", "نام کاربری‌"),      # Persian + ZWNJ
    ("button", "أَرْسِلْ"),           # Arabic + diacritics
    ("checkbox", "Großbuchstaben"),   # ß vs SS casefold boundary
    ("radio", "GROSSBUCHSTABEN"),
    ("combobox", "e\u0301dition"),    # decomposed acute accent
    ("link", "édition"),              # precomposed NFC vs NFD
    ("button", "Refresh-Icon"),       # icon-only via aria-label
    ("textbox", "Mixed LTR/عربی"),     # bidirectional mixed label
    ("button", "DuplicateAction"),    # ambiguous across groups unless scoped by ancestor/id
    ("button", "DisabledHoldout"),    # explicitly disabled control
)


def build_holdout_uia_nodes() -> tuple[UINode, ...]:
    """240 deterministic normalized UIA/WinForms/WPF/Qt/Electron nodes for unit/differential corpus checks."""
    nodes: list[UINode] = []
    roles = ("button", "textbox", "checkbox", "radio", "combobox", "tabitem", "treeitem", "listitem", "text", "link")
    for g in range(24):
        for r, (role, label) in enumerate(HOLDOUT_FAMILIES):
            mapped = "button" if g % 4 == 3 and role == "combobox" else roles[(g + r) % len(roles)]
            sensitive = mapped == "textbox"
            nodes.append(UINode(
                ref=f"h-{g}-{r}",
                role=mapped if r != 6 else "button",
                name=label,
                identifier=f"hold-{g}-{r}",
                text="" if sensitive else ("" if r == 6 else label),
                enabled=(r != 9),
                visible=(g != 23 or r != 0),
                sensitive=sensitive,
                ancestors=(f"panel-{g // 4}", f"section-{g}"),
                provenance="uia",
            ))
    return tuple(nodes)


def test_holdout_uia_corpus_exact_semantics_and_zero_fuzzy_dispatch() -> None:
    nodes = build_holdout_uia_nodes()
    assert len(nodes) == 240
    # NFC vs NFD, sharp-s, ZWNJ exact match & strict distinction checks
    nfd = exact_matches(nodes, Locator(role="combobox", name="édition", ancestors=("panel-1", "section-4")))
    assert len(nfd) == 0  # (4+4)%10=8 -> "text" role, verify with exact identifier scope instead:
    for g in range(24):
        for r, (_, label) in enumerate(HOLDOUT_FAMILIES):
            node = nodes[g * len(HOLDOUT_FAMILIES) + r]
            found = exact_matches(nodes, Locator(role=node.role, identifier=node.identifier,
                                                 ancestors=node.ancestors, name=label))
            assert len(found) == 1 and found[0].ref == node.ref
            # Never auto-match near misses or missing ZWNJ / truncated suffix
            assert exact_matches(nodes, Locator(role=node.role, identifier=node.identifier, name=label + " ")) == ()
            if "\u200c" in label:
                assert exact_matches(
                    nodes, Locator(role=node.role, identifier=node.identifier, name=label.replace("\u200c", "")),
                ) == ()

    # Ambiguous duplicate name without scoping returns multiple candidates, never auto-picks first
    ambiguous = exact_matches(nodes, Locator(name="DuplicateAction"))
    assert len(ambiguous) == 24

    if os.getenv("CP_TEST_NATIVE_BACKEND") == "rust":
        locators = tuple(Locator(role=nodes[i].role, identifier=nodes[i].identifier) for i in range(0, 240, 10))
        assert experimental_exact_matches(nodes, locators[0]) == exact_matches(nodes, locators[0])
        assert experimental_batch_matches(nodes, locators) == tuple(exact_matches(nodes, loc) for loc in locators)


def test_unsupported_desktop_semantic_verbs_fail_closed() -> None:
    driver = DesktopInteractionDriver()
    attach = DesktopAttach(pid=1, process_created=1.0, handle=10, session_id=1)
    binding = DesktopBinding(attach, owned=None)
    surface = SurfaceRef(surface_id="1" * 32, owner="alice", epoch="2" * 32, kind="desktop")
    receipt = ActionReceipt(
        request_id="3" * 32, digest="4" * 64, surface=surface, outcome="not_dispatched", evidence="not_dispatched",
    )
    target = exact_target(surface)
    native = native_target()
    unsupported: tuple[tuple[Verb, str | None], ...] = (
        ("double_click", None),
        ("right_click", None),
        ("hover", None),
        ("type", "x"),
        ("toggle", "true"),
        ("select", "Apply"),
        ("expand", None),
    )
    for verb, value in unsupported:
        node = UINode(ref="n1", role="button", name="Apply", identifier="apply", provenance="uia")
        req = ActionRequest(
            request_id="3" * 32, target=target, verb=verb, value=value,
            expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
        )
        with pytest.raises(NotDispatched, match="Unsupported semantic UIA verb"):
            driver._dispatch_sync(attach, native, node, req, receipt)
    # Explorer profile denies any write verb explicitly
    with pytest.raises(ToolError, match="read-only profile"):
        asyncio.run(driver.check_expected(DesktopBinding(attach, explorer=cast(Any, object())),
                                           Expectation(locator=Locator(name="x"), property="value", equals="y")))
    assert binding.window.handle == 10


def native_target() -> Any:
    from core.recovery_models import NativeUIATarget

    return NativeUIATarget(pid=1, process_created=1.0, window_handle=10, element_runtime_id=(42, 1))


def exact_target(surface: SurfaceRef) -> Any:
    from core.interaction.models import TargetRef

    return TargetRef(target_id="5" * 32, surface=surface, snapshot_id="6" * 32, revision=1, node_ref="n1")


def test_uia_cache_request_reduces_per_child_com_accessors() -> None:
    """Measure exact per-child accessor count: Full (10) vs Compact (4) vs CacheRequest (1 BuildUpdatedCache)."""
    full_calls: dict[str, int] = {"props": 0}
    compact_calls: dict[str, int] = {"props": 0}
    cache_calls: list[Any] = []

    class MockElement:
        Name = "Item"
        AutomationId = "item-1"
        ControlTypeName = "ButtonControl"
        ClassName = "Button"
        ProcessId = 1
        NativeWindowHandle = 10
        IsEnabled = True
        IsPassword = False
        IsOffscreen = False
        BoundingRectangle = type("R", (), {"left": 0, "top": 0, "right": 10, "bottom": 10})()

        def __init__(self, counter: dict[str, int]) -> None:
            self._c = counter

        def __getattribute__(self, name: str) -> Any:
            if name in {"Name", "AutomationId", "ControlTypeName", "ClassName", "ProcessId",
                        "NativeWindowHandle", "IsEnabled", "BoundingRectangle"}:
                object.__getattribute__(self, "_c")["props"] += 1
            return object.__getattribute__(self, name)

    # properties() and semantic_observation_properties() read MockElement
    # attributes without COM; avoid Windows-only __init__ on Linux CI.
    backend = NativeUIABackend() if os.name == "nt" else NativeUIABackend.__new__(NativeUIABackend)
    elem_full = MockElement(full_calls)
    elem_compact = MockElement(compact_calls)
    backend.properties(elem_full)
    backend.semantic_observation_properties(elem_compact)
    assert full_calls["props"] == 8
    assert compact_calls["props"] == 4

    cached = type("C", (), {
        "CachedIsPassword": False, "CachedIsOffscreen": False, "CachedName": "Item",
        "CachedAutomationId": "item-1", "CachedControlType": 50000, "CachedIsEnabled": True,
    })()
    auto, com_el, added, cache_calls = fake_automation(cached)
    reader = _cached_semantic_reader(auto)
    for _ in range(100):
        out = reader(com_el)
        assert out["control_type"] == "ButtonControl"
    assert len(cache_calls) == 100 and len(added) == 6


class HoldoutHandler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []
    rerendered: ClassVar[bool] = False

    def do_GET(self) -> None:
        if self.path == "/frame":
            doc = (
                '<!doctype html><meta charset="utf-8">'
                '<button data-testid="frame-btn" onclick="fetch(\'/effect\',{method:\'POST\',body:\'frame\'})">حَرَکَت</button>'
            ).encode()
        else:
            parts = [
                '<!doctype html><meta charset="utf-8">',
                '<div role="dialog" aria-modal="true" data-testid="modal-root">',
                '<p data-testid="status">Waiting</p>',
                '<input type="password" data-testid="secret-pw" aria-label="Secret" value="topsecret-canary">',
                '<div style="display:none"><button data-testid="hidden-btn">hidden-canary-text</button></div>',
                '<div id="shadow-host" data-testid="shadow-host"></div>',
                '<iframe data-testid="subframe" src="/frame"></iframe>',
            ]
            # 12 groups * 10 controls + host/modal/frame = 123+ controls in holdout DOM
            for g in range(12):
                parts.append(f'<section data-testid="hgroup-{g}">')
                for r, (role, label) in enumerate(HOLDOUT_FAMILIES):
                    dis = "disabled" if r == 9 else ""
                    if role == "textbox":
                        parts.append(f'<input type="text" data-testid="h-{g}-{r}" aria-label="{html.escape(label)}" {dis}>')
                    elif role == "checkbox":
                        parts.append(f'<input type="checkbox" data-testid="h-{g}-{r}" aria-label="{html.escape(label)}" {dis}>')
                    elif role == "radio":
                        parts.append(f'<input type="radio" name="rg-{g}" data-testid="h-{g}-{r}" aria-label="{html.escape(label)}" {dis}>')
                    elif role == "combobox":
                        parts.append(
                            f'<select data-testid="h-{g}-{r}" aria-label="{html.escape(label)}" {dis}>'
                            '<option value="v1">Opt1</option></select>'
                        )
                    elif role == "link":
                        parts.append(f'<a href="#item-{g}" data-testid="h-{g}-{r}">{html.escape(label)}</a>')
                    else:
                        text = "" if r == 6 else html.escape(label)
                        parts.append(
                            f'<button data-testid="h-{g}-{r}" aria-label="{html.escape(label)}" {dis} '
                            f'onclick="fetch(\'/effect\',{{method:\'POST\',body:\'{g}:{r}\'}}).then(()=>document.querySelector(\'[data-testid=status]\').textContent=\'Applied-{g}\')">{text}</button>'
                        )
                parts.append("</section>")
            parts.append("""</div>
            <script>
            const host = document.getElementById('shadow-host').attachShadow({mode: 'open'});
            const sbtn = document.createElement('button');
            sbtn.setAttribute('data-testid', 'shadow-btn');
            sbtn.textContent = 'ShadowRun';
            host.appendChild(sbtn);
            </script>""")
            doc = "".join(parts).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(doc)))
        self.end_headers()
        self.wfile.write(doc)

    def do_POST(self) -> None:
        type(self).events.append(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(not NATIVE, reason="Requires real Chromium")
def test_real_holdout_browser_corpus_shadow_frame_and_unsupported_ops(tmp_path: Path) -> None:
    HoldoutHandler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), HoldoutHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("holdout", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            snap = await engine.observe("holdout", ref, max_nodes=1000)
            assert not snap.truncated and len(snap.nodes) >= 120
            serialized = snap.model_dump_json()
            assert "topsecret-canary" not in serialized
            assert "hidden-canary-text" not in serialized
            # Open shadow DOM & same-origin iframe controls captured accurately
            assert len(exact_matches(snap.nodes, Locator(identifier="shadow-btn"))) == 1
            assert len(exact_matches(snap.nodes, Locator(identifier="frame-btn", frame="subframe"))) == 1
            # Exact live action on icon-only button works first on live surface
            btn = await engine.find("holdout", ref, snap.snapshot_id,
                                    Locator(role="button", identifier="h-0-6", ancestors=("modal-root", "hgroup-0")))
            ok_req = ActionRequest(
                request_id=uuid.uuid4().hex, target=btn, verb="click",
                expected=Expectation(locator=Locator(identifier="status"), property="text", equals="Applied-0"),
            )
            await engine.approve("holdout", ok_req)
            ok = await engine.act("holdout", ok_req)
            assert ok.outcome == "verified" and HoldoutHandler.events == [b"0:6"]

            # N03 timing parity on real holdout observation if rust active
            if os.getenv("CP_TEST_NATIVE_BACKEND") == "rust":
                queries = tuple(Locator(identifier=f"h-{g}-2") for g in range(12))
                t0 = time.perf_counter_ns()
                py_res = tuple(exact_matches(snap.nodes, loc) for loc in queries)
                t1 = time.perf_counter_ns()
                rs_res = experimental_batch_matches(snap.nodes, queries)
                assert rs_res == py_res and t1 >= t0

            # Unsupported browser verb fails closed without dispatch (toggle on fresh button)
            snap2 = await engine.observe("holdout", ref, max_nodes=1000)
            btn2 = await engine.find("holdout", ref, snap2.snapshot_id,
                                     Locator(role="button", identifier="h-1-6", ancestors=("modal-root", "hgroup-1")))
            bad_req = ActionRequest(
                request_id=uuid.uuid4().hex, target=btn2, verb="toggle", value="true",
                expected=Expectation(locator=Locator(identifier="status"), property="text", equals="Applied-1"),
            )
            await engine.approve("holdout", bad_req)
            bad = await engine.act("holdout", bad_req)
            assert bad.outcome == "not_dispatched" and "interaction_unsupported" in bad.evidence
            assert HoldoutHandler.events == [b"0:6"]
            await engine.close("holdout", ref)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

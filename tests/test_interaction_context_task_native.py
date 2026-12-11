"""P07/N07 repeated whole-task context bytes (>=30%), experimental reuse delta comparison & recipe/memory mutation tests."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.delta import SnapshotDelta, apply_delta, make_delta
from core.interaction.memory import UIMemory
from core.interaction.models import BrowserOpen, Locator, Observation
from core.interaction.native import native_engine
from core.interaction.native_candidates import experimental_make_delta
from core.interaction.recipe import Recipe, RecipeAction, RecipeExpectation, Slot
from core.interaction.recipe_catalog import RecipeCatalog
from core.interaction.recipe_runtime import reviewed_scopes, run_saved_recipe
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore


class ContextHandler(BaseHTTPRequestHandler):
    events: ClassVar[int] = 0

    def do_GET(self) -> None:
        buttons = "".join(f'<button data-testid="b-{i}">Static Control {i}</button>' for i in range(120))
        page = (
            b'<!doctype html><button data-testid="advance" '
            b'onclick="fetch(\'/effect\',{method:\'POST\'}).then(r=>r.text()).then(t=>document.querySelector(\'[data-testid=cnt]\').textContent=t)">Advance</button>'
            b'<p role="status" data-testid="cnt">0</p>' + buttons.encode()
        )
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
def test_full_repeated_task_context_bytes_reduction_and_rust_delta_parity(tmp_path: Path) -> None:
    """Measure complete model-bound message payload (system prompt + query + obs/delta + receipt) >=30% reduction."""
    ContextHandler.events = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), ContextHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    system_contract = {"role": "system", "content": "Unified ComputerPilot interaction loop. Safety receipts required."}

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("task-ctx", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            current = await engine.observe("task-ctx", ref)
            full_total_bytes = len(json.dumps([system_contract, current.model_dump(mode="json")]).encode())
            compact_total_bytes = full_total_bytes
            py_ns: list[int] = []
            cand_ns: list[int] = []

            for step in range(1, 21):
                target = await engine.find("task-ctx", ref, current.snapshot_id, Locator(identifier="advance"))
                req = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="click",
                    expected=Expectation(locator=Locator(identifier="cnt"), property="text", equals=str(step)),
                )
                await engine.approve("task-ctx", req)
                rec = await engine.act("task-ctx", req)
                assert rec.outcome == "verified"

                nxt = await engine.observe("task-ctx", ref)
                t0 = time.perf_counter_ns()
                delta = make_delta(current, nxt)
                py_ns.append(time.perf_counter_ns() - t0)
                assert isinstance(delta, SnapshotDelta)
                assert apply_delta(current, delta) == nxt

                if os.getenv("CP_TEST_NATIVE_BACKEND") == "rust":
                    t1 = time.perf_counter_ns()
                    cand = experimental_make_delta(current, nxt)
                    cand_ns.append(time.perf_counter_ns() - t1)
                    assert cand == delta

                step_meta = {"step": step, "receipt": rec.model_dump(mode="json"), "query": "advance"}
                full_msg = json.dumps({**step_meta, "observation": nxt.model_dump(mode="json")}).encode()
                compact_msg = json.dumps({**step_meta, "delta": delta.model_dump(mode="json")}).encode()
                full_total_bytes += len(full_msg)
                compact_total_bytes += len(compact_msg)
                current = nxt

            # Base snapshot mismatch triggers clean full refresh fallback in observe_delta
            wrong_base = await engine.observe_delta("task-ctx", ref, "f" * 32)
            assert isinstance(wrong_base, Observation)

            reduction = (full_total_bytes - compact_total_bytes) / full_total_bytes
            assert reduction >= 0.30, (full_total_bytes, compact_total_bytes, reduction)
            await engine.close("task-ctx", ref)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_memory_and_recipe_lru_secret_redaction_and_version_drift(tmp_path: Path) -> None:
    from core.interaction.models import SurfaceRef, UINode

    surface = SurfaceRef(surface_id="a" * 32, owner="alice", epoch="b" * 32, kind="browser")
    nodes = tuple(
        UINode(ref=f"n{i}", role="button", identifier=f"btn-{i}", name=f"SecretCanary-{i}", text="secret-text", provenance="dom")
        for i in range(4)
    )
    obs = Observation(surface=surface, snapshot_id="c" * 32, revision=1, nodes=nodes, truncated=False)
    mem = UIMemory("alice", enabled=True, root=tmp_path / "mem")
    for i in range(4):
        mem.remember(obs, f"n{i}", app_version="v1.0")
    raw = mem.path.read_text(encoding="utf-8")
    assert "SecretCanary" not in raw and "secret-text" not in raw
    # Changed app version fails safely (no wrong suggestion)
    assert mem.suggest(obs, app_version="v2.0") == ()
    # Tampered fingerprint stops matching; unexpected extra field fails closed
    data = json.loads(raw)
    data["hints"][0]["fingerprint"] = hashlib.sha256(b"tampered").hexdigest()
    mem.path.write_text(json.dumps(data), encoding="utf-8")
    reloaded = UIMemory("alice", enabled=True, root=tmp_path / "mem")
    assert len(reloaded.suggest(obs, app_version="v1.0")) == 3
    data["hints"][0]["unexpected"] = 1
    mem.path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ToolError, match="invalid"):
        reloaded.suggest(obs, app_version="v1.0")


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_recipe_layout_drift_ab_variant_and_partial_cancellation(tmp_path: Path) -> None:
    ContextHandler.events = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), ContextHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "wf.sqlite3")
    catalog = RecipeCatalog("alice", root=tmp_path / "recipes", enabled=True)
    loc = Locator(role="button", identifier="advance")
    expected_loc = Locator(role="status", identifier="cnt")
    recipe = Recipe(recipe_id="step-2", version=1, slots=("expected_count",), steps=(
        RecipeAction(
            surface="page", locator=loc, verb="click",
            expected=RecipeExpectation(locator=expected_loc, property="text", equals=Slot(name="expected_count")),
        ),
    ))

    async def run() -> None:
        url = f"http://127.0.0.1:{server.server_port}/"
        async with native_engine() as engine:
            ref = await engine.open("alice", BrowserOpen(url=url))
            scopes = await reviewed_scopes(engine, "alice", {"page": ref}, {"page": "v1"})
            catalog.publish(recipe, scopes, consent=True)

            async def deny(_: ActionRequest) -> bool:
                return False

            # Denying approval at step execution aborts cleanly without effect
            denied = await run_saved_recipe(catalog, store, engine, "step-2", 1, {"expected_count": "1"},
                                            {"page": ref}, {"page": "v1"}, approve=deny)
            assert denied.result.outcome == "blocked" and ContextHandler.events == 0

            # Version drift raises fail-closed; DOM layout mutation (A/B variant removes target) blocks cleanly before dispatch
            with pytest.raises(ToolError, match="changed"):
                await run_saved_recipe(catalog, store, engine, "step-2", 1, {"expected_count": "1"},
                                       {"page": ref}, {"page": "v2"}, approve=deny)
            binding: Any = engine._surfaces[ref.surface_id].binding
            await binding.page.evaluate("() => document.querySelector('[data-testid=advance]').remove()")

            async def approve_all(_: ActionRequest) -> bool:
                return True

            drifted = await run_saved_recipe(catalog, store, engine, "step-2", 1, {"expected_count": "1"},
                                             {"page": ref}, {"page": "v1"}, approve=approve_all)
            assert drifted.result.outcome == "blocked" and ContextHandler.events == 0
            await engine.close("alice", ref)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

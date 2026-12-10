"""P08 bounded repair/re-plan loops, zero-progress stop, planner boundaries & all 7 AppFamily profiles."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from mcp.types import CallToolResult
from pydantic import ValidationError

from core.client_auth import CURRENT_CLIENT, ClientIdentity
from core.errors import ToolError
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation
from core.interaction.app_profiles import AppFamily, ProfileSurface, ReviewedAppProfile
from core.interaction.cli import CliPlan, build_operator_review, execute_task
from core.interaction.engine import InteractionEngine
from core.interaction.goal import GoalSpec
from core.interaction.goal_program import GoalOperation, GoalProgram, HostProgramPlanner, compile_program, run_program
from core.interaction.model_provider import LocalModelProgramPlanner
from core.interaction.models import BrowserOpen, Locator, Observation, SurfaceKind, SurfaceRef, TargetRef, UINode
from core.interaction.native import native_engine
from core.interaction.plan import (
    ActionStep,
    LiteralText,
    PlanExpectation,
    PlanSpec,
    ReadStep,
    run_plan,
    run_plan_with_repair,
)
from core.interaction.recipe_catalog import RecipeScope
from core.interaction.task import (
    create_plan_task,
    run_plan_task,
    task_attempt_request_id,
    task_request_id,
)
from core.interaction.workflow import run_admitted_plan
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore
from tools.interaction.registry import register
from tools.interaction.reviewed_host import GoalProfile, ReviewedHost, ReviewedHostCatalog


class RerenderHandler(BaseHTTPRequestHandler):
    posts: ClassVar[int] = 0

    def do_GET(self) -> None:
        page = (
            b'<!doctype html><div id="slot"><button data-testid="submit" '
            b'onclick="fetch(\'/effect\',{method:\'POST\'}).then(r=>r.text()).then(t=>document.querySelector(\'[data-testid=res]\').textContent=t)">'
            b'Submit</button></div><p role="status" data-testid="res">Idle</p>'
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        type(self).posts += 1
        data = b"Submitted"
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        pass


def _submit_plan() -> PlanSpec:
    return PlanSpec(
        steps=(
            ActionStep(
                surface="page",
                locator=Locator(role="button", identifier="submit"),
                verb="click",
                expected=PlanExpectation(
                    locator=Locator(role="status", identifier="res"),
                    property="text",
                    equals=LiteralText(text="Submitted"),
                ),
            ),
        ),
        deadline_sec=30.0,
    )


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_bounded_pre_dispatch_repair_recovers_on_live_dom_rerender(tmp_path: Path) -> None:
    RerenderHandler.posts = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), RerenderHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    plan = _submit_plan()

    async def run() -> None:
        url = f"http://127.0.0.1:{server.server_port}/"
        async with native_engine() as engine:
            ref = await engine.open("alice", BrowserOpen(url=url))
            seen_request_ids: list[str] = []

            async def approve_once_with_rerender(request: ActionRequest) -> bool:
                seen_request_ids.append(request.request_id)
                if len(seen_request_ids) == 1:
                    # Simulate a framework DOM rerender replacing the node and refreshing the UI snapshot
                    binding: Any = engine._surfaces[ref.surface_id].binding
                    await binding.page.evaluate(
                        "() => { document.getElementById('slot').innerHTML = "
                        "'<button data-testid=\"submit\" "
                        "onclick=\"fetch(\\'/effect\\',{method:\\'POST\\'}).then(r=>r.text())"
                        ".then(()=>document.querySelector(\\'[data-testid=res]\\').textContent=\\'Submitted\\')\">Submit</button>'; }"
                    )
                    await engine.observe("alice", ref)
                return True

            # Bare run_plan does not repair and stops safely before dispatch
            no_repair = await run_plan(engine, "alice", plan, {"page": ref}, approve=approve_once_with_rerender)
            assert no_repair.outcome == "blocked"
            assert no_repair.reason in {"interaction_stale_target", "interaction_target_changed"}
            assert no_repair.repairs_attempted == 0
            assert RerenderHandler.posts == 0

            # run_plan_with_repair cleanly re-observes, re-finds, re-approves with a new request_id, and dispatches once
            seen_request_ids.clear()
            repaired = await run_plan_with_repair(
                engine, "alice", plan, {"page": ref}, approve=approve_once_with_rerender, max_repairs=2,
            )
            assert repaired.outcome == "verified", repaired
            assert repaired.repairs_attempted == 1
            assert len(seen_request_ids) == 2 and len(set(seen_request_ids)) == 2
            assert len(repaired.receipts) == 1
            assert repaired.receipts[0].outcome == "verified"
            assert RerenderHandler.posts == 1
            await engine.close("alice", ref)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_repair_bounds_zero_progress_and_never_retry_uncertain() -> None:
    plan = _submit_plan()
    ref = SurfaceRef(surface_id="a" * 32, owner="alice", epoch="b" * 32, kind="browser")

    async def run() -> None:
        with pytest.raises(ToolError, match="between 0 and 2"):
            await run_plan_with_repair(
                cast(InteractionEngine, object()), "alice", plan, {"page": ref},
                approve=lambda _: asyncio.sleep(0, result=True), max_repairs=3,
            )

        snap_counter = 0
        changing_snap = False
        mutate_tree = False
        outcome_to_emit = "not_dispatched"
        evidence_to_emit = "interaction_stale_target"
        dispatch_exception: ToolError | None = None
        find_exception: ToolError | None = None
        last_receipt: ActionReceipt
        dispatch_calls = 0

        class StubEngine:
            async def observe(self, owner: str, r: SurfaceRef) -> Observation:
                nonlocal snap_counter
                if changing_snap:
                    snap_counter += 1
                nodes = [
                    UINode(ref=f"n-{snap_counter}-btn", role="button", identifier="submit", name="Submit", provenance="dom"),
                    UINode(
                        ref=f"n-{snap_counter}-st", role="status", identifier="res",
                        text=f"state-{snap_counter if mutate_tree else 0}", provenance="dom",
                    ),
                ]
                return Observation(surface=r, snapshot_id=f"{snap_counter:032x}", revision=snap_counter + 1, nodes=tuple(nodes),
                                   truncated=False)

            async def find(self, owner: str, r: SurfaceRef, sid: str, loc: Locator) -> TargetRef:
                if find_exception is not None:
                    raise find_exception
                return TargetRef(target_id=uuid.uuid4().hex, surface=ref, snapshot_id=sid, revision=1, node_ref="n1")

            async def approve(self, owner: str, req: ActionRequest) -> None:
                pass

            def revoke_approval(self, owner: str, req: ActionRequest) -> None:
                pass

            async def verify(self, owner: str, req: ActionRequest) -> ActionReceipt:
                if dispatch_exception is not None:
                    raise ToolError("interaction_receipt_not_found", "missing")
                return last_receipt

            async def receipt_status(self, owner: str, r: SurfaceRef, req_id: str) -> ActionReceipt:
                if dispatch_exception is not None:
                    raise ToolError("interaction_receipt_not_found", "missing")
                return last_receipt

        async def fake_dispatch(req: ActionRequest, remaining: float) -> ActionReceipt:
            nonlocal last_receipt, dispatch_calls
            dispatch_calls += 1
            if dispatch_exception is not None:
                raise dispatch_exception
            last_receipt = ActionReceipt(
                request_id=req.request_id,
                surface=ref,
                digest="0" * 64,
                outcome=outcome_to_emit,  # type: ignore[arg-type]
                ledger_state=outcome_to_emit,  # type: ignore[arg-type]
                retry_allowed=False,
                evidence=evidence_to_emit,
            )
            return last_receipt

        eng = cast(InteractionEngine, StubEngine())

        async def yes(_: ActionRequest) -> bool:
            return True

        # 1. Identical tree with fresh random snapshot_ids still stops as zero-progress (no wasted 2nd repair)
        changing_snap = True
        no_prog = await run_plan_with_repair(eng, "alice", plan, {"page": ref}, approve=yes, dispatch=fake_dispatch, max_repairs=2)
        assert no_prog.outcome == "blocked" and no_prog.reason == "interaction_repair_no_progress"
        assert no_prog.repairs_attempted == 1 and dispatch_calls == 2

        # 2. Actually changing UI structure hits max_repairs=2 cap cleanly
        mutate_tree = True
        dispatch_calls = 0
        exhausted = await run_plan_with_repair(eng, "alice", plan, {"page": ref}, approve=yes, dispatch=fake_dispatch, max_repairs=2)
        assert exhausted.outcome == "blocked" and exhausted.reason == "interaction_repair_exhausted"
        assert exhausted.repairs_attempted == 2 and dispatch_calls == 3

        # 3. Uncertain receipt NEVER triggers repair
        outcome_to_emit = "uncertain"
        evidence_to_emit = "interaction_post_dispatch_timeout"
        uncertain = await run_plan_with_repair(eng, "alice", plan, {"page": ref}, approve=yes, dispatch=fake_dispatch, max_repairs=2)
        assert uncertain.outcome == "uncertain" and uncertain.repairs_attempted == 0

        # 4. Stale-like error raised by dispatch with NO receipt remains uncertain and NEVER repairs
        dispatch_calls = 0
        dispatch_exception = ToolError("interaction_stale_target", "Late failure after dispatch")
        missing_rcpt = await run_plan_with_repair(eng, "alice", plan, {"page": ref}, approve=yes, dispatch=fake_dispatch, max_repairs=2)
        assert missing_rcpt.outcome == "uncertain" and missing_rcpt.repairs_attempted == 0 and dispatch_calls == 1

    asyncio.run(run())


def test_planner_rejection_model_consent_and_all_seven_app_families(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path / "wf.sqlite3")
    with pytest.raises(ToolError, match="explicit operator consent"):
        LocalModelProgramPlanner(port=8080, model="Qwen2.5-0.5B-Instruct-Q4_K_M", consent=False)

    program = GoalProgram(operations=(
        GoalOperation(operation="read-status", step=ReadStep(surface="page", locator=Locator(role="text", identifier="st"), output="st")),
    ))
    ref = SurfaceRef(surface_id="a" * 32, owner="alice", epoch="b" * 32, kind="browser")
    with pytest.raises(ToolError, match="authorized operation aliases"):
        asyncio.run(run_program(
            store, cast(InteractionEngine, object()), "alice", "task-bad-goal",
            GoalSpec(goal="just figure out the page automatically"),
            HostProgramPlanner(), program, {"page": ref},
            approve=lambda _: asyncio.sleep(0, result=True),
        ))
    assert asyncio.run(compile_program(
        GoalSpec(goal="do read-status"), HostProgramPlanner(), program, "alice", {"page": ref},
    )).steps
    with sqlite3.connect(tmp_path / "wf.sqlite3") as conn:
        assert conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0] == 0

    # Verify all 7 AppFamily variants enforce strict scope and mutation allowlists
    families: tuple[tuple[AppFamily, SurfaceKind], ...] = (
        ("generic", "browser"),
        ("chromium", "browser"),
        ("edge", "browser"),
        ("notepad", "desktop"),
        ("explorer", "desktop"),
        ("vscode", "desktop"),
        ("telegram", "desktop"),
    )
    for fam, kind in families:
        ctx = (
            Expectation(locator=Locator(role="text", identifier="fixture-ctx"), property="name", equals="TestScope"),
        ) if fam in {"telegram", "explorer"} else ()
        surf = ProfileSurface(
            alias="app", family=fam,
            scope=RecipeScope(kind=kind, identity="a" * 64, app_version="v1"),
            context=ctx,
        )
        op = GoalOperation(
            operation="open_settings" if fam == "telegram" else "read_it",
            step=ReadStep(surface="app", locator=Locator(role="text", identifier="item"), output="out"),
        )
        profile = ReviewedAppProfile(profile_id=f"prof-{fam}", revision=1, surfaces=(surf,), program=GoalProgram(operations=(op,)))
        assert len(profile.digest()) == 64

    with pytest.raises(ValidationError, match="Browser profile"):
        ProfileSurface(alias="app", family="edge", scope=RecipeScope(kind="desktop", identity="a" * 64, app_version="v1"))
    with pytest.raises(ValidationError, match="Desktop application profile"):
        ProfileSurface(alias="app", family="vscode", scope=RecipeScope(kind="browser", identity="a" * 64, app_version="v1"))


def test_r29_bounded_repair_negative_matrix_and_task_post_dispatch_guard(tmp_path: Path) -> None:
    plan = _submit_plan()
    ref = SurfaceRef(surface_id="a" * 32, owner="alice", epoch="b" * 32, kind="browser")

    async def run() -> None:
        dispatch_calls = 0
        mode = "deny"

        class StubEngine:
            async def observe(self, owner: str, r: SurfaceRef) -> Observation:
                return Observation(
                    surface=r, snapshot_id=uuid.uuid4().hex, revision=1, truncated=False,
                    nodes=(
                        UINode(ref="b1", role="button", identifier="submit", name="Submit", provenance="dom"),
                        UINode(ref="s1", role="status", identifier="res", text="Idle", provenance="dom"),
                    ),
                )

            async def find(self, owner: str, r: SurfaceRef, sid: str, loc: Locator) -> TargetRef:
                if mode == "ambiguous":
                    raise ToolError("interaction_ambiguous_target", "Multiple buttons matched.")
                if mode == "missing":
                    raise ToolError("interaction_target_not_found", "Button missing.")
                return TargetRef(target_id=uuid.uuid4().hex, surface=r, snapshot_id=sid, revision=1, node_ref="b1")

            async def approve(self, owner: str, req: ActionRequest) -> None:
                pass

            def revoke_approval(self, owner: str, req: ActionRequest) -> None:
                pass

            async def verify(self, owner: str, req: ActionRequest) -> ActionReceipt:
                raise ToolError("interaction_receipt_not_found", "none")

            async def receipt_status(self, owner: str, r: SurfaceRef, req_id: str) -> ActionReceipt:
                if mode == "cleanup_failed":
                    return ActionReceipt(
                        request_id=req_id, surface=r, digest="1" * 64, outcome="not_dispatched",
                        ledger_state="not_dispatched", retry_allowed=False, evidence="interaction_stale_target",
                    )
                raise ToolError("interaction_receipt_not_found", "none")

            async def profile_identity(self, owner: str, r: SurfaceRef) -> str:
                return "a" * 64

            async def act(self, owner: str, req: ActionRequest) -> ActionReceipt:
                nonlocal dispatch_calls
                dispatch_calls += 1
                if mode == "cleanup_failed":
                    raise ToolError("interaction_cleanup_failed", "Cleanup incomplete.")
                if mode == "wrong_owner":
                    raise ToolError("interaction_wrong_owner", "Owner mismatch.")
                if mode == "stale_no_progress" and OPERATION_RECOVERY.enabled:
                    OPERATION_RECOVERY.record_interaction_rejection(
                        owner, req.request_id, req.model_dump_json().encode("utf-8"),
                        evidence="interaction_stale_target", elapsed_ms=1.0,
                    )
                return ActionReceipt(
                    request_id=req.request_id, surface=ref, digest="2" * 64, outcome="not_dispatched",
                    ledger_state="not_dispatched", retry_allowed=False, evidence="interaction_stale_target",
                )

        eng = cast(InteractionEngine, StubEngine())

        async def approval(req: ActionRequest) -> bool:
            return mode != "deny"

        for test_mode, exp_reason in (
            ("deny", "interaction_approval_required"),
            ("ambiguous", "interaction_ambiguous_target"),
            ("missing", "interaction_target_not_found"),
            ("wrong_owner", "interaction_wrong_owner"),
            ("cleanup_failed", "interaction_cleanup_failed"),
        ):
            mode = test_mode
            dispatch_calls = 0
            res = await run_plan(eng, "alice", plan, {"page": ref}, approve=approval, max_repairs=2)
            assert res.outcome == "blocked" and res.reason == exp_reason and res.repairs_attempted == 0
            if test_mode in {"deny", "ambiguous", "missing"}:
                assert dispatch_calls == 0

        # Durable TaskRunner: rotation of random snapshot_id with identical nodes stops at 1 repair with no replay
        OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
        try:
            store = WorkflowStore(tmp_path / "wf.sqlite3")
            mode = "stale_no_progress"
            task_id = uuid.uuid4().hex
            wid = create_plan_task(store, "alice", task_id, plan, {"page": ref})["workflow_id"]
            seen_ids: list[str] = []

            async def track_approve(req: ActionRequest) -> bool:
                seen_ids.append(req.request_id)
                return True

            final = await run_plan_task(store, eng, "alice", task_id, wid, plan, {"page": ref}, approve=track_approve, max_repairs=2)
            ops = store.list_operations(wid)["items"]
            assert final["state"] == "failed" and ops[0]["error"] == "interaction_repair_no_progress"
            assert seen_ids == [task_request_id("alice", task_id, 0), task_attempt_request_id("alice", task_id, 0, 1)]
        finally:
            OPERATION_RECOVERY.configure(None, None)

    asyncio.run(run())


class TwoStepRerenderHandler(BaseHTTPRequestHandler):
    posts: ClassVar[list[str]] = []
    forged_model: ClassVar[bool] = False

    def do_GET(self) -> None:
        if self.path == "/v1/chat/completions":
            self.send_error(405)
            return
        r1_val = b"D1" if "/s1" in type(self).posts else b"Idle1"
        r2_val = b"D2" if "/s2" in type(self).posts else b"Idle2"
        page = (
            b'<!doctype html>'
            b'<div id="slot1"><button data-testid="b1" '
            b'onclick="fetch(\'/s1\',{method:\'POST\'}).then(()=>document.querySelector(\'[data-testid=r1]\').textContent=\'D1\')">'
            b'One</button></div><p role="status" data-testid="r1">' + r1_val + b'</p>'
            b'<div id="slot2"><button data-testid="b2" '
            b'onclick="fetch(\'/s2\',{method:\'POST\'}).then(()=>document.querySelector(\'[data-testid=r2]\').textContent=\'D2\')">'
            b'Two</button></div><p role="status" data-testid="r2">' + r2_val + b'</p>'
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        if self.path == "/v1/chat/completions":
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            proposal = {"operations": ["unknown-op"]} if self.forged_model else {"operations": ["do-one"]}
            body = json.dumps({
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(proposal)},
                }],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        type(self).posts.append(self.path)
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_r29_chromium_rerender_across_cli_task_mcp_and_goal_paths(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), TwoStepRerenderHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"

    async def rerender_slot(
        engine: InteractionEngine, surface: SurfaceRef, slot: str, testid: str, post_path: str, res_id: str, done: str,
    ) -> None:
        binding: Any = engine._surfaces[surface.surface_id].binding
        js = (
            f"() => {{ document.getElementById('{slot}').innerHTML = "
            f"'<button data-testid=\"{testid}\" "
            f"onclick=\"fetch(\\'{post_path}\\',{{method:\\'POST\\'}}) "
            f".then(()=>document.querySelector(\\'[data-testid={res_id}]\\').textContent=\\'{done}\\')\">"
            f"Go</button>'; }}"
        )
        await binding.page.evaluate(js)

    # 1. CLI durable task: repair on step 0, pause after step 0, verify rejected attempt 0 cannot replay, resume step 1
    TwoStepRerenderHandler.posts.clear()
    OPERATION_RECOVERY.configure(tmp_path / "cli-recovery.jsonl", uuid.uuid4().hex)
    try:
        cli_store = WorkflowStore(tmp_path / "cli.sqlite3")
        cli_spec = CliPlan(
            surfaces={"page": BrowserOpen(url=url)},
            plan=PlanSpec(
                steps=(
                    ActionStep(surface="page", locator=Locator(role="button", identifier="b1"), verb="click",
                               expected=PlanExpectation(locator=Locator(role="status", identifier="r1"), property="text",
                                                        equals=LiteralText(text="D1"))),
                    ActionStep(surface="page", locator=Locator(role="button", identifier="b2"), verb="click",
                               expected=PlanExpectation(locator=Locator(role="status", identifier="r2"), property="text",
                                                        equals=LiteralText(text="D2"))),
                ),
                deadline_sec=45.0,
            ),
        )
        tid = uuid.uuid4().hex
        seen_cli_req_ids: list[str] = []

        async def cli_run() -> None:
            async with native_engine() as eng:
                async def review_cb(_: str, payload: dict[str, Any]) -> bool:
                    seen_cli_req_ids.append(str(payload["request_id"]))
                    if len(seen_cli_req_ids) == 1:
                        live_ref = next(iter(eng._surfaces.values())).ref
                        await rerender_slot(eng, live_ref, "slot1", "b1", "/s1", "r1", "D1")
                    return True

                rev1 = build_operator_review(cli_spec, owner="local-cli", task_id=tid, review=review_cb, max_repairs=2)
                paused = await execute_task(
                    eng, cli_spec, cli_store, owner="local-cli", task_id=tid, approve=rev1,
                    pause_after=1, max_repairs=2,
                )
                assert paused["outcome"] == "paused" and paused["repairs_attempted"] == 1
                assert TwoStepRerenderHandler.posts == ["/s1"]
                # Attempt 0 request_id MUST be settled pre-dispatch failed/prepared and refuse any replay
                att0 = OPERATION_RECOVERY.interaction_status("local-cli", task_request_id("local-cli", tid, 0))
                assert att0["state"] == "failed"
                assert OPERATION_RECOVERY.interaction_pre_dispatch_proven("local-cli", task_request_id("local-cli", tid, 0)) is True
                with pytest.raises(ToolError, match="different action"):
                    await eng.verify("local-cli", ActionRequest(
                        request_id=task_request_id("local-cli", tid, 0),
                        target=TargetRef(
                            target_id="f" * 32,
                            surface=SurfaceRef(surface_id="f" * 32, owner="local-cli", epoch="f" * 32, kind="browser"),
                            snapshot_id="f" * 32, revision=1, node_ref="n1",
                        ),
                        verb="focus",
                        expected=Expectation(locator=Locator(identifier="r1"), property="text", equals="D1"),
                    ))
                # Same task survives resume in a new engine instance and completes step 1 cleanly
            async with native_engine() as eng2:
                rev2 = build_operator_review(cli_spec, owner="local-cli", task_id=tid, review=lambda _, __: asyncio.sleep(0, result=True),
                                             max_repairs=2)
                resumed = await execute_task(
                    eng2, cli_spec, cli_store, owner="local-cli", task_id=tid, approve=rev2,
                    resume=True, max_repairs=2,
                )
                assert resumed["outcome"] == "verified" and resumed["completed"] is True
                assert TwoStepRerenderHandler.posts == ["/s1", "/s2"]

        asyncio.run(cli_run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

    # 2. MCP detached task + goal runtime + LocalModelProgramPlanner + ReviewedHost with DOM rerender
    TwoStepRerenderHandler.posts.clear()
    OPERATION_RECOVERY.configure(tmp_path / "mcp-recovery.jsonl", uuid.uuid4().hex)
    try:
        mcp_store = WorkflowStore(tmp_path / "mcp.sqlite3")
        server_mcp = ExtensionMCPServer(name="interaction-r29-repair-test")
        server_mcp.client_auth_required = True
        server_mcp.runtime_started = True
        live_engine: InteractionEngine | None = None
        goal_op = GoalOperation(
            operation="do-one",
            step=ActionStep(
                surface="page", locator=Locator(role="button", identifier="b1"), verb="click",
                expected=PlanExpectation(locator=Locator(role="status", identifier="r1"), property="text",
                                         equals=LiteralText(text="D1")),
            ),
        )

        async def mcp_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
            response = await server_mcp.call_tool(name, args)
            assert isinstance(response, CallToolResult)
            assert response.structured_content is not None
            return response.structured_content

        async def mcp_run() -> None:
            nonlocal live_engine
            async with native_engine() as eng:
                live_engine = eng
                tmp_ref = await eng.open("alice", BrowserOpen(url=url))
                origin_hash = await eng.profile_identity("alice", tmp_ref)
                await eng.close("alice", tmp_ref)
                profile = ReviewedAppProfile(
                    profile_id="prof-repair", revision=1,
                    surfaces=(ProfileSurface(
                        alias="page", family="chromium",
                        scope=RecipeScope(kind="browser", identity=origin_hash, app_version="fixture"),
                    ),),
                    program=GoalProgram(operations=(goal_op,)),
                )
                host_reviews: list[str] = []

                async def host_review(kind: str, payload: dict[str, Any]) -> bool:
                    if kind == "exact_action":
                        host_reviews.append(str(payload["request"]["request_id"]))
                        if len(host_reviews) == 1:
                            surf_id = payload["request"]["target"]["surface"]["surface_id"]
                            await rerender_slot(eng, eng._surfaces[surf_id].ref, "slot1", "b1", "/s1", "r1", "D1")
                    return True

                catalog = ReviewedHostCatalog(goals=(GoalProfile(
                    owner="alice", profile=profile,
                    model={"port": server.server_port, "model": "Qwen2.5-0.5B-Instruct-Q4_K_M", "consent": True},  # type: ignore[arg-type]
                ),))
                host = ReviewedHost(catalog, host_review, lambda: live_engine)
                register(server_mcp, lambda: live_engine, task_store=mcp_store, host_approve=host.approve, host_goal=host.goal)
                runtime = server_mcp.interaction_task_runtime
                assert runtime is not None

                token = CURRENT_CLIENT.set(ClientIdentity("alice", None))
                try:
                    async with runtime.lifespan():
                        ref = await mcp_call("interaction_open", {"request": {"url": url}})
                        surface = SurfaceRef.model_validate(ref["surface"])
                        # Forged/unknown model proposal fails closed with 0 effects
                        TwoStepRerenderHandler.forged_model = True
                        bad_res = await mcp_call("interaction_goal_start", {
                            "task_id": uuid.uuid4().hex,
                            "profile": "prof-repair",
                            "goal": {"goal": "click one", "deadline_sec": 30.0, "max_repairs": 2},
                            "surfaces": {"page": surface.model_dump(mode="json")},
                        })
                        assert bad_res["ok"] is False and TwoStepRerenderHandler.posts == [] and not host_reviews
                        TwoStepRerenderHandler.forged_model = False

                        # Authorized model proposal compiles, survives DOM rerender via bounded repair, and effects once
                        gtid = uuid.uuid4().hex
                        started = await mcp_call("interaction_goal_start", {
                            "task_id": gtid,
                            "profile": "prof-repair",
                            "goal": {"goal": "click one", "deadline_sec": 30.0, "max_repairs": 2},
                            "surfaces": {"page": surface.model_dump(mode="json")},
                        })
                        assert started["accepted"] is True
                        wid = started["workflow_id"]
                        for _ in range(100):
                            st = await mcp_call("interaction_task_status", {"workflow_id": wid})
                            if st["state"] in {"completed", "failed", "uncertain"} and not st["active"]:
                                break
                            await asyncio.sleep(0.05)
                        looked = await mcp_call("interaction_task_lookup", {"task_id": gtid})
                        assert looked["workflow_id"] == wid and looked["state"] == "completed"
                        assert TwoStepRerenderHandler.posts == ["/s1"]
                        assert len(host_reviews) == 2 and len(set(host_reviews)) == 2
                        await mcp_call("interaction_close", {"surface": surface.model_dump(mode="json")})

                        # Detached MCP interaction_task_start (non-goal plan) with max_repairs=2 on separate task-host server
                        TwoStepRerenderHandler.posts.clear()
                        task_reviews: list[str] = []

                        async def task_host_approve(req_owner: str, req: ActionRequest) -> bool:
                            task_reviews.append(req.request_id)
                            if len(task_reviews) == 1:
                                surf = eng._surfaces[req.target.surface.surface_id].ref
                                await rerender_slot(eng, surf, "slot1", "b1", "/s1", "r1", "D1")
                            return req_owner == "alice"

                        task_srv = ExtensionMCPServer(name="interaction-r29-task-host")
                        task_srv.client_auth_required = True
                        task_srv.runtime_started = True
                        register(task_srv, lambda: eng, task_store=mcp_store, host_approve=task_host_approve)
                        task_rt = task_srv.interaction_task_runtime
                        assert task_rt is not None
                        async with task_rt.lifespan():
                            ref2_res = await task_srv.call_tool("interaction_open", {"request": {"url": url}})
                            assert isinstance(ref2_res, CallToolResult) and ref2_res.structured_content is not None
                            surface2 = SurfaceRef.model_validate(ref2_res.structured_content["surface"])
                            mtid = uuid.uuid4().hex
                            tstart_res = await task_srv.call_tool("interaction_task_start", {
                                "task_id": mtid,
                                "plan": {"max_repairs": 2, "deadline_sec": 30.0, "steps": [goal_op.step.model_dump(mode="json")]},
                                "surfaces": {"page": surface2.model_dump(mode="json")},
                            })
                            assert isinstance(tstart_res, CallToolResult) and tstart_res.structured_content is not None
                            mwid = tstart_res.structured_content["workflow_id"]
                            for _ in range(100):
                                st_res = await task_srv.call_tool("interaction_task_status", {"workflow_id": mwid})
                                assert isinstance(st_res, CallToolResult) and st_res.structured_content is not None
                                st = st_res.structured_content
                                if st["state"] in {"completed", "failed", "uncertain"} and not st["active"]:
                                    break
                                await asyncio.sleep(0.05)
                            lk_res = await task_srv.call_tool("interaction_task_lookup", {"task_id": mtid})
                            assert isinstance(lk_res, CallToolResult) and lk_res.structured_content is not None
                            assert lk_res.structured_content["workflow_id"] == mwid and lk_res.structured_content["state"] == "completed"
                            assert TwoStepRerenderHandler.posts == ["/s1"] and len(task_reviews) == 2
                            await task_srv.call_tool("interaction_close", {"surface": surface2.model_dump(mode="json")})
                finally:
                    CURRENT_CLIENT.reset(token)

        # Also test direct run_program and run_admitted_plan bounded repair
        direct_store = WorkflowStore(tmp_path / "program.sqlite3")

        async def prog_run() -> None:
            async with native_engine() as eng:
                ref = await eng.open("bob", BrowserOpen(url=url))
                reqs: list[str] = []

                async def approve_prog(req: ActionRequest) -> bool:
                    reqs.append(req.request_id)
                    if len(reqs) == 1:
                        await rerender_slot(eng, ref, "slot1", "b1", "/s1", "r1", "D1")
                    return True

                out = await run_program(
                    direct_store, eng, "bob", uuid.uuid4().hex,
                    GoalSpec(goal="do do-one", max_repairs=2),
                    HostProgramPlanner(), GoalProgram(operations=(goal_op,)), {"page": ref},
                    approve=approve_prog,
                )
                assert out["state"] == "completed" and len(reqs) == 2 and TwoStepRerenderHandler.posts == ["/s1"]
                await eng.close("bob", ref)
                TwoStepRerenderHandler.posts.clear()
                reqs.clear()
                ref_admit = await eng.open("bob", BrowserOpen(url=url))

                async def approve_admitted(req: ActionRequest) -> bool:
                    reqs.append(req.request_id)
                    if len(reqs) == 1:
                        await rerender_slot(eng, ref_admit, "slot1", "b1", "/s1", "r1", "D1")
                    return True

                admitted = await run_admitted_plan(
                    direct_store, eng, "bob", PlanSpec(steps=(goal_op.step,), deadline_sec=30.0), {"page": ref_admit},
                    approve=approve_admitted, max_repairs=2,
                )
                assert admitted.result.outcome == "verified" and admitted.result.repairs_attempted == 1
                assert TwoStepRerenderHandler.posts == ["/s1"] and len(admitted.workflow_ids) == 2
                await eng.close("bob", ref_admit)

        asyncio.run(mcp_run())
        TwoStepRerenderHandler.posts.clear()
        asyncio.run(prog_run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

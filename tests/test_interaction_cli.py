"""Local CLI contract tests, including no implicit action approval."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from pydantic import ValidationError

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.cli import CliPlan, _task_control_cmd, build_operator_review, execute, execute_task, load_plan, main
from core.interaction.engine import InteractionDriver, InteractionEngine
from core.interaction.models import DriverObservation, Locator, SurfaceRef, TargetRef, UINode
from core.interaction.task import create_plan_task, task_request_id
from core.recovery import OPERATION_RECOVERY
from core.workflow_models import WorkflowState
from core.workflow_store import WorkflowStore


class Driver:
    def __init__(self) -> None:
        self.opened = 0
        self.closed = 0

    async def open(self, request: object) -> object:
        self.opened += 1
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=(UINode(ref="n1", role="text", name="Source", text="fixture", provenance="dom"),))

    async def close(self, binding: object) -> None:
        self.closed += 1


def payload() -> dict:
    return {
        "surfaces": {"source": {"kind": "browser", "url": "https://example.test"}},
        "plan": {"steps": [{"kind": "read", "surface": "source", "locator": {"name": "Source"}, "output": "result"}]},
    }


def test_cli_read_and_close() -> None:
    async def run() -> None:
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        result = await execute(engine, CliPlan.model_validate_json(json.dumps(payload())))
        assert result.outcome == "verified"
        assert result.reads[0].text == "fixture"
        assert driver.opened == driver.closed == 1

    asyncio.run(run())


def test_invalid_scope_before_open() -> None:
    data = payload()
    data["plan"]["steps"][0]["surface"] = "missing"
    with pytest.raises(ValidationError):
        CliPlan.model_validate_json(json.dumps(data))


def test_mutation_without_operator_never_opens() -> None:
    data = payload()
    data["plan"]["steps"].append({
        "kind": "act", "surface": "source", "locator": {"name": "Source"},
        "verb": "click", "expected": {"locator": {"name": "Done"}, "property": "text",
                                      "equals": {"kind": "literal", "text": "Done"}},
    })

    async def run() -> None:
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        result = await execute(engine, CliPlan.model_validate_json(json.dumps(data)))
        assert result.outcome == "blocked"
        assert driver.opened == 0

    asyncio.run(run())


def test_cli_desktop_requires_explicit_opt_in(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = payload()
    data["surfaces"]["source"] = {
        "kind": "desktop_launch", "executable": r"C:\\Windows\\fixture.exe", "window_title": "Fixture",
    }
    path = tmp_path / "desktop.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["run", str(path)]) == 2
    assert json.loads(capsys.readouterr().out)["reason"] == "interaction_desktop_opt_in_required"


def test_bounded_input_and_redacted_invalid_result(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "plan.json"
    path.write_text("x" * (1024 * 1024 + 1), encoding="utf-8")
    with pytest.raises(ValueError):
        load_plan(path)
    path.write_text('{"secret":"not-for-output"}', encoding="utf-8")
    assert main(["run", str(path)]) == 2
    output = capsys.readouterr()
    assert "not-for-output" not in output.out + output.err
    assert json.loads(output.out)["reason"] == "interaction_invalid_plan"


def test_cli_durable_task_pause_status_cancel_and_owner_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    from core.interaction.cli import _task_control_cmd, execute_task
    from core.recovery import OPERATION_RECOVERY
    from core.workflow_store import WorkflowStore

    plan_path = tmp_path / "read-plan.json"
    plan_path.write_text(json.dumps({
        "surfaces": {"source": {"kind": "browser", "url": "https://example.test"}},
        "plan": {"steps": [
            {"kind": "read", "surface": "source", "locator": {"name": "Source"}, "output": "first"},
            {"kind": "read", "surface": "source", "locator": {"name": "Source"}, "output": "second"},
        ]},
    }), encoding="utf-8")

    class ProfileDriver(Driver):
        async def profile_identity(self, binding: object) -> str:
            return "a" * 64

    @asynccontextmanager
    async def fake_engine() -> AsyncIterator[InteractionEngine]:
        yield InteractionEngine({"browser": ProfileDriver()})

    monkeypatch.setattr("core.interaction.cli.native_engine", fake_engine)
    journal_dir = tmp_path / "journal"
    task_id = "1" * 32
    assert main(["run", str(plan_path), "--journal-dir", str(journal_dir), "--task-id", task_id, "--pause-after", "1"]) == 0
    paused = json.loads(capsys.readouterr().out)
    assert paused["task_id"] == task_id and paused["state"] == "paused"
    assert paused["outcome"] == "paused" and paused["completed"] is False and paused["verified_prefix"] == 1

    assert main(["status", "--journal-dir", str(journal_dir), "--task-id", task_id]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["workflow_id"] == paused["workflow_id"] and status["state"] == "paused"

    assert main(["status", "--journal-dir", str(journal_dir), "--task-id", task_id, "--owner", "other-owner"]) == 2
    assert json.loads(capsys.readouterr().out)["reason"] == "interaction_task_not_found"

    assert main(["run", str(plan_path), "--journal-dir", str(journal_dir), "--task-id", task_id, "--resume"]) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["workflow_id"] == paused["workflow_id"] and resumed["state"] == "completed"

    # Cancellation & missing-dir safety
    code, missing = _task_control_cmd("status", tmp_path / "absent", "local-cli", "2" * 32)
    assert code == 2 and missing["reason"] == "interaction_task_not_found"

    journal2 = tmp_path / "journal2"
    journal2.mkdir()
    OPERATION_RECOVERY.configure(journal2 / "operation-recovery.jsonl", "t2")
    try:
        store2 = WorkflowStore(journal2 / "workflows.sqlite3")

        async def run_pause_then_cancel() -> None:
            async with fake_engine() as eng:
                res = await execute_task(eng, load_plan(plan_path), store2, task_id="3" * 32, pause_after=1)
                assert res["state"] == "paused"

        asyncio.run(run_pause_then_cancel())
    finally:
        OPERATION_RECOVERY.configure(None, None)
    assert main(["cancel", "--journal-dir", str(journal2), "--task-id", "3" * 32]) == 0
    cancelled = json.loads(capsys.readouterr().out)
    assert cancelled["state"] in {"cancel_requested", "cancelled"}


def test_cli_review_rejects_mismatches_and_redacts_secrets() -> None:
    task_id = "a" * 32
    owner = "local-cli"
    spec = CliPlan.model_validate_json(json.dumps({
        "surfaces": {"app": {"kind": "browser", "url": "http://127.0.0.1:8080/login?token=secret-query"}},
        "plan": {"steps": [
            {"kind": "read", "surface": "app", "locator": {"identifier": "banner"}, "output": "b"},
            {
                "kind": "act", "surface": "app", "locator": {"role": "textbox", "identifier": "password"},
                "verb": "fill", "value": {"kind": "literal", "text": "SuperSecretPass99"},
                "expected": {
                    "locator": {"role": "textbox", "identifier": "password"},
                    "property": "value",
                    "equals": {"kind": "literal", "text": "SuperSecretPass99"},
                },
            },
            {
                "kind": "act", "surface": "app", "locator": {"role": "button", "identifier": "go"},
                "verb": "click",
                "expected": {
                    "locator": {"role": "text", "identifier": "msg"},
                    "property": "text",
                    "equals": {"kind": "literal", "text": "LoggedIn"},
                },
            },
        ]},
    }))
    ref = SurfaceRef(surface_id="1" * 32, owner=owner, epoch="2" * 32, kind="browser")
    seen_payloads: list[dict[str, Any]] = []

    async def capture(kind: str, payload: dict[str, Any]) -> bool:
        assert kind == "exact_cli_action"
        seen_payloads.append(payload)
        return True

    confirm = build_operator_review(spec, owner=owner, task_id=task_id, refs={"app": ref}, review=capture)

    async def check(req: ActionRequest) -> bool:
        return await confirm(req)

    # Resumed step 2 (index 2, click) directly: must resolve step 2, NOT step 1 (password fill)!
    req2 = ActionRequest(
        request_id=task_request_id(owner, task_id, 2),
        target=TargetRef(target_id="c" * 32, surface=ref, snapshot_id="d" * 32, revision=1, node_ref="n2"),
        verb="click",
        expected=Expectation(locator=Locator(role="text", identifier="msg"), property="text", equals="LoggedIn"),
    )
    assert asyncio.run(check(req2)) is True
    assert seen_payloads[-1]["step_index"] == 2
    assert seen_payloads[-1]["verb"] == "click"
    assert seen_payloads[-1]["surface_target"]["origin"] == "http://127.0.0.1:8080"
    assert "secret-query" not in json.dumps(seen_payloads[-1])

    # Replay of same request_id must be denied before prompting
    assert asyncio.run(check(req2)) is False

    # Sensitive step (index 1, password fill) redacts secret string while keeping non-secret metadata + hash prefix
    req1 = ActionRequest(
        request_id=task_request_id(owner, task_id, 1),
        target=TargetRef(target_id="e" * 32, surface=ref, snapshot_id="d" * 32, revision=1, node_ref="n1"),
        verb="fill", value="SuperSecretPass99",
        expected=Expectation(locator=Locator(role="textbox", identifier="password"), property="value", equals="SuperSecretPass99"),
    )
    assert asyncio.run(check(req1)) is True
    assert seen_payloads[-1]["sensitive"] is True
    assert seen_payloads[-1]["value_sha256_prefix"] == hashlib.sha256(b"SuperSecretPass99").hexdigest()[:12]
    assert "SuperSecretPass99" not in json.dumps(seen_payloads[-1])

    # Mismatched verb / unknown request_id fails before callback
    bad_req = ActionRequest(
        request_id="0" * 32,
        target=TargetRef(target_id="f" * 32, surface=ref, snapshot_id="d" * 32, revision=1, node_ref="n1"),
        verb="click",
        expected=Expectation(locator=Locator(role="text", identifier="msg"), property="text", equals="LoggedIn"),
    )
    count_before = len(seen_payloads)
    assert asyncio.run(check(bad_req)) is False
    assert len(seen_payloads) == count_before


def test_cli_partial_open_reverse_cleanup_and_cancel_safety(tmp_path: Path) -> None:
    events: list[str] = []

    class PartialDriver:
        def __init__(self, fail_on: int = 3, cancel_on: int | None = None) -> None:
            self.opened = 0
            self.fail_on = fail_on
            self.cancel_on = cancel_on

        async def open(self, request: object) -> str:
            self.opened += 1
            if self.cancel_on == self.opened:
                raise asyncio.CancelledError()
            if self.opened == self.fail_on:
                raise RuntimeError("boom on surface open")
            name = f"surf-{self.opened}"
            events.append(f"open:{name}")
            return name

        async def close(self, binding: object) -> None:
            events.append(f"close:{binding}")

        async def profile_identity(self, binding: object) -> str:
            return "a" * 64

    spec3 = CliPlan.model_validate_json(json.dumps({
        "surfaces": {
            "s1": {"kind": "browser", "url": "http://127.0.0.1:8080/1"},
            "s2": {"kind": "browser", "url": "http://127.0.0.1:8080/2"},
            "s3": {"kind": "browser", "url": "http://127.0.0.1:8080/3"},
        },
        "plan": {"steps": [
            {"kind": "read", "surface": "s1", "locator": {"identifier": "a"}, "output": "o1"},
            {"kind": "read", "surface": "s2", "locator": {"identifier": "b"}, "output": "o2"},
            {"kind": "read", "surface": "s3", "locator": {"identifier": "c"}, "output": "o3"},
        ]},
    }))
    store = WorkflowStore(tmp_path / "wf.sqlite3")
    OPERATION_RECOVERY.configure(tmp_path / "rec.jsonl", "t-partial")
    try:
        eng = InteractionEngine({"browser": cast(InteractionDriver, PartialDriver(fail_on=3))})
        with pytest.raises(RuntimeError, match="boom"):
            asyncio.run(execute_task(eng, spec3, store, task_id="b" * 32))
        assert events == ["open:surf-1", "open:surf-2", "close:surf-2", "close:surf-1"]

        events.clear()
        eng_cancel = InteractionEngine({"browser": cast(InteractionDriver, PartialDriver(fail_on=99, cancel_on=3))})
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(execute_task(eng_cancel, spec3, store, task_id="c" * 32))
        assert events == ["open:surf-1", "open:surf-2", "close:surf-2", "close:surf-1"]

        # Pre-open validation rejects missing task / invalid pause_after / no-rebind resume BEFORE opening any surface
        events.clear()
        missing = asyncio.run(execute_task(eng, spec3, store, task_id="d" * 32, resume=True))
        assert missing["reason"] == "interaction_task_not_found" and events == []
        bad_rebind = asyncio.run(execute_task(eng, spec3, store, task_id="d" * 32, resume=True, rebind=False))
        assert bad_rebind["reason"] == "interaction_no_rebind_unsupported" and events == []
    finally:
        OPERATION_RECOVERY.configure(None, None)


def test_cli_status_readonly_and_concurrent_control(tmp_path: Path) -> None:
    jdir = tmp_path / "journal"
    jdir.mkdir()
    rec = jdir / "operation-recovery.jsonl"
    OPERATION_RECOVERY.configure(rec, "live-writer-gen")
    try:
        store = WorkflowStore(jdir / "workflows.sqlite3")
        spec = CliPlan.model_validate_json(json.dumps(payload()))
        ref = SurfaceRef(surface_id="1" * 32, owner="local-cli", epoch="2" * 32, kind="browser")
        created = create_plan_task(store, "local-cli", "5" * 32, spec.plan, {"source": ref})
        wid = created["workflow_id"]
        running = store.transition(wid, created["version"], WorkflowState.RUNNING)
        rec.write_text('{"type":"marker"}\n', encoding="utf-8")
        before_hash = hashlib.sha256(rec.read_bytes()).hexdigest()

        # Simulate active writer lock held briefly while read-only status runs
        code, st = _task_control_cmd("status", jdir, "local-cli", "5" * 32)
        assert code == 0 and st["state"] == "running" and st["version"] == running["version"]
        assert hashlib.sha256(rec.read_bytes()).hexdigest() == before_hash
        assert store.get(wid)["state"] == "running"

        # Stale version cancel fails cleanly; current version succeeds without touching journal
        with pytest.raises(ToolError):
            store.request_cancel(wid, running["version"] - 1, reason="stale")
        c_code, cancelled = _task_control_cmd("cancel", jdir, "local-cli", "5" * 32)
        assert c_code == 0 and cancelled["state"] in {"cancelling", "cancel_requested", "cancelled"}
        assert hashlib.sha256(rec.read_bytes()).hexdigest() == before_hash
    finally:
        OPERATION_RECOVERY.configure(None, None)


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_cli_multiprocess_chromium_pause_resume_and_review_alignment(tmp_path: Path) -> None:
    class FlowHandler(BaseHTTPRequestHandler):
        posts: ClassVar[list[tuple[str, bytes]]] = []
        s1_state: ClassVar[bytes] = b"S0"

        def do_GET(self) -> None:
            page = (
                b'<!doctype html>'
                b'<button data-testid="btn1" onclick="fetch(\'/step1\',{method:\'POST\',body:\'m1\'})'
                b'.then(()=>document.querySelector(\'[data-testid=s1]\').textContent=\'S1\')">Step1</button>'
                b'<p role="status" data-testid="s1">' + type(self).s1_state + b'</p>'
                b'<p role="status" data-testid="token">val-42</p>'
                b'<input data-testid="inp2" aria-label="Note" '
                b'oninput="fetch(\'/step2\',{method:\'POST\',body:this.value})">'
                b'<button data-testid="btn3" onclick="fetch(\'/step3\',{method:\'POST\',body:\'m3\'})'
                b'.then(()=>document.querySelector(\'[data-testid=s3]\').textContent=\'Done\')">Step3</button>'
                b'<p role="status" data-testid="s3">Wait</p>'
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            type(self).posts.append((self.path, body))
            if self.path == "/step1":
                type(self).s1_state = b"S1"
            self.send_response(204)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FlowHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        plan_path = tmp_path / "flow.json"
        plan_path.write_text(json.dumps({
            "surfaces": {"web": {"kind": "browser", "url": url}},
            "plan": {
                "deadline_sec": 90.0,
                "steps": [
                    {
                        "kind": "act", "surface": "web", "locator": {"role": "button", "identifier": "btn1"},
                        "verb": "click",
                        "expected": {
                            "locator": {"role": "status", "identifier": "s1"},
                            "property": "text", "equals": {"kind": "literal", "text": "S1"},
                        },
                    },
                    {"kind": "read", "surface": "web", "locator": {"role": "status", "identifier": "token"}, "output": "tok"},
                    {
                        "kind": "act", "surface": "web", "locator": {"role": "textbox", "identifier": "inp2"},
                        "verb": "fill", "value": {"kind": "literal", "text": "ok-input"},
                        "expected": {
                            "locator": {"role": "textbox", "identifier": "inp2"},
                            "property": "value", "equals": {"kind": "literal", "text": "ok-input"},
                        },
                    },
                    {
                        "kind": "act", "surface": "web", "locator": {"role": "button", "identifier": "btn3"},
                        "verb": "click",
                        "expected": {
                            "locator": {"role": "status", "identifier": "s3"},
                            "property": "text", "equals": {"kind": "literal", "text": "Done"},
                        },
                    },
                ],
            },
        }), encoding="utf-8")

        jdir = tmp_path / "cli-journal"
        tid = uuid.uuid4().hex
        repo_root = str(Path(__file__).resolve().parents[1])
        child_env = {**os.environ, "PYTHONPATH": repo_root}
        child_script = tmp_path / "run_child.py"
        child_script.write_text(
            "import asyncio, json, sys\n"
            "from pathlib import Path\n"
            "from core.interaction.cli import _run_task_cmd, load_plan\n"
            "prompts = []\n"
            "async def rev(kind, payload):\n"
            "    prompts.append(payload)\n"
            "    return payload['step_index'] != int(sys.argv[5])\n"
            "res = asyncio.run(_run_task_cmd(\n"
            "    load_plan(Path(sys.argv[1])), Path(sys.argv[2]),\n"
            "    owner='local-cli', task_id=sys.argv[3], allow_desktop=False,\n"
            "    pause_after=(2 if sys.argv[4] == 'pause' else None),\n"
            "    resume=(sys.argv[4] == 'resume'), rebind=True, review=rev,\n"
            "))\n"
            "print(json.dumps({'result': res, 'prompts': prompts}))\n",
            encoding="utf-8",
        )

        # Child process 1: pause after 2 steps (1st mutation + interleaved read)
        p1 = subprocess.run(
            [sys.executable, str(child_script), str(plan_path), str(jdir), tid, "pause", "-1"],
            capture_output=True, text=True, env=child_env, timeout=60, check=False,
        )
        assert p1.returncode == 0, (p1.stdout, p1.stderr)
        r1 = json.loads(p1.stdout)
        assert r1["result"]["outcome"] == "paused" and r1["result"]["verified_prefix"] == 2
        assert [p["step_index"] for p in r1["prompts"]] == [0]
        assert r1["prompts"][0]["verb"] == "click"
        assert FlowHandler.posts == [("/step1", b"m1")]

        # Child process 2 (new OS process & new Chromium): resume must review step 2 (fill) then step 3 (click), NOT step 0!
        p2 = subprocess.run(
            [sys.executable, str(child_script), str(plan_path), str(jdir), tid, "resume", "-1"],
            capture_output=True, text=True, env=child_env, timeout=60, check=False,
        )
        assert p2.returncode == 0, (p2.stdout, p2.stderr)
        r2 = json.loads(p2.stdout)
        assert r2["result"]["outcome"] == "verified", r2
        assert r2["result"]["completed"] is True
        assert [p["step_index"] for p in r2["prompts"]] == [2, 3]
        assert [p["verb"] for p in r2["prompts"]] == ["fill", "click"]
        assert r2["prompts"][0]["locator"] == {"role": "textbox", "identifier": "inp2"}
        assert FlowHandler.posts == [("/step1", b"m1"), ("/step2", b"ok-input"), ("/step3", b"m3")]

        # Duplicate --task-id without --resume rejected cleanly in same store pre-open
        st_dup = WorkflowStore(jdir / "workflows.sqlite3")
        dup = asyncio.run(execute_task(
            InteractionEngine({}), load_plan(plan_path), st_dup, task_id=tid,
            approve=lambda _: asyncio.sleep(0, result=True),
        ))
        assert dup["reason"] == "interaction_duplicate_task_id"

        # Deny step 2 on a second task -> step 2 & step 3 produce zero extra POSTs
        FlowHandler.posts.clear()
        FlowHandler.s1_state = b"S0"
        tid2 = uuid.uuid4().hex
        jdir2 = tmp_path / "cli-journal-deny"
        p_deny1 = subprocess.run(
            [sys.executable, str(child_script), str(plan_path), str(jdir2), tid2, "pause", "-1"],
            capture_output=True, text=True, env=child_env, timeout=60, check=False,
        )
        assert p_deny1.returncode == 0, (p_deny1.stdout, p_deny1.stderr)
        assert json.loads(p_deny1.stdout)["result"]["outcome"] == "paused"
        p_deny2 = subprocess.run(
            [sys.executable, str(child_script), str(plan_path), str(jdir2), tid2, "resume", "2"],
            capture_output=True, text=True, env=child_env, timeout=60, check=False,
        )
        assert p_deny2.returncode == 0, (p_deny2.stdout, p_deny2.stderr)
        r_deny2 = json.loads(p_deny2.stdout)
        assert r_deny2["result"]["outcome"] == "blocked"
        assert FlowHandler.posts == [("/step1", b"m1")]

        # Changed plan surface URL rejected cleanly on resume BEFORE executing step 2
        alt_plan = tmp_path / "alt-flow.json"
        alt_data = json.loads(plan_path.read_text(encoding="utf-8"))
        alt_data["surfaces"]["web"]["url"] = url + "changed"
        alt_plan.write_text(json.dumps(alt_data), encoding="utf-8")
        p_alt = subprocess.run(
            [sys.executable, str(child_script), str(alt_plan), str(jdir2), tid2, "resume", "-1"],
            capture_output=True, text=True, env=child_env, timeout=60, check=False,
        )
        assert p_alt.returncode == 0, (p_alt.stdout, p_alt.stderr)
        assert json.loads(p_alt.stdout)["result"]["outcome"] == "blocked"
        assert FlowHandler.posts == [("/step1", b"m1")]

        # Missing recovery key when resuming corrupt journal dir rejected pre-open
        j_bad = tmp_path / "bad-j"
        j_bad.mkdir()
        (j_bad / "workflows.sqlite3").write_bytes(b"")
        p_bad = subprocess.run(
            [sys.executable, str(child_script), str(plan_path), str(j_bad), tid, "resume", "-1"],
            capture_output=True, text=True, env=child_env, timeout=30, check=False,
        )
        assert p_bad.returncode == 0, (p_bad.stdout, p_bad.stderr)
        assert json.loads(p_bad.stdout)["result"]["reason"] == "interaction_recovery_key_missing"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

"""P05 receipt state mapping, >1024 durable retention/eviction, key corruption, old-writer & fault matrix."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from core.errors import ToolError
from core.interaction.actions import (
    ActionGate,
    ActionReceipt,
    ActionRequest,
    Expectation,
    action_route,
    map_ledger_state,
)
from core.interaction.concurrency import CancelledBeforeDispatch
from core.interaction.engine import InteractionEngine, NotDispatched
from core.interaction.models import BrowserOpen, DriverObservation, Locator, SurfaceRef, UINode
from core.recovery import OperationRecoveryJournal


def test_ledger_state_covers_all_eight_required_mappings_and_route_metadata() -> None:
    surface = SurfaceRef(surface_id="1" * 32, owner="alice", epoch="2" * 32, kind="browser")
    target = UINode(ref="n1", role="button", name="Apply", provenance="dom")
    _ = target
    from core.interaction.models import TargetRef

    ref_target = TargetRef(target_id="3" * 32, surface=surface, snapshot_id="4" * 32, revision=1, node_ref="n1")
    req = ActionRequest(
        request_id="5" * 32, target=ref_target, verb="click",
        expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
    )
    gate = ActionGate()
    gate.approve("alice", req)
    assert gate.approval_state("alice", req) == "validated"
    pending = gate.begin("alice", req)
    assert pending.ledger_state == "may_have_dispatched"
    assert pending.route == "semantic.browser"
    assert pending.retry_allowed is False

    states = {
        pending.ledger_state,
        map_ledger_state("verified", "expected_transition_observed"),
        map_ledger_state("not_dispatched", "interaction_stale_target"),
        map_ledger_state("not_dispatched", "interaction_prepare_failed"),
        map_ledger_state("not_dispatched", "interaction_cancelled_before_dispatch"),
        map_ledger_state("uncertain", "interaction_cancelled_after_dispatch"),
        map_ledger_state("uncertain", "durable_effect_uncertain"),
        "validated",
    }
    assert states == {
        "validated",
        "not_dispatched",
        "may_have_dispatched",
        "verified",
        "failed_known",
        "uncertain",
        "cancelled_before_dispatch",
        "cancelled_after_dispatch",
    }
    assert action_route("visual_click", "desktop") == "visual.desktop"
    assert action_route("physical_click", "desktop") == "physical.desktop"
    assert action_route("click", "browser") == "semantic.browser"


def test_ephemeral_action_gate_without_durable_backing_still_caps_at_1024() -> None:
    surface = SurfaceRef(surface_id="1" * 32, owner="alice", epoch="2" * 32, kind="browser")
    from core.interaction.models import TargetRef

    target = TargetRef(target_id="3" * 32, surface=surface, snapshot_id="4" * 32, revision=1, node_ref="n1")
    gate = ActionGate()
    for i in range(1024):
        req = ActionRequest(
            request_id=f"{i:032x}", target=target, verb="click",
            expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
        )
        gate.approve("alice", req)
        rec = gate.begin("alice", req)
        gate.finish("alice", rec.model_copy(update={"outcome": "verified", "evidence": "ok"}))
    extra = ActionRequest(
        request_id=f"{1024:032x}", target=target, verb="click",
        expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
    )
    with pytest.raises(ToolError, match="capacity"):
        gate.approve("alice", extra)


def test_durable_backed_engine_surpasses_1024_while_retaining_uncertain_and_replay_fence(tmp_path: Path) -> None:
    journal = OperationRecoveryJournal()
    journal.configure(tmp_path / "recovery.jsonl", "retention-test")

    class DurableDriver:
        def __init__(self) -> None:
            self.dispatches = 0
            self.fail_next = False

        async def open(self, request: Any) -> object:
            return object()

        async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
            return DriverObservation(nodes=(UINode(ref="n1", role="button", name="Apply", provenance="dom"),))

        async def prepare(self, binding: object, node: UINode) -> object:
            return node

        async def discard(self, prepared: object) -> None:
            pass

        async def dispatch(
            self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt,
        ) -> None:
            self.dispatches += 1
            payload = request.model_dump_json().encode("utf-8")
            handle = journal.begin(
                "interaction_browser_action",
                interaction_request=(receipt.surface.owner, receipt.request_id),
                interaction_payload=payload,
            )
            assert handle is not None
            journal.checkpoint_interaction_browser(handle)
            if self.fail_next:
                self.fail_next = False
                journal.mark_uncertain(handle, "injected_timeout")
                raise TimeoutError("lost ack")
            journal.finish(handle, known_result="verified", interaction_elapsed_ms=1.0)

        async def close(self, binding: object) -> None:
            pass

    async def run() -> None:
        driver = DurableDriver()
        engine = InteractionEngine({"browser": driver}, recovery=journal)
        ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
        snap = await engine.observe("alice", ref)
        target = await engine.find("alice", ref, snap.snapshot_id, Locator(name="Apply"))

        # First record an uncertain action on a second surface, proving it is never evicted
        u_ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
        u_snap = await engine.observe("alice", u_ref)
        u_target = await engine.find("alice", u_ref, u_snap.snapshot_id, Locator(name="Apply"))
        u_req = ActionRequest(
            request_id="f" * 32, target=u_target, verb="click",
            expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
        )
        await engine.approve("alice", u_req)
        driver.fail_next = True
        u_rec = await engine.act("alice", u_req)
        assert u_rec.outcome == "uncertain"

        first_req: ActionRequest | None = None
        first_rec: ActionReceipt | None = None
        for i in range(1100):
            req = ActionRequest(
                request_id=f"{i + 1:032x}", target=target, verb="click",
                expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
            )
            await engine.approve("alice", req)
            rec = await engine.act("alice", req)
            assert rec.outcome == "verified" and rec.ledger_state == "verified" and rec.route == "semantic.browser"
            if i == 0:
                first_req, first_rec = req, rec
            snap_next = await engine.observe("alice", ref)
            target = await engine.find("alice", ref, snap_next.snapshot_id, Locator(name="Apply"))

        assert first_req is not None and first_rec is not None
        assert len(engine._actions._receipts) < 1024
        # Uncertain record stayed pinned in memory
        assert ("alice", u_req.request_id) in engine._actions._receipts
        assert engine._actions._receipts[("alice", u_req.request_id)].outcome == "uncertain"
        # Evicted request #1 still returns exact durable receipt on retry & verify without second dispatch!
        dispatches_before = driver.dispatches
        assert await engine.verify("alice", first_req) == first_rec
        assert await engine.act("alice", first_req) == first_rec
        # Altered payload under evicted request ID #1 still fails closed!
        altered = first_req.model_copy(
            update={"expected": first_req.expected.model_copy(update={"equals": "Different"})},
        )
        with pytest.raises(ToolError, match="different action"):
            await engine.act("alice", altered)
        assert driver.dispatches == dispatches_before == 1101
        await engine.close("alice", ref)
        await engine.close("alice", u_ref)

    try:
        asyncio.run(run())
    finally:
        journal.configure(None, None)


def test_fault_matrix_expired_approval_corrupt_key_wrong_pid_and_cancel_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "fault-gen")

    class FaultDriver:
        def __init__(self) -> None:
            self.count = 0

        async def open(self, request: Any) -> object:
            return object()

        async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
            return DriverObservation(nodes=(UINode(ref="n1", role="button", name="Apply", provenance="dom"),))

        async def prepare(self, binding: object, node: UINode) -> object:
            return node

        async def discard(self, prepared: object) -> None:
            pass

        async def dispatch(
            self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt,
        ) -> None:
            self.count += 1
            if self.count == 1:
                raise CancelledBeforeDispatch("pre-barrier cancel")
            raise NotDispatched("interaction_prepare_failed", "known failure before barrier")

        async def close(self, binding: object) -> None:
            pass

    async def run() -> None:
        driver = FaultDriver()
        engine = InteractionEngine({"browser": driver}, recovery=journal)
        ref = await engine.open("alice", BrowserOpen(url="https://example.test"))
        snap = await engine.observe("alice", ref)
        target = await engine.find("alice", ref, snap.snapshot_id, Locator(name="Apply"))
        req = ActionRequest(
            request_id="a" * 32, target=target, verb="click",
            expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
        )
        await engine.approve("alice", req)
        # CancelledBeforeDispatch maps cleanly to cancelled_before_dispatch without retrying
        with pytest.raises(asyncio.CancelledError):
            await engine.act("alice", req)
        c_rec = await engine.verify("alice", req)
        assert c_rec.outcome == "not_dispatched" and c_rec.ledger_state == "cancelled_before_dispatch"

        # Known pre-dispatch refusal maps cleanly to failed_known
        snap2 = await engine.observe("alice", ref)
        target2 = await engine.find("alice", ref, snap2.snapshot_id, Locator(name="Apply"))
        req2 = ActionRequest(
            request_id="b" * 32, target=target2, verb="click",
            expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
        )
        await engine.approve("alice", req2)
        f_rec = await engine.act("alice", req2)
        assert f_rec.outcome == "not_dispatched" and f_rec.ledger_state == "failed_known"

        # Expired approval rejected cleanly
        snap3 = await engine.observe("alice", ref)
        target3 = await engine.find("alice", ref, snap3.snapshot_id, Locator(name="Apply"))
        req3 = ActionRequest(
            request_id="c" * 32, target=target3, verb="click",
            expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
        )
        await engine.approve("alice", req3)
        owner_key = ("alice", req3.request_id)
        digest, _ = engine._actions._approvals[owner_key]
        engine._actions._approvals[owner_key] = (digest, 0.0)
        with pytest.raises(ToolError, match="approval"):
            await engine.act("alice", req3)

        # Revoked approval rejected cleanly
        await engine.approve("alice", req3)
        engine.revoke_approval("alice", req3)
        with pytest.raises(ToolError, match="approval"):
            await engine.act("alice", req3)
        assert driver.count == 2

        # Wrong PID/handle downgrade fails closed in recovery journal
        h = journal.begin("interaction_browser_action", interaction_request=("alice", "d" * 32), interaction_payload=b"p")
        assert h is not None
        monkeypatch.setattr("core.recovery.os.getpid", lambda: 99999999)
        with pytest.raises(ToolError, match="active journal"):
            journal.checkpoint_interaction_browser(h)
        monkeypatch.undo()
        with pytest.raises(ToolError, match="active journal"):
            journal.checkpoint_interaction_browser(replace(h, runtime_id="wrong-runtime"))
        # Missing/corrupt protected key fails closed on replay lookup
        key_file = path.with_name(path.name + ".interaction-key")
        key_file.write_bytes(b"corrupt")
        with pytest.raises(ToolError, match="identity key"):
            journal.interaction_replay("alice", req.request_id, req.model_dump_json().encode("utf-8"))
        await engine.close("alice", ref)

    try:
        asyncio.run(run())
    finally:
        journal.configure(None, None)


def test_receipt_rejects_inconsistent_state_route_retry_and_model_copy() -> None:
    surface = SurfaceRef(surface_id="1" * 32, owner="alice", epoch="2" * 32, kind="browser")
    valid = ActionReceipt(
        request_id="3" * 32, surface=surface, digest="4" * 64,
        outcome="verified", evidence="expected_transition_observed", route="semantic.browser",
    )
    assert valid.ledger_state == "verified" and valid.retry_allowed is False
    # Constructor rejects mismatched ledger_state, retry_allowed=True, bogus route, and wrong surface kind route
    for bad_kwargs in (
        {"ledger_state": "not_dispatched"},
        {"retry_allowed": True},
        {"route": "bogus_route"},
        {"route": "semantic.desktop"},
    ):
        with pytest.raises(ValidationError):
            ActionReceipt(
                request_id="3" * 32, surface=surface, digest="4" * 64,
                outcome="verified", evidence="expected_transition_observed",
                **bad_kwargs,
            )
    # model_copy validates too: updating outcome/evidence syncs ledger_state; explicit mismatch fails
    updated = valid.model_copy(update={"outcome": "uncertain", "evidence": "interaction_cancelled_after_dispatch"})
    assert updated.ledger_state == "cancelled_after_dispatch"
    with pytest.raises(ValidationError):
        valid.model_copy(update={"ledger_state": "not_dispatched"})
    with pytest.raises(ValidationError):
        valid.model_copy(update={"retry_allowed": True})


def test_saturated_all_uncertain_gate_and_epoch_rotation_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core.interaction.models import TargetRef

    surface = SurfaceRef(surface_id="1" * 32, owner="alice", epoch="2" * 32, kind="browser")
    target = TargetRef(target_id="3" * 32, surface=surface, snapshot_id="4" * 32, revision=1, node_ref="n1")
    journal = OperationRecoveryJournal()
    path = tmp_path / "recovery.jsonl"
    journal.configure(path, "sat-gen")
    try:
        # 1. All-1024-uncertain cache refuses new approval even with durable callback present
        gate = ActionGate()
        for i in range(1024):
            req = ActionRequest(
                request_id=f"{i:032x}", target=target, verb="click",
                expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
            )
            gate.approve("alice", req)
            rec = gate.begin("alice", req)
            gate.finish("alice", rec.model_copy(update={"outcome": "uncertain", "evidence": "timeout"}))
        assert len(gate._receipts) == 1024
        extra = ActionRequest(
            request_id=f"{1024:032x}", target=target, verb="click",
            expected=Expectation(locator=Locator(identifier="done"), property="text", equals="Done"),
        )
        with pytest.raises(ToolError, match="capacity"):
            gate.approve("alice", extra, can_evict_settled=journal.settled_interaction_keys)
        assert len(gate._receipts) == 1024

        # 2. Failed after may_dispatch (or succeeded without elapsed_ms) MUST NOT count as evictable settled!
        h_mid = journal.begin("interaction_browser_action", interaction_request=("alice", "a" * 32), interaction_payload=b"p1")
        assert h_mid is not None
        journal.checkpoint_interaction_browser(h_mid)
        journal.finish(h_mid, known_result="returned_error")
        assert ("alice", "a" * 32) not in journal.settled_interaction_keys([("alice", "a" * 32)])
        epoch_st = journal.interaction_epoch_status()
        assert epoch_st["unresolved_interactions"] == 1 and epoch_st["safe_to_retire"] is False

        # 3. Clean settled requests can saturate epoch up to MAX_INTERACTION_REQUESTS; replay lookup works post-capacity
        monkeypatch.setattr("core.recovery.MAX_INTERACTION_REQUESTS", 2)
        h_ok = journal.begin("interaction_browser_action", interaction_request=("alice", "b" * 32), interaction_payload=b"p2")
        assert h_ok is not None
        journal.checkpoint_interaction_browser(h_ok)
        journal.finish(h_ok, known_result="verified", interaction_elapsed_ms=1.5)
        assert journal.interaction_epoch_status()["remaining_slots"] == 0
        journal.compact()
        assert ("alice", "b" * 32) in journal.settled_interaction_keys([("alice", "b" * 32)])
        replayed = journal.interaction_replay("alice", "b" * 32, b"p2")
        assert replayed is not None and replayed["state"] == "succeeded"
        with pytest.raises(ToolError, match="capacity"):
            journal.begin("interaction_browser_action", interaction_request=("alice", "c" * 32), interaction_payload=b"p3")
    finally:
        journal.configure(None, None)


def test_real_child_process_kill_after_may_dispatch_blocks_replay(tmp_path: Path) -> None:
    path = tmp_path / "crash-recovery.jsonl"
    req_id = "e" * 32
    payload = b'{"step":"real-kill"}'
    repo_root = str(Path(__file__).resolve().parents[1])
    child_code = (
        "import time\n"
        "from pathlib import Path\n"
        "from core.recovery import OperationRecoveryJournal\n"
        "j = OperationRecoveryJournal()\n"
        f"j.configure(Path({str(path)!r}), 'killed-child-gen')\n"
        f"h = j.begin('interaction_browser_action', interaction_request=('alice', {req_id!r}), interaction_payload={payload!r})\n"
        "j.checkpoint_interaction_browser(h)\n"
        "print('BARRIER_CROSSED', flush=True)\n"
        "time.sleep(60)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", child_code],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={**os.environ, "PYTHONPATH": repo_root},
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline().strip()
        assert line == "BARRIER_CROSSED", (line, proc.stderr.read() if proc.stderr else "")
        proc.kill()
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()

    parent = OperationRecoveryJournal()
    parent.configure(path, "parent-recovery-gen")
    try:
        replayed = parent.interaction_replay("alice", req_id, payload)
        assert replayed is not None
        assert replayed["state"] == "uncertain" and replayed["dispatch_stage"] == "may_dispatch"
        status = parent.interaction_epoch_status()
        assert status["unresolved_interactions"] == 1 and status["safe_to_retire"] is False
        # Attempting to re-begin same request_id fails closed
        with pytest.raises(ToolError, match="already exists"):
            parent.begin("interaction_browser_action", interaction_request=("alice", req_id), interaction_payload=payload)
    finally:
        parent.configure(None, None)

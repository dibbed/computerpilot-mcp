"""Bounded local typed plan interpreter over the same native interaction engine.

No scheduler, durable task ID, implicit approval, remote provider, or automatic
resume is introduced here. The caller owns surfaces and the existing recovery
runtime. This preview is not a replacement for durable WorkflowStore execution.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError, model_validator

from core.errors import ToolError
from core.interaction.actions import (
    BOOLEAN_PROPERTIES,
    CONFIRM_VERBS,
    PHYSICAL_VERBS,
    PRESS_KEYS,
    VALUE_VERBS,
    ActionReceipt,
    ActionRequest,
    Expectation,
    ExpectationProperty,
    Verb,
)
from core.interaction.engine import InteractionEngine
from core.interaction.models import Contract, Locator, SurfaceRef

Alias = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]
Text = Annotated[str, Field(max_length=10000)]


class LiteralText(Contract):
    kind: Literal["literal"] = "literal"
    text: Text


class OutputText(Contract):
    kind: Literal["output"] = "output"
    output: Alias


TextSource = Annotated[LiteralText | OutputText, Field(discriminator="kind")]


class PlanExpectation(Contract):
    locator: Locator
    property: ExpectationProperty
    equals: TextSource

    @model_validator(mode="after")
    def check_expected_value(self) -> PlanExpectation:
        if self.property in BOOLEAN_PROPERTIES and isinstance(self.equals, LiteralText) and self.equals.text not in {"true", "false"}:
            raise ValueError("Boolean expectations require true or false")
        return self


class ReadStep(Contract):
    kind: Literal["read"] = "read"
    surface: Alias
    locator: Locator
    output: Alias


class ActionStep(Contract):
    kind: Literal["act"] = "act"
    surface: Alias
    locator: Locator
    verb: Verb
    value: TextSource | None = None
    expected: PlanExpectation
    timeout_sec: Annotated[float, Field(gt=0, le=30, allow_inf_nan=False)] = 5.0

    @model_validator(mode="after")
    def check_value(self) -> ActionStep:
        if self.verb == "visual_click" or self.verb in PHYSICAL_VERBS:
            raise ValueError("Input pilot requires trusted local staging, not a replayable plan")
        if (self.verb in VALUE_VERBS) != (self.value is not None):
            raise ValueError("Value-bearing verbs require values; other verbs take none")
        if self.verb == "toggle" and isinstance(self.value, LiteralText) and self.value.text not in {"true", "false"}:
            raise ValueError("Toggle requires an explicit desired boolean state")
        if (
            self.verb in {"upload", "download", "save"} and isinstance(self.value, LiteralText)
            and not re.fullmatch(r"[a-f0-9]{64}", self.value.text)
        ):
            raise ValueError("File transfer requires a staged ticket or expected digest")
        if (self.verb in {"download", "save"}) != (self.expected.property == "file_sha256"):
            raise ValueError("Only downloads and saves use the exact file digest predicate")
        if self.verb in {"download", "save"} and self.expected.equals != self.value:
            raise ValueError("Download digest must match the exact expected state")
        if (self.verb in {"minimize", "restore"}) != (self.expected.property == "window_state"):
            raise ValueError("Window state predicate requires minimize or restore")
        if self.verb == "drag" and isinstance(self.value, LiteralText) and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", self.value.text):
            raise ValueError("Drag requires an explicit destination test ID")
        if self.verb in CONFIRM_VERBS and isinstance(self.value, LiteralText) and not 1 <= len(self.value.text) <= 1024:
            raise ValueError("Confirm requires the exact bounded dialog message")
        if self.verb == "press" and isinstance(self.value, LiteralText) and self.value.text not in PRESS_KEYS:
            raise ValueError("Press requires a supported single semantic key")
        return self


PlanStep = Annotated[ReadStep | ActionStep, Field(discriminator="kind")]


class PlanSpec(Contract):
    schema_version: Literal[1] = 1
    steps: Annotated[tuple[PlanStep, ...], Field(min_length=1, max_length=100)]
    deadline_sec: Annotated[float, Field(gt=0, le=300, allow_inf_nan=False)] = 60.0

    @model_validator(mode="after")
    def validate_references(self) -> PlanSpec:
        outputs: set[str] = set()
        for step in self.steps:
            if isinstance(step, ReadStep):
                if step.output in outputs:
                    raise ValueError("Duplicate output name")
                outputs.add(step.output)
            else:
                for source in (step.value, step.expected.equals):
                    if isinstance(source, OutputText) and source.output not in outputs:
                        raise ValueError("Output must refer to a preceding read step")
        return self


class ReadResult(Contract):
    output: Alias
    text: Text


REPAIRABLE_PRE_DISPATCH_EVIDENCE = frozenset({"interaction_stale_target", "interaction_target_changed"})


class PreDispatchWorkflowError(ToolError):
    """Internal proof that an admitted workflow action failed before dispatch."""


def observation_progress_digest(observation: Any, locator: Locator) -> str:
    """Canonical structural observation digest excluding volatile IDs and sensitive text."""
    nodes_payload: list[dict[str, Any] | str] = []
    for node in getattr(observation, "nodes", ()):
        if hasattr(node, "model_dump"):
            dumped = dict(node.model_dump(mode="json"))
            dumped.pop("ref", None)
            if dumped.get("sensitive"):
                for secret_key in ("name", "label", "text", "value"):
                    dumped[secret_key] = None
            nodes_payload.append(dumped)
        else:
            nodes_payload.append(type(node).__name__)
    payload = json.dumps(
        {
            "locator": locator.model_dump(mode="json"),
            "truncated": bool(getattr(observation, "truncated", False)),
            "nodes": nodes_payload,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class PlanResult(Contract):
    schema_version: Literal[1] = 1
    outcome: Literal["verified", "blocked", "uncertain"]
    completed_steps: Annotated[int, Field(ge=0, le=100)]
    reason: str | None = None
    receipts: tuple[ActionReceipt, ...] = ()
    reads: tuple[ReadResult, ...] = ()
    repairs_attempted: Annotated[int, Field(ge=0, le=2)] = 0


def _value(source: TextSource, outputs: Mapping[str, str]) -> str:
    return source.text if isinstance(source, LiteralText) else outputs[source.output]


async def _dispatch_and_record(
    engine: InteractionEngine,
    owner: str,
    ref: SurfaceRef,
    request: ActionRequest,
    deadline: float,
    dispatch: Callable[[ActionRequest, float], Awaitable[ActionReceipt]] | None,
) -> tuple[ActionReceipt | None, Literal["blocked", "uncertain"] | None, str | None, bool]:
    await engine.approve(owner, request)
    try:
        receipt = (
            await engine.act(owner, request) if dispatch is None
            else await dispatch(request, deadline - time.monotonic())
        )
        if dispatch is not None and receipt != await engine.verify(owner, request):
            raise ToolError("interaction_workflow_uncertain", "Dispatch result does not match the exact action receipt.")
    except ToolError as exc:
        # Dispatch may have completed before cleanup or receipt lookup failed.
        # Only prove no dispatch via an explicit not_dispatched receipt, internal
        # PreDispatchWorkflowError with verified absent receipt, or local pre-begin exit.
        live_receipt: ActionReceipt | None = None
        verified_absent = False
        try:
            live_receipt = await engine.receipt_status(owner, ref, request.request_id)
        except ToolError:
            try:
                live_receipt = await engine.verify(owner, request)
            except ToolError as verify_exc:
                verified_absent = verify_exc.code == "interaction_receipt_not_found"
        if live_receipt is not None:
            uncertain = live_receipt.outcome == "uncertain" or exc.code == "interaction_workflow_uncertain"
            repairable = (
                not uncertain
                and exc.code != "interaction_cleanup_failed"
                and live_receipt.outcome == "not_dispatched"
                and live_receipt.ledger_state == "not_dispatched"
                and not live_receipt.retry_allowed
                and live_receipt.evidence in REPAIRABLE_PRE_DISPATCH_EVIDENCE
            )
            return live_receipt, ("uncertain" if uncertain else "blocked"), exc.code, repairable
        if dispatch is None and verified_absent and exc.code != "interaction_cleanup_failed":
            outcome: Literal["blocked", "uncertain"] = "uncertain" if exc.code == "interaction_workflow_uncertain" else "blocked"
            return None, outcome, exc.code, exc.code in REPAIRABLE_PRE_DISPATCH_EVIDENCE
        if isinstance(exc, PreDispatchWorkflowError) and verified_absent:
            return None, "blocked", exc.code, exc.code in REPAIRABLE_PRE_DISPATCH_EVIDENCE
        return None, "uncertain", exc.code, False
    finally:
        engine.revoke_approval(owner, request)
    if receipt.outcome == "verified":
        return receipt, None, None, False
    repairable = (
        receipt.outcome == "not_dispatched"
        and receipt.ledger_state == "not_dispatched"
        and not receipt.retry_allowed
        and receipt.evidence in REPAIRABLE_PRE_DISPATCH_EVIDENCE
    )
    return receipt, ("uncertain" if receipt.outcome == "uncertain" else "blocked"), receipt.evidence, repairable


async def _execute_plan_step(
    engine: InteractionEngine,
    owner: str,
    ref: SurfaceRef,
    step: PlanStep,
    outputs: dict[str, str],
    deadline: float,
    approve: Callable[[ActionRequest], Awaitable[bool]],
    dispatch: Callable[[ActionRequest, float], Awaitable[ActionReceipt]] | None,
) -> tuple[str, ActionReceipt | None, Literal["blocked", "uncertain"] | None, str | None, str | None]:
    progress_sig = ""
    try:
        observation = await engine.observe(owner, ref)
        progress_sig = observation_progress_digest(observation, step.locator)
        if isinstance(step, ReadStep):
            node = await engine.read_observed(owner, ref, observation.snapshot_id, step.locator)
            outputs[step.output] = node.text or node.name
            return progress_sig, None, None, None, None
        target = await engine.find(owner, ref, observation.snapshot_id, step.locator)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return progress_sig, None, "blocked", "interaction_plan_deadline", None
        request = ActionRequest(
            request_id=uuid.uuid4().hex,
            target=target,
            verb=step.verb,
            value=_value(step.value, outputs) if step.value is not None else None,
            expected=Expectation(
                locator=step.expected.locator, property=step.expected.property, equals=_value(step.expected.equals, outputs),
            ),
            timeout_sec=min(step.timeout_sec, remaining),
        )
        try:
            approved = await asyncio.wait_for(approve(request), timeout=max(0, deadline - time.monotonic()))
        except TimeoutError:
            return progress_sig, None, "blocked", "interaction_plan_deadline", None
        if approved is not True:
            return progress_sig, None, "blocked", "interaction_approval_required", None
        if time.monotonic() + request.timeout_sec > deadline:
            return progress_sig, None, "blocked", "interaction_plan_deadline", None
        receipt, outcome, reason, repairable = await _dispatch_and_record(
            engine, owner, ref, request, deadline, dispatch,
        )
        evidence_code = (
            (receipt.evidence if receipt is not None else reason) if repairable else None
        )
        return progress_sig, receipt, outcome, reason, evidence_code
    except ValidationError:
        return progress_sig, None, "blocked", "interaction_invalid_action_input", None
    except ToolError as exc:
        evidence_code = exc.code if exc.code in REPAIRABLE_PRE_DISPATCH_EVIDENCE else None
        return progress_sig, None, "blocked", exc.code, evidence_code


async def _run_plan_loop(
    engine: InteractionEngine,
    owner: str,
    plan: PlanSpec,
    surfaces: Mapping[str, SurfaceRef],
    *,
    approve: Callable[[ActionRequest], Awaitable[bool]],
    dispatch: Callable[[ActionRequest, float], Awaitable[ActionReceipt]] | None,
    max_repairs: int,
) -> PlanResult:
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        raise ToolError("interaction_repair_budget", "Bounded plan repair limit must be between 0 and 2.")
    refs = dict(surfaces)
    if any(step.surface not in refs or refs[step.surface].owner != owner for step in plan.steps):
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_plan_scope")
    deadline = time.monotonic() + plan.deadline_sec
    outputs: dict[str, str] = {}
    receipts: list[ActionReceipt] = []
    completed = 0
    repairs = 0

    def build_result(outcome: Literal["verified", "blocked", "uncertain"], reason: str | None = None) -> PlanResult:
        return PlanResult(
            outcome=outcome,
            reason=reason,
            completed_steps=completed,
            receipts=tuple(receipts),
            reads=tuple(ReadResult(output=key, text=value) for key, value in outputs.items()),
            repairs_attempted=repairs,
        )

    for idx, step in enumerate(plan.steps):
        seen_signatures: set[tuple[int, str, str]] = set()
        while True:
            if time.monotonic() >= deadline:
                return build_result("blocked", "interaction_plan_deadline")
            progress_sig, receipt, fail_outcome, fail_reason, evidence_code = await _execute_plan_step(
                engine, owner, refs[step.surface], step, outputs, deadline, approve, dispatch,
            )
            if receipt is not None:
                receipts.append(receipt)
            if fail_outcome is None:
                completed += 1
                break
            if receipt is not None and receipt.outcome == "verified":
                completed += 1
            if max_repairs <= 0 or evidence_code not in REPAIRABLE_PRE_DISPATCH_EVIDENCE:
                return build_result(fail_outcome, fail_reason)
            sig = (idx, progress_sig, evidence_code)
            if sig in seen_signatures:
                return build_result("blocked", "interaction_repair_no_progress")
            if repairs >= max_repairs:
                return build_result("blocked", "interaction_repair_exhausted")
            seen_signatures.add(sig)
            repairs += 1
    return build_result("verified")


async def run_plan(
    engine: InteractionEngine,
    owner: str,
    plan: PlanSpec,
    surfaces: Mapping[str, SurfaceRef],
    *,
    approve: Callable[[ActionRequest], Awaitable[bool]],
    dispatch: Callable[[ActionRequest, float], Awaitable[ActionReceipt]] | None = None,
    max_repairs: int = 0,
) -> PlanResult:
    """Execute a caller-bound plan once, or with opt-in pre-dispatch repair (0..2)."""
    return await _run_plan_loop(
        engine, owner, plan, surfaces, approve=approve, dispatch=dispatch, max_repairs=max_repairs,
    )


async def run_plan_with_repair(
    engine: InteractionEngine,
    owner: str,
    plan: PlanSpec,
    surfaces: Mapping[str, SurfaceRef],
    *,
    approve: Callable[[ActionRequest], Awaitable[bool]],
    dispatch: Callable[[ActionRequest, float], Awaitable[ActionReceipt]] | None = None,
    max_repairs: int = 2,
) -> PlanResult:
    """Execute a caller-bound plan with strictly bounded pre-dispatch target repair.

    Only ``not_dispatched`` failures caused by pre-dispatch target staleness or
    mutation trigger fresh observation, re-binding, a fresh ``request_id``, and
    explicit re-approval up to ``max_repairs`` (``<= 2``). Post-dispatch,
    uncertain, approval-denied, or zero-progress failures stop immediately.
    """
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        raise ToolError("interaction_repair_budget", "Bounded plan repair limit must be between 0 and 2.")
    return await _run_plan_loop(engine, owner, plan, surfaces, approve=approve, dispatch=dispatch, max_repairs=max_repairs)

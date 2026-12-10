"""Bounded local typed plan interpreter over the same native interaction engine.

No scheduler, durable task ID, implicit approval, remote provider, or automatic
resume is introduced here. The caller owns surfaces and the existing recovery
runtime. This preview is not a replacement for durable WorkflowStore execution.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Annotated, Literal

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


class PlanResult(Contract):
    schema_version: Literal[1] = 1
    outcome: Literal["verified", "blocked", "uncertain"]
    completed_steps: Annotated[int, Field(ge=0, le=100)]
    reason: str | None = None
    receipts: tuple[ActionReceipt, ...] = ()
    reads: tuple[ReadResult, ...] = ()


def _value(source: TextSource, outputs: Mapping[str, str]) -> str:
    return source.text if isinstance(source, LiteralText) else outputs[source.output]


async def run_plan(
    engine: InteractionEngine,
    owner: str,
    plan: PlanSpec,
    surfaces: Mapping[str, SurfaceRef],
    *,
    approve: Callable[[ActionRequest], Awaitable[bool]],
    dispatch: Callable[[ActionRequest, float], Awaitable[ActionReceipt]] | None = None,
) -> PlanResult:
    """Execute a caller-bound plan once; stop at the first unverified action.

    Approval is supplied by trusted local application code for each exact live
    ActionRequest; a plan or model output cannot grant its own authority.
    The cooperative deadline is checked between awaits; native COM work may
    outlive a deadline and is not reported as cancelled while still in flight.
    """
    refs = dict(surfaces)
    # Validate the entire surface scope before executing any step.
    for step in plan.steps:
        if step.surface not in refs or refs[step.surface].owner != owner:
            return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_plan_scope")
    deadline = time.monotonic() + plan.deadline_sec
    outputs: dict[str, str] = {}
    receipts: list[ActionReceipt] = []
    completed = 0

    def result(outcome: Literal["verified", "blocked", "uncertain"], reason: str | None = None) -> PlanResult:
        return PlanResult(
            outcome=outcome,
            reason=reason,
            completed_steps=completed,
            receipts=tuple(receipts),
            reads=tuple(ReadResult(output=key, text=value) for key, value in outputs.items()),
        )

    for step in plan.steps:
        if time.monotonic() >= deadline:
            return result("blocked", "interaction_plan_deadline")
        ref = refs[step.surface]
        try:
            observation = await engine.observe(owner, ref)
            if isinstance(step, ReadStep):
                node = await engine.read_observed(owner, ref, observation.snapshot_id, step.locator)
                outputs[step.output] = node.text or node.name
            else:
                target = await engine.find(owner, ref, observation.snapshot_id, step.locator)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return result("blocked", "interaction_plan_deadline")
                request = ActionRequest(
                    request_id=uuid.uuid4().hex,
                    target=target,
                    verb=step.verb,
                    value=_value(step.value, outputs) if step.value is not None else None,
                    expected=Expectation(
                        locator=step.expected.locator, property=step.expected.property, equals=_value(step.expected.equals, outputs)
                    ),
                    timeout_sec=min(step.timeout_sec, remaining),
                )
                try:
                    approved = await asyncio.wait_for(approve(request), timeout=max(0, deadline - time.monotonic()))
                except TimeoutError:
                    return result("blocked", "interaction_plan_deadline")
                if approved is not True:
                    return result("blocked", "interaction_approval_required")
                if time.monotonic() + request.timeout_sec > deadline:
                    return result("blocked", "interaction_plan_deadline")
                await engine.approve(owner, request)
                try:
                    receipt = (
                        await engine.act(owner, request) if dispatch is None
                        else await dispatch(request, deadline - time.monotonic())
                    )
                    if dispatch is not None and receipt != await engine.verify(owner, request):
                        raise ToolError("interaction_workflow_uncertain", "Dispatch result does not match the exact action receipt.")
                except ToolError as exc:
                    # Dispatch may have completed before cleanup failed. Preserve
                    # the recorded outcome and never replay the action.
                    try:
                        receipt = await engine.receipt_status(owner, ref, request.request_id)
                    except ToolError:
                        return result("uncertain" if exc.code == "interaction_workflow_uncertain" else "blocked", exc.code)
                    receipts.append(receipt)
                    if receipt.outcome == "verified":
                        completed += 1
                    uncertain = receipt.outcome == "uncertain" or exc.code == "interaction_workflow_uncertain"
                    return result("uncertain" if uncertain else "blocked", exc.code)
                finally:
                    engine.revoke_approval(owner, request)
                receipts.append(receipt)
                if receipt.outcome != "verified":
                    return result("uncertain" if receipt.outcome == "uncertain" else "blocked", receipt.evidence)
        except ValidationError:
            return result("blocked", "interaction_invalid_action_input")
        except ToolError as exc:
            return result("blocked", exc.code)
        completed += 1
    return result("verified")

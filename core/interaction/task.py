"""Bounded dynamic action tasks on the existing durable WorkflowStore.

The task definition contains only opaque exact plan bindings and surface IDs.
Targets are resolved under the existing admission immediately before each
effect, and exact receipt evidence is persisted before crossing its dispatch
barrier. Strict tasks resume in the same live epoch; opt-in profiled tasks
may rebind only after exact checkpoint review. No unknown-effect retry or
persistent raw input is admitted.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from typing import Any, NoReturn

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.concurrency import await_settled
from core.interaction.engine import InteractionEngine
from core.interaction.models import SurfaceRef
from core.interaction.plan import (
    REPAIRABLE_PRE_DISPATCH_EVIDENCE,
    ActionStep,
    LiteralText,
    PlanSpec,
    PlanStep,
    ReadStep,
    TextSource,
    observation_progress_digest,
)
from core.interaction.recipe_catalog import RecipeScope
from core.interaction.recipe_runtime import reviewed_scopes
from core.recovery import OPERATION_RECOVERY
from core.resource_claims import ResourceClaim, canonical_claims, current_resource_capability, validate_resource_capability
from core.workflow_actions import (
    DYNAMIC_INTERACTION_ACTIONS,
    ActionCancelled,
    ActionContext,
    PreDispatchRepairError,
    SideEffectUncertain,
    derive_action_resource_claims,
)
from core.workflow_executor import NATIVE_ONLY_ROUTING, WorkflowExecutor
from core.workflow_models import StepDefinition, WorkflowDefinition, WorkflowState
from core.workflow_store import WorkflowStore

REVIEWED_ACTION_PREPARATION_SECONDS = 45.0


def task_request_id(owner: str, task_id: str, index: int) -> str:
    """Deterministic request_id binding one owner, task_id, and step index."""
    return hashlib.sha256(f"interaction-plan-action-v1\0{owner}\0{task_id}\0{index}".encode()).hexdigest()[:32]


def task_attempt_request_id(owner: str, task_id: str, index: int, repair_attempt: int) -> str:
    """Deterministic per-attempt request_id correlated to one logical task step."""
    if repair_attempt <= 0:
        return task_request_id(owner, task_id, index)
    return hashlib.sha256(
        f"interaction-plan-action-v1\0{owner}\0{task_id}\0{index}\0repair\0{repair_attempt}".encode(),
    ).hexdigest()[:32]


def task_idempotency_key(owner: str, task_id: str) -> str:
    """Canonical WorkflowStore idempotency key for a durable interaction task."""
    return "interaction-plan-" + hashlib.sha256(f"interaction-plan-task-v1\0{owner}\0{task_id}".encode()).hexdigest()


def _definition(
    owner: str, task_id: str, plan: PlanSpec, surfaces: Mapping[str, SurfaceRef],
    *, scopes: Mapping[str, RecipeScope] | None = None, profile_digest: str | None = None,
) -> WorkflowDefinition:
    if not re.fullmatch(r"[a-f0-9]{32}", task_id):
        raise ToolError("interaction_task_id", "Task ID must be an opaque hexadecimal ID.")
    if not 1 <= len(plan.steps) <= 16 or set(surfaces) != {step.surface for step in plan.steps}:
        raise ToolError("interaction_task_scope", "Task requires 1..16 steps and exactly the declared surfaces.")
    if any(ref.owner != owner for ref in surfaces.values()):
        raise ToolError("interaction_wrong_owner", "Task surfaces do not match the caller.")
    if scopes is not None and (set(scopes) != set(surfaces) or any(scope.kind != surfaces[a].kind for a, scope in scopes.items())):
        raise ToolError("interaction_task_scope", "Reviewed profile scopes must match the exact task aliases.")
    if profile_digest is not None and (scopes is not None or not re.fullmatch(r"[a-f0-9]{64}", profile_digest)):
        raise ToolError("interaction_task_scope", "Invalid reviewed profile digest.")
    payload = json.dumps({
        "protocol": (
            "dynamic-task-v4-profile" if profile_digest is not None else "dynamic-task-v2" if scopes is not None else "dynamic-task-v1"
        ),
        **({"profile_digest": profile_digest} if profile_digest is not None else {}),
        "plan": plan.model_dump(mode="json"),
        "surfaces": {alias: scope.model_dump(mode="json") for alias, scope in scopes.items()} if scopes is not None
        else {alias: ref.model_dump(mode="json") for alias, ref in surfaces.items()},
    }, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    digest = OPERATION_RECOVERY.interaction_binding_digest(owner, task_id, payload)
    steps = []
    for index, step in enumerate(plan.steps):
        ref = surfaces[step.surface]
        request_id = task_request_id(owner, task_id, index)
        scope_id = ref.surface_id if scopes is None else hashlib.sha256(
            f"interaction-rebind-scope-v2\0{owner}\0{task_id}\0{step.surface}".encode(),
        ).hexdigest()[:32]
        arguments = {"owner": owner, "request_id": request_id, "digest": digest,
                     "surface_id": scope_id, "surface_kind": ref.kind}
        steps.append(StepDefinition(
            name="Dynamic native action" if isinstance(step, ActionStep) else "Dynamic native read",
            action="interaction_plan_action" if isinstance(step, ActionStep) else "interaction_plan_read",
            arguments=arguments, timeout_sec=(
                min(60.0, step.timeout_sec + (REVIEWED_ACTION_PREPARATION_SECONDS if profile_digest is not None else 15))
                if isinstance(step, ActionStep) else 15
            ), max_retries=0,
            step_id=f"act{index}", depends_on=(f"act{index-1}",) if index else (),
            postcondition={"kind": "interaction_pending", "expected": {}} if isinstance(step, ActionStep) else None,
        ))
    return WorkflowDefinition(name="Reviewed rebindable native task" if scopes is not None else "Dynamic native interaction task",
                              steps=tuple(steps), execution_mode="dag", max_parallel_steps=1, total_timeout_sec=plan.deadline_sec)


def create_plan_task(
    store: WorkflowStore, owner: str, task_id: str, plan: PlanSpec, surfaces: Mapping[str, SurfaceRef],
    *, profile_digest: str | None = None,
) -> dict[str, Any]:
    plan = PlanSpec.model_validate_json(plan.model_dump_json())
    definition = _definition(owner, task_id, plan, surfaces, profile_digest=profile_digest)
    return store.create(definition, idempotency_key=task_idempotency_key(owner, task_id), initial_state=WorkflowState.QUEUED)


async def create_rebindable_plan_task(
    store: WorkflowStore, engine: InteractionEngine, owner: str, task_id: str, plan: PlanSpec,
    surfaces: Mapping[str, SurfaceRef], versions: Mapping[str, str], *, consent: bool = False,
) -> dict[str, Any]:
    """Trusted local opt-in. The immutable definition binds reviewed native profiles, not old handles."""
    if consent is not True:
        raise ToolError("interaction_rebind_consent", "Creating a rebindable task requires explicit operator review.")
    plan = PlanSpec.model_validate_json(plan.model_dump_json())
    refs = dict(surfaces)
    scopes = await reviewed_scopes(engine, owner, refs, dict(versions))
    definition = _definition(owner, task_id, plan, refs, scopes=scopes)
    return store.create(definition, idempotency_key=task_idempotency_key(owner, task_id), initial_state=WorkflowState.QUEUED)


def plan_task_status(store: WorkflowStore, owner: str, workflow_id: str) -> dict[str, Any]:
    definition = store.execution_definition(workflow_id)
    if not definition.steps or any(
        step.action not in DYNAMIC_INTERACTION_ACTIONS or step.arguments.get("owner") != owner for step in definition.steps
    ):
        raise ToolError("interaction_wrong_owner", "Workflow is not a dynamic interaction task of this owner.")
    return store.get(workflow_id)


def lookup_plan_task(store: WorkflowStore, owner: str, task_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[a-f0-9]{32}", task_id):
        raise ToolError("interaction_task_id", "Task ID must be an opaque hexadecimal ID.")
    workflow_id = store.find_idempotent_workflow(task_idempotency_key(owner, task_id))
    if workflow_id is None:
        raise ToolError("interaction_task_not_found", "No task matches this exact owner and task ID.")
    return plan_task_status(store, owner, workflow_id)


def cancel_plan_task(store: WorkflowStore, owner: str, workflow_id: str, expected_version: int) -> dict[str, Any]:
    plan_task_status(store, owner, workflow_id)
    return store.request_cancel(workflow_id, expected_version, reason="interaction task cancellation")


def task_remaining_deadline(status: Mapping[str, Any], plan: PlanSpec) -> float:
    """Return remaining seconds against original task creation timestamp without resetting budget."""
    elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(status["created_at"])).total_seconds()
    if elapsed < 0 or elapsed >= plan.deadline_sec:
        raise ToolError("interaction_task_deadline", "Durable task deadline has expired or clock moved backwards.")
    return plan.deadline_sec - elapsed


def _deadline(status: Mapping[str, Any], plan: PlanSpec) -> float:
    return time.monotonic() + task_remaining_deadline(status, plan)


class _TaskAdapter:
    def __init__(
        self, store: WorkflowStore, engine: InteractionEngine, owner: str, workflow_id: str, definition: WorkflowDefinition,
        plan: PlanSpec, surfaces: Mapping[str, SurfaceRef], deadline: float, approve: Callable[[ActionRequest], Awaitable[bool]],
        *, task_id: str = "", rebind: bool = False, scope_guard: Callable[[SurfaceRef], Awaitable[None]] | None = None,
        max_repairs: int = 0,
    ) -> None:
        self.scope_guard = scope_guard
        self.store, self.engine, self.owner, self.workflow_id = store, engine, owner, workflow_id
        self.task_id, self.max_repairs = task_id, max_repairs
        self.surfaces, self.deadline, self.approve = surfaces, deadline, approve
        self.loop = asyncio.get_running_loop()
        self.bindings = {step.arguments["request_id"]: (step, plan_step, index)
                         for index, (step, plan_step) in enumerate(zip(definition.steps, plan.steps, strict=True))}
        self.prepared: dict[tuple[str, int], tuple[ActionRequest, int]] = {}
        self.outputs: dict[str, str] = {}
        self.rebind = rebind
        self.definition, self.plan = definition, plan
        self.rebind_prefix: tuple[dict[str, Any], ...] = ()
        self.rebind_pending = False
        self.repair_lock = threading.Lock()
        self.last_progress: dict[str, str] = {}
        operations = store.list_operations(workflow_id, limit=500)["items"]
        self.repairs_used = sum(max(0, int(op.get("attempt_generation") or 1) - 1) for op in operations)
        self.seen_signatures: dict[int, set[str]] = {}
        for op in operations:
            sig = (op.get("evidence") or {}).get("progress_signature")
            if isinstance(sig, str) and sig:
                self.seen_signatures.setdefault(int(op["step_index"]), set()).add(sig)

    def live_claims(self, definition: StepDefinition) -> tuple[ResourceClaim, ...]:
        bound = self.bindings.get(definition.arguments["request_id"])
        if bound is None or bound[0] != definition:
            raise ToolError("interaction_workflow_conflict", "Resource admission does not match the reviewed task.")
        refs = tuple(self.surfaces.values()) if self.rebind else (self.surfaces[bound[1].surface],)
        claims: list[ResourceClaim] = []
        for ref in refs:
            args = {**definition.arguments, "surface_id": ref.surface_id, "surface_kind": ref.kind}
            claims.extend(derive_action_resource_claims(definition.action, args, definition.postcondition))
        return canonical_claims(claims)

    def _bound(self, arguments: dict[str, Any], context: ActionContext) -> tuple[StepDefinition, PlanStep, int]:
        request_id = arguments.get("request_id")
        bound = self.bindings.get(request_id) if isinstance(request_id, str) else None
        if context.workflow_id != self.workflow_id or bound is None or arguments != bound[0].arguments:
            raise ToolError("interaction_workflow_conflict", "Local task adapter received a different workflow binding.")
        definition, step, step_index = bound
        capability = current_resource_capability()
        if capability is None:
            raise ToolError("interaction_admission_required", "An active workflow resource claim is required.")
        baseline = derive_action_resource_claims(definition.action, definition.arguments, definition.postcondition)
        claims = canonical_claims((*baseline, *self.live_claims(definition)))
        validate_resource_capability(capability, claims, self.store)
        return definition, step, step_index

    def _remaining(self, limit: float) -> float:
        remaining = min(limit, self.deadline - time.monotonic())
        if remaining <= 0:
            raise ToolError("interaction_task_deadline", "Durable task deadline expired.")
        return remaining

    def _value(self, source: TextSource) -> str:
        if isinstance(source, LiteralText):
            return source.text
        if source.output not in self.outputs:
            raise ToolError("interaction_task_output_missing", "A preceding exact read output is required.")
        return self.outputs[source.output]

    async def _review_scope(self, ref: SurfaceRef) -> None:
        if self.scope_guard is not None:
            await asyncio.wait_for(self.scope_guard(ref), timeout=self._remaining(15))

    async def _read(self, step: ReadStep, request_id: str) -> dict[str, Any]:
        ref = self.surfaces[step.surface]
        await self._review_scope(ref)
        snapshot = await self.engine.observe(self.owner, ref)
        node = await self.engine.read_observed(self.owner, ref, snapshot.snapshot_id, step.locator)
        await self._review_scope(ref)
        value = node.text or node.name
        digest = OPERATION_RECOVERY.interaction_binding_digest(self.owner, request_id, b"dynamic-read-v1\0" + value.encode())
        self.outputs[step.output] = value
        return {"output_digest": digest}

    async def restore_reads(
        self, definition: WorkflowDefinition, plan: PlanSpec, *, operations: tuple[dict[str, Any], ...] | None = None,
    ) -> None:
        # Only read-only operations are repeated. Any changed data blocks
        # continuation instead of silently substituting a new input.
        if operations is None:
            operations = tuple(self.store.list_operations(self.workflow_id, limit=500)["items"])
        for operation in operations:
            if operation["state"] != "succeeded":
                continue
            index = operation["step_index"]
            step = plan.steps[index]
            if not isinstance(step, ReadStep):
                continue
            previous = self.store.get_operation(operation["operation_id"]).get("result") or {}
            digest = previous.get("output_digest")
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ToolError("interaction_task_output_missing", "A completed read lacks an authenticated checkpoint.")
            result = await asyncio.wait_for(self._read(step, definition.steps[index].arguments["request_id"]),
                                            timeout=self._remaining(15))
            if not hmac.compare_digest(result["output_digest"], digest):
                raise ToolError("interaction_task_output_changed", "A previously read output changed; continuation requires review.")

    def _expectation(self, step: ActionStep) -> Expectation:
        return Expectation(locator=step.expected.locator, property=step.expected.property, equals=self._value(step.expected.equals))

    async def restore_checkpoints(self, definition: WorkflowDefinition, plan: PlanSpec) -> None:
        operations = self.store.list_operations(self.workflow_id, limit=500)["items"]
        if any(op["state"] not in {"created", "succeeded"} for op in operations):
            raise ToolError("interaction_task_state", "Only fully settled task checkpoints can be rebound.")
        complete = [op for op in operations if op["state"] == "succeeded"]
        if [op["step_index"] for op in complete] != list(range(len(complete))):
            raise ToolError("interaction_task_state", "Completed task checkpoints are not a contiguous prefix.")
        self.rebind_prefix = tuple(complete)
        self.rebind_pending = bool(complete)
        await self._verify_rebind_prefix()

    async def _verify_rebind_prefix(self) -> None:
        definition, plan = self.definition, self.plan
        await self.restore_reads(definition, plan, operations=self.rebind_prefix)
        for op in self.rebind_prefix:
            index = op["step_index"]
            step = plan.steps[index]
            if not isinstance(step, ActionStep):
                continue
            exact = self.store.get_operation(op["operation_id"])
            if exact.get("state") != "succeeded":
                raise ToolError("interaction_task_checkpoint_unverified", "A completed checkpoint is no longer settled.")
            condition = exact.get("postcondition") or {}
            binding = condition.get("expected") or {}
            if condition.get("kind") != "interaction_receipt" or set(binding) != {"owner", "request_id", "digest"}:
                raise ToolError("interaction_task_checkpoint_unverified", "A completed action lacks exact receipt evidence.")
            valid_ids = (
                {task_attempt_request_id(self.owner, self.task_id, index, attempt) for attempt in range(3)}
                if self.task_id else {definition.steps[index].arguments["request_id"]}
            )
            if binding["owner"] != self.owner or binding["request_id"] not in valid_ids:
                raise ToolError("interaction_task_checkpoint_unverified", "The receipt does not match the completed task step.")
            receipt = OPERATION_RECOVERY.interaction_receipt_evidence(**binding)
            if receipt.get("conclusive") is not True or receipt.get("satisfied") is not True:
                raise ToolError("interaction_task_checkpoint_unverified", "A completed action lacks authenticated durable proof.")
            ref = self.surfaces[step.surface]
            matched = await asyncio.wait_for(self.engine.check_checkpoint(self.owner, ref, self._expectation(step)),
                                             timeout=self._remaining(15))
            if matched is not True:
                raise ToolError("interaction_task_checkpoint_changed", "Completed action state changed; do not replay or continue.")

    def _attempt_request_id(self, definition: StepDefinition, step_index: int, context: ActionContext) -> str:
        repair_attempt = max(0, context.attempt_generation - 1)
        if self.max_repairs <= 0 or repair_attempt <= 0 or not self.task_id:
            return str(definition.arguments["request_id"])
        return task_attempt_request_id(self.owner, self.task_id, step_index, repair_attempt)

    def _maybe_raise_repair(
        self, step_index: int, code: str, request_id: str | None, progress_sig: str, *, absent_ok: bool = False,
    ) -> NoReturn:
        if self.max_repairs <= 0:
            raise ToolError(code, "Bounded task repair is disabled.")
        sig = f"{step_index}:{code}:{progress_sig}"
        with self.repair_lock:
            seen = self.seen_signatures.setdefault(step_index, set())
            if sig in seen:
                raise PreDispatchRepairError(
                    "interaction_repair_no_progress", progress_signature=sig, request_id=request_id,
                    absent_ok=absent_ok, retryable=False,
                )
            if self.repairs_used >= self.max_repairs:
                raise PreDispatchRepairError(
                    "interaction_repair_exhausted", progress_signature=sig, request_id=request_id,
                    absent_ok=absent_ok, retryable=False,
                )
            seen.add(sig)
            self.repairs_used += 1
        raise PreDispatchRepairError(code, progress_signature=sig, request_id=request_id, absent_ok=absent_ok)

    async def _prepare(
        self, step: ActionStep, step_index: int, request_id: str, timeout_sec: float, context: ActionContext,
    ) -> ActionRequest:
        end = time.monotonic() + self._remaining(timeout_sec)
        ref = self.surfaces[step.surface]
        if context.is_cancel_requested():
            raise ActionCancelled("Task cancelled before preparation.")
        await self._review_scope(ref)
        if self.rebind_pending:
            # The existing workflow now owns claims for every reviewed live
            # surface. Check the original prefix again before resolving the
            # first new effect. No old action is dispatched.
            await self._verify_rebind_prefix()
            self.rebind_pending = False
        progress_sig = ""
        try:
            snapshot = await self.engine.observe(self.owner, ref)
            progress_sig = observation_progress_digest(snapshot, step.locator)
            self.last_progress[context.operation_id] = progress_sig
            target = await self.engine.find(self.owner, ref, snapshot.snapshot_id, step.locator)
        except ToolError as exc:
            if self.max_repairs > 0 and progress_sig and exc.code in REPAIRABLE_PRE_DISPATCH_EVIDENCE:
                self._maybe_raise_repair(step_index, exc.code, None, progress_sig)
            raise
        request = ActionRequest(
            request_id=request_id, target=target, verb=step.verb,
            value=self._value(step.value) if step.value is not None else None,
            expected=self._expectation(step),
            timeout_sec=step.timeout_sec,
        )
        if await self.approve(request) is not True:
            raise ToolError("interaction_approval_required", "A fresh exact local approval is required.")
        await self._review_scope(ref)
        if context.is_cancel_requested():
            raise ActionCancelled("Task cancelled before dispatch.")
        if end - time.monotonic() <= request.timeout_sec:
            raise ToolError("interaction_task_deadline", "Insufficient budget for the approved native action.")
        await self.engine.approve(self.owner, request)
        self.prepared[(context.operation_id, context.attempt_generation)] = (request, step_index)
        return request

    def prepare(
        self, arguments: dict[str, Any], timeout_sec: float, context: ActionContext,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        definition, step, step_index = self._bound(arguments, context)
        if not isinstance(step, ActionStep):
            raise ToolError("interaction_workflow_conflict", "Dynamic preparation requires an action.")
        request_id = self._attempt_request_id(definition, step_index, context)
        future = asyncio.run_coroutine_threadsafe(
            asyncio.wait_for(self._prepare(step, step_index, request_id, timeout_sec, context),
                             timeout=self._remaining(timeout_sec)), self.loop,
        )
        request = future.result()
        digest = OPERATION_RECOVERY.interaction_binding_digest(self.owner, request.request_id, request.model_dump_json().encode())
        binding = {"owner": self.owner, "request_id": request.request_id, "digest": digest}
        return {"kind": "interaction_receipt", "expected": binding}, {"interaction_binding": binding}

    async def _act(
        self, step_index: int, request: ActionRequest, timeout_sec: float, context: ActionContext,
    ) -> dict[str, Any]:
        await self._review_scope(request.target.surface)
        if context.is_cancel_requested() or self._remaining(timeout_sec) < request.timeout_sec:
            raise ActionCancelled("Task stopped before native dispatch.")
        try:
            receipt = await asyncio.wait_for(self.engine.act(self.owner, request), timeout=self._remaining(timeout_sec))
        except ToolError as exc:
            if self.max_repairs > 0 and exc.code in REPAIRABLE_PRE_DISPATCH_EVIDENCE:
                progress_sig = self.last_progress.get(context.operation_id, "")
                verified_absent = False
                prior = None
                try:
                    prior = await self.engine.verify(self.owner, request)
                except ToolError as verify_exc:
                    verified_absent = verify_exc.code == "interaction_receipt_not_found"
                if (
                    prior is not None
                    and prior.outcome == "not_dispatched"
                    and prior.ledger_state == "not_dispatched"
                    and not prior.retry_allowed
                    and prior.evidence in REPAIRABLE_PRE_DISPATCH_EVIDENCE
                ):
                    self._maybe_raise_repair(step_index, prior.evidence, prior.request_id, progress_sig)
                if verified_absent:
                    self._maybe_raise_repair(step_index, exc.code, request.request_id, progress_sig, absent_ok=True)
                raise SideEffectUncertain("Native effect outcome could not be proven pre-dispatch.") from exc
            raise
        finally:
            self.prepared.pop((context.operation_id, context.attempt_generation), None)
            self.engine.revoke_approval(self.owner, request)
        if receipt.outcome == "verified":
            return {"request_id": receipt.request_id, "digest": receipt.digest, "outcome": receipt.outcome}
        if (
            self.max_repairs > 0
            and receipt.outcome == "not_dispatched"
            and receipt.ledger_state == "not_dispatched"
            and not receipt.retry_allowed
            and receipt.evidence in REPAIRABLE_PRE_DISPATCH_EVIDENCE
        ):
            self._maybe_raise_repair(
                step_index, receipt.evidence, receipt.request_id, self.last_progress.get(context.operation_id, ""),
            )
        if receipt.outcome == "not_dispatched":
            raise ToolError(receipt.evidence or "interaction_not_dispatched", "Native effect did not execute safely.")
        raise SideEffectUncertain("Native effect did not produce a verified receipt.")

    def dispatch(self, arguments: dict[str, Any], timeout_sec: float, context: ActionContext) -> dict[str, Any]:
        definition, step, step_index = self._bound(arguments, context)
        if isinstance(step, ReadStep):
            if context.is_cancel_requested():
                raise ActionCancelled("Task cancelled before read.")
            read_future = asyncio.run_coroutine_threadsafe(
                asyncio.wait_for(self._read(step, definition.arguments["request_id"]), timeout=self._remaining(timeout_sec)), self.loop,
            )
            return read_future.result()
        prepared = self.prepared.get((context.operation_id, context.attempt_generation))
        expected_id = self._attempt_request_id(definition, step_index, context)
        if prepared is None or prepared[0].request_id != expected_id or prepared[1] != step_index:
            raise ToolError("interaction_workflow_conflict", "Dynamic request was not prepared under this attempt.")
        request = prepared[0]
        future = asyncio.run_coroutine_threadsafe(self._act(step_index, request, timeout_sec, context), self.loop)
        return future.result()

    def revoke(self) -> None:
        for request, _ in self.prepared.values():
            self.engine.revoke_approval(self.owner, request)


async def run_plan_task(
    store: WorkflowStore, engine: InteractionEngine, owner: str, task_id: str, workflow_id: str,
    plan: PlanSpec, surfaces: Mapping[str, SurfaceRef], *, approve: Callable[[ActionRequest], Awaitable[bool]],
    pause_after: int | None = None, profile_digest: str | None = None,
    scope_guard: Callable[[SurfaceRef], Awaitable[None]] | None = None,
    max_repairs: int = 0,
) -> dict[str, Any]:
    if (profile_digest is None) != (scope_guard is None):
        raise ToolError("interaction_task_scope", "Reviewed profile task requires its exact live context guard.")
    plan = PlanSpec.model_validate_json(plan.model_dump_json())
    refs = dict(surfaces)
    definition = _definition(owner, task_id, plan, refs, profile_digest=profile_digest)
    return await _run_bound_task(store, engine, owner, workflow_id, plan, refs, definition, approve, pause_after,
                                 task_id=task_id, scope_guard=scope_guard, max_repairs=max_repairs)


async def run_rebindable_plan_task(
    store: WorkflowStore, engine: InteractionEngine, owner: str, task_id: str, workflow_id: str,
    plan: PlanSpec, surfaces: Mapping[str, SurfaceRef], versions: Mapping[str, str],
    *, approve: Callable[[ActionRequest], Awaitable[bool]], consent: bool = False, pause_after: int | None = None,
    max_repairs: int = 0,
) -> dict[str, Any]:
    """Resume only an explicitly reviewed fresh binding with every prior checkpoint still proven."""
    if consent is not True:
        raise ToolError("interaction_rebind_consent", "Rebinding a task requires explicit operator review.")
    plan = PlanSpec.model_validate_json(plan.model_dump_json())
    refs, reviewed = dict(surfaces), dict(versions)
    scopes = await reviewed_scopes(engine, owner, refs, reviewed)
    definition = _definition(owner, task_id, plan, refs, scopes=scopes)

    async def confirm(request: ActionRequest) -> bool:
        if await reviewed_scopes(engine, owner, refs, reviewed) != scopes:
            return False
        if await approve(request) is not True:
            return False
        return await reviewed_scopes(engine, owner, refs, reviewed) == scopes

    return await _run_bound_task(store, engine, owner, workflow_id, plan, refs, definition, confirm, pause_after,
                                 task_id=task_id, rebind=True, max_repairs=max_repairs)


async def _run_bound_task(
    store: WorkflowStore, engine: InteractionEngine, owner: str, workflow_id: str, plan: PlanSpec,
    refs: Mapping[str, SurfaceRef], definition: WorkflowDefinition, approve: Callable[[ActionRequest], Awaitable[bool]],
    pause_after: int | None, *, task_id: str = "", rebind: bool = False,
    scope_guard: Callable[[SurfaceRef], Awaitable[None]] | None = None,
    max_repairs: int = 0,
) -> dict[str, Any]:
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        raise ToolError("interaction_repair_budget", "Bounded task repair limit must be between 0 and 2.")
    if store.execution_definition(workflow_id) != definition:
        raise ToolError("interaction_workflow_conflict", "Stored task does not match the supplied exact plan and live surface scope.")
    status = plan_task_status(store, owner, workflow_id)
    if status["state"] == "completed":
        return status
    if status["state"] not in {"queued", "paused"}:
        raise ToolError("interaction_task_state", "Only queued or safely paused tasks can run; reconcile unknown effects separately.")
    if pause_after is not None and (type(pause_after) is not int or not 1 <= pause_after <= 16):
        raise ToolError("interaction_task_pause_budget", "Pause budget must be 1..16 completed steps.")
    deadline = _deadline(status, plan)
    # Validate every live ref before touching the durable state; no rebinding
    # to a different process generation or replacement surface is allowed.
    for ref in refs.values():
        await engine.profile_identity(owner, ref)
        if scope_guard is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ToolError("interaction_task_deadline", "Durable task deadline expired during profile review.")
            await asyncio.wait_for(scope_guard(ref), timeout=min(remaining, 15))
    if time.monotonic() >= deadline:
        raise ToolError("interaction_task_deadline", "Durable task deadline expired during scope review.")
    adapter = _TaskAdapter(store, engine, owner, workflow_id, definition, plan, refs, deadline, approve,
                           task_id=task_id, rebind=rebind, scope_guard=scope_guard, max_repairs=max_repairs)
    if rebind:
        await adapter.restore_checkpoints(definition, plan)
    else:
        await adapter.restore_reads(definition, plan)
    if time.monotonic() >= deadline:
        raise ToolError("interaction_task_deadline", "Durable task deadline expired during checkpoint review.")
    if status["state"] == "paused":
        store.transition(workflow_id, status["version"], WorkflowState.QUEUED)
    executor = WorkflowExecutor(
        store, route_planner=NATIVE_ONLY_ROUTING, enable_dag_execution=True,
        interaction_prepare=adapter.prepare, interaction_dispatch=adapter.dispatch, interaction_pause_after=pause_after,
        interaction_claims=adapter.live_claims if rebind else None, interaction_max_repairs=max_repairs,
    )
    try:
        job = asyncio.create_task(asyncio.to_thread(executor.execute, workflow_id, owner_id="interaction-" + owner))
        return await await_settled(job)
    finally:
        adapter.revoke()

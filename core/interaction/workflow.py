"""Trusted local native action and bounded task bridge to existing WorkflowStore.

Only protected exact request digests and opaque scopes are persisted. Tasks
bind separately prepared live surfaces, not arbitrary future model actions.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest
from core.interaction.concurrency import await_settled
from core.interaction.engine import InteractionEngine
from core.interaction.models import Contract, OpaqueId, SurfaceRef
from core.interaction.plan import (
    REPAIRABLE_PRE_DISPATCH_EVIDENCE,
    PlanResult,
    PlanSpec,
    PreDispatchWorkflowError,
    run_plan,
)
from core.recovery import OPERATION_RECOVERY
from core.resource_claims import current_resource_capability, validate_resource_capability
from core.workflow_actions import (
    ActionCancelled,
    ActionContext,
    PreDispatchRepairError,
    SideEffectUncertain,
    derive_action_resource_claims,
)
from core.workflow_executor import NATIVE_ONLY_ROUTING, WorkflowExecutor
from core.workflow_models import StepDefinition, WorkflowDefinition, WorkflowState
from core.workflow_store import WorkflowStore


def _step(owner: str, request: ActionRequest, index: int, *, single: bool) -> StepDefinition:
    surface = request.target.surface
    if owner != surface.owner:
        raise ToolError("interaction_wrong_owner", "Action owner does not match the caller.")
    digest = OPERATION_RECOVERY.interaction_binding_digest(owner, request.request_id, request.model_dump_json().encode("utf-8"))
    binding = {"owner": owner, "request_id": request.request_id, "digest": digest}
    return StepDefinition(
        name="Exact native action", action="interaction_action",
        arguments={**binding, "surface_id": surface.surface_id, "surface_kind": surface.kind},
        timeout_sec=request.timeout_sec + 10, max_retries=0,
        step_id="act" if single else f"act{index}",
        depends_on=(f"act{index-1}",) if index else (),
        postcondition={"kind": "interaction_receipt", "expected": binding},
    )


def _definition(owner: str, requests: tuple[ActionRequest, ...], *, single: bool) -> WorkflowDefinition:
    if not 1 <= len(requests) <= 16 or len({r.request_id for r in requests}) != len(requests):
        raise ToolError("interaction_task_scope", "Task requires 1..16 distinct requests.")
    if len({r.target.surface.surface_id for r in requests}) != len(requests):
        raise ToolError("interaction_task_scope", "Exact task steps must have separately prepared surfaces.")
    steps = tuple(_step(owner, request, i, single=single) for i, request in enumerate(requests))
    return WorkflowDefinition(
        name="Native interaction" if single else "Native interaction task",
        execution_mode="dag", max_parallel_steps=1, total_timeout_sec=sum(s.timeout_sec for s in steps), steps=steps,
    )


def create_action_workflow(store: WorkflowStore, owner: str, request: ActionRequest) -> dict[str, Any]:
    definition = _definition(owner, (request,), single=True)
    key = hashlib.sha256(f"interaction-workflow-v1\0{owner}\0{request.request_id}".encode()).hexdigest()
    return store.create(definition, idempotency_key="interaction-" + key, initial_state=WorkflowState.QUEUED)


def create_task_workflow(
    store: WorkflowStore, owner: str, task_id: str, requests: tuple[ActionRequest, ...],
) -> dict[str, Any]:
    if not re.fullmatch(r"[a-f0-9]{32}", task_id):
        raise ToolError("interaction_task_id", "Task ID must be an opaque 32 character hexadecimal ID.")
    definition = _definition(owner, requests, single=False)
    key = hashlib.sha256(f"interaction-task-v1\0{owner}\0{task_id}".encode()).hexdigest()
    return store.create(definition, idempotency_key="interaction-task-" + key, initial_state=WorkflowState.QUEUED)


def task_status(store: WorkflowStore, owner: str, workflow_id: str) -> dict[str, Any]:
    definition = store.execution_definition(workflow_id)
    if not definition.steps or any(
        step.action != "interaction_action" or step.arguments.get("owner") != owner for step in definition.steps
    ):
        raise ToolError("interaction_wrong_owner", "Workflow is not an interaction task of this owner.")
    return store.get(workflow_id)


def cancel_task(store: WorkflowStore, owner: str, workflow_id: str, expected_version: int) -> dict[str, Any]:
    task_status(store, owner, workflow_id)
    return store.request_cancel(workflow_id, expected_version, reason="interaction task cancellation")


async def _execute(
    store: WorkflowStore, engine: InteractionEngine, owner: str, requests: tuple[ActionRequest, ...], workflow_id: str,
    *, single: bool,
) -> dict[str, Any]:
    definition = _definition(owner, requests, single=single)
    if store.execution_definition(workflow_id) != definition:
        raise ToolError("interaction_workflow_conflict", "Stored workflow does not match these exact interactions.")
    status = task_status(store, owner, workflow_id)
    if status["state"] == "queued":
        # Validate all still-pending approvals before any new effect. Completed
        # operations never require a new grant. Stale live targets cannot resume.
        states = {op["step_index"]: op["state"] for op in store.list_operations(workflow_id)["items"]}
        for index, request in enumerate(requests):
            if states.get(index) != "succeeded":
                await engine.require_approved(owner, request)
    loop = asyncio.get_running_loop()
    bindings = {r.request_id: (step, r) for step, r in zip(definition.steps, requests, strict=True)}

    async def perform(request: ActionRequest, timeout_sec: float, context: ActionContext) -> ActionReceipt:
        if context.is_cancel_requested():
            raise ActionCancelled("Workflow cancelled before native dispatch.")
        return await asyncio.wait_for(engine.act(owner, request), timeout=timeout_sec)

    def dispatch(arguments: dict[str, Any], timeout_sec: float, context: ActionContext) -> dict[str, Any]:
        request_id = arguments.get("request_id")
        bound = bindings.get(request_id) if isinstance(request_id, str) else None
        if context.workflow_id != workflow_id or bound is None or arguments != bound[0].arguments:
            raise ToolError("interaction_workflow_conflict", "Local action adapter received a different workflow binding.")
        step, request = bound
        capability = current_resource_capability()
        if capability is None:
            raise ToolError("interaction_admission_required", "An active workflow resource claim is required.")
        validate_resource_capability(capability, derive_action_resource_claims(step.action, step.arguments, step.postcondition), store)
        if timeout_sec < request.timeout_sec:
            raise ActionCancelled("Insufficient workflow budget before native dispatch.")
        future = asyncio.run_coroutine_threadsafe(perform(request, timeout_sec, context), loop)
        try:
            receipt = future.result()
        except ActionCancelled:
            raise
        except ToolError as exc:
            if exc.code in REPAIRABLE_PRE_DISPATCH_EVIDENCE:
                try:
                    prior = asyncio.run_coroutine_threadsafe(engine.verify(owner, request), loop).result()
                except ToolError as verify_exc:
                    if verify_exc.code == "interaction_receipt_not_found":
                        raise PreDispatchRepairError(
                            exc.code, progress_signature="", request_id=request.request_id, absent_ok=True, retryable=False,
                        ) from exc
                    raise SideEffectUncertain("Native interaction did not return a conclusive receipt.") from exc
                if (
                    prior.outcome == "not_dispatched"
                    and prior.ledger_state == "not_dispatched"
                    and not prior.retry_allowed
                ):
                    raise PreDispatchRepairError(
                        prior.evidence, progress_signature="", request_id=prior.request_id, retryable=False,
                    ) from exc
            raise SideEffectUncertain("Native interaction did not return a conclusive receipt.") from exc
        except Exception as exc:
            raise SideEffectUncertain("Native interaction did not return a conclusive receipt.") from exc
        if receipt.outcome == "uncertain":
            raise SideEffectUncertain("Native interaction effect is uncertain.")
        if receipt.outcome == "not_dispatched" and receipt.ledger_state == "not_dispatched" and not receipt.retry_allowed:
            raise PreDispatchRepairError(
                receipt.evidence, progress_signature="", request_id=receipt.request_id, retryable=False,
            )
        return {"request_id": receipt.request_id, "digest": receipt.digest, "outcome": receipt.outcome}

    executor = WorkflowExecutor(
        store, route_planner=NATIVE_ONLY_ROUTING, enable_dag_execution=True,
        interaction_dispatch=dispatch,
    )
    task = asyncio.create_task(asyncio.to_thread(executor.execute, workflow_id, owner_id="interaction-" + owner))
    return await await_settled(task)


async def execute_action_workflow(
    store: WorkflowStore, engine: InteractionEngine, owner: str, request: ActionRequest, workflow_id: str,
) -> dict[str, Any]:
    return await _execute(store, engine, owner, (request,), workflow_id, single=True)


async def execute_task_workflow(
    store: WorkflowStore, engine: InteractionEngine, owner: str, requests: tuple[ActionRequest, ...], workflow_id: str,
) -> dict[str, Any]:
    """Execute an exact prepared task, with existing workflow status/cancellation.

    No automatic replanning or restart of a stale native surface is permitted.
    """
    return await _execute(store, engine, owner, requests, workflow_id, single=False)

class AdmittedPlanResult(Contract):
    """Dynamic plan result and individual existing durable workflow checkpoints."""

    result: PlanResult
    workflow_ids: tuple[OpaqueId, ...]


async def run_admitted_plan(
    store: WorkflowStore, engine: InteractionEngine, owner: str, plan: PlanSpec, surfaces: Mapping[str, SurfaceRef],
    *, approve: Callable[[ActionRequest], Awaitable[bool]], max_repairs: int = 0,
) -> AdmittedPlanResult:
    """Resolve each step live and admit every effect through the existing workflow.

    This does not grant remote approval or persist plaintext read/slot data.
    Workflow IDs are durable per effect, not an automatically resumable parent
    task. Unknown effect or cleanup stops the interpreter without retry.
    """
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        raise ToolError("interaction_repair_budget", "Bounded plan repair limit must be between 0 and 2.")
    workflows: list[str] = []

    async def dispatch(request: ActionRequest, remaining: float) -> ActionReceipt:
        if remaining < request.timeout_sec + 10:
            raise ToolError("interaction_plan_deadline", "Insufficient remaining plan budget for workflow admission.")
        created = create_action_workflow(store, owner, request)
        wid = created["workflow_id"]
        workflows.append(wid)
        state = await execute_action_workflow(store, engine, owner, request, wid)
        if state["state"] == "uncertain":
            raise ToolError("interaction_workflow_uncertain", "Workflow effect or cleanup is uncertain.")
        if state["state"] != "completed":
            try:
                receipt = await engine.verify(owner, request)
            except ToolError as verify_exc:
                if max_repairs > 0 and verify_exc.code == "interaction_receipt_not_found":
                    ops = store.list_operations(wid, limit=10)["items"]
                    err = str(ops[0].get("error") or "") if len(ops) == 1 else ""
                    if (
                        len(ops) == 1
                        and ops[0].get("dispatch_phase") != "may_dispatch"
                        and err in REPAIRABLE_PRE_DISPATCH_EVIDENCE
                    ):
                        raise PreDispatchWorkflowError(err, "Workflow action failed before dispatch.") from None
                raise ToolError("interaction_workflow_blocked", "Workflow did not complete.") from None
            if (
                max_repairs > 0
                and receipt.outcome == "not_dispatched"
                and receipt.ledger_state == "not_dispatched"
                and not receipt.retry_allowed
                and receipt.evidence in REPAIRABLE_PRE_DISPATCH_EVIDENCE
            ):
                return receipt
            raise ToolError("interaction_workflow_blocked", "Workflow did not complete.")
        receipt = await engine.verify(owner, request)
        if receipt.outcome != "verified":
            raise ToolError("interaction_workflow_uncertain", "Workflow lacks a matching verified effect.")
        return receipt

    result = await run_plan(engine, owner, plan, surfaces, approve=approve, dispatch=dispatch, max_repairs=max_repairs)
    return AdmittedPlanResult(result=result, workflow_ids=tuple(workflows))

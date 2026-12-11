"""Local, single-process interaction plan CLI (no MCP listener or remote planner).

Supports one-shot read/mutation execution (`run`) and durable task lifecycle
(`run --task-id ... [--pause-after N] [--resume]`, `status`, `cancel`) backed by
the existing WorkflowStore and OperationRecoveryJournal. A plan must be supplied
by a trusted local operator; mutations require separate interactive
confirmation and an explicit journal directory. No model or plan can approve.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import time
import urllib.parse
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import Field, ValidationError, model_validator

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import (
    BrowserOpen,
    Contract,
    DesktopAttach,
    DesktopLaunch,
    ExplorerAttach,
    OpenRequest,
    SurfaceRef,
)
from core.interaction.native import native_engine
from core.interaction.operator_review import ConsoleReview
from core.interaction.plan import ActionStep, Alias, LiteralText, PlanResult, PlanSpec, run_plan
from core.recovery import OPERATION_RECOVERY

if TYPE_CHECKING:
    from core.workflow_store import WorkflowStore

MAX_PLAN_BYTES = 1024 * 1024
Approval = Callable[[ActionRequest], Awaitable[bool]]


class CliPlan(Contract):
    surfaces: Annotated[dict[Alias, OpenRequest], Field(min_length=1, max_length=16)]
    plan: PlanSpec

    @model_validator(mode="after")
    def validate_scope(self) -> CliPlan:
        if any(step.surface not in self.surfaces for step in self.plan.steps):
            raise ValueError("Every step must reference a declared surface")
        return self

    @property
    def has_actions(self) -> bool:
        return any(isinstance(step, ActionStep) for step in self.plan.steps)

    @property
    def uses_desktop(self) -> bool:
        used = {step.surface for step in self.plan.steps}
        return any(alias in used and not isinstance(request, BrowserOpen) for alias, request in self.surfaces.items())


def load_plan(path: Path) -> CliPlan:
    with path.open("rb") as stream:
        data = stream.read(MAX_PLAN_BYTES + 1)
    if len(data) > MAX_PLAN_BYTES:
        raise ValueError("Plan exceeds size budget")
    return CliPlan.model_validate_json(data)


ReviewCallback = Callable[[str, dict[str, Any]], Awaitable[bool]]
_SENSITIVE_RE = re.compile(r"(password|passcode|secret|token|credential|api[_-]?key|\bpin\b)", re.IGNORECASE)
_OWNER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TASK_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_EXIT_CODES = {"verified": 0, "paused": 0, "blocked": 2, "cancelled": 2, "uncertain": 3}


def _surface_target_summary(request: OpenRequest) -> dict[str, Any]:
    if isinstance(request, BrowserOpen):
        parsed = urllib.parse.urlsplit(request.url)
        return {"kind": "browser", "origin": f"{parsed.scheme}://{parsed.netloc}", "path": parsed.path or "/"}
    if isinstance(request, DesktopLaunch):
        return {"kind": "desktop_launch", "executable": Path(request.executable).name, "window_title": request.window_title}
    if isinstance(request, DesktopAttach):
        return {"kind": "desktop_attach", "pid": request.pid, "handle": request.handle}
    if isinstance(request, ExplorerAttach):
        return {"kind": "explorer_attach", "test_root": request.test_root}
    return {"kind": "unknown"}


def _is_sensitive_action(step: ActionStep) -> bool:
    if step.verb in {"upload", "download", "save"}:
        return True
    loc = step.locator
    return any(isinstance(v, str) and bool(_SENSITIVE_RE.search(v)) for v in (loc.role, loc.identifier, loc.name, loc.text, loc.label))


def _request_matches_step(
    request: ActionRequest, step: ActionStep, owner: str | None, refs: Mapping[str, SurfaceRef] | None,
) -> bool:
    if owner is not None and request.target.surface.owner != owner:
        return False
    if refs is not None and (step.surface not in refs or request.target.surface != refs[step.surface]):
        return False
    if request.verb != step.verb:
        return False
    if request.expected.locator != step.expected.locator or request.expected.property != step.expected.property:
        return False
    if isinstance(step.expected.equals, LiteralText) and request.expected.equals != step.expected.equals.text:
        return False
    if step.value is not None and isinstance(step.value, LiteralText) and request.value != step.value.text:
        return False
    return True


def _build_review_payload(
    spec: CliPlan, index: int, step: ActionStep, request: ActionRequest,
    *, task_id: str | None, deadline: float | None,
) -> dict[str, Any] | None:
    surface_summary = _surface_target_summary(spec.surfaces[step.surface])
    locator_dump = step.locator.model_dump(mode="json", exclude_none=True)
    if not surface_summary or not locator_dump:
        return None
    sensitive = _is_sensitive_action(step)
    payload_bytes = request.model_dump_json().encode("utf-8")
    req_digest = (
        OPERATION_RECOVERY.interaction_binding_digest(request.target.surface.owner, request.request_id, payload_bytes)
        if OPERATION_RECOVERY.enabled
        else hashlib.sha256(payload_bytes).hexdigest()
    )
    expected_payload = request.expected.model_dump(mode="json")
    if sensitive and isinstance(expected_payload.get("equals"), str):
        raw_eq = expected_payload["equals"]
        expected_payload["equals_sha256_prefix"] = hashlib.sha256(raw_eq.encode("utf-8")).hexdigest()[:12]
        expected_payload["equals"] = "[redacted]"
    payload: dict[str, Any] = {
        "owner": request.target.surface.owner,
        "task_id": task_id,
        "step_index": index,
        "request_id": request.request_id,
        "request_digest": req_digest,
        "verb": request.verb,
        "surface": step.surface,
        "surface_target": surface_summary,
        "locator": locator_dump,
        "target_ref": request.target.node_ref,
        "expected": expected_payload,
        "sensitive": sensitive,
        "value_length": len(request.value or ""),
        "timeout_sec": request.timeout_sec,
    }
    if sensitive:
        if request.value is not None:
            payload["value_sha256_prefix"] = hashlib.sha256(request.value.encode("utf-8")).hexdigest()[:12]
    elif request.value is not None:
        preview = request.value[:120]
        payload["value_preview"] = preview + ("..." if len(request.value) > 120 else "")
    if deadline is not None:
        payload["deadline_remaining_sec"] = round(max(0.0, deadline - time.monotonic()), 2)
    return payload


async def _can_advance_direct_review(
    engine: InteractionEngine | None, last_req: ActionRequest, owner: str | None,
) -> Literal["advance", "repair", "deny"]:
    if engine is None:
        return "deny"
    try:
        receipt = await engine.verify(owner or last_req.target.surface.owner, last_req)
    except ToolError as exc:
        return "repair" if exc.code == "interaction_receipt_not_found" else "deny"
    if receipt.outcome == "verified":
        return "advance"
    if (
        receipt.outcome == "not_dispatched"
        and receipt.ledger_state == "not_dispatched"
        and not receipt.retry_allowed
        and receipt.evidence in {"interaction_stale_target", "interaction_target_changed"}
    ):
        return "repair"
    return "deny"


def _durable_prev_repair_allowed(owner: str, prev_id: str) -> bool:
    if not OPERATION_RECOVERY.enabled:
        return True
    try:
        proven = OPERATION_RECOVERY.interaction_pre_dispatch_proven(owner, prev_id)
    except ToolError:
        return False
    return True if proven is None else proven


def build_operator_review(
    spec: CliPlan,
    *,
    owner: str | None = None,
    task_id: str | None = None,
    deadline: float | None = None,
    refs: Mapping[str, SurfaceRef] | None = None,
    review: ReviewCallback | None = None,
    engine: InteractionEngine | None = None,
    max_repairs: int = 0,
) -> Approval:
    """Bind each exact live ActionRequest to its declared step without blind positional drift."""
    from core.interaction.task import task_attempt_request_id

    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        raise ToolError("interaction_repair_budget", "Bounded CLI repair limit must be between 0 and 2.")
    indexed = [(i, step) for i, step in enumerate(spec.plan.steps) if isinstance(step, ActionStep)]
    by_id: dict[str, tuple[int, int, ActionStep]] | None = None
    if owner is not None and task_id is not None:
        by_id = {
            task_attempt_request_id(owner, task_id, i, attempt): (i, attempt, step)
            for i, step in indexed
            for attempt in range(max_repairs + 1)
        }
    cursor = 0
    last_direct_req: dict[int, ActionRequest] = {}
    approved_ids: set[str] = set()
    approved_attempts: dict[int, int] = {}
    repairs_approved = 0
    denied = False
    callback = review if review is not None else ConsoleReview()

    async def confirm(request: ActionRequest) -> bool:
        nonlocal cursor, repairs_approved, denied
        if denied or (deadline is not None and time.monotonic() >= deadline) or request.request_id in approved_ids:
            return False
        if by_id is not None:
            entry = by_id.get(request.request_id)
            if entry is None:
                return False
            index, attempt, step = entry
            if attempt == 0:
                if index in approved_attempts:
                    return False
            elif (
                owner is None or task_id is None
                or approved_attempts.get(index) != attempt - 1
                or repairs_approved >= max_repairs
                or not _durable_prev_repair_allowed(owner, task_attempt_request_id(owner, task_id, index, attempt - 1))
            ):
                return False
        else:
            if cursor >= len(indexed):
                return False
            curr_idx, _ = indexed[cursor]
            if curr_idx in last_direct_req:
                if max_repairs <= 0:
                    cursor += 1
                else:
                    verdict = await _can_advance_direct_review(engine, last_direct_req[curr_idx], owner)
                    if verdict == "deny":
                        return False
                    if verdict == "advance":
                        cursor += 1
                    elif repairs_approved >= max_repairs:
                        return False
                    else:
                        repairs_approved += 1
            if cursor >= len(indexed):
                return False
            index, step = indexed[cursor]
            attempt = approved_attempts.get(index, -1) + 1
            last_direct_req[index] = request
        if not _request_matches_step(request, step, owner, refs):
            return False
        payload = _build_review_payload(spec, index, step, request, task_id=task_id, deadline=deadline)
        if payload is None:
            return False
        approved_ids.add(request.request_id)
        approved_attempts[index] = attempt
        if by_id is not None and attempt > 0:
            repairs_approved += 1
        elif by_id is None and max_repairs <= 0:
            cursor += 1
        accepted = await callback("exact_cli_action", payload)
        if accepted is not True:
            denied = True
            return False
        return deadline is None or time.monotonic() < deadline

    return confirm


def _operator(spec: CliPlan) -> Approval:
    return build_operator_review(spec)


async def _open_plan_surfaces(
    engine: InteractionEngine, owner: str, spec: CliPlan, deadline: float, refs: dict[str, SurfaceRef],
) -> None:
    used = {step.surface for step in spec.plan.steps}
    for alias, request in spec.surfaces.items():
        if alias in used:
            if time.monotonic() >= deadline:
                raise ToolError("interaction_plan_deadline", "Plan deadline expired while opening surfaces.")
            refs[alias] = await engine.open(owner, request)


async def _close_surfaces(engine: InteractionEngine, owner: str, refs: dict[str, SurfaceRef]) -> bool:
    cleanup_failed = False
    cancel_exc: asyncio.CancelledError | None = None
    for ref in reversed(tuple(refs.values())):
        try:
            await engine.close(owner, ref)
        except asyncio.CancelledError as exc:
            cleanup_failed = True
            if cancel_exc is None:
                cancel_exc = exc
        except Exception:
            cleanup_failed = True
    if cancel_exc is not None:
        raise cancel_exc
    return cleanup_failed


async def execute(
    engine: InteractionEngine, spec: CliPlan, *, approve: Approval | None = None, allow_desktop: bool = False,
    store: WorkflowStore | None = None, max_repairs: int = 0,
) -> PlanResult:
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_repair_budget")
    if spec.uses_desktop and not allow_desktop:
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_desktop_opt_in_required")
    if spec.has_actions and approve is None:
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_approval_required")

    async def deny(_: ActionRequest) -> bool:
        return False

    owner = "local-" + uuid.uuid4().hex
    refs: dict[str, SurfaceRef] = {}
    result: PlanResult | None = None
    cleanup_failed = False
    deadline = time.monotonic() + spec.plan.deadline_sec
    try:
        await _open_plan_surfaces(engine, owner, spec, deadline, refs)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ToolError("interaction_plan_deadline", "Plan deadline expired before executing steps.")
        plan = spec.plan.model_copy(update={"deadline_sec": remaining})
        if spec.has_actions and store is not None:
            from core.interaction.workflow import run_admitted_plan

            admitted = await run_admitted_plan(store, engine, owner, plan, refs, approve=approve or deny, max_repairs=max_repairs)
            result = admitted.result
        else:
            result = await run_plan(engine, owner, plan, refs, approve=approve or deny, max_repairs=max_repairs)
    except ToolError as exc:
        result = PlanResult(outcome="blocked", completed_steps=0, reason=exc.code)
    finally:
        cleanup_failed = await _close_surfaces(engine, owner, refs)
    assert result is not None
    if cleanup_failed:
        return result.model_copy(update={
            "outcome": "uncertain" if result.outcome == "uncertain" else "blocked",
            "reason": "interaction_cleanup_failed",
        })
    return result


async def _run(spec: CliPlan, journal_dir: Path | None, *, allow_desktop: bool, max_repairs: int = 0) -> PlanResult:
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_repair_budget")
    if spec.uses_desktop and not allow_desktop:
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_desktop_opt_in_required")
    if spec.has_actions and (journal_dir is None or not sys.stdin.isatty() or not sys.stderr.isatty()):
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_approval_required")
    if journal_dir is not None:
        if journal_dir.exists():
            return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_journal_exists")
        journal_dir.mkdir(parents=False, exist_ok=False)
        OPERATION_RECOVERY.configure(journal_dir / "operation-recovery.jsonl", uuid.uuid4().hex)
    try:
        store = None
        if spec.has_actions:
            from core.workflow_store import WorkflowStore

            assert journal_dir is not None
            store = WorkflowStore(journal_dir / "workflows.sqlite3")
        async with native_engine() as engine:
            return await execute(
                engine, spec,
                approve=build_operator_review(spec, engine=engine, max_repairs=max_repairs) if spec.has_actions else None,
                allow_desktop=allow_desktop,
                store=store, max_repairs=max_repairs,
            )
    finally:
        if journal_dir is not None:
            OPERATION_RECOVERY.configure(None, None)


def _task_outcome(state: str) -> str:
    if state == "completed":
        return "verified"
    if state == "paused":
        return "paused"
    if state in {"cancelled", "cancelling", "cancel_requested"}:
        return "cancelled"
    if state == "uncertain":
        return "uncertain"
    return "blocked"


def _surface_versions(spec: CliPlan, used: set[str]) -> dict[str, str]:
    return {
        alias: "cli-surface-v1:" + hashlib.sha256(spec.surfaces[alias].model_dump_json().encode("utf-8")).hexdigest()[:16]
        for alias in spec.surfaces
        if alias in used
    }


def _validate_task_inputs(
    spec: CliPlan, *, owner: str, task_id: str, pause_after: int | None, allow_desktop: bool,
    approve: Approval | None, resume: bool, rebind: bool,
) -> dict[str, Any] | None:
    if not _OWNER_RE.fullmatch(owner):
        return {"outcome": "blocked", "reason": "interaction_invalid_owner", "task_id": task_id}
    if not _TASK_ID_RE.fullmatch(task_id):
        return {"outcome": "blocked", "reason": "interaction_task_id", "task_id": task_id}
    if pause_after is not None and (type(pause_after) is not int or not 1 <= pause_after <= 16):
        return {"outcome": "blocked", "reason": "interaction_task_pause_budget", "task_id": task_id}
    if spec.uses_desktop and not allow_desktop:
        return {"outcome": "blocked", "reason": "interaction_desktop_opt_in_required", "task_id": task_id}
    if spec.has_actions and approve is None:
        return {"outcome": "blocked", "reason": "interaction_approval_required", "task_id": task_id}
    if resume and not rebind:
        return {"outcome": "blocked", "reason": "interaction_no_rebind_unsupported", "task_id": task_id}
    return None


def _preflight_task_store(
    store: WorkflowStore, spec: CliPlan, *, owner: str, task_id: str, resume: bool,
) -> tuple[dict[str, Any] | None, float]:
    from core.interaction.task import lookup_plan_task, task_idempotency_key, task_remaining_deadline

    if not resume:
        if store.find_idempotent_workflow(task_idempotency_key(owner, task_id)) is not None:
            return {"outcome": "blocked", "reason": "interaction_duplicate_task_id", "task_id": task_id}, 0.0
        return None, spec.plan.deadline_sec
    status = lookup_plan_task(store, owner, task_id)
    wid = str(status["workflow_id"])
    state = str(status["state"])
    ops = store.list_operations(wid, limit=500)["items"]
    if state == "completed":
        return {
            "task_id": task_id, "workflow_id": wid, "state": state, "version": status["version"],
            "outcome": "verified", "completed": True, "reused_completed": True,
            "verified_prefix": len(spec.plan.steps), "steps": ops, "error": status.get("error"),
        }, 0.0
    if state not in {"queued", "paused"}:
        return {
            "task_id": task_id, "workflow_id": wid, "state": state, "version": status["version"],
            "outcome": _task_outcome(state), "completed": False, "reason": "interaction_task_state",
            "verified_prefix": sum(1 for s in ops if s.get("state") == "succeeded"),
            "steps": ops, "error": status.get("error"),
        }, 0.0
    defn = store.execution_definition(wid)
    expected_actions = ["interaction_plan_action" if isinstance(s, ActionStep) else "interaction_plan_read" for s in spec.plan.steps]
    if [s.action for s in defn.steps] != expected_actions:
        raise ToolError("interaction_workflow_conflict", "Stored task plan structure does not match supplied plan.")
    remaining_sec = task_remaining_deadline(status, spec.plan)
    return None, remaining_sec


async def execute_task(
    engine: InteractionEngine, spec: CliPlan, store: WorkflowStore, *, owner: str = "local-cli",
    task_id: str, approve: Approval | None = None, allow_desktop: bool = False,
    pause_after: int | None = None, resume: bool = False, rebind: bool = True, max_repairs: int = 0,
) -> dict[str, Any]:
    from core.interaction.task import (
        create_plan_task,
        create_rebindable_plan_task,
        lookup_plan_task,
        run_plan_task,
        run_rebindable_plan_task,
    )

    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        return {"outcome": "blocked", "reason": "interaction_repair_budget", "task_id": task_id}
    invalid = _validate_task_inputs(
        spec, owner=owner, task_id=task_id, pause_after=pause_after,
        allow_desktop=allow_desktop, approve=approve, resume=resume, rebind=rebind,
    )
    if invalid is not None:
        return invalid
    try:
        short_circuit, remaining_budget = _preflight_task_store(store, spec, owner=owner, task_id=task_id, resume=resume)
    except ToolError as exc:
        return {"outcome": "blocked", "reason": exc.code, "task_id": task_id}
    if short_circuit is not None:
        return short_circuit

    async def deny(_: ActionRequest) -> bool:
        return False

    used = {step.surface for step in spec.plan.steps}
    versions = _surface_versions(spec, used)
    refs: dict[str, SurfaceRef] = {}
    deadline = time.monotonic() + remaining_budget
    cleanup_failed = False
    outcome_payload: dict[str, Any] | None = None
    try:
        await _open_plan_surfaces(engine, owner, spec, deadline, refs)
        if time.monotonic() >= deadline:
            raise ToolError("interaction_plan_deadline", "Plan deadline expired before executing steps.")
        # Keep the canonical plan definition immutable across pause and resume so
        # open timing jitter never alters the durable WorkflowDefinition digest.
        plan = spec.plan
        if resume:
            status = lookup_plan_task(store, owner, task_id)
        elif rebind:
            status = await create_rebindable_plan_task(store, engine, owner, task_id, plan, refs, versions, consent=True)
        else:
            status = create_plan_task(store, owner, task_id, plan, refs)
        wid = str(status["workflow_id"])
        step_confirm = approve or deny
        if rebind:
            final = await run_rebindable_plan_task(
                store, engine, owner, task_id, wid, plan, refs, versions,
                approve=step_confirm, consent=True, pause_after=pause_after, max_repairs=max_repairs,
            )
        else:
            final = await run_plan_task(
                store, engine, owner, task_id, wid, plan, refs,
                approve=step_confirm, pause_after=pause_after, max_repairs=max_repairs,
            )
        state = str(final.get("state", "failed"))
        ops = store.list_operations(wid, limit=500)["items"]
        outcome_payload = {
            "task_id": task_id,
            "workflow_id": wid,
            "state": state,
            "version": final.get("version"),
            "outcome": _task_outcome(state),
            "completed": state == "completed",
            "verified_prefix": sum(1 for s in ops if s.get("state") == "succeeded"),
            "repairs_attempted": sum(max(0, int(op.get("attempt_generation") or 1) - 1) for op in ops),
            "steps": ops,
            "error": final.get("error"),
        }
    except ToolError as exc:
        outcome_payload = {
            "outcome": "uncertain" if exc.code == "workflow_uncertain" else "blocked",
            "reason": exc.code,
            "task_id": task_id,
        }
    finally:
        cleanup_failed = await _close_surfaces(engine, owner, refs)
    assert outcome_payload is not None
    if cleanup_failed:
        return {
            **outcome_payload,
            "outcome": "uncertain" if outcome_payload["outcome"] == "uncertain" else "blocked",
            "reason": "interaction_cleanup_failed",
        }
    return outcome_payload


async def _run_task_cmd(
    spec: CliPlan, journal_dir: Path, *, owner: str, task_id: str,
    allow_desktop: bool, pause_after: int | None, resume: bool, rebind: bool,
    review: ReviewCallback | None = None, max_repairs: int = 0,
) -> dict[str, Any]:
    if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
        return {"outcome": "blocked", "reason": "interaction_repair_budget", "task_id": task_id}
    requires_tty = spec.has_actions and review is None and (not sys.stdin.isatty() or not sys.stderr.isatty())
    invalid = _validate_task_inputs(
        spec, owner=owner, task_id=task_id, pause_after=pause_after, allow_desktop=allow_desktop,
        approve=(lambda _: asyncio.sleep(0, result=False)) if not requires_tty else None,
        resume=resume, rebind=rebind,
    )
    if invalid is not None:
        return invalid
    db_path = journal_dir / "workflows.sqlite3"
    rec_path = journal_dir / "operation-recovery.jsonl"
    key_path = rec_path.with_name(rec_path.name + ".interaction-key")
    if resume:
        if not db_path.is_file() or not key_path.is_file():
            reason = "interaction_recovery_key_missing" if db_path.is_file() else "interaction_task_not_found"
            return {"outcome": "blocked", "reason": reason, "task_id": task_id}
    else:
        if journal_dir.exists():
            return {"outcome": "blocked", "reason": "interaction_journal_exists", "task_id": task_id}
        journal_dir.mkdir(parents=False, exist_ok=False)
    OPERATION_RECOVERY.configure(rec_path, uuid.uuid4().hex)
    try:
        from core.workflow_store import WorkflowStore

        store = WorkflowStore(db_path)
        approval = (
            build_operator_review(
                spec, owner=owner, task_id=task_id, deadline=time.monotonic() + spec.plan.deadline_sec,
                review=review, max_repairs=max_repairs,
            )
            if spec.has_actions
            else None
        )
        async with native_engine() as engine:
            return await execute_task(
                engine, spec, store, owner=owner, task_id=task_id, approve=approval,
                allow_desktop=allow_desktop, pause_after=pause_after, resume=resume, rebind=rebind,
                max_repairs=max_repairs,
            )
    finally:
        OPERATION_RECOVERY.configure(None, None)


def _task_control_cmd(command: str, journal_dir: Path, owner: str, task_id: str) -> tuple[int, dict[str, Any]]:
    from core.interaction.task import cancel_plan_task, lookup_plan_task
    from core.workflow_store import WorkflowStore

    if not _OWNER_RE.fullmatch(owner):
        return 2, {"outcome": "blocked", "reason": "interaction_invalid_owner", "task_id": task_id}
    if not _TASK_ID_RE.fullmatch(task_id):
        return 2, {"outcome": "blocked", "reason": "interaction_task_id", "task_id": task_id}
    db_path = journal_dir / "workflows.sqlite3"
    if not db_path.is_file():
        return 2, {"outcome": "blocked", "reason": "interaction_task_not_found", "task_id": task_id}
    try:
        # Never run recovery or touch the recovery journal during status/cancel control
        # calls so an active concurrent writer cannot be marked dead or compacted.
        store = WorkflowStore(db_path, recover=False)
        status = lookup_plan_task(store, owner, task_id)
        if command == "cancel":
            status = cancel_plan_task(store, owner, str(status["workflow_id"]), int(status["version"]))
        return 0, {
            "task_id": task_id,
            "workflow_id": status["workflow_id"],
            "state": status["state"],
            "version": status["version"],
            "error": status.get("error"),
        }
    except ToolError as exc:
        return 2, {"outcome": "blocked", "reason": exc.code, "task_id": task_id}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Execute one bounded local JSON plan")
    run.add_argument("plan", type=Path)
    run.add_argument("--journal-dir", type=Path, help="New directory for operator-approved action recovery")
    run.add_argument("--allow-desktop", action="store_true", help="Explicitly allow trusted local desktop attach or executable launch")
    run.add_argument("--task-id", help="Optional 32-hex durable task ID for WorkflowStore lifecycle")
    run.add_argument("--owner", default="local-cli", help="Local owner label bound to durable tasks")
    run.add_argument("--pause-after", type=int, help="Pause durable task cleanly after N steps (1..16)")
    run.add_argument("--resume", action="store_true", help="Resume an existing durable --task-id in --journal-dir")
    run.add_argument("--no-rebind", action="store_true", help="Bind strict single-process epoch instead of rebindable profile")
    run.add_argument("--max-repairs", type=int, default=0, choices=(0, 1, 2), help="Opt-in pre-dispatch target repair limit (0..2)")

    for sub_name, help_text in (("status", "Read durable CLI task status"), ("cancel", "Cancel a durable CLI task")):
        sub = commands.add_parser(sub_name, help=help_text)
        sub.add_argument("--journal-dir", type=Path, required=True)
        sub.add_argument("--task-id", required=True)
        sub.add_argument("--owner", default="local-cli")

    args = parser.parse_args(argv)
    if args.command in {"status", "cancel"}:
        code, payload = _task_control_cmd(args.command, args.journal_dir, args.owner, args.task_id)
        print(json.dumps(payload))
        return code
    try:
        spec = load_plan(args.plan)
    except (OSError, ValueError, ValidationError):
        print(PlanResult(outcome="blocked", completed_steps=0, reason="interaction_invalid_plan").model_dump_json())
        return 2
    if args.task_id is not None:
        if args.journal_dir is None:
            print(json.dumps({"outcome": "blocked", "reason": "interaction_journal_required", "task_id": args.task_id}))
            return 2
        try:
            payload = asyncio.run(_run_task_cmd(
                spec, args.journal_dir, owner=args.owner, task_id=args.task_id,
                allow_desktop=args.allow_desktop, pause_after=args.pause_after,
                resume=args.resume, rebind=not args.no_rebind, max_repairs=args.max_repairs,
            ))
        except (Exception, KeyboardInterrupt):
            payload = {"outcome": "uncertain", "reason": "interaction_runtime_interrupted", "task_id": args.task_id}
        print(json.dumps(payload))
        return _EXIT_CODES.get(str(payload.get("outcome", "uncertain")), 3)
    try:
        result = asyncio.run(_run(spec, args.journal_dir, allow_desktop=args.allow_desktop, max_repairs=args.max_repairs))
    except (Exception, KeyboardInterrupt):
        # Do not expose arbitrary driver exceptions or claim that an effect did not happen.
        result = PlanResult(outcome="uncertain", completed_steps=0, reason="interaction_runtime_interrupted")
    print(result.model_dump_json())
    return {"verified": 0, "blocked": 2, "uncertain": 3}[result.outcome]


if __name__ == "__main__":
    raise SystemExit(main())

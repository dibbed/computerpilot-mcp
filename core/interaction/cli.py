"""Local, single-process interaction plan CLI (no MCP listener or remote planner).

Operator-approved mutations use the existing durable workflow admission.
This preview does not support durable task resume. A plan must be explicitly supplied
by a trusted local operator; mutations require separate interactive confirmation
and a fresh recovery journal directory. No model or plan can grant approval.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

from pydantic import Field, ValidationError, model_validator

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, Contract, OpenRequest, SurfaceRef
from core.interaction.native import native_engine
from core.interaction.plan import ActionStep, Alias, PlanResult, PlanSpec, run_plan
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


async def execute(
    engine: InteractionEngine, spec: CliPlan, *, approve: Approval | None = None, allow_desktop: bool = False,
    store: WorkflowStore | None = None,
) -> PlanResult:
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
        # Open only surfaces referenced by the validated plan.
        used = {step.surface for step in spec.plan.steps}
        for alias, request in spec.surfaces.items():
            if alias in used:
                if time.monotonic() >= deadline:
                    raise ToolError("interaction_plan_deadline", "Plan deadline expired while opening surfaces.")
                refs[alias] = await engine.open(owner, request)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ToolError("interaction_plan_deadline", "Plan deadline expired before executing steps.")
        plan = spec.plan.model_copy(update={"deadline_sec": remaining})
        if spec.has_actions and store is not None:
            from core.interaction.workflow import run_admitted_plan

            admitted = await run_admitted_plan(store, engine, owner, plan, refs, approve=approve or deny)
            result = admitted.result
        else:
            result = await run_plan(engine, owner, plan, refs, approve=approve or deny)
    except ToolError as exc:
        result = PlanResult(outcome="blocked", completed_steps=0, reason=exc.code)
    finally:
        for ref in reversed(tuple(refs.values())):
            try:
                await engine.close(owner, ref)
            except Exception:
                cleanup_failed = True
    assert result is not None
    if cleanup_failed:
        return result.model_copy(update={
            "outcome": "uncertain" if result.outcome == "uncertain" else "blocked",
            "reason": "interaction_cleanup_failed",
        })
    return result


def _operator(spec: CliPlan) -> Approval:
    steps = iter(step for step in spec.plan.steps if isinstance(step, ActionStep))

    async def confirm(request: ActionRequest) -> bool:
        step = next(steps)
        # Display the exact declared target, destination and action locally;
        # values may be sensitive, so never echo them in the approval prompt.
        print(
            f"Action {request.request_id}: {step.verb} on surface {step.surface}; "
            f"locator={step.locator.model_dump_json(exclude_none=True)}; "
            f"value length={len(request.value or '')}. Review the plan before approving.",
            file=sys.stderr,
        )
        print("Type the action ID to approve this single action: ", end="", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip() == request.request_id

    return confirm


async def _run(spec: CliPlan, journal_dir: Path | None, *, allow_desktop: bool) -> PlanResult:
    if spec.uses_desktop and not allow_desktop:
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_desktop_opt_in_required")
    if spec.has_actions and (journal_dir is None or not sys.stdin.isatty() or not sys.stderr.isatty()):
        return PlanResult(outcome="blocked", completed_steps=0, reason="interaction_approval_required")
    if journal_dir is not None:
        # Never reuse a previous runtime journal or the live MCP service state.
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
                engine, spec, approve=_operator(spec) if spec.has_actions else None, allow_desktop=allow_desktop,
                store=store,
            )
    finally:
        if journal_dir is not None:
            OPERATION_RECOVERY.configure(None, None)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Execute one bounded local JSON plan")
    run.add_argument("plan", type=Path)
    run.add_argument("--journal-dir", type=Path, help="New directory for operator-approved action recovery")
    run.add_argument("--allow-desktop", action="store_true", help="Explicitly allow trusted local desktop attach or executable launch")
    args = parser.parse_args(argv)
    try:
        spec = load_plan(args.plan)
    except (OSError, ValueError, ValidationError):
        print(PlanResult(outcome="blocked", completed_steps=0, reason="interaction_invalid_plan").model_dump_json())
        return 2
    try:
        result = asyncio.run(_run(spec, args.journal_dir, allow_desktop=args.allow_desktop))
    except (Exception, KeyboardInterrupt):
        # Do not expose arbitrary driver exceptions or claim that an effect did not happen.
        result = PlanResult(outcome="uncertain", completed_steps=0, reason="interaction_runtime_interrupted")
    print(result.model_dump_json())
    return {"verified": 0, "blocked": 2, "uncertain": 3}[result.outcome]


if __name__ == "__main__":
    raise SystemExit(main())

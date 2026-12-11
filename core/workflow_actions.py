"""Fixed allowlist of typed workflow actions."""

from __future__ import annotations

import hashlib
import inspect
import math
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.config import SETTINGS, resolve_path
from core.errors import ToolError
from core.execution_models import ExecutionIntent
from core.executor import run_bounded
from core.job_scheduler import ensure_job_scheduler
from core.jobs import JobStore
from core.resource_claims import (
    ResourceClaim,
    canonical_claims,
    coordination_claim,
    current_resource_capability,
    endpoint_claim,
    managed_resource_claims,
    path_claim,
)
from core.tool_catalog import intent_route_rules
from core.workflow_models import WorkflowDefinition, workflow_topological_order
from tools.filesystem.patches import apply_patch_transaction
from tools.git.service import command_arguments, command_environment
from tools.testing.impact import select_affected_tests
from tools.testing.verification import verify_changed_repository

ActionHandler = Callable[..., dict[str, Any]]
DYNAMIC_INTERACTION_ACTIONS = frozenset({"interaction_plan_action", "interaction_plan_read"})
INTERACTION_ACTIONS = DYNAMIC_INTERACTION_ACTIONS | {"interaction_action"}


class _ActionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VerifyChangesInput(_ActionInput):
    cwd: str = "."
    changed_paths: list[str] | None = None
    base: str | None = None
    checks: list[str] | None = None
    test_backend: Literal["python", "auto"] = "python"
    affected_only: bool = True
    fallback_policy: str = "select_full_suite"
    fail_fast: bool = False
    maxfail: int = 1
    stage_timeout_sec: float = 300
    total_timeout_sec: float = 1800
    ruff_fix: bool = False
    diagnostic_cap: int = 20
    max_parallel_checks: int = Field(default=1, ge=1, le=3)


class GitStatusInput(_ActionInput):
    repo: str = "."
    require_clean: bool = False
    tag_must_not_exist: str | None = None


class GitStageInput(_ActionInput):
    repo: str = "."
    paths: list[str] = Field(min_length=1)


class GitCommitInput(_ActionInput):
    repo: str = "."
    message: str = Field(min_length=1, max_length=10_000)


class DurableJobInput(_ActionInput):
    executable: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1, max_length=500)
    args: list[str] = Field(default_factory=list)
    cwd: str = "."
    encoding: str = "utf-8"


class CheckFileInput(_ActionInput):
    path: str = Field(min_length=1)
    exists: bool = True
    contains: str | None = None


class CheckHttpInput(_ActionInput):
    url: str = Field(pattern=r"^https?://")
    status: int = Field(default=200, ge=100, le=599)


class ApplyPatchInput(_ActionInput):
    cwd: str = "."
    patch: str = Field(min_length=1)
    expected_sha256: dict[str, str] | None = None
    backup: bool = True
    encoding: str = "auto"


class AffectedTestsInput(_ActionInput):
    cwd: str = "."
    changed_paths: list[str] | None = None
    base: str | None = None
    fallback_policy: Literal["report", "select_full_suite"] = "report"


class SemanticActionInput(_ActionInput):
    action: str = Field(min_length=1)
    automation_id: str | None = None
    control_type: str | None = None
    name: str | None = None
    value: str | None = None


class BrowserActionInput(_ActionInput):
    action: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    selector: str | None = None
    value: str | None = None


class InteractionActionInput(_ActionInput):
    """Opaque exact-action binding; no literal UI content is persisted."""

    model_config = ConfigDict(extra="forbid", strict=True)
    owner: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    surface_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    surface_kind: Literal["browser", "desktop"]


@dataclass(frozen=True, slots=True)
class ActionDescriptor:
    name: str
    input_model: type[BaseModel]
    handler: ActionHandler
    mutates: bool
    retry_policy: Literal["never", "transient"]
    allowed_postconditions: frozenset[str]
    secret_fields: frozenset[str] = frozenset()
    cancel_mode: Literal["immediate", "cooperative", "deferred"] = "deferred"
    availability: Literal["available", "disabled", "adapter_required", "platform_unavailable"] = "available"
    execution_route: str | None = None


@dataclass(frozen=True, slots=True)
class ActionContext:
    workflow_id: str
    operation_id: str
    is_cancel_requested: Callable[[], bool]
    persist_external_ref: Callable[[dict[str, Any]], None]
    persist_intent_evidence: Callable[[dict[str, Any]], None]
    durable_job_timeout_sec: float | None = None
    interaction_dispatch: ActionHandler | None = None
    attempt_generation: int = 1


class ActionCancelled(RuntimeError):
    pass


class TransientActionError(RuntimeError):
    pass


class SideEffectUncertain(RuntimeError):
    pass


class PreDispatchRepairError(RuntimeError):
    """Raised ONLY after proof that a dynamic interaction action did not dispatch."""

    def __init__(
        self,
        code: str,
        *,
        progress_signature: str,
        request_id: str | None = None,
        absent_ok: bool = False,
        retryable: bool = True,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.progress_signature = progress_signature
        self.request_id = request_id
        self.absent_ok = absent_ok
        self.retryable = retryable


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        del req, fp, code, msg, headers, newurl
        return None


def _run_git(
    arguments: dict[str, Any],
    timeout_sec: float,
    *command: str,
    uncertain_on_timeout: bool = False,
) -> dict[str, Any]:
    if timeout_sec <= 0:
        raise TimeoutError("Workflow Git deadline expired.")
    repo = resolve_path(str(arguments.get("repo", ".")))
    if uncertain_on_timeout:
        with managed_resource_claims(
            (coordination_claim(exclusive=True), path_claim(repo, "write", scope="subtree")),
            category="workflow.git", timeout_sec=timeout_sec, quarantine_on_error=True,
        ):
            owned = run_bounded(
                ["git", "-C", str(repo), *command_arguments(command)], cwd=repo, timeout_sec=timeout_sec,
                env=command_environment(),
                stdout_limit=80_000, stderr_limit=8_000, output_mode="head", encoding="utf-8",
            )
            if owned["timed_out"] or not owned.get("capture_complete", True):
                raise SideEffectUncertain("Git mutation ended without a known result.")
        if owned["exit_code"] != 0:
            raise ToolError("workflow_git_failed", owned["stderr"]["text"].strip()[:2_000] or "Git command failed.")
        return {"repo": str(repo), "stdout": owned["stdout"]["text"][:20_000], "exit_code": owned["exit_code"]}
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), *command_arguments(command)],
            env=command_environment(),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise TransientActionError("Git read timed out.") from exc
    if completed.returncode != 0:
        raise ToolError("workflow_git_failed", completed.stderr.strip()[:2_000] or "Git command failed.")
    return {"repo": str(repo), "stdout": completed.stdout[:20_000], "exit_code": completed.returncode}


def _verify_changes(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    allowed = {
        key: value
        for key, value in arguments.items()
        if key
        in {
            "changed_paths",
            "base",
            "checks",
            "test_backend",
            "affected_only",
            "fallback_policy",
            "fail_fast",
            "maxfail",
            "stage_timeout_sec",
            "total_timeout_sec",
            "ruff_fix",
            "diagnostic_cap",
            "max_parallel_checks",
        }
    }
    stage_budget = float(allowed.get("stage_timeout_sec", 300))
    total_budget = float(allowed.get("total_timeout_sec", timeout_sec))
    if any(not math.isfinite(value) or value <= 0 for value in (stage_budget, total_budget, timeout_sec)):
        raise ValueError("Verification deadlines must be positive finite values")
    if allowed.get("test_backend") == "auto" and (stage_budget > 600 or total_budget > 1800):
        raise ValueError("auto verification requires stage_timeout_sec<=600 and total_timeout_sec<=1800")
    if stage_budget > 3600 or total_budget > 7200:
        raise ValueError("Verification deadlines exceed the supported limits")
    effective_budget = min(total_budget, timeout_sec)
    deadline = time.monotonic() + effective_budget
    allowed["total_timeout_sec"] = effective_budget
    repo = resolve_path(str(arguments.get("cwd", ".")))
    # Sequential workflows do not inherit a DAG resource capability. The
    # verifier may write via pytest or Ruff fix, so coordinate its full subtree
    # before invoking any analyzer; DAG callers safely reuse the parent claim.
    try:
        with managed_resource_claims(
            (coordination_claim(), path_claim(repo, "write", scope="subtree")),
            category="workflow.verify_changes",
            timeout_sec=effective_budget,
            db_path=SETTINGS.workflow_db,
        ):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Workflow verification deadline expired during resource admission.")
            allowed["total_timeout_sec"] = min(float(allowed["total_timeout_sec"]), remaining)
            result = verify_changed_repository(
                repo,
                **allowed,
                analyzer_capacity_db=SETTINGS.workflow_db,
                analyzer_capacity_limit=SETTINGS.max_running_analyzers,
            )
    except ToolError as error:
        if error.code == "process_cleanup_incomplete":
            raise SideEffectUncertain("Verification process cleanup could not be confirmed.") from None
        raise
    if result.get("execution_uncertain"):
        raise SideEffectUncertain("Verification ended without a known execution result.")
    if not result.get("ok"):
        raise ToolError("workflow_verification_failed", "Change-aware verification did not pass.")
    return result


def _git_status(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    result = _run_git(arguments, deadline - time.monotonic(), "status", "--short", "--branch")
    lines = result["stdout"].splitlines()
    dirty = any(line and not line.startswith("##") for line in lines)
    if arguments.get("require_clean") is True and dirty:
        raise ToolError("workflow_git_dirty", "Repository must be clean for this workflow.")
    tag = arguments.get("tag_must_not_exist")
    if isinstance(tag, str) and tag:
        tag_result = _run_git(arguments, deadline - time.monotonic(), "tag", "--list", tag)
        if tag_result["stdout"].strip():
            raise ToolError("workflow_tag_exists", f"Git tag {tag!r} already exists.")
    result["dirty"] = dirty
    return result


def _git_stage(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    paths = arguments.get("paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(item, str) and item for item in paths):
        raise ToolError("invalid_workflow_action", "git_stage requires a non-empty paths list.")
    deadline = time.monotonic() + timeout_sec
    result = _run_git(arguments, deadline - time.monotonic(), "add", "--", *paths, uncertain_on_timeout=True)
    staged = _run_git(arguments, deadline - time.monotonic(), "diff", "--cached", "--name-only")["stdout"].splitlines()
    result["requested_paths"] = paths
    result["staged_paths"] = staged
    return result


def _git_commit(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    message = arguments.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > 10_000:
        raise ToolError("invalid_workflow_action", "git_commit requires a bounded non-empty message.")
    deadline = time.monotonic() + timeout_sec
    result = _run_git(arguments, deadline - time.monotonic(), "commit", "-m", message, uncertain_on_timeout=True)
    head = _run_git(arguments, deadline - time.monotonic(), "rev-parse", "HEAD")["stdout"].strip()
    result["head"] = head
    return result


def _run_durable_job(
    arguments: dict[str, Any], timeout_sec: float, context: ActionContext | None = None
) -> dict[str, Any]:
    executable = arguments.get("executable")
    idempotency_key = arguments.get("idempotency_key")
    if not isinstance(executable, str) or not executable or not isinstance(idempotency_key, str) or not idempotency_key:
        raise ToolError("invalid_workflow_action", "run_durable_job requires executable and idempotency_key.")
    args = arguments.get("args", [])
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        raise ToolError("invalid_workflow_action", "run_durable_job args must be a string list.")
    store = JobStore()
    ensure_job_scheduler(store)
    job = store.submit(
        [executable, *args],
        resolve_path(str(arguments.get("cwd", "."))),
        context.durable_job_timeout_sec if context is not None and context.durable_job_timeout_sec is not None else timeout_sec,
        idempotency_key,
        str(arguments.get("encoding", "utf-8")),
        _resource_capability=current_resource_capability(),
    )
    job_id = str(job["job_id"])
    if context is not None:
        context.persist_external_ref({"job_id": job_id, "request_key": idempotency_key})
    deadline = time.monotonic() + timeout_sec
    terminal = {"succeeded", "failed", "cancelled", "timed_out", "interrupted"}
    status = job
    while True:
        if status["status"] in terminal:
            if status["status"] == "cancelled" and context is not None and context.is_cancel_requested():
                raise ActionCancelled("Durable job was cancelled with its workflow.")
            if status["status"] != "succeeded":
                raise ToolError("workflow_job_failed", f"Durable job ended as {status['status']}.")
            return {"job_id": status["job_id"], "status": status["status"], "exit_code": status.get("exit_code")}
        if context is not None and context.is_cancel_requested():
            status = store.cancel(job_id)
            if status["status"] == "cancelled":
                raise ActionCancelled("Durable job was cancelled with its workflow.")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SideEffectUncertain("Durable job did not reach a terminal state before the workflow deadline.")
        waited = store.wait(job_id, int(status["version"]), min(remaining, 1.0))
        status = waited


def _check_file(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    path = resolve_path(str(arguments.get("path", "")))
    exists = path.exists()
    expected = bool(arguments.get("exists", True))
    if exists != expected:
        raise ToolError("workflow_file_check_failed", f"File existence was {exists}, expected {expected}.")
    contains = arguments.get("contains")
    if contains is not None:
        if not isinstance(contains, str) or not path.is_file():
            raise ToolError("invalid_workflow_action", "check_file contains requires an existing text file.")
        if path.stat().st_size > SETTINGS.max_file_write_chars * 4 or len(contains) > SETTINGS.max_file_write_chars:
            raise ToolError("workflow_file_check_limit", "File content check exceeds the bounded text size limit.")
        matched = contains == ""
        tail = ""
        scanned = 0
        with path.open(encoding="utf-8", errors="replace", newline=None) as handle:
            while not matched:
                if time.monotonic() >= deadline:
                    raise TimeoutError("File content check deadline expired.")
                chunk = handle.read(65_536)
                if not chunk:
                    break
                scanned += len(chunk)
                if scanned > SETTINGS.max_file_write_chars * 4:
                    raise ToolError("workflow_file_check_limit", "File grew beyond the bounded text scan limit.")
                window = tail + chunk
                matched = contains in window
                tail = window[-(len(contains) - 1):] if len(contains) > 1 else ""
        if not matched:
            raise ToolError("workflow_file_check_failed", "Expected text was not found in the file.")
    return {"path": str(path), "exists": exists, "contains_matched": contains is not None}


def _check_http(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    url = arguments.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise ToolError("invalid_workflow_action", "check_http requires an HTTP(S) URL.")
    expected = int(arguments.get("status", 200))
    request = urllib.request.Request(url, method="GET")
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(request, timeout=timeout_sec) as response:
            status = int(response.status)
    except urllib.error.HTTPError as exc:
        status = exc.code
        exc.close()
    except (urllib.error.URLError, TimeoutError) as exc:
        raise TransientActionError(str(exc)) from exc
    if status != expected:
        raise ToolError("workflow_http_check_failed", f"HTTP status was {status}, expected {expected}.")
    return {"url": url, "status": status}


def _apply_patch(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    return apply_patch_transaction(
        resolve_path(str(arguments["cwd"])),
        str(arguments["patch"]),
        expected_sha256=arguments.get("expected_sha256"),
        backup=bool(arguments["backup"]),
        timeout_sec=timeout_sec,
        encoding=str(arguments["encoding"]),
    )


def _affected_tests(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    return select_affected_tests(
        resolve_path(str(arguments["cwd"])),
        changed_paths=arguments.get("changed_paths"),
        base=arguments.get("base"),
        fallback_policy=arguments["fallback_policy"],
        deadline=deadline,
    )


def _adapter_required(arguments: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    del arguments, timeout_sec
    raise ToolError("workflow_adapter_required", "This action requires an active semantic runtime adapter.")


def _interaction_action(arguments: dict[str, Any], timeout_sec: float, context: ActionContext | None = None) -> dict[str, Any]:
    # The generic workflow tool and stored definitions cannot install this
    # trusted in-process adapter. No approval or raw action is persisted.
    if context is None or context.interaction_dispatch is None:
        raise ToolError("interaction_local_adapter_required", "Interaction execution requires a trusted local adapter.")
    return context.interaction_dispatch(arguments, timeout_sec, context)


ACTION_HANDLERS: dict[str, ActionHandler] = {
    "interaction_action": _interaction_action,
    "interaction_plan_action": _interaction_action,
    "interaction_plan_read": _interaction_action,
    "apply_patch": _apply_patch,
    "affected_tests": _affected_tests,
    "verify_changes": _verify_changes,
    "git_status": _git_status,
    "git_stage": _git_stage,
    "git_commit": _git_commit,
    "run_durable_job": _run_durable_job,
    "check_file": _check_file,
    "check_http": _check_http,
    "desktop_semantic_action": _adapter_required,
    "browser_action": _adapter_required,
}

ACTION_DESCRIPTORS: dict[str, ActionDescriptor] = {
    "interaction_action": ActionDescriptor(
        "interaction_action", InteractionActionInput, _interaction_action, True, "never",
        frozenset({"interaction_receipt"}), cancel_mode="deferred",
    ),
    "interaction_plan_action": ActionDescriptor(
        "interaction_plan_action", InteractionActionInput, _interaction_action, True, "never",
        frozenset({"interaction_pending"}), cancel_mode="deferred",
    ),
    "interaction_plan_read": ActionDescriptor(
        "interaction_plan_read", InteractionActionInput, _interaction_action, False, "never",
        frozenset(), cancel_mode="deferred",
    ),
    "apply_patch": ActionDescriptor(
        "apply_patch", ApplyPatchInput, _apply_patch, True, "never", frozenset({"patch_effect_intent"}),
        execution_route="native.filesystem",
    ),
    "affected_tests": ActionDescriptor(
        "affected_tests", AffectedTestsInput, _affected_tests, False, "never", frozenset(),
        execution_route="native.code",
    ),
    "verify_changes": ActionDescriptor(
        "verify_changes", VerifyChangesInput, _verify_changes, False, "never", frozenset(),
        execution_route="native.code",
    ),
    "git_status": ActionDescriptor(
        "git_status", GitStatusInput, _git_status, False, "transient", frozenset(),
        execution_route="native.git",
    ),
    "git_stage": ActionDescriptor(
        "git_stage", GitStageInput, _git_stage, True, "never", frozenset({"git_stage_intent"}),
        execution_route="native.git",
    ),
    "git_commit": ActionDescriptor(
        "git_commit", GitCommitInput, _git_commit, True, "never", frozenset({"git_commit_intent"}),
        execution_route="native.git",
    ),
    "run_durable_job": ActionDescriptor(
        "run_durable_job",
        DurableJobInput,
        _run_durable_job,
        True,
        "never",
        frozenset({"job_request_key_intent"}),
        frozenset(),
        "cooperative",
        execution_route="native.process",
    ),
    "check_file": ActionDescriptor(
        "check_file", CheckFileInput, _check_file, False, "never", frozenset(),
        execution_route="native.filesystem",
    ),
    "check_http": ActionDescriptor("check_http", CheckHttpInput, _check_http, False, "transient", frozenset()),
    "desktop_semantic_action": ActionDescriptor(
        "desktop_semantic_action", SemanticActionInput, _adapter_required, True, "never",
        frozenset({"ui_element_state"}), availability="adapter_required",
        execution_route="semantic.windows_uia",
    ),
    "browser_action": ActionDescriptor(
        "browser_action", BrowserActionInput, _adapter_required, True, "never",
        frozenset({"browser_state"}), availability="adapter_required",
        execution_route="semantic.browser",
    ),
}


def get_action_descriptor(name: str) -> ActionDescriptor:
    descriptor = ACTION_DESCRIPTORS.get(name)
    if descriptor is None:
        raise ToolError(
            "workflow_action_not_allowed",
            f"Workflow action {name!r} is not allowlisted.",
            hint=f"Use one of: {', '.join(sorted(ACTION_DESCRIPTORS))}.",
        )
    return descriptor


def validate_operation(
    name: str,
    arguments: dict[str, Any],
    postcondition: dict[str, Any] | None,
) -> tuple[ActionDescriptor, dict[str, Any]]:
    descriptor = get_action_descriptor(name)
    if descriptor.availability != "available":
        raise ToolError(
            "workflow_action_unavailable",
            f"Workflow action {name!r} is {descriptor.availability} and cannot be planned or executed.",
        )
    try:
        validated = descriptor.input_model.model_validate(arguments).model_dump()
    except ValidationError as exc:
        raise ToolError("invalid_workflow_arguments", f"Invalid {name} arguments: {exc.errors(include_url=False)}") from exc
    for field in descriptor.secret_fields:
        value = validated.get(field)
        if value is not None:
            raise ToolError(
                "workflow_secret_literal_not_supported",
                f"Durable workflow action {name!r} cannot persist literal secret field {field!r}.",
                hint="Use a future opaque secret-reference contract instead of embedding credentials in workflow JSON.",
            )
    if descriptor.mutates:
        kind = str((postcondition or {}).get("kind", ""))
        if kind not in descriptor.allowed_postconditions:
            raise ToolError(
                "workflow_postcondition_required",
                f"Mutating action {name!r} requires a supported postcondition.",
            )
    return descriptor, validated


def derive_action_resource_claims(
    name: str,
    arguments: dict[str, Any],
    postcondition: dict[str, Any] | None,
) -> tuple[ResourceClaim, ...]:
    """Derive a conservative authoritative footprint for one allowlisted workflow action."""

    _descriptor, validated = validate_operation(name, arguments, postcondition)
    claims: list[ResourceClaim] = []
    if name == "run_durable_job":
        claims.append(coordination_claim(exclusive=True))
        claims.append(path_claim(str(validated["cwd"]), "write", scope="subtree"))
        return canonical_claims(claims)

    claims.append(coordination_claim(exclusive=name in {"git_stage", "git_commit"}))
    if name in INTERACTION_ACTIONS:
        if validated["surface_kind"] == "desktop":
            from tools.desktop.admission import DESKTOP_INPUT_CLAIMS

            claims.extend(DESKTOP_INPUT_CLAIMS)
        else:
            claims.append(ResourceClaim("browser", "interaction-" + validated["surface_id"], "write"))
    elif name == "check_file":
        claims.append(path_claim(str(validated["path"]), "read"))
    elif name == "check_http":
        claims.append(endpoint_claim(str(validated["url"])))
    elif name == "affected_tests":
        claims.append(path_claim(str(validated["cwd"]), "read", scope="subtree"))
    elif name == "verify_changes":
        # pytest executes repository code and Ruff fix may mutate; treat the repo as write-coarse
        # unless a future isolation policy proves a narrower footprint.
        claims.append(path_claim(str(validated["cwd"]), "write", scope="subtree"))
    elif name == "apply_patch":
        claims.append(path_claim(str(validated["cwd"]), "write", scope="subtree"))
    elif name in {"git_status", "git_stage", "git_commit"}:
        repo = resolve_path(str(validated["repo"]))
        common_dir_raw = _run_git({"repo": str(repo)}, 10, "rev-parse", "--git-common-dir")["stdout"].strip()
        common_dir = Path(common_dir_raw)
        if not common_dir.is_absolute():
            common_dir = (repo / common_dir).resolve(strict=False)
        claims.append(path_claim(repo, "write" if name in {"git_stage", "git_commit"} else "read", scope="subtree"))
        claims.append(
            path_claim(
                common_dir,
                "write" if name in {"git_stage", "git_commit"} else "read",
                scope="subtree",
                kind="git",
            )
        )
    else:  # pragma: no cover - validate_operation rejects unavailable adapters
        raise ToolError("workflow_resource_footprint_unavailable", f"No resource footprint is defined for {name!r}.")
    return canonical_claims(claims)


def validate_workflow_definition(definition: WorkflowDefinition) -> None:
    workflow_topological_order(definition)
    interactions = [step for step in definition.steps if step.action in INTERACTION_ACTIONS]
    if interactions:
        action_names = {step.action for step in interactions}
        if (
            definition.execution_mode != "dag" or definition.max_parallel_steps != 1
            or len(interactions) != len(definition.steps) or len(interactions) > 16
            or ("interaction_action" in action_names and bool(action_names & DYNAMIC_INTERACTION_ACTIONS))
            or len({step.arguments.get("owner") for step in interactions if isinstance(step.arguments.get("owner"), str)}) != 1
        ):
            raise ToolError("interaction_workflow_scope", "Interaction tasks require one owner and a bounded sequential DAG.")
        for index, step in enumerate(interactions):
            if (
                step.max_retries != 0 or step.execution_intent is not None or not 0 < step.timeout_sec <= 60
                or step.depends_on != ((interactions[index-1].step_id,) if index else ())
            ):
                raise ToolError("interaction_workflow_scope", "Interaction tasks must be ordered and non-retrying.")
    for step in definition.steps:
        _descriptor, validated = validate_operation(step.action, step.arguments, step.postcondition)
        if definition.execution_mode == "dag" and step.action == "verify_changes" and validated["ruff_fix"]:
            raise ToolError(
                "workflow_parallel_fix_unavailable",
                "DAG verification cannot apply Ruff fixes without a mutation recovery contract.",
            )
        if step.execution_intent is not None:
            try:
                intent = ExecutionIntent(**step.execution_intent)
            except (TypeError, ValueError) as exc:
                raise ToolError(
                    "invalid_execution_intent",
                    f"Invalid execution intent for step {step.name!r}: {exc}",
                ) from exc
            intent_route_rules(intent.name)


def prepare_action_intent(
    name: str,
    arguments: dict[str, Any],
    postcondition: dict[str, Any] | None,
    *,
    timeout_sec: float = 60,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Materialize result-independent recovery intent before a side effect begins."""

    deadline = time.monotonic() + timeout_sec

    def remaining() -> float:
        budget = deadline - time.monotonic()
        if budget <= 0:
            raise TimeoutError("Workflow intent deadline expired.")
        return budget

    descriptor, validated = validate_operation(name, arguments, postcondition)
    if not descriptor.mutates:
        return postcondition, None
    if name == "interaction_plan_action":
        raise ToolError("interaction_local_adapter_required", "Dynamic interaction requires live preparation under workflow admission.")
    if name == "interaction_action":
        binding = {key: validated[key] for key in ("owner", "request_id", "digest")}
        return {"kind": "interaction_receipt", "expected": binding}, {"interaction_binding": binding}
    if name == "apply_patch":
        root = resolve_path(str(validated["cwd"]))
        planned = apply_patch_transaction(
            root,
            str(validated["patch"]),
            dry_run=True,
            expected_sha256=validated.get("expected_sha256"),
            backup=False,
            timeout_sec=remaining(),
            encoding=str(validated["encoding"]),
        )
        files: list[dict[str, Any]] = []
        for item in planned["files"]:
            operation = str(item["operation"])
            old_path = item.get("old_path")
            new_path = item.get("new_path")
            if operation in {"delete", "rename"} and isinstance(old_path, str):
                files.append({"path": str((root / old_path).resolve(strict=False)), "absent": True})
            if operation != "delete":
                target = new_path or old_path
                digest = item.get("sha256_after")
                if isinstance(target, str) and isinstance(digest, str):
                    files.append({
                        "path": str((root / target).resolve(strict=False)),
                        "sha256": digest,
                    })
        patch_expected: dict[str, Any] = {"files": files}
        return {"kind": "files_all_sha256", "expected": patch_expected}, {
            "file_count": len(planned["files"]),
            "files": files,
        }
    if name == "git_stage":
        canonical = {
            "kind": "git_index_contains",
            "expected": {
                "repo": str(resolve_path(str(validated["repo"]))),
                "paths": list(validated["paths"]),
            },
        }
        return canonical, {"requested_paths": list(validated["paths"])}
    if name == "git_commit":
        repo = str(resolve_path(str(validated["repo"])))
        git_args = {"repo": repo}
        before_head = _run_git(git_args, min(10, remaining()), "rev-parse", "HEAD")["stdout"].strip()
        staged_tree = _run_git(git_args, min(10, remaining()), "write-tree")["stdout"].strip()
        message_hash = hashlib.sha256(str(validated["message"]).strip().encode("utf-8")).hexdigest()
        commit_expected: dict[str, Any] = {
            "repo": repo,
            "before_head": before_head,
            "staged_tree": staged_tree,
            "message_sha256": message_hash,
        }
        return {"kind": "git_commit_effect", "expected": commit_expected}, commit_expected
    if name == "run_durable_job":
        request_key = str(validated["idempotency_key"])
        job_expected: dict[str, Any] = {"request_key": request_key, "status": "succeeded"}
        return {"kind": "job_request_key_state", "expected": job_expected}, {"request_key": request_key}
    return postcondition, None


def execute_action(
    name: str,
    arguments: dict[str, Any],
    timeout_sec: float,
    context: ActionContext | None = None,
) -> dict[str, Any]:
    descriptor = get_action_descriptor(name)
    try:
        validated = descriptor.input_model.model_validate(arguments).model_dump()
    except ValidationError as exc:
        raise ToolError("invalid_workflow_arguments", f"Invalid {name} arguments: {exc.errors(include_url=False)}") from exc
    handler = ACTION_HANDLERS[name]
    if context is not None and "context" in inspect.signature(handler).parameters:
        return handler(validated, timeout_sec, context)
    return handler(validated, timeout_sec)

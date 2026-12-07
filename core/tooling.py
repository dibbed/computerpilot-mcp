"""MCP annotations, schema aliases, and compact exception handling."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Annotated, Any, TypeVar

from mcp.types import ToolAnnotations
from pydantic import Field

from core.lifecycle import RUNTIME_LIFECYCLE
from core.recovery import (
    OPERATION_RECOVERY,
    operation_recovery_context,
    uses_native_uia_dispatch_protocol,
)
from core.response import failure
from core.timings import tool_timing, trace_operation
from core.tool_activity import TOOL_ACTIVITY

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
MUTATING = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)
OPEN_WORLD_READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
OPEN_WORLD_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True)

PathArg = Annotated[str, Field(min_length=1, max_length=32_767, description="Absolute or server-root-relative path.")]
SmallText = Annotated[str, Field(max_length=100_000)]
OffsetArg = Annotated[int, Field(ge=0, le=10_000_000)]
LimitArg = Annotated[int, Field(ge=1, le=5_000)]
TimeoutArg = Annotated[float, Field(gt=0, le=3_600)]


F = TypeVar("F", bound=Callable[..., Any])

_TARGET_FIELDS = ("path", "source", "destination", "cwd", "job_id", "workflow_id", "operation_id", "pid", "session_id", "project_name")
_PRIVATE_COMMAND_ID_TOOLS = frozenset({"run_process", "run_powershell", "run_cmd", "run_shell", "cancel_operation"})
_CONTROL_PLANE_SYNC = frozenset({"job_status", "cancel_job", "cancel_operation", "workflow_status", "workflow_cancel"})

MUTATING_TOOL_OPERATIONS = frozenset(
    {
        "write_file",
        "create_file",
        "delete_file",
        "move_file",
        "copy_file",
        "replace_exact",
        "replace_between_anchors",
        "replace_function",
        "replace_class",
        "safe_refactor",
        "apply_patch",
        "run_process",
        "run_powershell",
        "run_cmd",
        "run_shell",
        "cancel_operation",
        "kill_process",
        "run_background",
        "sandbox_launch",
        "run_pytest",
        "run_ruff",
        "run_mypy",
        "verify_changes",
        "start_verification",
        "collect_diagnostics",
        "start_validation_watch",
        "rename_symbol",
        "apply_code_action",
        "git_create_branch",
        "git_stage",
        "git_commit",
        "git_restore_file",
        "excel_write_range",
        "excel_clear_range",
        "excel_add_sheet",
        "excel_rename_sheet",
        "excel_delete_sheet",
        "excel_set_formula",
        "excel_create_table",
        "docx_replace_text",
        "docx_insert_paragraph",
        "docx_replace_table_cell",
        "docx_create",
        "pdf_create_from_text",
        "pdf_create_from_markdown",
        "browser_click",
        "browser_fill",
        "browser_click_semantic",
        "browser_fill_semantic",
        "browser_select",
        "browser_tabs",
        "browser_upload",
        "browser_download",
        "browser_screenshot",
        "browser_close",
        "desktop_screenshot",
        "mouse_click",
        "keyboard_type",
        "hotkey",
        "memory_update",
        "submit_job",
        "submit_jobs",
        "cancel_job",
        "reconcile_operation",
        "acknowledge_uncertain_operation",
        "ui_invoke",
        "ui_set_value",
        "ui_select",
        "workflow_start",
        "workflow_execute",
        "workflow_reconcile",
        "workflow_acknowledge_operation",
        "workflow_resume",
        "workflow_cancel",
    }
)


def _mutation_target(
    operation: str, signature: inspect.Signature, args: tuple[Any, ...], kwargs: dict[str, Any],
) -> str | None:
    """Extract only bounded non-secret mutation identity metadata for recovery."""
    try:
        bound = signature.bind_partial(*args, **kwargs)
    except TypeError:
        return None
    values: list[str] = []
    for name in _TARGET_FIELDS:
        if name == "operation_id" and operation in _PRIVATE_COMMAND_ID_TOOLS:
            continue
        if name not in bound.arguments:
            continue
        value = bound.arguments[name]
        if value is None:
            continue
        values.append(f"{name}={str(value)[:500]}")
    return ";".join(values)[:1_000] if values else None


def compact_errors(operation: str) -> Callable[[F], F]:
    """Convert tool exceptions into small structured failures while preserving schemas."""

    def decorate(fn: F) -> F:
        signature = inspect.signature(fn)
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                try:
                    with TOOL_ACTIVITY.track(operation), tool_timing(operation):
                        if operation in MUTATING_TOOL_OPERATIONS:
                            target = _mutation_target(operation, signature, args, kwargs)
                            with RUNTIME_LIFECYCLE.mutation(operation):
                                handle = OPERATION_RECOVERY.begin(
                                    operation,
                                    target,
                                    native_uia_protocol=uses_native_uia_dispatch_protocol(operation),
                                )
                                recovery_scope = None
                                try:
                                    with (
                                        operation_recovery_context(handle) as recovery_scope,
                                        trace_operation(handle.operation_id if handle is not None else None),
                                    ):
                                        result = await fn(*args, **kwargs)
                                except BaseException:
                                    try:
                                        if (
                                            recovery_scope is not None
                                            and recovery_scope.native_test_dispatch.is_set()
                                        ):
                                            OPERATION_RECOVERY.mark_uncertain(handle, "native_test_execution_outcome_unknown")
                                        else:
                                            OPERATION_RECOVERY.finish(handle, known_result="raised")
                                    except Exception:
                                        pass
                                    raise
                                OPERATION_RECOVERY.finish_returned(handle, result)
                                return result
                        return await fn(*args, **kwargs)
                except Exception as exc:  # boundary: errors become MCP data
                    return failure(operation, exc)

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                with TOOL_ACTIVITY.track(operation), tool_timing(operation):
                    if operation in MUTATING_TOOL_OPERATIONS:
                        target = _mutation_target(operation, signature, args, kwargs)
                        with RUNTIME_LIFECYCLE.mutation(operation):
                            handle = OPERATION_RECOVERY.begin(
                                operation,
                                target,
                                native_uia_protocol=uses_native_uia_dispatch_protocol(operation),
                            )
                            recovery_scope = None
                            try:
                                with (
                                    operation_recovery_context(handle) as recovery_scope,
                                    trace_operation(handle.operation_id if handle is not None else None),
                                ):
                                    result = fn(*args, **kwargs)
                            except BaseException:
                                try:
                                    if (
                                        recovery_scope is not None
                                        and recovery_scope.native_test_dispatch.is_set()
                                    ):
                                        OPERATION_RECOVERY.mark_uncertain(handle, "native_test_execution_outcome_unknown")
                                    else:
                                        OPERATION_RECOVERY.finish(handle, known_result="raised")
                                except Exception:
                                    pass
                                raise
                            OPERATION_RECOVERY.finish_returned(handle, result)
                            return result
                    return fn(*args, **kwargs)
            except Exception as exc:  # boundary: errors become MCP data
                return failure(operation, exc)

        if operation in _CONTROL_PLANE_SYNC or operation == "job_wait":
            @functools.wraps(fn)
            async def isolated_wrapper(*args: Any, **kwargs: Any) -> Any:
                import anyio.to_thread

                from core.operation_control import control_worker_limiter, wait_worker_limiter

                limiter = wait_worker_limiter() if operation == "job_wait" else control_worker_limiter()
                # Keep the complete sync activity/recovery scope in its worker;
                # a cancelled request must not abandon its mutation bookkeeping.
                return await anyio.to_thread.run_sync(functools.partial(sync_wrapper, *args, **kwargs), limiter=limiter)

            return isolated_wrapper  # type: ignore[return-value]
        return sync_wrapper  # type: ignore[return-value]

    return decorate

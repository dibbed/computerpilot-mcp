"""MCP registration for direct, PowerShell, and platform shell execution."""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from pydantic import Field

from core.artifacts import default_delivery
from core.audit import audit_action
from core.config import PROJECT_ROOT, resolve_path
from core.errors import ToolError
from core.executor import run_bounded
from core.operation_control import OPERATIONS, cancellation_audit_target, run_cancellable_operation
from core.resource_claims import ResourceClaim, coordination_claim, managed_resource_claims, path_claim
from core.tooling import OPEN_WORLD_WRITE, READ_ONLY, compact_errors
from tools.jobs.registry import JobResourceSpec

CommandAccess = Literal["auto", "exclusive", "read", "declared"]
_ACCESS_DESCRIPTION = (
    "Auto scopes writes to cwd or supplied resources. Declared requires explicit resources. "
    "Use exclusive for unknown/global effects. Legacy read is a compatibility hint and stays exclusive. "
    "Claims are cooperative, not isolation; declare all shared resources. Reports effective_access."
)


def _command_claims(
    working: Path, access: CommandAccess, resources: list[JobResourceSpec] | None,
) -> tuple[list[ResourceClaim], str]:
    if access in {"read", "exclusive"}:
        if resources is not None:
            raise ToolError("command_resource_mode_invalid", "Resources require access='auto' or 'declared'.")
        return [coordination_claim(exclusive=True), path_claim(working, "write", scope="subtree")], "exclusive"
    if resources is None and access == "auto":
        return [coordination_claim(), path_claim(working, "write", scope="subtree")], "workspace"
    if not resources:
        raise ToolError("command_resource_mode_invalid", "Declared access requires explicit resource claims.")
    claims = [coordination_claim(), path_claim(working, "read")]
    for resource in resources:
        path = Path(resource.path)
        claims.append(path_claim(path if path.is_absolute() else working / path, resource.mode, scope=resource.scope))
    return claims, "declared"


def _cwd(value: str | None) -> Path:
    return resolve_path(value) if value else PROJECT_ROOT


@contextmanager
def _managed_command_claims(
    working: Path, timeout_sec: float, cancel_event: threading.Event | None = None,
    *, claims: list[ResourceClaim] | None = None,
) -> Iterator[float]:
    """Hold the selected cooperative claims until owned process cleanup finishes."""
    deadline = time.monotonic() + timeout_sec
    if claims is None:
        claims, _ = _command_claims(working, "exclusive", None)
    with managed_resource_claims(
        claims,
        category="native.command",
        timeout_sec=timeout_sec,
        cancel_event=cancel_event,
    ):
        remaining = deadline - time.monotonic()
        if cancel_event is not None and cancel_event.is_set():
            raise ToolError("command_cancelled", "The command was cancelled before dispatch.")
        if remaining <= 0:
            raise ToolError("resource_admission_timeout", "The command was not started before the admission deadline.")
        yield remaining


def _report_effective_access(
    result: dict[str, Any], requested: CommandAccess, effective: str,
) -> dict[str, Any]:
    """Expose actual coordination; legacy read remains conservative."""
    result["effective_access"] = effective
    if requested == "read":
        result["access_reason"] = "terminal_command_read_untrusted"
    return result


def _audit_command(operation: str, command: list[str], cwd: Path, *, script_chars: int | None = None) -> None:
    digest = hashlib.sha256("\0".join(command).encode("utf-8", errors="replace")).hexdigest()
    details: dict[str, Any] = {
        "executable": command[0],
        "argument_count": max(len(command) - 1, 0),
        "command_sha256": digest,
    }
    if script_chars is not None:
        details["script_chars"] = script_chars
    audit_action(operation, target=cwd, details=details)


def register(mcp: MCPServer) -> None:
    output_default = default_delivery()

    @mcp.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("run_process")
    async def run_process(
        executable: Annotated[str, Field(min_length=1, max_length=32_767)],
        args: Annotated[list[str] | None, Field(max_length=200)] = None,
        cwd: Annotated[str | None, Field(max_length=32_767)] = None,
        timeout_sec: Annotated[float, Field(gt=0, le=3_600)] = 60,
        stdout_limit: Annotated[int | None, Field(ge=0)] = None,
        stderr_limit: Annotated[int | None, Field(ge=0)] = None,
        output_mode: Literal["head", "tail", "both"] = "tail",
        env: Annotated[dict[str, str] | None, Field(max_length=100)] = None,
        stdin_text: Annotated[str | None, Field(max_length=100_000)] = None,
        delivery: Literal["inline", "file", "auto"] = output_default,
        operation_id: Annotated[str | None, Field(
            min_length=8, max_length=128,
            description="Client-chosen id for cancel_operation; enables HTTP cancellation.",
        )] = None,
        access: Annotated[CommandAccess, Field(description=_ACCESS_DESCRIPTION)] = "auto",
        resources: Annotated[list[JobResourceSpec] | None, Field(max_length=32)] = None,
    ) -> dict[str, Any]:
        """Run an executable with a timeout and optional per-stream output limits. For long work use submit_job then job_wait."""

        def execute(cancel: threading.Event) -> dict[str, Any]:
            working = _cwd(cwd)
            process_args = args or []
            command = [executable, *process_args]
            _audit_command("run_process", command, working)
            claims, effective = _command_claims(working, access, resources)
            with _managed_command_claims(working, timeout_sec, cancel, claims=claims) as remaining:
                result = run_bounded(
                    command,
                    cwd=working,
                    timeout_sec=remaining,
                    stdout_limit=stdout_limit,
                    stderr_limit=stderr_limit,
                    output_mode=output_mode,
                    env=env,
                    stdin_text=stdin_text,
                    delivery=delivery,
                    cancel_event=cancel,
                )
            result = _report_effective_access(result, access, effective)
            result["command"] = {"executable": executable, "argument_count": len(process_args)}
            audit_action(
                "run_process", target=working, outcome="completed",
                details={"pid": result["pid"], "exit_code": result["exit_code"]},
            )
            return result

        return await run_cancellable_operation(operation_id, "run_process", execute)

    @mcp.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("run_powershell")
    async def run_powershell(
        script: Annotated[str, Field(min_length=1, max_length=100_000)],
        cwd: Annotated[str | None, Field(max_length=32_767)] = None,
        timeout_sec: Annotated[float, Field(gt=0, le=3_600)] = 60,
        stdout_limit: Annotated[int | None, Field(ge=0)] = None,
        stderr_limit: Annotated[int | None, Field(ge=0)] = None,
        output_mode: Literal["head", "tail", "both"] = "tail",
        env: Annotated[dict[str, str] | None, Field(max_length=100)] = None,
        delivery: Literal["inline", "file", "auto"] = output_default,
        operation_id: Annotated[str | None, Field(min_length=8, max_length=128)] = None,
        access: Annotated[CommandAccess, Field(description=_ACCESS_DESCRIPTION)] = "auto",
        resources: Annotated[list[JobResourceSpec] | None, Field(max_length=32)] = None,
    ) -> dict[str, Any]:
        """Run PowerShell non-interactively with optional output limits and a hard timeout.
        For cmdlets/pipelines; prefer run_process or native file/search/Git tools.
        """

        def execute(cancel: threading.Event) -> dict[str, Any]:
            executable = shutil.which("pwsh") or shutil.which("powershell")
            if executable is None:
                raise ToolError("powershell_not_found", "Neither pwsh nor powershell is available on PATH.")
            working = _cwd(cwd)
            command = [executable, "-NoLogo", "-NoProfile", "-NonInteractive"]
            if os.name == "nt":
                command.extend(["-ExecutionPolicy", "Bypass"])
            command.extend(["-Command", script])
            _audit_command("run_powershell", command, working, script_chars=len(script))
            claims, effective = _command_claims(working, access, resources)
            with _managed_command_claims(working, timeout_sec, cancel, claims=claims) as remaining:
                result = run_bounded(
                    command,
                    cwd=working,
                    timeout_sec=remaining,
                    stdout_limit=stdout_limit,
                    stderr_limit=stderr_limit,
                    output_mode=output_mode,
                    env=env,
                    delivery=delivery,
                    cancel_event=cancel,
                )
            result = _report_effective_access(result, access, effective)
            result["command"] = {"shell": Path(executable).name, "script_chars": len(script)}
            audit_action(
                "run_powershell", target=working, outcome="completed",
                details={"pid": result["pid"], "exit_code": result["exit_code"]},
            )
            return result

        return await run_cancellable_operation(operation_id, "run_powershell", execute)

    if os.name == "nt":
        @mcp.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
        @compact_errors("run_cmd")
        async def run_cmd(
            command_text: Annotated[str, Field(min_length=1, max_length=100_000)],
            cwd: Annotated[str | None, Field(max_length=32_767)] = None,
            timeout_sec: Annotated[float, Field(gt=0, le=3_600)] = 60,
            stdout_limit: Annotated[int | None, Field(ge=0)] = None,
            stderr_limit: Annotated[int | None, Field(ge=0)] = None,
            output_mode: Literal["head", "tail", "both"] = "tail",
            env: Annotated[dict[str, str] | None, Field(max_length=100)] = None,
            delivery: Literal["inline", "file", "auto"] = output_default,
            operation_id: Annotated[str | None, Field(min_length=8, max_length=128)] = None,
            access: Annotated[CommandAccess, Field(description=_ACCESS_DESCRIPTION)] = "auto",
            resources: Annotated[list[JobResourceSpec] | None, Field(max_length=32)] = None,
        ) -> dict[str, Any]:
            """Run one Windows CMD command line with optional output limits and a hard timeout."""

            def execute(cancel: threading.Event) -> dict[str, Any]:
                executable = os.environ.get("COMSPEC") or shutil.which("cmd.exe")
                if not executable:
                    raise ToolError("cmd_not_found", "cmd.exe is unavailable.")
                working = _cwd(cwd)
                command = [executable, "/d", "/s", "/c", command_text]
                _audit_command("run_cmd", command, working, script_chars=len(command_text))
                claims, effective = _command_claims(working, access, resources)
                with _managed_command_claims(working, timeout_sec, cancel, claims=claims) as remaining:
                    result = run_bounded(
                        command,
                        cwd=working,
                        timeout_sec=remaining,
                        stdout_limit=stdout_limit,
                        stderr_limit=stderr_limit,
                        output_mode=output_mode,
                        env=env,
                        delivery=delivery,
                        cancel_event=cancel,
                    )
                result = _report_effective_access(result, access, effective)
                result["command"] = {"shell": "cmd.exe", "command_chars": len(command_text)}
                audit_action(
                    "run_cmd",
                    target=working,
                    outcome="completed",
                    details={"pid": result["pid"], "exit_code": result["exit_code"]},
                )
                return result

            return await run_cancellable_operation(operation_id, "run_cmd", execute)
    else:
        @mcp.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
        @compact_errors("run_shell")
        async def run_shell(
            command_text: Annotated[str, Field(min_length=1, max_length=100_000)],
            cwd: Annotated[str | None, Field(max_length=32_767)] = None,
            timeout_sec: Annotated[float, Field(gt=0, le=3_600)] = 60,
            stdout_limit: Annotated[int | None, Field(ge=0)] = None,
            stderr_limit: Annotated[int | None, Field(ge=0)] = None,
            output_mode: Literal["head", "tail", "both"] = "tail",
            env: Annotated[dict[str, str] | None, Field(max_length=100)] = None,
            delivery: Literal["inline", "file", "auto"] = output_default,
            operation_id: Annotated[str | None, Field(min_length=8, max_length=128)] = None,
            access: Annotated[CommandAccess, Field(description=_ACCESS_DESCRIPTION)] = "auto",
            resources: Annotated[list[JobResourceSpec] | None, Field(max_length=32)] = None,
        ) -> dict[str, Any]:
            """Run one POSIX sh command line with explicit shell expansion and a hard timeout."""

            def execute(cancel: threading.Event) -> dict[str, Any]:
                executable = shutil.which("sh")
                if executable is None:
                    raise ToolError("posix_shell_not_found", "A POSIX sh executable is unavailable on PATH.")
                working = _cwd(cwd)
                command = [executable, "-c", command_text]
                _audit_command("run_shell", command, working, script_chars=len(command_text))
                claims, effective = _command_claims(working, access, resources)
                with _managed_command_claims(working, timeout_sec, cancel, claims=claims) as remaining:
                    result = run_bounded(
                        command,
                        cwd=working,
                        timeout_sec=remaining,
                        stdout_limit=stdout_limit,
                        stderr_limit=stderr_limit,
                        output_mode=output_mode,
                        env=env,
                        delivery=delivery,
                        cancel_event=cancel,
                    )
                result = _report_effective_access(result, access, effective)
                result["command"] = {"shell": Path(executable).name, "command_chars": len(command_text)}
                audit_action(
                    "run_shell",
                    target=working,
                    outcome="completed",
                    details={"pid": result["pid"], "exit_code": result["exit_code"]},
                )
                return result

            return await run_cancellable_operation(operation_id, "run_shell", execute)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    @compact_errors("command_status")
    async def command_status(
        operation_id: Annotated[str, Field(min_length=8, max_length=128)],
    ) -> dict[str, Any]:
        """Check a foreground command by its client-chosen operation_id in this runtime. For durable output, use job_status/job_output."""
        return OPERATIONS.status(operation_id)

    @mcp.tool(annotations=OPEN_WORLD_WRITE, structured_output=True)
    @compact_errors("cancel_operation")
    def cancel_operation(
        operation_id: Annotated[str, Field(min_length=8, max_length=128)],
    ) -> dict[str, Any]:
        """Cancel one in-flight terminal command by its client-chosen operation_id; the HTTP-safe explicit contract."""
        audit_action("cancel_operation", target=cancellation_audit_target(operation_id), durable=True)
        return OPERATIONS.request_cancel(operation_id)

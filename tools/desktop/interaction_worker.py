"""Private, one-shot UIA worker under the existing native process owner.

Each command gets one COM apartment in its own process. No new scheduler,
arbitrary method invocation, shell, or independent recovery authority.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
from contextlib import nullcontext, redirect_stdout
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from pydantic import Field, TypeAdapter, ValidationError

from core.errors import NativeUIAFailure, ToolError, valid_native_uia_diagnostic
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation
from core.interaction.engine import NotDispatched
from core.interaction.models import Contract, DesktopAttach, ExplorerAttach, UINode
from core.interaction.vision import PixelBox
from core.process_ownership import spawn_owned_process
from core.recovery_models import NativeUIATarget
from core.resource_claims import RESOURCE_CAPABILITY_ENV, current_resource_capability
from tools.desktop.interaction_deadline import WORKER_DEADLINE_ENV, worker_budget, worker_cutoff
from tools.desktop.interaction_visual import DesktopVisualProof, dispatch_visual

_ROOT = Path(__file__).resolve().parents[2]
_MAX_REQUEST = 256 * 1024
_MAX_RESPONSE = 32 * 1024 * 1024
_READ_TIMEOUT = 10.0


class ListCall(Contract):
    kind: Literal["list"] = "list"
    pid: Annotated[int, Field(gt=0)]
    title: Annotated[str, Field(min_length=1, max_length=500)]


class VerifyCall(Contract):
    kind: Literal["verify"] = "verify"
    window: DesktopAttach


class ObserveCall(Contract):
    kind: Literal["observe"] = "observe"
    window: DesktopAttach
    limit: Annotated[int, Field(ge=1, le=5000)]
    semantic_only: bool = False
    cache_properties: bool = False


class ExplorerObserveCall(Contract):
    kind: Literal["explorer_observe"] = "explorer_observe"
    scope: ExplorerAttach
    limit: Annotated[int, Field(ge=1, le=5000)]


class PrepareCall(Contract):
    kind: Literal["prepare"] = "prepare"
    window: DesktopAttach
    node: UINode


class CheckCall(Contract):
    kind: Literal["check"] = "check"
    window: DesktopAttach
    expected: Expectation


class CaptureCall(Contract):
    kind: Literal["capture"] = "capture"
    window: DesktopAttach
    crop: PixelBox


class DispatchCall(Contract):
    kind: Literal["dispatch"] = "dispatch"
    window: DesktopAttach
    node: UINode
    target: NativeUIATarget
    request: ActionRequest
    receipt: ActionReceipt
    journal: Annotated[str, Field(min_length=1, max_length=32767)]
    generation: Annotated[str, Field(min_length=1, max_length=128)]


class PhysicalDragDispatchCall(Contract):
    kind: Literal["physical_drag_dispatch"] = "physical_drag_dispatch"
    window: DesktopAttach
    node: UINode
    target: NativeUIATarget
    destination: UINode
    destination_identity: NativeUIATarget
    request: ActionRequest
    receipt: ActionReceipt
    journal: Annotated[str, Field(min_length=1, max_length=32767)]
    generation: Annotated[str, Field(min_length=1, max_length=128)]


class VisualDispatchCall(Contract):
    kind: Literal["visual_dispatch"] = "visual_dispatch"
    window: DesktopAttach
    target: NativeUIATarget
    proof: DesktopVisualProof
    request: ActionRequest
    receipt: ActionReceipt
    journal: Annotated[str, Field(min_length=1, max_length=32767)]
    generation: Annotated[str, Field(min_length=1, max_length=128)]


WorkerCall = Annotated[
    ListCall | VerifyCall | ObserveCall | ExplorerObserveCall | PrepareCall | CheckCall | CaptureCall
    | DispatchCall | VisualDispatchCall | PhysicalDragDispatchCall,
    Field(discriminator="kind"),
]
_CALL: TypeAdapter[WorkerCall] = TypeAdapter(cast(Any, WorkerCall))


def _environment(*, mutation: bool) -> dict[str, str]:
    allowed = {
        "systemroot", "windir", "path", "temp", "tmp", "userprofile", "appdata", "localappdata",
        "programfiles", "programfiles(x86)", "programdata", "homedrive", "homepath", "systemdrive",
    }
    env = {key: value for key, value in os.environ.items() if key.casefold() in allowed}
    # These are process-owned native selectors, not caller-provided environment
    # or paths. Without them the isolated worker silently resets to auto and
    # managed installs lose the verified wheel selector.
    mode = os.getenv("MCP_NATIVE_BACKEND", "auto").strip().casefold() or "auto"
    managed = os.getenv("MCP_NATIVE_MANAGED_SHA")
    if mode not in {"auto", "python", "rust"} or (
        managed is not None and managed != "disabled" and not re.fullmatch(r"[a-f0-9]{64}", managed)
    ):
        raise ToolError("interaction_uia_backend_invalid", "Invalid configured native worker backend selector.")
    env["MCP_NATIVE_BACKEND"] = mode
    if managed is not None:
        env["MCP_NATIVE_MANAGED_SHA"] = managed
    if mutation:
        capability = current_resource_capability()
        if not capability:
            raise ToolError("interaction_admission_required", "UIA worker requires an existing desktop resource claim.")
        env[RESOURCE_CAPABILITY_ENV] = capability
    return env


def call_worker(call: WorkerCall, *, timeout_sec: float = _READ_TIMEOUT) -> Any:
    """Hold ownership until the child exits or the watchdog proves cleanup."""
    deadline = time.monotonic() + timeout_sec
    payload = call.model_dump_json().encode("utf-8")
    if len(payload) > _MAX_REQUEST:
        raise ToolError("interaction_uia_worker_invalid", "UIA worker request exceeded its byte limit.")
    mutation = isinstance(call, (DispatchCall, VisualDispatchCall, PhysicalDragDispatchCall))
    environment = _environment(mutation=mutation)
    if mutation:
        environment[WORKER_DEADLINE_ENV] = str(worker_cutoff(deadline))
    proc = spawn_owned_process(
        [sys.executable, "-E", "-s", "-m", "tools.desktop.interaction_worker"],
        cwd=_ROOT, env=environment,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=0x08000000 if os.name == "nt" else 0, require_native=True,
    )
    try:
        try:
            stdout, _ = proc.process.communicate(payload, timeout=max(0.001, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise ToolError("interaction_uia_worker_timeout", "Owned UIA worker exceeded its deadline.",
                            hint="native_uia_worker_timeout_hr_none") from None
        if proc.returncode != 0:
            code = proc.returncode
            diagnostic = f"native_uia_worker_exit_{code & 0xffffffff:08x}" if type(code) is int else None
            raise ToolError("interaction_uia_worker_failed", "Owned UIA worker exited without a valid result.", hint=diagnostic)
        if len(stdout) > _MAX_RESPONSE or time.monotonic() >= deadline:
            raise ToolError("interaction_uia_worker_timeout", "UIA worker response exceeded the execution budget.")
    finally:
        proc.close_ownership()
        # If cleanup fails, propagate the quarantine error without waiting on
        # a pipe reader whose still-owned process may not have exited.
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()
    try:
        reply = json.loads(stdout)
        if not isinstance(reply, dict):
            raise ValueError
        if reply.get("ok") is True and set(reply) == {"ok", "value"}:
            return reply["value"]
        if set(reply) not in ({"ok", "code", "not_dispatched"}, {"ok", "code", "not_dispatched", "diagnostic"}) or reply["ok"] is not False:
            raise ValueError
        diagnostic = reply.get("diagnostic")
        if "diagnostic" in reply and not valid_native_uia_diagnostic(diagnostic):
            raise ValueError
        code = reply["code"]
        if not isinstance(code, str) or not code.isascii() or not code.replace("_", "").isalnum() or len(code) > 100:
            raise ValueError
        if type(reply["not_dispatched"]) is not bool:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise ToolError("interaction_uia_worker_invalid", "Invalid response from owned UIA worker.") from None
    cls = NotDispatched if reply["not_dispatched"] else ToolError
    message = (
        "Windows process or window identity changed." if code == "interaction_stale_surface"
        else "Native UIA worker rejected the operation: " + code
    )
    raise cls(code, message, hint=diagnostic) if cls is ToolError else cls(code, message)


def _execute(call: WorkerCall) -> Any:
    from core.recovery import OPERATION_RECOVERY
    from tools.desktop.admission import DESKTOP_INPUT_CLAIMS
    from tools.desktop.interaction_adapter import DesktopInteractionDriver, verify_window
    from tools.desktop.uia import UIAutomationService, WindowLocator

    if isinstance(call, ExplorerObserveCall):
        from tools.desktop.interaction_explorer import observe_explorer

        return observe_explorer(call.scope, call.limit).model_dump(mode="json")
    service = UIAutomationService()
    driver = DesktopInteractionDriver(service=service)
    if isinstance(call, ListCall):
        return service.list_windows(WindowLocator(pid=call.pid, title=call.title), limit=2)
    if isinstance(call, VerifyCall):
        return asdict(verify_window(call.window, service))
    if isinstance(call, ObserveCall):
        return driver._observe(call.window, call.limit, semantic_only=call.semantic_only,
                               cache_properties=call.cache_properties).model_dump(mode="json")
    if isinstance(call, PrepareCall):
        return asdict(driver._prepare_sync(call.window, call.node))
    if isinstance(call, CheckCall):
        return driver._check_sync(call.window, call.expected)
    if isinstance(call, CaptureCall):
        from tools.desktop.interaction_capture import capture_client

        return base64.b64encode(capture_client(call.window, call.crop, service)).decode("ascii")
    if call.request.request_id != call.receipt.request_id or call.request.target.surface != call.receipt.surface:
        raise ToolError("interaction_invalid_request", "Worker action and receipt do not match.")
    from core.resource_claims import validate_resource_capability

    capability = current_resource_capability()
    if not capability:
        raise ToolError("interaction_admission_required", "UIA worker requires a resource claim.")
    validate_resource_capability(capability, DESKTOP_INPUT_CLAIMS)
    OPERATION_RECOVERY.attach_interaction_worker(Path(call.journal), call.generation)
    if isinstance(call, VisualDispatchCall):
        dispatch_visual(call.window, call.target, call.proof, call.request, call.receipt, service)
    elif isinstance(call, PhysicalDragDispatchCall):
        driver._dispatch_drag_sync(call.window, call.target, call.node, call.destination,
                                   call.destination_identity, call.request, call.receipt)
    else:
        driver._dispatch_sync(call.window, call.target, call.node, call.request, call.receipt)
    return None


def main() -> int:
    raw = sys.stdin.buffer.read(_MAX_REQUEST + 1)
    if len(raw) > _MAX_REQUEST:
        return 2
    try:
        call = _CALL.validate_json(raw)
    except ValidationError:
        return 2
    try:
        mutation = isinstance(call, (DispatchCall, VisualDispatchCall, PhysicalDragDispatchCall))
        budget = worker_budget(os.environ.get(WORKER_DEADLINE_ENV, "")) if mutation else nullcontext()
        with budget, redirect_stdout(sys.stderr):
            value = _execute(call)
        reply = {"ok": True, "value": value}
    except ToolError as exc:
        diagnostic = exc.hint if valid_native_uia_diagnostic(exc.hint) else NativeUIAFailure("worker", exc).diagnostic
        reply = {"ok": False, "code": exc.code, "not_dispatched": isinstance(exc, NotDispatched),
                 "diagnostic": diagnostic}
    except Exception as exc:
        failure = NativeUIAFailure("worker", exc)
        reply = {"ok": False, "code": failure.code, "not_dispatched": False, "diagnostic": failure.diagnostic}
    encoded = json.dumps(reply, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(encoded) > _MAX_RESPONSE:
        return 2
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Native Windows UIA surface adapter using the existing service and process identity."""

from __future__ import annotations

import asyncio
import base64
import ctypes
import hashlib
import json
import os
import subprocess
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil
from pydantic import TypeAdapter

from core.errors import ToolError
from core.interaction.actions import PHYSICAL_EDIT_VERBS, PHYSICAL_VERBS, ActionReceipt, ActionRequest, Expectation
from core.interaction.concurrency import CancelledBeforeDispatch, await_settled
from core.interaction.engine import NotDispatched
from core.interaction.models import DesktopAttach, DesktopLaunch, DriverObservation, ExplorerAttach, Locator, OpenRequest, UINode
from core.interaction.vision import MAX_PNG_BYTES, GroundCandidate, GroundingProvider, PixelBox
from core.lifecycle import RUNTIME_LIFECYCLE
from core.process_ownership import OwnedProcess, spawn_owned_process
from core.recovery import OPERATION_RECOVERY, native_uia_mutation
from core.recovery_models import NativeUIATarget
from tools.desktop import interaction_worker as worker
from tools.desktop.admission import interaction_desktop_admission
from tools.desktop.interaction_visual import DesktopVisualProof, root_hit_test
from tools.desktop.interaction_window import OWNED_WINDOW_ID, set_window_state, window_state
from tools.desktop.native import _windows_dll, require_windows
from tools.desktop.uia import ElementLocator, UIAutomationService, WindowLocator


def windows_session_id(pid: int) -> int:
    require_windows()
    kernel = _windows_dll("kernel32")
    fn = kernel.ProcessIdToSessionId
    fn.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    fn.restype = wintypes.BOOL
    session = wintypes.DWORD()
    if not fn(pid, ctypes.byref(session)):
        raise ToolError("interaction_session_unavailable", "Could not verify the Windows session.")
    return int(session.value)


def verify_window(request: DesktopAttach, service: UIAutomationService) -> WindowLocator:
    require_windows()
    try:
        if psutil.Process(request.pid).create_time() != request.process_created:
            raise ToolError("interaction_stale_surface", "Windows process identity changed.")
    except psutil.Error as exc:
        raise ToolError("interaction_stale_surface", "Windows process is unavailable.") from exc
    if (
        request.session_id == 0
        or windows_session_id(request.pid) != request.session_id
        or windows_session_id(os.getpid()) != request.session_id
    ):
        raise ToolError("interaction_wrong_session", "An interactive Windows session matching the caller is required.")
    locator = WindowLocator(pid=request.pid, handle=request.handle, modal_parent_handle=request.modal_parent_handle)
    try:
        service.interaction_verify_window(locator)
        if psutil.Process(request.pid).create_time() != request.process_created:
            raise ToolError("interaction_stale_surface", "Windows process identity changed.")
    except (ToolError, psutil.Error):
        raise ToolError("interaction_stale_surface", "The bound HWND or process identity is missing or changed.") from None
    return locator


_CONTROL_TYPES = {
    "button": "ButtonControl",
    "textbox": "EditControl",
    "text": "TextControl",
    "listitem": "ListItemControl",
    "combobox": "ComboBoxControl",
    "document": "DocumentControl",
    "checkbox": "CheckBoxControl",
    "radio": "RadioButtonControl",
    "treeitem": "TreeItemControl",
    "tabitem": "TabItemControl",
}


def _element(locator: Locator) -> ElementLocator:
    if (
        locator.frame is not None
        or locator.label is not None
        or locator.text is not None
        or locator.enabled is not None
        or locator.visible is not None
        or (locator.role is not None and locator.role not in _CONTROL_TYPES)
    ):
        raise NotDispatched("interaction_locator_unsupported", "Unsupported UIA locator field or role.")
    return ElementLocator(name=locator.name, automation_id=locator.identifier, control_type=_CONTROL_TYPES.get(locator.role or ""),
                          ancestors=locator.ancestors)


def _node_element(node: UINode) -> ElementLocator:
    return _element(Locator(role=node.role, name=node.name or None, identifier=node.identifier or None, ancestors=node.ancestors))


@dataclass(slots=True)
class DesktopBinding:
    window: DesktopAttach
    owned: OwnedProcess | None = None
    root_identity: NativeUIATarget | None = None
    explorer: ExplorerAttach | None = None


@dataclass(frozen=True)
class DesktopVisualPrepared:
    target: NativeUIATarget
    proof: DesktopVisualProof


@dataclass(frozen=True)
class DesktopDragPrepared:
    target: NativeUIATarget
    destination: UINode
    destination_identity: NativeUIATarget


@dataclass(frozen=True)
class DesktopSwitchPrepared:
    target: NativeUIATarget
    source: DesktopBinding
    source_identity: NativeUIATarget


class DesktopInteractionDriver:
    def __init__(self, service: UIAutomationService | None = None) -> None:
        # Explicit injection is used by the private child and unit drivers.
        # The default never initializes the native COM client in this process.
        self.service = service

    def _verify(self, request: DesktopAttach) -> None:
        if self.service is not None:
            verify_window(request, self.service)
        else:
            worker.call_worker(worker.VerifyCall(window=request))

    def _launch_windows(self, pid: int, title: str, remaining: float) -> dict[str, Any]:
        if self.service is not None:
            return self.service.list_windows(WindowLocator(pid=pid, title=title), limit=2)
        from tools.desktop.interaction_window import discover_owned_windows

        return discover_owned_windows(pid, title, remaining)

    async def open(self, request: OpenRequest) -> DesktopBinding:
        if isinstance(request, ExplorerAttach):
            scope = ExplorerAttach.model_validate_json(request.model_dump_json())
            binding = DesktopBinding(scope.window, explorer=scope)
            await self.observe(binding, 1)
            return binding
        if isinstance(request, DesktopAttach):
            await await_settled(asyncio.create_task(asyncio.to_thread(self._verify, request)))
            return DesktopBinding(request)
        if not isinstance(request, DesktopLaunch):
            raise ToolError("interaction_invalid_surface", "Desktop request required.")
        task = asyncio.create_task(asyncio.to_thread(self._launch, request))
        try:
            return await await_settled(task)
        except asyncio.CancelledError:
            if task.done() and not task.cancelled() and task.exception() is None:
                await self.close(task.result())
            raise

    async def open_modal(self, binding: object, title: str) -> DesktopBinding:
        if not isinstance(binding, DesktopBinding) or binding.owned is None:
            raise NotDispatched("interaction_modal_scope", "A live owned parent is required.")
        return await await_settled(asyncio.create_task(asyncio.to_thread(self._open_modal, binding, title)))

    def _open_modal(self, binding: DesktopBinding, title: str) -> DesktopBinding:
        from tools.desktop.interaction_window import discover_owned_windows, verify_modal_owner

        if (
            binding.owned is None or binding.owned.poll() is not None
            or binding.owned.pid != binding.window.pid or binding.window.modal_parent_handle is not None
            or window_state(binding.window) == "minimized"
        ):
            raise NotDispatched("interaction_modal_scope", "A visible owned root is required.")
        windows = discover_owned_windows(binding.window.pid, title, 2.0)
        if windows["total_count"] != 1:
            raise NotDispatched("interaction_modal_scope", "Exactly one matching owned modal is required.")
        hwnd = windows["items"][0]["handle"]
        verify_modal_owner(binding.window.pid, hwnd, binding.window.handle)
        request = DesktopAttach(
            pid=binding.window.pid, process_created=binding.window.process_created,
            handle=hwnd, session_id=binding.window.session_id, modal_parent_handle=binding.window.handle,
        )
        self._verify(request)
        return DesktopBinding(request)

    def _launch(self, request: DesktopLaunch) -> DesktopBinding:
        require_windows()
        caller_session = windows_session_id(os.getpid())
        if caller_session == 0:
            raise ToolError("interaction_wrong_session", "An interactive Windows session is required.")
        executable = Path(request.executable).resolve(strict=True)
        if executable.suffix.casefold() != ".exe" or not executable.is_file() or len(executable.drive) != 2:
            raise ToolError("interaction_invalid_executable", "A local executable file is required.")
        allowed = {
            "systemroot",
            "windir",
            "path",
            "temp",
            "tmp",
            "userprofile",
            "appdata",
            "localappdata",
            "programfiles",
            "programfiles(x86)",
            "programdata",
            "homedrive",
            "homepath",
            "systemdrive",
        }
        env = {key: value for key, value in os.environ.items() if key.casefold() in allowed}
        process = spawn_owned_process(
            [str(executable), *request.argv],
            cwd=executable.parent,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=0,
            require_native=True,
        )
        try:
            created = psutil.Process(process.pid).create_time()
            deadline = time.monotonic() + request.timeout_sec
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise ToolError("interaction_app_exited", "Owned application exited before a window was available.")
                windows = self._launch_windows(process.pid, request.window_title, max(0.001, deadline - time.monotonic()))
                if windows["total_count"] > 1:
                    raise ToolError("interaction_ambiguous_window", "Owned application has multiple matching windows.")
                if windows["total_count"] == 1:
                    attach = DesktopAttach(
                        pid=process.pid, process_created=created, handle=windows["items"][0]["handle"], session_id=caller_session
                    )
                    self._verify(attach)
                    return DesktopBinding(attach, process)
                time.sleep(0.1)
            raise ToolError("interaction_window_timeout", "Owned application window was not found before the deadline.")
        except BaseException:
            process.close_ownership()
            raise

    def _profile_identity(self, binding: DesktopBinding) -> str:
        self._verify(binding.window)
        process = psutil.Process(binding.window.pid)
        path = Path(process.exe()).resolve(strict=True)
        before = path.stat()
        if not path.is_file() or not 0 < before.st_size <= 512 * 1024 * 1024:
            raise ToolError("interaction_profile_unavailable", "Executable identity exceeds the supported profile budget.")
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
                before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
            ):
                raise ToolError("interaction_profile_unavailable", "Executable identity changed before hashing.")
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        after = path.stat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
        ):
            raise ToolError("interaction_profile_unavailable", "Executable identity changed while hashing.")
        self._verify(binding.window)
        if Path(process.exe()).resolve(strict=True) != path:
            raise ToolError("interaction_profile_unavailable", "Owned executable identity changed.")
        return hashlib.sha256(("desktop-executable-v1\0" + os.path.normcase(str(path)) + "\0" + digest).encode()).hexdigest()

    def _check_sync(self, binding: DesktopAttach, expected: Expectation) -> bool:
        if self.service is None:
            result = worker.call_worker(worker.CheckCall(window=binding, expected=expected))
            if type(result) is not bool:
                raise ToolError("interaction_uia_worker_invalid", "Invalid checkpoint verification response.")
            return result
        window = verify_window(binding, self.service)
        matched = self.service.interaction_check(window, _element(expected.locator), expected.property, expected.equals)
        verify_window(binding, self.service)
        return matched

    async def check_expected(self, binding: object, expected: Expectation) -> bool:
        if isinstance(binding, DesktopBinding) and binding.explorer is not None:
            if expected.property not in {"name", "text"}:
                raise ToolError("interaction_checkpoint_unavailable", "Explorer is an explicitly read-only profile.")
            snapshot = await self.observe(binding, 5000)
            matches = tuple(node for node in snapshot.nodes if expected.locator.matches(node))
            return not snapshot.truncated and len(matches) == 1 and getattr(matches[0], expected.property) == expected.equals
        if not isinstance(binding, DesktopBinding) or binding.owned is None:
            raise ToolError("interaction_checkpoint_unavailable", "Checkpoint verification requires an owned application.")
        return await await_settled(asyncio.create_task(asyncio.to_thread(self._check_sync, binding.window, expected)))

    async def profile_identity(self, binding: object) -> str:
        if isinstance(binding, DesktopBinding) and binding.explorer is not None:
            await self.observe(binding, 1)
            identity = await await_settled(asyncio.create_task(asyncio.to_thread(self._profile_identity, binding)))
            return hashlib.sha256(("explorer-readonly-v1\0" + identity + "\0" +
                                   os.path.normcase(binding.explorer.test_root)).encode()).hexdigest()
        if not isinstance(binding, DesktopBinding) or binding.owned is None:
            raise ToolError("interaction_profile_unavailable", "Persistent recipe profiles require an owned desktop application.")
        if binding.owned.poll() is not None:
            raise ToolError("interaction_stale_surface", "Owned application exited.")
        try:
            return await await_settled(asyncio.create_task(asyncio.to_thread(self._profile_identity, binding)))
        except (OSError, psutil.Error):
            raise ToolError("interaction_profile_unavailable", "Owned executable profile is unavailable.") from None

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        if not isinstance(binding, DesktopBinding):
            raise ToolError("interaction_invalid_binding", "Invalid desktop surface binding.")
        if binding.explorer is not None:
            result = await await_settled(asyncio.create_task(asyncio.to_thread(
                worker.call_worker, worker.ExplorerObserveCall(scope=binding.explorer, limit=max_nodes),
            )))
            return DriverObservation.model_validate_json(json.dumps(result))
        if binding.owned is None:
            return await await_settled(asyncio.create_task(asyncio.to_thread(self._observe, binding.window, max_nodes)))
        return await await_settled(asyncio.create_task(asyncio.to_thread(self._observe_owned, binding, max_nodes)))

    def _observe_owned(self, binding: DesktopBinding, max_nodes: int) -> DriverObservation:
        state = window_state(binding.window)
        root = UINode(ref="owned_window", role="window", identifier=OWNED_WINDOW_ID, name="Owned window",
                      text=state, provenance="uia")
        if state == "minimized" or max_nodes <= 1:
            return DriverObservation(nodes=(root,), truncated=True)
        observation = self._observe(binding.window, max_nodes-1)
        if window_state(binding.window) != state:
            raise ToolError("interaction_stale_surface", "Window state changed during observation.")
        if any(node.identifier == OWNED_WINDOW_ID for node in observation.nodes):
            raise ToolError("interaction_window_scope", "Reserved window identifier collision.")
        return DriverObservation(nodes=(root, *observation.nodes), truncated=observation.truncated)

    def _observe(
        self, binding: DesktopAttach, max_nodes: int, *, semantic_only: bool = False, cache_properties: bool = False,
    ) -> DriverObservation:
        if cache_properties and not semantic_only:
            raise ValueError("Property cache requires compact observation qualification")
        if self.service is None:
            result = worker.call_worker(worker.ObserveCall(window=binding, limit=max_nodes,
                                                          semantic_only=semantic_only, cache_properties=cache_properties))
            return DriverObservation.model_validate_json(json.dumps(result))
        locator = verify_window(binding, self.service)
        tree = (
            self.service.interaction_snapshot(locator, limit=max_nodes, semantic_only=True, cache_properties=cache_properties)
            if semantic_only else self.service.interaction_snapshot(locator, limit=max_nodes)
        )
        nodes = tuple(self._node(index, item) for index, item in enumerate(tree["items"], 1))
        verify_window(binding, self.service)
        return DriverObservation(nodes=nodes, truncated=bool(tree["has_more"]))

    @staticmethod
    def _node(index: int, item: dict[str, Any]) -> UINode:
        role = str(item.get("control_type", "")).removesuffix("Control").casefold()
        role = {"edit": "textbox", "radiobutton": "radio"}.get(role, role)
        sensitive = role in {"textbox", "document"} or bool(item.get("is_password"))
        return UINode(
            ref=f"n{index}",
            role=role,
            name=str(item.get("name", ""))[:2000],
            identifier=str(item.get("automation_id", ""))[:2000],
            text=str(item.get("name", ""))[:2000] if role == "text" and not sensitive else "",
            enabled=bool(item.get("enabled")),
            visible=not bool(item.get("offscreen")),
            sensitive=sensitive,
            checked=item.get("checked"),
            expanded=item.get("expanded"),
            selected=item.get("selected"),
            provenance="uia",
            ancestors=tuple(item.get("ancestors", ())),
        )

    def is_owned_root_locator(self, binding: object, locator: Locator) -> bool:
        return (
            isinstance(binding, DesktopBinding) and binding.owned is not None
            and binding.owned.poll() is None
            and locator == Locator(role="window", identifier=OWNED_WINDOW_ID)
        )

    def _prepare_owned_root(self, binding: DesktopBinding, node: UINode) -> NativeUIATarget:
        if binding.owned is None or binding.owned.poll() is not None or binding.owned.pid != binding.window.pid:
            raise NotDispatched("interaction_window_scope", "Live owned process required.")
        state = window_state(binding.window)
        if node.text != state or node.ref != "owned_window":
            raise NotDispatched("interaction_stale_target", "Observed window state changed.")
        if state != "minimized":
            binding.root_identity = self._prepare_sync(binding.window, node)
        target = binding.root_identity
        if (
            target is None or target.pid != binding.window.pid or target.process_created != binding.window.process_created
            or target.window_handle != binding.window.handle or not target.element_runtime_id
        ):
            raise NotDispatched("interaction_window_scope", "Previously verified owned root identity required.")
        return target

    async def prepare(self, binding: object, node: UINode) -> NativeUIATarget | None:
        if isinstance(binding, DesktopBinding) and binding.explorer is not None:
            # Resolve a read-only node without manufacturing a native action target.
            return None
        if node.role not in {"button", "textbox", "listitem", "checkbox", "radio", "treeitem", "tabitem", "combobox", "window"}:
            return None
        if isinstance(binding, DesktopBinding) and node.role == "window" and (
            binding.owned is None or node.identifier != OWNED_WINDOW_ID
        ):
            return None
        if not isinstance(binding, DesktopBinding):
            raise NotDispatched("interaction_invalid_binding", "Invalid desktop surface binding.")
        if node.role == "window":
            return await await_settled(asyncio.create_task(asyncio.to_thread(self._prepare_owned_root, binding, node)))
        return await await_settled(asyncio.create_task(asyncio.to_thread(self._prepare_sync, binding.window, node)))

    async def prepare_offscreen_scroll(self, binding: object, node: UINode) -> NativeUIATarget | None:
        if node.role not in {"listitem", "treeitem"} or node.visible or node.sensitive or not node.identifier:
            return None
        if not isinstance(binding, DesktopBinding) or binding.owned is None:
            return None
        return await await_settled(asyncio.create_task(asyncio.to_thread(self._prepare_sync, binding.window, node)))

    def _prepare_sync(self, binding: DesktopAttach, node: UINode) -> NativeUIATarget:
        if self.service is None:
            result = worker.call_worker(worker.PrepareCall(window=binding, node=node))
            return TypeAdapter(NativeUIATarget).validate_json(json.dumps(result))
        if node.role == "window" and node.identifier == OWNED_WINDOW_ID:
            return self.service.interaction_prepare_window(verify_window(binding, self.service))
        locator = _node_element(node) if node.visible else _element(
            Locator(role=node.role, identifier=node.identifier, ancestors=node.ancestors),
        )
        return self.service.interaction_prepare(verify_window(binding, self.service), locator, allow_offscreen_scroll=not node.visible)

    async def bind_drag(self, binding: object, prepared: object, node: UINode, destination: UINode) -> DesktopDragPrepared:
        if isinstance(prepared, DesktopDragPrepared):
            prepared = prepared.target
        if (
            not isinstance(binding, DesktopBinding) or binding.owned is None or binding.owned.poll() is not None
            or not isinstance(prepared, NativeUIATarget) or node.role != "button" or destination.role != "button"
            or node.ref == destination.ref or not destination.identifier or node.sensitive or destination.sensitive
        ):
            raise NotDispatched("interaction_drag_scope", "Owned native button drag endpoints required.")
        identity = await await_settled(asyncio.create_task(asyncio.to_thread(self._prepare_sync, binding.window, destination)))
        if identity == prepared or identity.window_handle != prepared.window_handle or identity.pid != prepared.pid:
            raise NotDispatched("interaction_drag_scope", "Exact distinct native child endpoints required.")
        return DesktopDragPrepared(prepared, destination, identity)

    def _bind_switch(
        self, binding: DesktopBinding, prepared: NativeUIATarget, node: UINode, source: DesktopBinding,
    ) -> DesktopSwitchPrepared:
        from tools.desktop.interaction_window import require_switch_scope

        if (
            binding is source or binding.owned is None or source.owned is None
            or binding.owned.poll() is not None or source.owned.poll() is not None
            or node.identifier != OWNED_WINDOW_ID or node.role != "window" or node.ref != "owned_window"
            or not self.is_owned_root_locator(binding, Locator(role="window", identifier=OWNED_WINDOW_ID))
            or self._prepare_owned_root(binding, node) != prepared
        ):
            raise NotDispatched("interaction_switch_scope", "Exact owned destination root required.")
        source_state = window_state(source.window)
        source_node = UINode(ref="owned_window", role="window", identifier=OWNED_WINDOW_ID,
                             name="Owned window", text=source_state, provenance="uia")
        source_identity = self._prepare_owned_root(source, source_node)
        require_switch_scope(source.window, binding.window)
        return DesktopSwitchPrepared(prepared, source, source_identity)

    def switch_source_matches(self, prepared: object, source: object) -> bool:
        return isinstance(prepared, DesktopSwitchPrepared) and prepared.source is source

    async def bind_switch(self, binding: object, prepared: object, node: UINode, source: object) -> DesktopSwitchPrepared:
        if isinstance(prepared, DesktopSwitchPrepared):
            prepared = prepared.target
        if not isinstance(binding, DesktopBinding) or not isinstance(source, DesktopBinding) or not isinstance(prepared, NativeUIATarget):
            raise NotDispatched("interaction_switch_scope", "Two exact native window bindings required.")
        return await await_settled(asyncio.create_task(asyncio.to_thread(self._bind_switch, binding, prepared, node, source)))

    async def stage_visual(
        self, binding: object, prepared: object, node: UINode, crop: PixelBox, label: str,
        provider: GroundingProvider, timeout_sec: float,
    ) -> tuple[DesktopVisualPrepared, str, GroundCandidate]:
        if (
            not isinstance(binding, DesktopBinding) or binding.owned is None or binding.owned.poll() is not None
            or not isinstance(prepared, NativeUIATarget) or binding.root_identity != prepared
            or node.identifier != OWNED_WINDOW_ID or node.role != "window" or node.ref != "owned_window"
        ):
            raise NotDispatched("interaction_visual_scope", "Exact owned root target is required.")
        deadline = time.monotonic() + timeout_sec
        png = await self.capture_vision(binding, crop)
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise ToolError("interaction_vision_timeout", "Visual capture exceeded the deadline.")
        candidates, truncated = await provider.ground(png, crop, label, timeout_sec=remaining)
        if time.monotonic() >= deadline or truncated or len(candidates) != 1 or candidates[0].label != label:
            raise NotDispatched("interaction_visual_ambiguous", "Exactly one fresh visual candidate is required.")
        candidate = candidates[0]
        geometry = root_hit_test(binding.window, crop, candidate)
        digest = hashlib.sha256(png).hexdigest()
        proof = DesktopVisualProof(
            ticket=hashlib.sha256((uuid.uuid4().hex+digest+candidate.model_dump_json()).encode()).hexdigest(),
            crop=crop, candidate=candidate, png_sha256=digest, geometry=geometry,
            provider=provider.name, provider_revision=provider.revision, expires=time.monotonic()+60,
        )
        if (
            hashlib.sha256(await self.capture_vision(binding, crop)).hexdigest() != digest
            or root_hit_test(binding.window, crop, candidate) != geometry or time.monotonic() >= deadline
        ):
            raise NotDispatched("interaction_visual_stale", "Visual evidence changed during staging.")
        return DesktopVisualPrepared(prepared, proof), proof.ticket, candidate

    async def discard(self, prepared: object) -> None:
        # A numeric runtime identity has no COM handle to release.
        pass

    def _dispatch_sync(
        self, binding: DesktopAttach, prepared: NativeUIATarget, node: UINode, request: ActionRequest, receipt: ActionReceipt,
    ) -> None:
        roles = {
            "click": {"button"}, "fill": {"textbox"}, "clear": {"textbox"}, "save": {"textbox"},
            **{verb: {"textbox"} for verb in PHYSICAL_EDIT_VERBS}, "physical_click": {"button"},
            "select": {"listitem", "radio", "tabitem", "treeitem"}, "toggle": {"checkbox"},
            "expand": {"treeitem", "combobox"}, "collapse": {"treeitem", "combobox"},
            "scroll": {"listitem", "treeitem"}, "focus": {"button", "textbox", "checkbox", "listitem", "treeitem", "tabitem", "combobox"},
        }
        if node.role not in roles.get(request.verb, set()):
            raise NotDispatched("interaction_unsupported", "Unsupported semantic UIA verb for this control.")
        if request.verb == "select" and request.value != node.name:
            raise NotDispatched("interaction_selection_mismatch", "Selection value must match the exact target name.")
        if self.service is None:
            self._dispatch_worker(binding, prepared, node, request, receipt)
            return
        try:
            window = verify_window(binding, self.service)
        except ToolError as exc:
            raise NotDispatched(exc.code, exc.message) from None
        locator = _node_element(node) if node.visible else _element(
            Locator(role=node.role, identifier=node.identifier, ancestors=node.ancestors),
        )
        if request.verb == "physical_click":
            self.service.interaction_physical_click(
                window, locator, prepared, expected_locator=_element(request.expected.locator),
                property_name=request.expected.property, expected=request.expected.equals, timeout_sec=request.timeout_sec,
                interaction_request=(receipt.surface.owner, receipt.request_id),
                interaction_payload=request.model_dump_json().encode("utf-8"),
            )
            return
        if request.verb in PHYSICAL_EDIT_VERBS:
            assert request.value is not None
            self.service.interaction_physical_edit(
                window, locator, prepared, verb=request.verb, value=request.value,
                expected_locator=_element(request.expected.locator), expected=request.expected.equals, timeout_sec=request.timeout_sec,
                interaction_request=(receipt.surface.owner, receipt.request_id),
                interaction_payload=request.model_dump_json().encode("utf-8"),
            )
            return
        if request.verb == "save":
            self.service.interaction_save_notepad(
                window, locator, prepared, expected_locator=_element(request.expected.locator),
                expected=request.expected.equals, timeout_sec=request.timeout_sec,
                interaction_request=(receipt.surface.owner, receipt.request_id),
                interaction_payload=request.model_dump_json().encode("utf-8"),
            )
            return
        same_control_property = {
            "fill": "value", "clear": "value", "select": "selected", "toggle": "checked",
            "expand": "expanded", "collapse": "expanded",
        }.get(request.verb)
        self.service.interaction_dispatch(
            window,
            locator,
            prepared,
            verb="fill" if request.verb == "clear" else request.verb,
            value="" if request.verb == "clear" else request.value,
            bind_expected_target=request.expected.property == same_control_property and request.expected.locator.matches(node),
            expected_locator=_element(request.expected.locator),
            property_name=request.expected.property,
            expected=request.expected.equals,
            timeout_sec=request.timeout_sec,
            interaction_request=(receipt.surface.owner, receipt.request_id),
            interaction_payload=request.model_dump_json().encode("utf-8"),
        )

    def _dispatch_drag_sync(
        self, window: DesktopAttach, target: NativeUIATarget, node: UINode, destination: UINode,
        destination_identity: NativeUIATarget, request: ActionRequest, receipt: ActionReceipt,
    ) -> None:
        if self.service is None:
            raise NotDispatched("interaction_drag_scope", "Drag mutation requires the owned UIA worker.")
        if (request.verb != "physical_drag" or request.value != destination.identifier
                or node.role != "button" or destination.role != "button"):
            raise NotDispatched("interaction_drag_scope", "Prepared destination does not match the approved drag.")
        self.service.interaction_physical_drag(
            verify_window(window, self.service), _node_element(node), target,
            destination=_node_element(destination), destination_identity=destination_identity,
            expected_locator=_element(request.expected.locator), property_name=request.expected.property,
            expected=request.expected.equals, timeout_sec=request.timeout_sec,
            interaction_request=(receipt.surface.owner, receipt.request_id), interaction_payload=request.model_dump_json().encode("utf-8"),
        )

    def _dispatch_drag_worker(
        self, binding: DesktopBinding, prepared: DesktopDragPrepared, node: UINode,
        request: ActionRequest, receipt: ActionReceipt,
    ) -> None:
        if not OPERATION_RECOVERY.enabled:
            raise NotDispatched("interaction_recovery_required", "Enable the recovery journal before dispatch.")
        if binding.owned is None or binding.owned.poll() is not None or request.value != prepared.destination.identifier:
            raise NotDispatched("interaction_drag_scope", "Approved drag destination or owned process changed.")
        journal, generation = OPERATION_RECOVERY.interaction_worker_binding()
        deadline = time.monotonic() + request.timeout_sec
        call = worker.PhysicalDragDispatchCall(
            window=binding.window, target=prepared.target, node=node, destination=prepared.destination,
            destination_identity=prepared.destination_identity, request=request, receipt=receipt, journal=journal, generation=generation,
        )
        with RUNTIME_LIFECYCLE.mutation("interaction_desktop_action"), interaction_desktop_admission(timeout_sec=request.timeout_sec):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NotDispatched("interaction_deadline", "Drag admission consumed the action deadline.")
            try:
                worker.call_worker(call, timeout_sec=remaining)
            except ToolError as exc:
                if isinstance(exc, NotDispatched) or exc.code == "process_cleanup_incomplete":
                    raise
                prior = OPERATION_RECOVERY.interaction_replay(
                    receipt.surface.owner, receipt.request_id, request.model_dump_json().encode("utf-8"),
                )
                if prior is not None and prior["state"] == "succeeded" and prior["known_result"] == "verified":
                    return
                if prior is not None and prior["dispatch_stage"] == "may_dispatch":
                    raise ToolError("process_cleanup_incomplete", "Physical drag cleanup could not be established.") from exc
                raise

    def _dispatch_worker(
        self, binding: DesktopAttach, prepared: NativeUIATarget, node: UINode, request: ActionRequest, receipt: ActionReceipt,
    ) -> None:
        if not OPERATION_RECOVERY.enabled:
            raise NotDispatched("interaction_recovery_required", "Enable the recovery journal before dispatch.")
        journal, generation = OPERATION_RECOVERY.interaction_worker_binding()
        deadline = time.monotonic() + request.timeout_sec
        call = worker.DispatchCall(
            window=binding, node=node, target=prepared, request=request, receipt=receipt, journal=journal, generation=generation,
        )
        with RUNTIME_LIFECYCLE.mutation("interaction_desktop_action"), interaction_desktop_admission(timeout_sec=request.timeout_sec):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NotDispatched("interaction_deadline", "Desktop admission consumed the action deadline.")
            try:
                worker.call_worker(call, timeout_sec=remaining)
            except ToolError as exc:
                if isinstance(exc, NotDispatched) or exc.code == "process_cleanup_incomplete":
                    raise
                # An exact durable result can outlive a worker's lost reply.
                prior = OPERATION_RECOVERY.interaction_replay(
                    receipt.surface.owner, receipt.request_id, request.model_dump_json().encode("utf-8"),
                )
                if prior is not None and prior["state"] == "succeeded" and prior["known_result"] == "verified":
                    return
                if request.verb in PHYSICAL_VERBS and prior is not None and prior["dispatch_stage"] == "may_dispatch":
                    raise ToolError("process_cleanup_incomplete", "Physical input cleanup could not be established.") from exc
                raise

    def _dispatch_visual_worker(
        self, binding: DesktopBinding, prepared: DesktopVisualPrepared, request: ActionRequest, receipt: ActionReceipt,
    ) -> None:
        if not OPERATION_RECOVERY.enabled:
            raise NotDispatched("interaction_recovery_required", "Enable the recovery journal before dispatch.")
        journal, generation = OPERATION_RECOVERY.interaction_worker_binding()
        call = worker.VisualDispatchCall(
            window=binding.window, target=prepared.target, proof=prepared.proof,
            request=request, receipt=receipt, journal=journal, generation=generation,
        )
        deadline = time.monotonic() + request.timeout_sec
        with RUNTIME_LIFECYCLE.mutation("interaction_desktop_action"), interaction_desktop_admission(timeout_sec=request.timeout_sec):
            if binding.owned is None or binding.owned.poll() is not None or binding.root_identity != prepared.target:
                raise NotDispatched("interaction_visual_scope", "Owned root identity changed.")
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise NotDispatched("interaction_deadline", "Visual admission consumed the deadline.")
            try:
                worker.call_worker(call, timeout_sec=remaining)
            except ToolError as exc:
                if isinstance(exc, NotDispatched) or exc.code == "process_cleanup_incomplete":
                    raise
                prior = OPERATION_RECOVERY.interaction_replay(
                    receipt.surface.owner, receipt.request_id, request.model_dump_json().encode("utf-8"),
                )
                if prior is not None and prior["state"] == "succeeded" and prior["known_result"] == "verified":
                    return
                if prior is not None and prior["dispatch_stage"] == "may_dispatch":
                    raise ToolError("process_cleanup_incomplete", "Visual message cleanup could not be established.") from exc
                raise

    def _dispatch_owned_window(
        self, binding: DesktopBinding, prepared: NativeUIATarget, node: UINode,
        request: ActionRequest, receipt: ActionReceipt,
    ) -> None:
        if not OPERATION_RECOVERY.enabled:
            raise NotDispatched("interaction_recovery_required", "Enable the recovery journal before dispatch.")
        deadline = time.monotonic() + request.timeout_sec
        with interaction_desktop_admission(timeout_sec=request.timeout_sec):
            if (
                not self.is_owned_root_locator(binding, request.expected.locator)
                or node.role != "window" or node.identifier != OWNED_WINDOW_ID or node.ref != "owned_window"
                or binding.root_identity != prepared or self._prepare_owned_root(binding, node) != prepared
            ):
                raise NotDispatched("interaction_window_scope", "Exact prepared owned window required.")
            desired = request.expected.equals
            if window_state(binding.window) == desired:
                raise NotDispatched("interaction_expectation_already_true", "Window already has the requested state.")
            if time.monotonic() >= deadline:
                raise NotDispatched("interaction_deadline", "Window action deadline expired before dispatch.")
            with native_uia_mutation(
                "interaction_window_state", prepared, interaction_request=(receipt.surface.owner, receipt.request_id),
                interaction_payload=request.model_dump_json().encode("utf-8"),
            ):
                if time.monotonic() >= deadline or window_state(binding.window) != node.text:
                    raise RuntimeError("Owned window state changed at dispatch.")
                set_window_state(binding.window, desired)
                consecutive = 0
                while time.monotonic() < deadline:
                    if binding.owned is None or binding.owned.poll() is not None:
                        raise RuntimeError("Owned process exited after dispatch.")
                    consecutive = consecutive + 1 if window_state(binding.window) == desired else 0
                    if consecutive >= 2:
                        return
                    time.sleep(.05)
                raise TimeoutError("Window visual state was not verified.")

    def _dispatch_switch(
        self, binding: DesktopBinding, prepared: DesktopSwitchPrepared, node: UINode,
        request: ActionRequest, receipt: ActionReceipt,
    ) -> None:
        from tools.desktop.interaction_window import activate_owned_window, require_switch_scope
        from tools.desktop.native import foreground_identity

        if not OPERATION_RECOVERY.enabled:
            raise NotDispatched("interaction_recovery_required", "Enable the recovery journal before dispatch.")
        deadline = time.monotonic() + request.timeout_sec
        source = prepared.source
        with interaction_desktop_admission(timeout_sec=request.timeout_sec):
            fresh = self._bind_switch(binding, prepared.target, node, source)
            if fresh.source_identity != prepared.source_identity or not self.is_owned_root_locator(binding, request.expected.locator):
                raise NotDispatched("interaction_switch_scope", "Source or destination root identity changed.")
            tick = require_switch_scope(source.window, binding.window)
            if time.monotonic() >= deadline:
                raise NotDispatched("interaction_deadline", "Window switch preconditions exceeded deadline.")
            with native_uia_mutation(
                "interaction_window_switch", prepared.target, interaction_request=(receipt.surface.owner, receipt.request_id),
                interaction_payload=request.model_dump_json().encode("utf-8"),
            ):
                activate_owned_window(source.window, binding.window, tick, deadline)
                consecutive = 0
                expected = (binding.window.handle, binding.window.pid)
                original = (source.window.handle, source.window.pid)
                while time.monotonic() < deadline:
                    if any(item.owned is None or item.owned.poll() is not None for item in (source, binding)):
                        raise RuntimeError("An owned window process exited during switch.")
                    if window_state(source.window) == "minimized" or window_state(binding.window) == "minimized":
                        raise RuntimeError("Owned window state changed during switch.")
                    actual = foreground_identity()
                    if actual not in (original, expected):
                        raise RuntimeError("Foreground changed to an unrelated window.")
                    consecutive = consecutive + 1 if actual == expected else 0
                    if consecutive >= 2:
                        return
                    time.sleep(.05)
                raise TimeoutError("Foreground switch was not verified.")

    async def dispatch(self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt) -> None:
        if isinstance(binding, DesktopBinding) and binding.explorer is not None:
            raise NotDispatched("interaction_explorer_readonly", "Explorer folder attachment grants no action authority.")
        if isinstance(binding, DesktopBinding) and isinstance(prepared, DesktopDragPrepared):
            if request.verb != "physical_drag" or prepared.destination.identifier != request.value:
                raise NotDispatched("interaction_drag_scope", "Prepared drag does not authorize this request.")
            try:
                await await_settled(asyncio.create_task(
                    asyncio.to_thread(self._dispatch_drag_worker, binding, prepared, node, request, receipt)))
            except asyncio.CancelledError as exc:
                if isinstance(exc.__cause__, NotDispatched):
                    raise CancelledBeforeDispatch from exc
                raise
            return
        if request.verb == "physical_drag":
            raise NotDispatched("interaction_drag_scope", "Separately prepared native drag endpoints required.")
        if isinstance(binding, DesktopBinding) and isinstance(prepared, DesktopSwitchPrepared):
            if request.verb != "physical_switch":
                raise NotDispatched("interaction_switch_scope", "Prepared window switch cannot authorize a different action.")
            try:
                await await_settled(asyncio.create_task(
                    asyncio.to_thread(self._dispatch_switch, binding, prepared, node, request, receipt)))
            except asyncio.CancelledError as exc:
                if isinstance(exc.__cause__, NotDispatched):
                    raise CancelledBeforeDispatch from exc
                raise
            return
        if request.verb == "physical_switch":
            raise NotDispatched("interaction_switch_scope", "A separately prepared source root is required.")
        if isinstance(binding, DesktopBinding) and isinstance(prepared, DesktopVisualPrepared):
            if request.verb != "visual_click" or binding.owned is None or binding.owned.poll() is not None:
                raise NotDispatched("interaction_visual_scope", "Exact live owned visual action required.")
            await await_settled(asyncio.create_task(asyncio.to_thread(self._dispatch_visual_worker, binding, prepared, request, receipt)))
            return
        if not isinstance(binding, DesktopBinding) or not isinstance(prepared, NativeUIATarget):
            raise NotDispatched("interaction_invalid_binding", "Invalid prepared desktop target.")
        if request.verb in ({"focus", "scroll", "save", "minimize", "restore"} | PHYSICAL_VERBS) and binding.owned is None:
            raise NotDispatched(
                "interaction_owned_window_required", "This action requires an explicitly launched owned application.",
            )
        # Keep the surface lock while a COM call is in flight. A cancellation
        # does not prove that the native mutation stopped.
        if request.verb in {"minimize", "restore"}:
            task = asyncio.create_task(asyncio.to_thread(self._dispatch_owned_window, binding, prepared, node, request, receipt))
        else:
            task = asyncio.create_task(asyncio.to_thread(self._dispatch_sync, binding.window, prepared, node, request, receipt))
        try:
            await await_settled(task)
        except asyncio.CancelledError as exc:
            if isinstance(exc.__cause__, NotDispatched):
                raise CancelledBeforeDispatch from exc
            raise

    async def capture_vision(self, binding: object, crop: PixelBox) -> bytes:
        if not isinstance(binding, DesktopBinding) or binding.owned is None:
            raise ToolError("interaction_vision_scope", "Desktop vision requires an explicitly launched owned application.")
        if binding.owned.poll() is not None:
            raise ToolError("interaction_stale_surface", "Owned application exited.")
        result = await await_settled(asyncio.create_task(asyncio.to_thread(
            worker.call_worker, worker.CaptureCall(window=binding.window, crop=crop), timeout_sec=8.0,
        )))
        if not isinstance(result, str) or len(result) > 4 * ((MAX_PNG_BYTES + 2) // 3):
            raise ToolError("interaction_vision_budget", "Worker capture exceeds its byte limit.")
        try:
            png = base64.b64decode(result, validate=True)
        except ValueError:
            raise ToolError("interaction_vision_invalid_image", "Invalid worker capture encoding.") from None
        if len(png) > MAX_PNG_BYTES:
            raise ToolError("interaction_vision_budget", "Worker capture exceeds its byte limit.")
        return png

    async def close(self, binding: object) -> None:
        # Attach is non-owning. A launch retains the existing Job Object owner.
        if not isinstance(binding, DesktopBinding):
            raise ToolError("interaction_invalid_binding", "Invalid desktop surface binding.")
        if binding.owned is not None:
            await await_settled(asyncio.create_task(asyncio.to_thread(binding.owned.close_ownership)))

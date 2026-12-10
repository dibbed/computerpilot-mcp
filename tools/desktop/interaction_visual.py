"""Experimental owned-root-only visual action (not global physical input)."""
from __future__ import annotations

import ctypes
import hashlib
import time
from ctypes import wintypes
from typing import Annotated, Any

from pydantic import Field

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest
from core.interaction.engine import NotDispatched
from core.interaction.models import Contract, DesktopAttach
from core.interaction.vision import GroundCandidate, PixelBox
from core.recovery import native_uia_mutation
from core.recovery_models import NativeUIATarget
from tools.desktop.admission import interaction_desktop_admission
from tools.desktop.interaction_capture import _function, _geometry, capture_client
from tools.desktop.interaction_deadline import action_deadline, remaining_budget
from tools.desktop.interaction_window import window_state
from tools.desktop.native import _windows_dll
from tools.desktop.uia import UIAutomationService


class DesktopVisualProof(Contract):
    ticket: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    crop: PixelBox
    candidate: GroundCandidate
    png_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    geometry: tuple[int, int, int, int]
    provider: Annotated[str, Field(min_length=1, max_length=128)]
    provider_revision: Annotated[str, Field(min_length=1, max_length=128)]
    expires: Annotated[float, Field(gt=0, allow_inf_nan=False)]


def root_hit_test(window: DesktopAttach, crop: PixelBox, candidate: GroundCandidate) -> tuple[int, int, int, int]:
    import win32gui

    if window_state(window) != "normal":
        raise NotDispatched("interaction_visual_hit_test", "Pilot requires a normal owned root window.")
    user = _windows_dll("user32")
    awareness = _function(user, "SetThreadDpiAwarenessContext", [ctypes.c_void_p], ctypes.c_void_p)
    previous = awareness(ctypes.c_void_p(-4))
    if not previous:
        raise NotDispatched("interaction_visual_geometry", "Physical client coordinates are unavailable.")
    try:
        dpi = _function(user, "GetDpiForWindow", [wintypes.HWND], wintypes.UINT)
        if dpi(window.handle) != 96:
            raise NotDispatched("interaction_visual_geometry", "Pilot is limited to 96 DPI.")
        x, y, width, height = _geometry(user, window.handle)
        b = candidate.box
        if (
            crop.x + crop.width > width or crop.y + crop.height > height
            or b.x < crop.x or b.y < crop.y or b.x+b.width > crop.x+crop.width or b.y+b.height > crop.y+crop.height
        ):
            raise NotDispatched("interaction_visual_geometry", "Candidate is outside the authorized crop.")
        points = ((b.x+b.width//2, b.y+b.height//2), (b.x,b.y), (b.x+b.width-1,b.y),
                  (b.x,b.y+b.height-1), (b.x+b.width-1,b.y+b.height-1))
        if not win32gui.IsWindowEnabled(window.handle) or any(win32gui.WindowFromPoint((x+px,y+py)) != window.handle for px,py in points):
            raise NotDispatched("interaction_visual_hit_test", "Visual point is occluded or belongs to another window or control.")
        return x, y, width, height
    finally:
        awareness(previous)


def _revalidate(
    window: DesktopAttach, target: NativeUIATarget, proof: DesktopVisualProof, service: UIAutomationService,
) -> None:
    from tools.desktop.interaction_adapter import verify_window

    if time.monotonic() >= proof.expires:
        raise NotDispatched("interaction_visual_stale", "Visual evidence expired.")
    locator = verify_window(window, service)
    if service.interaction_prepare_window(locator) != target:
        raise NotDispatched("interaction_visual_stale", "Owned UIA root identity changed.")
    if root_hit_test(window, proof.crop, proof.candidate) != proof.geometry:
        raise NotDispatched("interaction_visual_stale", "Owned client geometry changed.")
    if hashlib.sha256(capture_client(window, proof.crop, service)).hexdigest() != proof.png_sha256:
        raise NotDispatched("interaction_visual_stale", "Reviewed pixels changed.")
    if root_hit_test(window, proof.crop, proof.candidate) != proof.geometry:
        raise NotDispatched("interaction_visual_stale", "Owned client geometry changed during capture.")


def _send_click(window: DesktopAttach, proof: DesktopVisualProof, deadline: float) -> None:
    import win32gui

    if root_hit_test(window, proof.crop, proof.candidate) != proof.geometry:
        raise RuntimeError("Visual point changed at dispatch.")
    b = proof.candidate.box
    point = (b.x+b.width//2) | ((b.y+b.height//2) << 16)

    def send(message: int, state: int) -> Any:
        if time.monotonic() >= deadline:
            raise TimeoutError("Visual dispatch deadline expired.")
        return win32gui.SendMessageTimeout(window.handle, message, state, point, 0x3,
                                           max(1, int((deadline-time.monotonic())*1000)))

    # Targeted client messages, never SendInput, cursor movement or a focus request.
    # A down without a known up is an uncertain effect, not a retry grant.
    released = False
    try:
        send(0x0201, 1)
        if root_hit_test(window, proof.crop, proof.candidate) != proof.geometry:
            raise RuntimeError("Visual point changed before release.")
        send(0x0202, 0)
        released = True
    finally:
        if not released:
            # No additional click after ambiguous down/up. Only cancel a
            # possibly armed control on the exact same still-owned HWND.
            try:
                window_state(window)
                win32gui.SendMessageTimeout(window.handle, 0x001f, 0, 0, 0x3, 1000)
            except Exception as exc:
                raise ToolError("process_cleanup_incomplete", "Owned visual message cancellation was not confirmed.") from exc


def dispatch_visual(
    window: DesktopAttach, target: NativeUIATarget, proof: DesktopVisualProof,
    request: ActionRequest, receipt: ActionReceipt, service: UIAutomationService,
) -> None:
    from tools.desktop.interaction_adapter import _element, verify_window

    if (
        request.verb != "visual_click" or request.value != proof.ticket or request.expected.property != "text"
        or target.pid != window.pid or target.process_created != window.process_created or target.window_handle != window.handle
    ):
        raise NotDispatched("interaction_visual_scope", "Exact owned visual proof is required.")
    deadline = action_deadline(request.timeout_sec)
    with interaction_desktop_admission(timeout_sec=remaining_budget(deadline)):
        _revalidate(window, target, proof, service)
        locator = verify_window(window, service)
        expected = _element(request.expected.locator)
        if service.interaction_check(locator, expected, "text", request.expected.equals):
            raise NotDispatched("interaction_expectation_already_true", "Expected visual effect already exists.")
        if time.monotonic() >= deadline:
            raise NotDispatched("interaction_deadline", "Visual preconditions consumed the deadline.")
        with native_uia_mutation(
            "interaction_visual_click", target, interaction_request=(receipt.surface.owner, receipt.request_id),
            interaction_payload=request.model_dump_json().encode("utf-8"),
        ):
            _revalidate(window, target, proof, service)
            _send_click(window, proof, deadline)
            consecutive = 0
            while time.monotonic() < deadline:
                locator = verify_window(window, service)
                matched = service.interaction_check(locator, expected, "text", request.expected.equals)
                consecutive = consecutive + 1 if matched else 0
                if consecutive >= 2:
                    return
                time.sleep(.05)
            raise TimeoutError("Visual effect was not verified.")

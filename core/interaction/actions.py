"""Exact local approval and live duplicate protection for semantic actions.

Durable recovery is delegated to the existing native recovery journal. Live
receipts are deliberately epoch-scoped; this is not a durable task scheduler.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from typing import Annotated, Literal

from pydantic import Field, model_validator

from core.errors import ToolError
from core.interaction.models import Contract, Locator, OpaqueId, SurfaceRef, TargetRef

Verb = Literal[
    "click", "fill", "select", "clear", "toggle", "double_click", "right_click", "focus", "hover",
    "expand", "collapse", "type", "press", "scroll", "confirm_accept", "confirm_dismiss", "drag", "upload", "download", "save",
    "minimize", "restore", "visual_click", "physical_type", "physical_paste", "physical_press", "physical_hotkey",
    "physical_click", "physical_switch", "physical_drag",
]
ExpectationProperty = Literal[
    "text", "value", "name", "checked", "focused", "selected", "expanded", "url", "in_viewport", "file_sha256", "window_state",
    "foreground",
]
CONFIRM_VERBS = frozenset({"confirm_accept", "confirm_dismiss"})
PHYSICAL_TEXT_VERBS = frozenset({"physical_type", "physical_paste"})
PHYSICAL_KEY_VERBS = frozenset({"physical_press", "physical_hotkey"})
PHYSICAL_EDIT_VERBS = PHYSICAL_TEXT_VERBS | PHYSICAL_KEY_VERBS
PHYSICAL_VERBS = PHYSICAL_EDIT_VERBS | {"physical_click", "physical_switch", "physical_drag"}
PHYSICAL_PRESS_KEYS = frozenset({"Backspace", "Delete"})
PHYSICAL_HOTKEYS = frozenset({"Ctrl+Z"})
VALUE_VERBS = frozenset({
    "fill", "select", "toggle", "type", "press", "drag", "upload", "download", "save", "visual_click",
}) | CONFIRM_VERBS | PHYSICAL_EDIT_VERBS | {"physical_switch", "physical_drag"}
PRESS_KEYS = frozenset({"Enter", "Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End"})
BOOLEAN_PROPERTIES = frozenset({"checked", "focused", "selected", "expanded", "in_viewport", "foreground"})


class Expectation(Contract):
    locator: Locator
    property: ExpectationProperty
    equals: Annotated[str, Field(max_length=10000)]

    @model_validator(mode="after")
    def check_expected_value(self) -> Expectation:
        if self.property in BOOLEAN_PROPERTIES and self.equals not in {"true", "false"}:
            raise ValueError("Boolean expectations require true or false")
        return self


class ActionRequest(Contract):
    request_id: OpaqueId
    target: TargetRef
    verb: Verb
    value: Annotated[str | None, Field(max_length=10000)] = None
    expected: Expectation
    timeout_sec: Annotated[float, Field(gt=0, le=30, allow_inf_nan=False)] = 5.0

    @model_validator(mode="after")
    def check_value(self) -> ActionRequest:
        if (self.verb in VALUE_VERBS) != (self.value is not None):
            raise ValueError("Value-bearing verbs require values; other verbs take none")
        if self.verb == "toggle" and self.value not in {"true", "false"}:
            raise ValueError("Toggle requires an explicit desired boolean state")
        if self.verb in PHYSICAL_VERBS and self.target.surface.kind != "desktop":
            raise ValueError("Physical input requires a desktop surface")
        if self.verb in PHYSICAL_EDIT_VERBS and self.expected.property != "value":
            raise ValueError("Physical edit pilot requires an exact desktop value predicate")
        if self.verb in {"physical_click", "physical_drag"} and (
            self.expected.property not in {"name", "text"} or not self.expected.locator.identifier
            or not self.expected.locator.role or self.expected.locator.name is not None
            or self.expected.locator.text is not None or self.expected.locator.label is not None
        ):
            raise ValueError("Physical pointer action requires a stable structural effect locator")
        if (self.verb == "physical_switch") != (self.expected.property == "foreground"):
            raise ValueError("Foreground predicate requires an exact owned window switch")
        if self.verb == "physical_switch" and (
            self.value is None or not re.fullmatch(r"[a-f0-9]{32}", self.value)
            or self.value == self.target.surface.surface_id or self.expected.equals != "true"
            or self.expected.locator != Locator(role="window", identifier="__cp_owned_window__")
        ):
            raise ValueError("Window switch requires a distinct owned source surface ID and exact root predicate")
        if self.verb in PHYSICAL_TEXT_VERBS and (
            not self.value or len(self.value) > 128
            or any(not ch.isprintable() and ch not in "\u200c\u200d" for ch in self.value)
        ):
            raise ValueError("Physical text requires bounded printable text")
        if self.verb == "physical_press" and self.value not in PHYSICAL_PRESS_KEYS:
            raise ValueError("Physical press requires an allowlisted edit key")
        if self.verb == "physical_hotkey" and self.value not in PHYSICAL_HOTKEYS:
            raise ValueError("Physical hotkey requires an allowlisted edit command")
        if self.verb == "visual_click" and (
            not self.value or not re.fullmatch(r"[a-f0-9]{64}", self.value)
            or self.expected.property != "text"
        ):
            raise ValueError("Visual pilot requires an evidence ticket and exact text predicate")
        if self.verb in {"upload", "download", "save"} and (not self.value or not re.fullmatch(r"[a-f0-9]{64}", self.value)):
            raise ValueError("File transfer requires a bounded staged ticket or expected digest")
        if (self.verb in {"download", "save"}) != (self.expected.property == "file_sha256"):
            raise ValueError("Only downloads and saves use the exact file digest predicate")
        if self.verb in {"download", "save"} and self.expected.equals != self.value:
            raise ValueError("Download digest must match the exact expected state")
        if (self.verb in {"minimize", "restore"}) != (self.expected.property == "window_state"):
            raise ValueError("Window state predicate requires minimize or restore")
        if self.verb in {"minimize", "restore"} and self.expected.equals != ("minimized" if self.verb == "minimize" else "normal"):
            raise ValueError("Window action must verify its exact visual state")
        if self.verb in {"drag", "physical_drag"} and (not self.value or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", self.value)):
            raise ValueError("Drag requires an explicit destination test ID")
        if self.verb in CONFIRM_VERBS and (not self.value or len(self.value) > 1024):
            raise ValueError("Confirm requires the exact bounded dialog message")
        if self.verb == "press" and self.value not in PRESS_KEYS:
            raise ValueError("Press requires a supported single semantic key")
        return self


class ActionReceipt(Contract):
    request_id: OpaqueId
    surface: SurfaceRef
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    outcome: Literal["verified", "not_dispatched", "uncertain"]
    evidence: str
    elapsed_ms: Annotated[float, Field(ge=0)] = 0.0


class ActionGate:
    """Bounded live cache. Only trusted local code can approve a request."""

    def __init__(self) -> None:
        self._key = os.urandom(32)
        self._approvals: dict[tuple[str, str], tuple[str, float]] = {}
        self._receipts: dict[tuple[str, str], ActionReceipt] = {}
        self._receipt_digests: dict[tuple[str, str], str] = {}

    def digest(self, owner: str, request: ActionRequest) -> str:
        data = (owner + "\0" + request.model_dump_json()).encode("utf-8")
        return hmac.new(self._key, data, hashlib.sha256).hexdigest()

    def approve(self, owner: str, request: ActionRequest) -> None:
        if request.target.surface.owner != owner:
            raise ToolError("interaction_wrong_owner", "Action owner does not match the caller.")
        key = (owner, request.request_id)
        now = time.monotonic()
        self._approvals = {k: v for k, v in self._approvals.items() if v[1] > now}
        if key in self._receipts:
            raise ToolError("interaction_request_exists", "This request already has a live receipt.")
        if len(self._approvals) + len(self._receipts) >= 1024:
            raise ToolError("interaction_receipt_limit", "Live receipt capacity reached; do not replay requests.")
        digest = self.digest(owner, request)
        previous = self._approvals.get(key)
        if previous is not None and previous[0] != digest:
            raise ToolError("interaction_request_conflict", "Request ID is already bound to different action data.")
        self._approvals[key] = (digest, now + 30.0)

    def prior(self, owner: str, request: ActionRequest) -> ActionReceipt | None:
        key = (owner, request.request_id)
        result = self._receipts.get(key)
        if result is not None and self._receipt_digests[key] != self.digest(owner, request):
            raise ToolError("interaction_request_conflict", "Request ID is already bound to different action data.")
        # An in-flight duplicate must wait on the same surface lock, not return
        # a provisional receipt as a terminal outcome.
        if result is not None and result.evidence == "dispatch_pending":
            return None
        return result

    def receipt_status(self, owner: str, ref: SurfaceRef, request_id: str) -> ActionReceipt:
        receipt = self._receipts.get((owner, request_id))
        if receipt is None or receipt.surface != ref:
            raise ToolError("interaction_receipt_not_found", "No live receipt matches this owner and surface.")
        if receipt.evidence == "dispatch_pending":
            raise ToolError("interaction_in_progress", "The action has not settled.")
        return receipt

    def revoke(self, owner: str, request: ActionRequest) -> None:
        """Remove only an unused exact grant, never alter a receipt."""
        if owner != request.target.surface.owner:
            raise ToolError("interaction_wrong_owner", "Action owner does not match the caller.")
        key = (owner, request.request_id)
        previous = self._approvals.get(key)
        if previous is not None and hmac.compare_digest(previous[0], self.digest(owner, request)):
            self._approvals.pop(key, None)

    def require_approved(self, owner: str, request: ActionRequest) -> str:
        key = (owner, request.request_id)
        digest = self.digest(owner, request)
        approval = self._approvals.get(key)
        if approval is None or approval[0] != digest or approval[1] <= time.monotonic():
            raise ToolError("interaction_approval_required", "A fresh exact local approval is required.")
        return digest

    def begin(self, owner: str, request: ActionRequest) -> ActionReceipt:
        key = (owner, request.request_id)
        digest = self.require_approved(owner, request)
        del self._approvals[key]
        receipt = ActionReceipt(
            request_id=request.request_id, surface=request.target.surface, digest=digest, outcome="uncertain", evidence="dispatch_pending"
        )
        self._receipts[key] = receipt
        self._receipt_digests[key] = digest
        return receipt

    def finish(self, owner: str, receipt: ActionReceipt) -> None:
        self._receipts[(owner, receipt.request_id)] = receipt

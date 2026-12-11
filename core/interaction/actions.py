"""Exact local approval and live duplicate protection for semantic actions.

Durable recovery is delegated to the existing native recovery journal. Live
receipts are deliberately epoch-scoped; this is not a durable task scheduler.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Annotated, Any, Literal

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


LedgerState = Literal[
    "validated",
    "not_dispatched",
    "may_have_dispatched",
    "verified",
    "failed_known",
    "uncertain",
    "cancelled_before_dispatch",
    "cancelled_after_dispatch",
]

_KNOWN_PRE_DISPATCH_FAILURES = frozenset({
    "interaction_prepare_failed",
    "interaction_dispatch_refused_known",
    "durable_pre_dispatch_known_failure",
})


def map_ledger_state(outcome: Literal["verified", "not_dispatched", "uncertain"], evidence: str) -> LedgerState:
    if outcome == "verified":
        return "verified"
    if outcome == "not_dispatched":
        if evidence == "interaction_cancelled_before_dispatch":
            return "cancelled_before_dispatch"
        if evidence in _KNOWN_PRE_DISPATCH_FAILURES:
            return "failed_known"
        return "not_dispatched"
    if evidence == "dispatch_pending":
        return "may_have_dispatched"
    if evidence in {"cancelled_during_dispatch", "interaction_cancelled_after_dispatch"}:
        return "cancelled_after_dispatch"
    return "uncertain"


def action_route(verb: Verb, surface_kind: str) -> str:
    if verb == "visual_click":
        return f"visual.{surface_kind}"
    if verb in PHYSICAL_VERBS:
        return f"physical.{surface_kind}"
    return f"semantic.{surface_kind}"


class ActionReceipt(Contract):
    request_id: OpaqueId
    surface: SurfaceRef
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    outcome: Literal["verified", "not_dispatched", "uncertain"]
    evidence: str
    elapsed_ms: Annotated[float, Field(ge=0)] = 0.0
    ledger_state: LedgerState = "uncertain"
    route: str = ""
    retry_allowed: bool = False

    @model_validator(mode="after")
    def _sync_ledger_state(self) -> ActionReceipt:
        if self.retry_allowed is not False:
            raise ValueError("Automatic interaction retry is not permitted")
        if self.route and (
            not re.fullmatch(r"(?:semantic|visual|physical)\.(?:browser|desktop)", self.route)
            or not self.route.endswith("." + self.surface.kind)
        ):
            raise ValueError("Invalid interaction action route for surface kind")
        expected = map_ledger_state(self.outcome, self.evidence)
        if "ledger_state" in self.model_fields_set:
            if self.ledger_state != expected:
                raise ValueError(
                    f"Receipt ledger_state {self.ledger_state!r} disagrees with outcome/evidence ({expected!r})",
                )
        else:
            object.__setattr__(self, "ledger_state", expected)
        return self

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> ActionReceipt:
        if not update:
            return super().model_copy(deep=deep)
        updates = dict(update)
        data = self.model_dump()
        if ("outcome" in updates or "evidence" in updates) and "ledger_state" not in updates:
            next_outcome = updates.get("outcome", self.outcome)
            next_evidence = updates.get("evidence", self.evidence)
            if (
                next_outcome in ("verified", "not_dispatched", "uncertain")
                and isinstance(next_evidence, str)
            ):
                updates["ledger_state"] = map_ledger_state(next_outcome, next_evidence)
        data.update(updates)
        if deep:
            data = copy.deepcopy(data)
        return type(self).model_validate(data)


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

    def _evict_settled_for_capacity(
        self, settled_durable_batch: Callable[[Iterable[tuple[str, str]]], set[tuple[str, str]]] | None,
    ) -> None:
        if settled_durable_batch is None:
            return
        candidates = [
            key
            for key, receipt in self._receipts.items()
            if receipt.outcome in {"verified", "not_dispatched"} and receipt.evidence != "dispatch_pending"
        ][:128]
        if not candidates:
            return
        confirmed = settled_durable_batch(candidates)
        for key in candidates:
            if key not in confirmed:
                continue
            self._receipts.pop(key, None)
            self._receipt_digests.pop(key, None)

    def approve(
        self,
        owner: str,
        request: ActionRequest,
        *,
        can_evict_settled: Callable[[Iterable[tuple[str, str]]], set[tuple[str, str]]] | None = None,
    ) -> None:
        if request.target.surface.owner != owner:
            raise ToolError("interaction_wrong_owner", "Action owner does not match the caller.")
        key = (owner, request.request_id)
        now = time.monotonic()
        self._approvals = {k: v for k, v in self._approvals.items() if v[1] > now}
        if key in self._receipts:
            raise ToolError("interaction_request_exists", "This request already has a live receipt.")
        if len(self._approvals) + len(self._receipts) >= 1024:
            self._evict_settled_for_capacity(can_evict_settled)
        if len(self._approvals) + len(self._receipts) >= 1024:
            raise ToolError("interaction_receipt_limit", "Live receipt capacity reached; do not replay requests.")
        digest = self.digest(owner, request)
        previous = self._approvals.get(key)
        if previous is not None and previous[0] != digest:
            raise ToolError("interaction_request_conflict", "Request ID is already bound to different action data.")
        self._approvals[key] = (digest, now + 30.0)

    def approval_state(self, owner: str, request: ActionRequest) -> LedgerState | None:
        """Inspect current in-memory grant or receipt state mapped onto the canonical 8-state ledger."""
        key = (owner, request.request_id)
        receipt = self._receipts.get(key)
        if receipt is not None:
            return receipt.ledger_state
        approval = self._approvals.get(key)
        if approval is not None and hmac.compare_digest(approval[0], self.digest(owner, request)) and approval[1] > time.monotonic():
            return "validated"
        return None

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
            request_id=request.request_id, surface=request.target.surface, digest=digest,
            outcome="uncertain", evidence="dispatch_pending",
            route=action_route(request.verb, request.target.surface.kind),
        )
        self._receipts[key] = receipt
        self._receipt_digests[key] = digest
        return receipt

    def finish(self, owner: str, receipt: ActionReceipt) -> None:
        synced = receipt.model_copy(update={"ledger_state": map_ledger_state(receipt.outcome, receipt.evidence)})
        self._receipts[(owner, receipt.request_id)] = synced

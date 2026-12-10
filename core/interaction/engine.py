"""One owner-scoped coordinator; drivers contain native implementation details."""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from core.errors import ToolError
from core.interaction.actions import (
    PHYSICAL_VERBS,
    ActionGate,
    ActionReceipt,
    ActionRequest,
    Expectation,
    action_route,
    map_ledger_state,
)
from core.interaction.concurrency import CancelledBeforeDispatch
from core.interaction.delta import SnapshotDelta, make_delta
from core.interaction.matching import exact_matches
from core.interaction.models import (
    DesktopLaunch,
    DriverObservation,
    ExplorerAttach,
    Locator,
    Observation,
    OpenRequest,
    SurfaceKind,
    SurfaceRef,
    SurfaceTab,
    TargetRef,
    UINode,
)
from core.interaction.query import ObservationPage, page_observation
from core.interaction.vision import GroundCandidate, GroundingProvider, GroundResult, PixelBox

if TYPE_CHECKING:
    from core.interaction.policy import NativeInteractionPolicy
    from core.recovery import OperationRecoveryJournal


class InteractionDriver(Protocol):
    async def open(self, request: OpenRequest) -> object: ...
    async def observe(self, binding: object, max_nodes: int) -> DriverObservation: ...
    async def close(self, binding: object) -> None: ...


@runtime_checkable
class ActionDriver(InteractionDriver, Protocol):
    async def prepare(self, binding: object, node: UINode) -> object | None: ...
    async def discard(self, prepared: object) -> None: ...
    async def dispatch(self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt) -> None: ...


@runtime_checkable
class TransferDriver(InteractionDriver, Protocol):
    async def stage_upload(self, binding: object, name: str, content: bytes) -> str: ...


@runtime_checkable
class DragDriver(ActionDriver, Protocol):
    async def bind_drag(self, binding: object, prepared: object, node: UINode, destination: UINode) -> object: ...


@runtime_checkable
class WindowSwitchDriver(ActionDriver, Protocol):
    async def bind_switch(self, binding: object, prepared: object, node: UINode, source: object) -> object: ...
    def switch_source_matches(self, prepared: object, source: object) -> bool: ...


@runtime_checkable
class OwnedModalDriver(InteractionDriver, Protocol):
    async def open_modal(self, binding: object, title: str) -> object: ...


@runtime_checkable
class VisualPilotDriver(ActionDriver, Protocol):
    async def stage_visual(
        self, binding: object, prepared: object, node: UINode, crop: PixelBox, label: str,
        provider: GroundingProvider, timeout_sec: float,
    ) -> tuple[object, str, GroundCandidate]: ...


@runtime_checkable
class RootWindowDriver(ActionDriver, Protocol):
    def is_owned_root_locator(self, binding: object, locator: Locator) -> bool: ...


@runtime_checkable
class OffscreenScrollDriver(ActionDriver, Protocol):
    async def prepare_offscreen_scroll(self, binding: object, node: UINode) -> object | None: ...


@runtime_checkable
class TabDriver(InteractionDriver, Protocol):
    async def list_tabs(self, binding: object) -> tuple[SurfaceTab, ...]: ...
    async def activate_tab(self, binding: object, page_id: str) -> object: ...


@runtime_checkable
class ProfileDriver(InteractionDriver, Protocol):
    async def profile_identity(self, binding: object) -> str: ...


@runtime_checkable
class CheckpointDriver(InteractionDriver, Protocol):
    async def check_expected(self, binding: object, expected: Expectation) -> bool: ...


@runtime_checkable
class CaptureDriver(InteractionDriver, Protocol):
    async def capture_vision(self, binding: object, crop: PixelBox) -> bytes: ...


class NotDispatched(ToolError):
    """Driver proved that no native effect was attempted."""


@dataclass(slots=True)
class _Surface:
    ref: SurfaceRef
    driver: InteractionDriver
    binding: object
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    revision: int = 0
    observation: Observation | None = None
    context_base: Observation | None = None
    prepared: tuple[TargetRef, UINode, object] | None = None
    closed: bool = False
    uncertain: bool = False


class InteractionEngine:
    """Live native surfaces, not a second durable workflow authority.

    Owner is supplied by the trusted transport boundary, not a request payload.
    This service is used on its owning event loop. Closing an attached surface
    releases the adapter binding, not an unrelated native process.
    """

    def __init__(
        self, drivers: Mapping[SurfaceKind, InteractionDriver], *, max_surfaces: int = 16,
        recovery: OperationRecoveryJournal | None = None,
        policy: NativeInteractionPolicy | None = None, allow_visual_pilot: bool = False, allow_physical_pilot: bool = False,
    ) -> None:
        if type(max_surfaces) is not int or not 1 <= max_surfaces <= 64:
            raise ValueError("Invalid live surface limit")
        self._allow_visual_pilot = allow_visual_pilot is True
        self._allow_physical_pilot = allow_physical_pilot is True
        self._drivers = dict(drivers)
        self._max_surfaces = max_surfaces
        self._epoch = uuid.uuid4().hex
        self._surfaces: dict[str, _Surface] = {}
        self._opening = 0
        self._opening_idle = asyncio.Event()
        self._opening_idle.set()
        self._stopping = False
        self._shutdown_lock = asyncio.Lock()
        self._actions = ActionGate()
        self._recovery = recovery
        self._policy = policy

    def _authorize(self, owner: str, ref: SurfaceRef) -> None:
        if owner != ref.owner:
            raise ToolError("interaction_wrong_owner", "Surface owner does not match the caller.")
        if ref.epoch != self._epoch:
            raise ToolError("interaction_stale_surface", "Surface belongs to a different runtime epoch.")

    def _lookup(self, owner: str, ref: SurfaceRef) -> _Surface:
        self._authorize(owner, ref)
        if self._stopping:
            raise ToolError("interaction_stopping", "The interaction runtime is stopping.")
        record = self._surfaces.get(ref.surface_id)
        if record is None or record.closed or record.ref != ref:
            raise ToolError("interaction_stale_surface", "Surface is missing, closed or changed.")
        return record

    def has_live_surface(self, ref: SurfaceRef) -> bool:
        """Trusted host bookkeeping only; no native identity or approval grant."""
        record = self._surfaces.get(ref.surface_id)
        return bool(not self._stopping and ref.epoch == self._epoch and record is not None
                    and record.ref == ref and not record.closed)

    def _check_live(self, record: _Surface) -> None:
        if self._stopping:
            raise ToolError("interaction_stopping", "The interaction runtime is stopping.")
        if record.closed:
            raise ToolError("interaction_stale_surface", "Surface is closed.")

    @asynccontextmanager
    async def _action_records(self, record: _Surface, request: ActionRequest) -> AsyncIterator[_Surface | None]:
        if request.verb != "physical_switch":
            async with record.lock:
                yield None
            return
        source = self._surfaces.get(request.value or "")
        if (
            source is None or source is record or source.ref.owner != record.ref.owner
            or source.ref.epoch != record.ref.epoch or source.ref.kind != "desktop"
            or record.ref.kind != "desktop" or source.driver is not record.driver
            or not isinstance(record.driver, WindowSwitchDriver)
        ):
            raise ToolError("interaction_switch_scope", "A distinct live owned source surface is required.")
        first, second = sorted((source, record), key=lambda item: item.ref.surface_id)
        async with first.lock, second.lock:
            self._check_live(source)
            if source.uncertain or self._surfaces.get(source.ref.surface_id) is not source:
                raise ToolError("interaction_switch_scope", "The source surface is no longer safe to switch.")
            yield source

    @staticmethod
    async def _discard(record: _Surface) -> None:
        prepared = record.prepared
        if prepared is not None and isinstance(record.driver, ActionDriver):
            await record.driver.discard(prepared[2])
        record.prepared = None

    async def open(self, owner: str, request: OpenRequest) -> SurfaceRef:
        if self._stopping:
            raise ToolError("interaction_stopping", "The interaction runtime is stopping.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", owner):
            raise ToolError("interaction_invalid_owner", "Invalid owner identity.")
        if len(self._surfaces) + self._opening >= self._max_surfaces:
            raise ToolError("interaction_surface_limit", "Live surface limit reached.")
        kind: SurfaceKind = "desktop" if isinstance(request, (DesktopLaunch, ExplorerAttach)) else request.kind
        driver = self._drivers.get(kind)
        if driver is None:
            raise ToolError("interaction_backend_unavailable", "Requested native backend is unavailable.")
        self._opening += 1
        self._opening_idle.clear()
        try:
            binding = await driver.open(request)
            ref = SurfaceRef(surface_id=uuid.uuid4().hex, owner=owner, epoch=self._epoch, kind=kind)
            self._surfaces[ref.surface_id] = _Surface(ref, driver, binding)
            if self._stopping:
                raise ToolError("interaction_stopping", "The interaction runtime is stopping.")
            return ref
        finally:
            self._opening -= 1
            if self._opening == 0:
                self._opening_idle.set()

    async def open_owned_modal(self, owner: str, parent: SurfaceRef, title: str) -> SurfaceRef:
        """Trusted local explicit modal attach, never a global window search."""
        record = self._lookup(owner, parent)
        if type(title) is not str or not 1 <= len(title) <= 500 or "\x00" in title:
            raise ToolError("interaction_modal_scope", "A bounded exact modal title is required.")
        async with record.lock:
            self._check_live(record)
            if record.uncertain or parent.kind != "desktop" or not isinstance(record.driver, OwnedModalDriver):
                raise ToolError("interaction_modal_scope", "A supported live owned parent is required.")
            if len(self._surfaces) + self._opening >= self._max_surfaces:
                raise ToolError("interaction_surface_limit", "Live surface limit reached.")
            self._opening += 1
            self._opening_idle.clear()
            try:
                binding = await record.driver.open_modal(record.binding, title)
                ref = SurfaceRef(surface_id=uuid.uuid4().hex, owner=owner, epoch=self._epoch, kind="desktop")
                self._surfaces[ref.surface_id] = _Surface(ref, record.driver, binding)
                # The modal changes the parent's actionability. Old parent
                # observations and prepared targets cannot remain usable.
                record.observation = None
                record.context_base = None
                await self._discard(record)
                if self._stopping:
                    raise ToolError("interaction_stopping", "The interaction runtime is stopping.")
                return ref
            finally:
                self._opening -= 1
                if self._opening == 0:
                    self._opening_idle.set()

    async def stage_upload(self, owner: str, ref: SurfaceRef, name: str, content: bytes) -> str:
        """Trusted local caller stages explicit bytes; this grants no upload approval."""
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            if record.uncertain or not isinstance(record.driver, TransferDriver):
                raise ToolError("interaction_upload_unavailable", "A live supported upload surface is required.")
            return await record.driver.stage_upload(record.binding, name, content)

    async def profile_identity(self, owner: str, ref: SurfaceRef) -> str:
        """Local reviewed profile binding; not an approval or a persistent surface ref."""
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            if record.uncertain or not isinstance(record.driver, ProfileDriver):
                raise ToolError("interaction_profile_unavailable", "A live supported application profile is required.")
            identity = await record.driver.profile_identity(record.binding)
            if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{64}", identity):
                raise ToolError("interaction_profile_unavailable", "Native profile identity is invalid.")
            return identity

    async def check_profile_context(self, owner: str, ref: SurfaceRef, expected: Expectation) -> bool:
        """Trusted bounded predicate without replacing a prepared target.

        This is a read-only context check, not an action authorization. The
        adapter still revalidates the prepared target at native dispatch.
        """
        locator = expected.locator
        if (
            not locator.identifier or locator.role not in {"text", "button", "heading", "window", "listitem"}
            or any(value is not None for value in (locator.name, locator.text, locator.label))
            or expected.property not in {"name", "text"}
        ):
            raise ToolError("interaction_profile_scope", "Context marker must be an exact structural public predicate.")
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            if record.uncertain or not isinstance(record.driver, CheckpointDriver):
                raise ToolError("interaction_checkpoint_unavailable", "Live context verification is unavailable.")
            return await record.driver.check_expected(record.binding, expected)

    async def check_checkpoint(self, owner: str, ref: SurfaceRef, expected: Expectation) -> bool:
        """Trusted local read-only verification; never an action grant or replay."""
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            if record.uncertain or not isinstance(record.driver, CheckpointDriver):
                raise ToolError("interaction_checkpoint_unavailable", "A live supported verification backend is required.")
            record.observation = None
            record.context_base = None
            await self._discard(record)
            observation = await record.driver.observe(record.binding, 5000)
            matches = exact_matches(observation.nodes, expected.locator)
            if observation.truncated or len(matches) != 1 or not matches[0].visible:
                return False
            return await record.driver.check_expected(record.binding, expected)

    async def observe(self, owner: str, ref: SurfaceRef, *, max_nodes: int = 500, max_bytes: int = 262144) -> Observation:
        if type(max_nodes) is not int or not 1 <= max_nodes <= 5000 or type(max_bytes) is not int or not 1024 <= max_bytes <= 4194304:
            raise ToolError("interaction_invalid_budget", "Observation budget is outside supported bounds.")
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            record.observation = None
            await self._discard(record)
            raw = await record.driver.observe(record.binding, max_nodes)
            record.revision += 1
            base = Observation(surface=ref, snapshot_id=uuid.uuid4().hex, revision=record.revision, nodes=(), truncated=True)
            selected: list[UINode] = []
            seen: set[str] = set()
            budget = max_bytes - len(base.model_dump_json().encode("utf-8"))
            for node in raw.nodes[:max_nodes]:
                if node.ref in seen:
                    raise ToolError("interaction_invalid_snapshot", "Driver supplied duplicate node references.")
                seen.add(node.ref)
                cost = len(node.model_dump_json().encode("utf-8")) + 1
                if cost > budget:
                    break
                selected.append(node)
                budget -= cost
            result = base.model_copy(update={"nodes": tuple(selected), "truncated": raw.truncated or len(selected) != len(raw.nodes)})
            if len(result.model_dump_json().encode("utf-8")) > max_bytes:
                raise ToolError("interaction_observation_budget", "Observation metadata exceeds the byte budget.")
            record.observation = result
            record.context_base = result
            return result

    async def query(
        self, owner: str, ref: SurfaceRef, snapshot_id: str, locator: Locator | None = None,
        *, offset: int = 0, limit: int = 100, max_bytes: int = 262144,
    ) -> ObservationPage:
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            observation = record.observation
            if observation is None or observation.snapshot_id != snapshot_id:
                raise ToolError("interaction_stale_snapshot", "Query requires the current snapshot.")
            return page_observation(observation, locator, offset=offset, limit=limit, max_bytes=max_bytes)

    async def observe_delta(
        self, owner: str, ref: SurfaceRef, base_snapshot_id: str, *, max_nodes: int = 500, max_bytes: int = 262144,
    ) -> Observation | SnapshotDelta:
        """Return a lossless transport delta or a full refresh, never a stale action target."""
        record = self._lookup(owner, ref)
        base = record.context_base
        fresh = await self.observe(owner, ref, max_nodes=max_nodes, max_bytes=max_bytes)
        # Interleaved observations produce a revision gap and force refresh.
        if base is not None and base.snapshot_id == base_snapshot_id:
            delta = make_delta(base, fresh)
            if delta is not None:
                return delta
        return fresh

    async def ground(
        self, owner: str, ref: SurfaceRef, snapshot_id: str, crop: PixelBox, target: str,
        provider: GroundingProvider, *, timeout_sec: float = 10.0,
    ) -> GroundResult:
        """Trusted local opt-in read-only capture and provider. Never creates TargetRef."""
        record = self._lookup(owner, ref)
        if not 1 <= len(target) <= 256 or not 0 < timeout_sec <= 15:
            raise ToolError("interaction_vision_budget", "Invalid visual grounding request.")
        deadline = time.monotonic() + timeout_sec
        async with record.lock:
            self._check_live(record)
            observation = record.observation
            if observation is None or observation.snapshot_id != snapshot_id or observation.truncated:
                raise ToolError("interaction_stale_snapshot", "A fresh complete snapshot is required for capture.")
            if not isinstance(record.driver, CaptureDriver):
                raise ToolError("interaction_vision_unavailable", "Scoped visual capture is unavailable for this surface.")
            png = await record.driver.capture_vision(record.binding, crop)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ToolError("interaction_vision_timeout", "Capture consumed the grounding deadline.")
        candidates, truncated = await provider.ground(png, crop, target, timeout_sec=remaining)
        if time.monotonic() > deadline:
            raise ToolError("interaction_vision_timeout", "Visual grounding exceeded its deadline.")
        async with record.lock:
            self._check_live(record)
            if record.observation is not observation:
                raise ToolError("interaction_stale_snapshot", "Snapshot changed during visual grounding.")
            for candidate in candidates:
                box = candidate.box
                if (
                    box.x < crop.x or box.y < crop.y or box.x + box.width > crop.x + crop.width
                    or box.y + box.height > crop.y + crop.height
                ):
                    raise ToolError("interaction_vision_geometry", "Provider candidate lies outside the authorized crop.")
            return GroundResult(
                surface=ref, snapshot_id=snapshot_id, revision=observation.revision,
                coordinate_space="viewport_css" if ref.kind == "browser" else "window_client_physical",
                crop=crop, provider=provider.name, provider_revision=provider.revision,
                candidates=candidates, truncated=truncated,
            )

    async def list_tabs(self, owner: str, ref: SurfaceRef) -> tuple[SurfaceTab, ...]:
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            if not isinstance(record.driver, TabDriver):
                raise ToolError("interaction_unsupported", "This surface does not support tab selection.")
            return await record.driver.list_tabs(record.binding)

    async def activate_tab(self, owner: str, ref: SurfaceRef, page_id: str) -> None:
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            if record.uncertain:
                raise ToolError("interaction_uncertain_surface", "An uncertain effect blocks tab selection.")
            if not isinstance(record.driver, TabDriver):
                raise ToolError("interaction_unsupported", "This surface does not support tab selection.")
            if not isinstance(page_id, str) or not re.fullmatch(r"p[1-9][0-9]{0,15}", page_id):
                raise ToolError("interaction_invalid_tab", "Invalid tab ID.")
            record.observation = None
            record.context_base = None
            await self._discard(record)
            record.binding = await record.driver.activate_tab(record.binding, page_id)

    async def read_observed(self, owner: str, ref: SurfaceRef, snapshot_id: str, locator: Locator) -> UINode:
        """Read only a unique, non-sensitive node in the current bounded snapshot."""
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            observed = record.observation
            if observed is None or observed.snapshot_id != snapshot_id:
                raise ToolError("interaction_stale_snapshot", "Take a fresh snapshot before reading.")
            if observed.truncated:
                raise ToolError("interaction_truncated_snapshot", "Cannot prove uniqueness in a truncated snapshot.")
            matches = exact_matches(observed.nodes, locator)
            if len(matches) != 1:
                raise ToolError("interaction_read_not_unique", "A unique observed node is required.")
            node = matches[0]
            if node.sensitive or not node.visible:
                raise ToolError("interaction_sensitive_read", "Hidden or sensitive content is not available for observed read.")
            return node

    async def find(self, owner: str, ref: SurfaceRef, snapshot_id: str, locator: Locator) -> TargetRef:
        record = self._lookup(owner, ref)
        async with record.lock:
            self._check_live(record)
            observed = record.observation
            if observed is None or observed.snapshot_id != snapshot_id:
                raise ToolError("interaction_stale_snapshot", "Take a fresh snapshot before resolving a target.")
            if observed.truncated and not (
                isinstance(record.driver, RootWindowDriver)
                and record.driver.is_owned_root_locator(record.binding, locator)
            ):
                raise ToolError("interaction_truncated_snapshot", "Cannot prove uniqueness in a truncated snapshot.")
            matches = exact_matches(observed.nodes, locator)
            if not matches:
                raise ToolError("interaction_target_not_found", "No target matched the semantic locator.")
            if len(matches) != 1:
                raise ToolError("interaction_ambiguous_target", "The target is ambiguous; refine the locator.")
            node = matches[0]
            target = TargetRef(
                target_id=uuid.uuid4().hex, surface=ref, snapshot_id=snapshot_id, revision=observed.revision, node_ref=node.ref
            )
            await self._discard(record)
            if isinstance(record.driver, ActionDriver) and node.enabled and locator.text is None:
                prepared = None
                if node.visible:
                    prepared = await record.driver.prepare(record.binding, node)
                elif (
                    ref.kind == "desktop" and isinstance(record.driver, OffscreenScrollDriver)
                    and not node.sensitive and locator.identifier == node.identifier and locator.role == node.role
                    and bool(node.identifier)
                ):
                    prepared = await record.driver.prepare_offscreen_scroll(record.binding, node)
                if prepared is not None:
                    record.prepared = (target, node, prepared)
            return target

    @staticmethod
    def _prepared(record: _Surface, request: ActionRequest) -> tuple[TargetRef, UINode, object]:
        if record.uncertain:
            raise ToolError("interaction_uncertain_surface", "An uncertain effect blocks further actions on this surface.")
        if record.closed or record.observation is None or record.prepared is None or record.prepared[0] != request.target:
            raise ToolError("interaction_stale_target", "Target is stale, disabled or not prepared for native action.")
        _, node, _ = record.prepared
        if not node.visible and (
            request.verb != "scroll" or request.expected.property != "in_viewport" or request.expected.equals != "true"
            or request.expected.locator not in (
                Locator(role=node.role, identifier=node.identifier),
                Locator(role=node.role, identifier=node.identifier, ancestors=node.ancestors),
            )
        ):
            raise ToolError("interaction_offscreen_scroll_only", "An offscreen target is prepared only for exact scroll into view.")
        if request.verb in {"drag", "physical_drag"}:
            matches = tuple(candidate for candidate in record.observation.nodes if candidate.identifier == request.value)
            expected_kind = "browser" if request.verb == "drag" else "desktop"
            if (
                record.ref.kind != expected_kind or record.observation.truncated or node.frame
                or len(matches) != 1 or matches[0].ref == node.ref
                or matches[0].frame or not matches[0].visible or not matches[0].enabled or matches[0].sensitive
                or (request.verb == "physical_drag" and (node.role != "button" or matches[0].role != "button"))
            ):
                raise ToolError("interaction_drag_scope", "Drag requires a unique eligible destination in the same root snapshot.")
        return record.prepared

    def _durable_receipt(self, owner: str, request: ActionRequest) -> ActionReceipt | None:
        if self._recovery is None or not self._recovery.enabled:
            return None
        found = self._recovery.interaction_replay(owner, request.request_id, request.model_dump_json().encode("utf-8"))
        if found is None:
            return None
        state = found["state"]
        if state == "running":
            raise ToolError("interaction_in_progress", "The durable action has not settled; do not replay.")
        route = action_route(request.verb, request.target.surface.kind)
        if (
            state == "succeeded" and found["dispatch_stage"] == "may_dispatch"
            and found["known_result"] == "verified" and found["elapsed_ms"] is not None
        ):
            evidence = "expected_transition_observed"
            return ActionReceipt(
                request_id=request.request_id, surface=request.target.surface, digest=found["digest"],
                outcome="verified", evidence=evidence, elapsed_ms=found["elapsed_ms"],
                ledger_state=map_ledger_state("verified", evidence), route=route, retry_allowed=False,
            )
        if state == "failed" and found["dispatch_stage"] == "prepared":
            evidence = found["evidence"] or "durable_pre_dispatch_failure"
            return ActionReceipt(
                request_id=request.request_id, surface=request.target.surface, digest=found["digest"],
                outcome="not_dispatched", evidence=evidence, elapsed_ms=found["elapsed_ms"] or 0.0,
                ledger_state=map_ledger_state("not_dispatched", evidence), route=route, retry_allowed=False,
            )
        evidence = (
            "interaction_cancelled_after_dispatch"
            if found["uncertain_reason"] == "interaction_cancelled_after_dispatch"
            else "durable_effect_uncertain"
        )
        return ActionReceipt(
            request_id=request.request_id, surface=request.target.surface, digest=found["digest"],
            outcome="uncertain", evidence=evidence,
            ledger_state=map_ledger_state("uncertain", evidence), route=route, retry_allowed=False,
        )

    async def verify(self, owner: str, request: ActionRequest) -> ActionReceipt:
        """Read an exact live or durable receipt without authorizing another effect."""
        if owner != request.target.surface.owner:
            raise ToolError("interaction_wrong_owner", "Surface owner does not match the caller.")
        receipt = self._actions.prior(owner, request)
        if receipt is not None:
            return receipt
        durable = self._durable_receipt(owner, request)
        if durable is None:
            raise ToolError("interaction_receipt_not_found", "No receipt matches this exact owner and request.")
        return durable

    def _persist_rejection(self, owner: str, request: ActionRequest, code: str, elapsed_ms: float) -> ActionReceipt | None:
        if self._recovery is None or not self._recovery.enabled:
            return None
        payload = request.model_dump_json().encode("utf-8")
        existing = self._durable_receipt(owner, request)
        if existing is None:
            self._recovery.record_interaction_rejection(
                owner, request.request_id, payload, evidence=code, elapsed_ms=elapsed_ms,
            )
            existing = self._durable_receipt(owner, request)
        if existing is None or existing.outcome != "not_dispatched":
            raise ToolError("interaction_receipt_conflict", "Durable outcome did not prove no dispatch.")
        return existing

    def _settle_rejection(
        self, owner: str, request: ActionRequest, receipt: ActionReceipt, code: str, elapsed_ms: float,
    ) -> tuple[ActionReceipt, bool]:
        fallback = receipt.model_copy(update={"outcome": "not_dispatched", "evidence": code})
        try:
            durable = self._persist_rejection(owner, request, code, elapsed_ms)
        except ToolError:
            return receipt.model_copy(update={"outcome": "uncertain", "evidence": "interaction_receipt_unavailable"}), False
        return (durable, True) if durable is not None else (fallback, False)

    def _settled_durable(self, owner: str, request: ActionRequest) -> ActionReceipt | None:
        try:
            return self._durable_receipt(owner, request)
        except ToolError:
            # Unavailable, conflicting or still-running state is never proof
            # of either success or no dispatch.
            return None

    async def stage_visual(
        self, owner: str, target: TargetRef, crop: PixelBox, label: str, provider: GroundingProvider,
        *, timeout_sec: float = 10.0,
    ) -> tuple[str, GroundCandidate]:
        """Trusted local opt-in evidence staging. Does not grant action approval."""
        if not self._allow_visual_pilot:
            raise ToolError("interaction_visual_disabled", "Visual effect pilot is disabled by default.")
        if not 1 <= len(label) <= 256 or not 0 < timeout_sec <= 15:
            raise ToolError("interaction_vision_budget", "Invalid visual evidence request.")
        record = self._lookup(owner, target.surface)
        async with record.lock:
            self._check_live(record)
            if (
                record.uncertain or record.observation is None or record.observation.truncated
                or record.prepared is None or record.prepared[0] != target
                or not isinstance(record.driver, VisualPilotDriver)
            ):
                raise ToolError("interaction_visual_scope", "A fresh prepared scoped visual target is required.")
            _, node, prepared = record.prepared
            prepared, ticket, candidate = await record.driver.stage_visual(
                record.binding, prepared, node, crop, label, provider, timeout_sec,
            )
            record.prepared = (target, node, prepared)
            return ticket, candidate

    async def review_prepared_action(self, owner: str, request: ActionRequest) -> UINode:
        """Trusted host inspection, not a grant or action execution."""
        record = self._lookup(owner, request.target.surface)
        async with record.lock:
            self._check_live(record)
            _, node, _ = self._prepared(record, request)
            # UIA masks all edit values, including ordinary non-password
            # textboxes. Native preparation separately rejects password
            # controls. Review may inspect metadata for a prepared fill/clear,
            # never its masked value or any other sensitive operation.
            masked_edit = (
                record.ref.kind == "desktop" and node.role == "textbox"
                and node.provenance == "uia" and request.verb in {"fill", "clear"}
                and not node.text
            )
            if (node.sensitive and not masked_edit) or not node.enabled:
                raise ToolError("interaction_ineligible_target", "Prepared target is not eligible for review.")
            return node

    async def approve(self, owner: str, request: ActionRequest) -> None:
        """Trusted local operator boundary. Never exposed as an MCP/model tool."""
        record = self._lookup(owner, request.target.surface)
        async with self._action_records(record, request) as source:
            self._check_live(record)
            target, node, prepared = self._prepared(record, request)
            if self._durable_receipt(owner, request) is not None:
                raise ToolError("interaction_request_exists", "This request already has a durable receipt.")
            if request.verb == "visual_click" and not self._allow_visual_pilot:
                raise ToolError("interaction_visual_disabled", "Visual effect pilot is disabled by default.")
            if request.verb in PHYSICAL_VERBS:
                if not self._allow_physical_pilot or self._policy is None:
                    raise ToolError("interaction_physical_disabled", "Physical edit pilot is disabled by default.")
                self._policy.require_physical(request)
            elif self._policy is not None:
                self._policy.require_semantic(request)
            if request.verb in {"drag", "physical_drag"}:
                if not isinstance(record.driver, DragDriver) or record.observation is None:
                    raise ToolError("interaction_unsupported", "The backend does not support prepared drag endpoints.")
                destination = next(n for n in record.observation.nodes if n.identifier == request.value)
                prepared = await record.driver.bind_drag(record.binding, prepared, node, destination)
                record.prepared = (target, node, prepared)
            if source is not None:
                if not isinstance(record.driver, WindowSwitchDriver):
                    raise ToolError("interaction_switch_scope", "Window switch driver unavailable.")
                prepared = await record.driver.bind_switch(record.binding, prepared, node, source.binding)
                record.prepared = (target, node, prepared)
            self._actions.approve(owner, request, can_evict_settled=self._settled_durable_batch)

    def revoke_approval(self, owner: str, request: ActionRequest) -> None:
        """Trusted local caller abandons an unused exact grant."""
        self._actions.revoke(owner, request)

    async def require_approved(self, owner: str, request: ActionRequest) -> None:
        """Check a live grant without consuming it; dispatch rechecks under lock."""
        record = self._lookup(owner, request.target.surface)
        async with record.lock:
            self._check_live(record)
            self._prepared(record, request)
            self._actions.require_approved(owner, request)

    async def _prepare_switch_dispatch(
        self, owner: str, request: ActionRequest, record: _Surface, source: _Surface | None, prepared: object,
    ) -> None:
        # A switch invalidates both surfaces and holds their locks through
        # the native effect, verification and cleanup.
        if source is not None:
            self._actions.require_approved(owner, request)
            if not isinstance(record.driver, WindowSwitchDriver) or not record.driver.switch_source_matches(prepared, source.binding):
                raise ToolError("interaction_switch_scope", "Prepared source does not match the approved source.")
            await self._discard(source)
            source.observation = None
            source.context_base = None
            record.context_base = None

    def _settled_durable_batch(self, keys: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
        if self._recovery is None or not self._recovery.enabled:
            return set()
        try:
            return self._recovery.settled_interaction_keys(keys)
        except ToolError:
            return set()

    async def _finish_dispatch(
        self, owner: str, record: _Surface, source: _Surface | None,
        receipt: ActionReceipt, durable_result: bool, started: float,
    ) -> ActionReceipt:
        synced = receipt.model_copy(update={
            **({} if durable_result else {"elapsed_ms": (time.monotonic() - started) * 1000}),
            "ledger_state": map_ledger_state(receipt.outcome, receipt.evidence),
        })
        receipt = synced
        self._actions.finish(owner, receipt)
        if receipt.outcome == "uncertain":
            record.uncertain = True
        if record.uncertain and source is not None:
            source.uncertain = True
        try:
            await self._discard(record)
        except Exception as exc:
            record.uncertain = True
            if source is not None:
                source.uncertain = True
            raise ToolError("interaction_cleanup_failed", "Action receipt retained; surface cleanup failed.") from exc
        return receipt

    async def act(self, owner: str, request: ActionRequest) -> ActionReceipt:
        if owner != request.target.surface.owner:
            raise ToolError("interaction_wrong_owner", "Surface owner does not match the caller.")
        previous = self._actions.prior(owner, request)
        if previous is not None:
            return previous
        # An exact old request is a read of a durable receipt, never permission
        # to act on a stale surface. A different payload still fails closed.
        if (
            request.verb == "physical_switch" or request.target.surface.epoch != self._epoch
            or request.target.surface.surface_id not in self._surfaces
        ):
            durable = self._durable_receipt(owner, request)
            if durable is not None:
                return durable
        record = self._lookup(owner, request.target.surface)
        async with self._action_records(record, request) as source:
            previous = self._actions.prior(owner, request)
            if previous is not None:
                return previous
            self._check_live(record)
            durable = self._durable_receipt(owner, request)
            if durable is not None:
                return durable
            _, node, prepared = self._prepared(record, request)
            if not isinstance(record.driver, ActionDriver):
                raise ToolError("interaction_unsupported", "This backend does not support verified actions.")
            if request.verb == "visual_click" and not self._allow_visual_pilot:
                raise ToolError("interaction_visual_disabled", "Visual effect pilot is disabled by default.")
            if request.verb in PHYSICAL_VERBS:
                if not self._allow_physical_pilot or self._policy is None:
                    raise ToolError("interaction_physical_disabled", "Physical edit pilot is disabled by default.")
                self._policy.require_physical(request)
            elif self._policy is not None:
                self._policy.require_semantic(request)
            await self._prepare_switch_dispatch(owner, request, record, source, prepared)
            receipt = self._actions.begin(owner, request)
            record.observation = None
            started = time.monotonic()
            durable_result = False
            try:
                await record.driver.dispatch(record.binding, prepared, node, request, receipt)
                if self._recovery is not None:
                    durable = self._durable_receipt(owner, request)
                    if durable is None or durable.outcome != "verified":
                        raise ToolError("interaction_receipt_missing", "Native action did not produce a durable verified receipt.")
                    receipt = durable
                    durable_result = True
                else:
                    receipt = receipt.model_copy(update={"outcome": "verified", "evidence": "expected_transition_observed"})
            except asyncio.CancelledError as exc:
                durable = self._settled_durable(owner, request)
                if durable is not None:
                    receipt, durable_result = durable, True
                    # A drained worker may have verified the effect despite
                    # cancellation. A separate cleanup failure still fences it.
                    if isinstance(exc.__cause__, ToolError) and exc.__cause__.code == "process_cleanup_incomplete":
                        record.uncertain = True
                elif isinstance(exc, CancelledBeforeDispatch):
                    receipt, durable_result = self._settle_rejection(
                        owner, request, receipt, "interaction_cancelled_before_dispatch", (time.monotonic() - started) * 1000,
                    )
                else:
                    receipt = receipt.model_copy(update={"outcome": "uncertain", "evidence": "cancelled_during_dispatch"})
                raise
            except NotDispatched as exc:
                receipt, durable_result = self._settle_rejection(owner, request, receipt, exc.code, (time.monotonic() - started) * 1000)
            except Exception as exc:
                durable = self._settled_durable(owner, request)
                if durable is not None:
                    receipt, durable_result = durable, True
                    # Receipt describes the effect, not proof of safe cleanup.
                    record.uncertain = True
                else:
                    evidence = "interaction_request_exists" if (
                        isinstance(exc, ToolError) and exc.code == "interaction_request_exists"
                    ) else "effect_not_verified"
                    receipt = receipt.model_copy(update={"outcome": "uncertain", "evidence": evidence})
            finally:
                receipt = await self._finish_dispatch(owner, record, source, receipt, durable_result, started)
            return receipt

    async def receipt_status(self, owner: str, ref: SurfaceRef, request_id: str) -> ActionReceipt:
        """Return a terminal live receipt, not a fresh postcondition or durable reconciliation."""
        self._authorize(owner, ref)
        return self._actions.receipt_status(owner, ref, request_id)

    async def shutdown(self) -> None:
        """Drain opens and close all owned bindings, including on shared-manager lifespans."""
        self._stopping = True
        async with self._shutdown_lock:
            await self._opening_idle.wait()
            failed = False
            for record in tuple(self._surfaces.values()):
                try:
                    await self.close(record.ref.owner, record.ref)
                except Exception:
                    failed = True
            if failed:
                raise ToolError("interaction_cleanup_failed", "One or more owned surface bindings could not be closed.")

    async def close(self, owner: str, ref: SurfaceRef) -> bool:
        self._authorize(owner, ref)
        record = self._surfaces.get(ref.surface_id)
        if record is None:
            return False
        if record.ref != ref:
            raise ToolError("interaction_stale_surface", "Surface identity changed.")
        async with record.lock:
            if record.closed:
                return False
            record.observation = None
            await self._discard(record)
            await record.driver.close(record.binding)
            record.closed = True
            self._surfaces.pop(ref.surface_id, None)
            return True

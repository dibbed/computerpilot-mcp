"""Native BrowserManager adapter; no outbound MCP calls."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

from core.errors import ToolError
from core.interaction.actions import ActionReceipt, ActionRequest, Expectation
from core.interaction.concurrency import CancelledBeforeDispatch
from core.interaction.engine import NotDispatched
from core.interaction.models import BrowserOpen, DriverObservation, Locator, OpenRequest, SurfaceTab, UINode
from core.interaction.vision import MAX_PIXELS, GroundCandidate, GroundingProvider, PixelBox, crop_redacted_png
from core.lifecycle import RUNTIME_LIFECYCLE
from core.recovery import OPERATION_RECOVERY
from tools.browser.interaction_dialog import confirm_click
from tools.browser.interaction_drag import DragBinding, prepare_drag
from tools.browser.interaction_transfer import Upload, download_path, download_verified, get_upload, stage_bytes, upload_bytes
from tools.browser.interaction_visual import VisualBinding, hit_test, validate_candidate, verify_pixels
from tools.browser.manager import MANAGER, BrowserManager
from tools.browser.semantics import ANCESTOR_IDS_JS, build_snapshot


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)


@dataclass(frozen=True, slots=True)
class BrowserBinding:
    session_id: str
    token: str
    origin: tuple[str, str, int]
    page: Any
    frames: dict[str, tuple[Any, str]] = field(default_factory=dict)
    uploads: dict[str, Upload] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BrowserPrepared:
    handle: Any
    generation: int
    scope: Any
    drag: DragBinding | None = None
    upload: Upload | None = None
    visual: VisualBinding | None = None


def _locator(page: Any, target: Locator) -> Any:
    if target.text is not None or target.enabled is not None or target.visible is not None:
        raise NotDispatched("interaction_locator_unsupported", "This live browser locator does not support observed text or state filters.")
    for ancestor in target.ancestors or ():
        page = page.get_by_test_id(ancestor)
    parts: list[Any] = []
    if target.identifier:
        parts.append(page.get_by_test_id(target.identifier))
    if target.role and target.role != "unknown":
        parts.append(page.get_by_role(target.role, name=target.name, exact=True))
    elif target.name:
        parts.append(page.get_by_text(target.name, exact=True))
    if target.label:
        parts.append(page.get_by_label(target.label, exact=True))
    if not parts:
        raise NotDispatched("interaction_locator_unsupported", "No usable exact browser locator.")
    result = parts[0]
    for part in parts[1:]:
        result = result.and_(part)
    return result


def _node_locator(node: UINode) -> Locator:
    return Locator(
        role=node.role, name=node.name or None, identifier=node.identifier or None, label=node.label or None,
        frame=node.frame or None, ancestors=node.ancestors,
    )


async def _ancestors_match(locator: Any, ancestors: tuple[str, ...] | None, timeout_ms: int) -> bool:
    if ancestors is None:
        return True
    actual = await locator.evaluate(ANCESTOR_IDS_JS, timeout=timeout_ms)
    return isinstance(actual, list) and tuple(actual) == ancestors


async def _matches_held_expected(page: Any, expected: Expectation, held: Any) -> bool:
    """Verify on the exact held input, not a locator that can migrate to a clone."""
    locator = _locator(page, expected.locator)
    # Both probes are read-only metadata on the same held handle. Overlap
    # their transport waits, but settle both before reading any value.
    # Preserve identity-error precedence and the native visibility semantics.
    probe: Any
    visible: bool | BaseException
    probe, visible = await asyncio.gather(
        locator.evaluate_all(
            "(elements, held) => [elements.length, elements.length === 1 && "
            "elements[0] === held && held.isConnected, (" + ANCESTOR_IDS_JS + ")(held)]", held,
        ),
        held.is_visible(),
        return_exceptions=True,
    )
    if isinstance(probe, BaseException):
        raise probe
    if not isinstance(probe, list) or len(probe) != 3 or type(probe[0]) is not int:
        raise NotDispatched("interaction_stale_target", "Expected control identity could not be established.")
    if probe[0] > 1:
        raise NotDispatched("interaction_ambiguous_expectation", "Expected state locator is ambiguous.")
    if probe[0] != 1 or probe[1] is not True:
        raise NotDispatched("interaction_stale_target", "Expected control no longer refers to the approved element.")
    if expected.locator.ancestors is not None and (
        not isinstance(probe[2], list) or tuple(probe[2]) != expected.locator.ancestors
    ):
        raise NotDispatched("interaction_stale_target", "Expected control ancestry changed.")
    if isinstance(visible, BaseException):
        raise visible
    if not visible:
        return False
    # ElementHandle read methods differ from Locator: get_attribute and
    # is_checked take no timeout keyword. The enclosing wait_for bounds this
    # whole probe; use the existing Playwright read semantics.
    kind = await held.get_attribute("type")
    if expected.property == "value":
        if kind == "password":
            raise NotDispatched("interaction_sensitive_value", "Password verification is not available.")
        actual = await held.input_value()
    elif expected.property == "checked":
        if kind not in {"checkbox", "radio"}:
            raise NotDispatched("interaction_expectation_unsupported", "Checked state requires a native checkbox or radio.")
        actual = "true" if await held.is_checked() else "false"
    else:
        raise NotDispatched("interaction_expectation_unsupported", "Unsupported held-control predicate.")
    if not await held.evaluate("(el) => el.isConnected"):
        raise NotDispatched("interaction_stale_target", "Expected control was detached during verification.")
    return bool(actual == expected.equals)


async def _matches_expected(page: Any, expected: Expectation, timeout_ms: int, held: Any = None) -> bool:
    if held is not None:
        return await asyncio.wait_for(_matches_held_expected(page, expected, held), timeout=timeout_ms / 1000)
    locator = _locator(page, expected.locator)
    count = await locator.count()
    if count > 1:
        raise NotDispatched("interaction_ambiguous_expectation", "Expected state locator is ambiguous.")
    if count == 0 or not await locator.is_visible():
        return False
    if not await _ancestors_match(locator, expected.locator.ancestors, timeout_ms):
        return False
    if expected.property == "value":
        if await locator.get_attribute("type", timeout=timeout_ms) == "password":
            raise NotDispatched("interaction_sensitive_value", "Password verification is not available.")
        actual = await locator.input_value(timeout=timeout_ms)
    elif expected.property == "text":
        actual = await locator.inner_text(timeout=timeout_ms)
    elif expected.property == "checked":
        if await locator.get_attribute("type", timeout=timeout_ms) not in {"checkbox", "radio"}:
            raise NotDispatched("interaction_expectation_unsupported", "Checked state requires a native checkbox or radio.")
        actual = "true" if await locator.is_checked(timeout=timeout_ms) else "false"
    elif expected.property == "focused":
        focused = await locator.evaluate("""(el) => {
          for (let node=el; node; node=node.getRootNode().host || null) {
            if (node.getRootNode().activeElement !== node) return false;
          }
          return true;
        }""", timeout=timeout_ms)
        actual = "true" if focused else "false"
    elif expected.property == "url":
        actual = page.url
    elif expected.property == "in_viewport":
        in_view = await asyncio.wait_for(locator.evaluate("""(el) => new Promise(resolve => {
          let observer;
          const timer = setTimeout(() => {observer.disconnect(); resolve(false);}, 250);
          observer = new IntersectionObserver(entries => {
            clearTimeout(timer);
            observer.disconnect();
            resolve(entries[0].isIntersecting && entries[0].intersectionRatio >= 0.5);
          }, {threshold:[0,0.5]});
          observer.observe(el);
        })""", timeout=timeout_ms), timeout=timeout_ms / 1000)
        actual = "true" if in_view else "false"
    else:
        raise NotDispatched("interaction_expectation_unsupported", "Unsupported browser state predicate.")
    return bool(actual == expected.equals)


def _raise_stale_if_playwright(exc: Exception) -> None:
    if type(exc).__module__.startswith("playwright."):
        raise NotDispatched("interaction_stale_target", "Browser element or page became stale before dispatch.") from None


class BrowserInteractionDriver:
    def __init__(self, manager: BrowserManager = MANAGER) -> None:
        self.manager = manager

    @staticmethod
    def _binding(binding: object) -> BrowserBinding:
        if not isinstance(binding, BrowserBinding):
            raise ToolError("interaction_invalid_binding", "Invalid browser surface binding.")
        return binding

    async def open(self, request: OpenRequest) -> BrowserBinding:
        if not isinstance(request, BrowserOpen):
            raise ToolError("interaction_invalid_surface", "Browser request required.")
        sid, token = "interaction-" + uuid.uuid4().hex, uuid.uuid4().hex
        opened = False
        try:
            await self.manager.open(
                sid,
                request.url,
                browser_name="chromium",
                headless=request.headless,
                timeout_ms=20000,
                wait_until="domcontentloaded",
                scope_token=token,
            )
            opened = True
            async with self.manager.session(sid, scope_token=token):
                page = self.manager.page(sid)
                origin = _origin(request.url)
                if _origin(page.url) != origin:
                    raise ToolError("interaction_origin_changed", "Initial navigation left the requested origin.")
                return BrowserBinding(sid, token, origin, page)
        except BaseException:
            if opened:
                await self.manager.close(sid, scope_token=token)
            raise

    @staticmethod
    async def _frame_segment(parent: Any, frame: Any, origin: tuple[str, str, int]) -> str | None:
        if frame.is_detached() or _origin(frame.url) != origin:
            return None
        handle = await frame.frame_element()
        try:
            if not await handle.is_visible() or not await handle.evaluate(
                "(el) => el.getRootNode() === document && !el.closest('[hidden],[aria-hidden=true],[inert],[contenteditable=true]')"
            ):
                return None
            key = await handle.get_attribute("data-testid")
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", key):
                return None
            if await parent.get_by_test_id(key).count() != 1:
                raise ToolError("interaction_ambiguous_frame", "Named frame identifier is not unique.")
            return key
        finally:
            await handle.dispose()

    async def _frame_chain(self, page: Any, frame: Any, origin: tuple[str, str, int]) -> dict[str, tuple[Any, str]]:
        # Check outermost first: never inspect content of a hidden or foreign
        # ancestor. A path is scoped to its exact chain, not globally unique.
        ancestors: list[Any] = []
        current = frame
        while current is not page.main_frame:
            if current is None or len(ancestors) == 4:
                return {}
            ancestors.append(current)
            current = current.parent_frame
        result: dict[str, tuple[Any, str]] = {}
        parent = page.main_frame
        segments: list[str] = []
        for child in reversed(ancestors):
            url = child.url
            segment = await self._frame_segment(parent, child, origin)
            if segment is None or child.url != url or child.parent_frame is not parent:
                return {}
            segments.append(segment)
            result["/".join(segments)] = (child, url)
            parent = child
        return result

    async def _scope(self, value: BrowserBinding, page: Any, key: str | None) -> Any:
        if not key:
            return page
        anchor = value.frames.get(key)
        if anchor is None:
            raise NotDispatched("interaction_frame_scope", "Frame is not in the current scoped observation.")
        frame, _ = anchor
        try:
            chain = await self._frame_chain(page, frame, value.origin)
        except ToolError as exc:
            raise NotDispatched(exc.code, "Observed browser frame scope is no longer unique.") from None
        if not chain or next(reversed(chain)) != key or any(value.frames.get(path) != item for path, item in chain.items()):
            raise NotDispatched("interaction_stale_target", "Observed browser frame or ancestor changed.")
        return frame

    @staticmethod
    def _origin_text(origin: tuple[str, str, int]) -> str:
        scheme, host, port = origin
        host = f"[{host}]" if ":" in host else host
        return f"{scheme}://{host}" + (f":{port}" if port != (443 if scheme == "https" else 80) else "")

    async def _snapshot(self, value: BrowserBinding, scope: Any, max_nodes: int, max_chars: int) -> dict[str, Any]:
        snapshot = await build_snapshot(
            scope, generation=self.manager.semantic_generation(value.session_id), page_id=value.session_id,
            max_nodes=max_nodes, max_text_chars=max_chars, mask_editable=True, allowed_origin=self._origin_text(value.origin),
        )
        self._page(value)
        source = snapshot.get("source_origin")
        if not isinstance(source, str) or _origin(source) != value.origin or _origin(snapshot["url"]) != value.origin:
            raise ToolError("interaction_origin_changed", "Observation left the allowed origin.")
        return snapshot

    async def check_expected(self, binding: object, expected: Expectation) -> bool:
        value = self._binding(binding)
        async with self.manager.session(value.session_id, scope_token=value.token):
            page = self._page(value)
            scope = await self._scope(value, page, expected.locator.frame)
            matched = await _matches_expected(scope, expected, 1000)
            self._page(value)
            return matched

    async def profile_identity(self, binding: object) -> str:
        value = self._binding(binding)
        async with self.manager.session(value.session_id, scope_token=value.token):
            page = self._page(value)
            browser = page.context.browser
            version = browser.version if browser is not None else None
            if not isinstance(version, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,4}", version):
                raise ToolError("interaction_profile_unavailable", "Browser version is unavailable.")
            return hashlib.sha256(("browser-origin-version-v2\0" + self._origin_text(value.origin) + "\0" + version).encode()).hexdigest()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        value = self._binding(binding)
        async with self.manager.session(value.session_id, scope_token=value.token):
            page = self._page(value)
            value.frames.clear()
            root_url = page.url
            root = await self._snapshot(value, page, max_nodes, 64000)
            nodes = [self._node(item) for item in root["nodes"]]
            remaining_chars = 64000 - root["text_chars"]
            truncated = bool(root["truncated"])
            # Explicitly named visible same-origin ancestor chains only.
            # Unnamed, foreign, hidden and deeper-than-four frames are excluded.
            frames = page.frames
            if len(frames) > 65:
                truncated = True
            for frame in frames[:65]:
                if truncated:
                    break
                chain = await self._frame_chain(page, frame, value.origin)
                if not chain:
                    continue
                key = next(reversed(chain))
                if any(value.frames.get(path) != item for path, item in chain.items() if path != key):
                    raise ToolError("interaction_stale_target", "Browser frame ancestor changed or is not observed.")
                if len(value.frames) >= 16 or len(nodes) >= max_nodes or remaining_chars <= 0:
                    truncated = True
                    break
                scoped = await self._snapshot(value, frame, max_nodes - len(nodes), remaining_chars)
                if await self._frame_chain(page, frame, value.origin) != chain:
                    raise ToolError("interaction_stale_target", "Browser frame changed during observation.")
                value.frames[key] = chain[key]
                for item in scoped["nodes"]:
                    nodes.append(self._node({**item, "ref": f"n{len(nodes)+1}", "frame": key}))
                remaining_chars -= scoped["text_chars"]
                truncated = bool(scoped["truncated"])
            if page.url != root_url:
                raise ToolError("interaction_stale_surface", "Browser page changed during observation.")
            return DriverObservation(nodes=tuple(nodes), truncated=truncated)

    @staticmethod
    def _node(item: dict[str, Any]) -> UINode:
        return UINode(
            ref=item["ref"],
            role=item.get("role") or "unknown",
            name=item.get("name") or "",
            identifier=item.get("test_id") or "",
            label=item.get("label") or "",
            text="" if item.get("sensitive") else item.get("text") or "",
            enabled=not item.get("disabled", False),
            sensitive=bool(item.get("sensitive")),
            checked=item.get("checked") if item.get("role") in {"checkbox", "radio"} else None,
            expanded=item.get("expanded"),
            selected=item.get("selected") if item.get("role") in {"option", "tab"} else None,
            provenance="dom",
            ancestors=tuple(item.get("ancestors") or ()),
            frame=item.get("frame") or "",
        )

    def _page(self, value: BrowserBinding) -> Any:
        page = self.manager.page(value.session_id)
        if page is not value.page or _origin(page.url) != value.origin:
            raise NotDispatched("interaction_stale_surface", "The browser page or origin changed.")
        return page

    async def _live_locator(self, value: BrowserBinding, scope: Any, node: UINode) -> Any:
        async def matches_identity(candidate: Any) -> bool | None:
            # Keep cancellation in this task even if the read completes concurrently on Python 3.11.
            async with asyncio.timeout(1):
                return await self._exact_identity_probe(candidate, node)

        locator = _locator(scope, _node_locator(node))
        if await matches_identity(locator):
            return locator
        # The redacted DOM name deliberately omits editable descendant text.
        # Native accessible names (e.g. a select inside a wrapping label)
        # may include its chosen value. A unique structural ID is usable
        # only if a fresh, complete normalized observation still matches.
        if node.identifier:
            structural = _locator(scope, Locator(identifier=node.identifier, role=node.role, ancestors=node.ancestors))
            if await matches_identity(structural):
                fresh = await self._snapshot(value, scope, 5000, 64000)
                matches = [
                    self._node({**item, "ref": node.ref, "frame": node.frame})
                    for item in fresh["nodes"] if item.get("test_id") == node.identifier
                    and tuple(item.get("ancestors") or ()) == node.ancestors
                ]
                if not fresh["truncated"] and matches == [node]:
                    return structural
        raise NotDispatched("interaction_target_changed", "Live browser target is not unique or its observed identity changed.")

    async def stage_upload(self, binding: object, name: str, content: bytes) -> str:
        value = self._binding(binding)
        async with self.manager.session(value.session_id, scope_token=value.token):
            self._page(value)
            return stage_bytes(value.uploads, name, content)

    async def prepare(self, binding: object, node: UINode) -> BrowserPrepared | None:
        file_candidate = node.role == "unknown" and bool(node.identifier)
        if node.role not in {"button", "link", "textbox", "combobox", "checkbox", "radio"} and not file_candidate:
            return None
        value = self._binding(binding)
        async with self.manager.session(value.session_id, scope_token=value.token):
            page = self._page(value)
            scope = await self._scope(value, page, node.frame)
            locator = await self._live_locator(value, scope, node)
            handle = await locator.element_handle(timeout=5000)
            if handle is None:
                raise NotDispatched("interaction_target_changed", "Live browser element disappeared.")
            if file_candidate and not await handle.evaluate(
                "(el) => el instanceof HTMLCanvasElement || (el instanceof HTMLInputElement && el.type === 'file')",
            ):
                await handle.dispose()
                return None
            actual = await handle.evaluate(ANCESTOR_IDS_JS)
            if not isinstance(actual, list) or tuple(actual) != node.ancestors:
                await handle.dispose()
                raise NotDispatched("interaction_target_changed", "Live browser ancestry changed.")
            return BrowserPrepared(handle, self.manager.semantic_generation(value.session_id), scope)

    async def bind_drag(self, binding: object, prepared: object, node: UINode, destination: UINode) -> BrowserPrepared:
        if not isinstance(prepared, BrowserPrepared):
            raise NotDispatched("interaction_invalid_target", "Invalid prepared browser drag source.")
        value = self._binding(binding)
        async with self.manager.session(value.session_id, scope_token=value.token):
            page = await self._revalidate(value, prepared, node)
            fresh = await self._snapshot(value, page, 5000, 64000)
            matches = [
                self._node({**item, "ref": destination.ref}) for item in fresh["nodes"]
                if item.get("test_id") == destination.identifier
            ]
            if fresh["truncated"] or matches != [destination]:
                raise NotDispatched("interaction_drag_target_changed", "The observed destination changed.")
            drag = await prepare_drag(page, prepared.handle, destination.identifier, destination.ancestors)
            try:
                if prepared.drag is not None:
                    await prepared.drag.destination.dispose()
            except BaseException:
                await drag.destination.dispose()
                raise
            return replace(prepared, drag=drag)

    async def stage_visual(
        self, binding: object, prepared: object, node: UINode, crop: PixelBox, label: str,
        provider: GroundingProvider, timeout_sec: float,
    ) -> tuple[BrowserPrepared, str, GroundCandidate]:
        value = self._binding(binding)
        if (
            value.origin[1] != "127.0.0.1" or not isinstance(prepared, BrowserPrepared)
            or node.role != "unknown" or not node.identifier or node.frame or node.sensitive
        ):
            raise NotDispatched("interaction_visual_scope", "Visual pilot is restricted to an exact local fixture canvas.")
        deadline = time.monotonic() + timeout_sec
        async with self.manager.session(value.session_id, scope_token=value.token):
            page = await self._revalidate(value, prepared, node)
            if len(page.frames) != 1 or not await prepared.handle.evaluate("(el) => el instanceof HTMLCanvasElement"):
                raise NotDispatched("interaction_visual_scope", "Only a root canvas without child frames is supported.")
            url = page.url
            png = await self._capture(value, crop)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ToolError("interaction_vision_timeout", "Capture consumed the grounding deadline.")
            candidates, truncated = await provider.ground(png, crop, label, timeout_sec=remaining)
            if time.monotonic() >= deadline or truncated or len(candidates) != 1:
                raise NotDispatched("interaction_visual_ambiguous", "Exactly one fresh visual candidate is required.")
            candidate = candidates[0]
            validate_candidate(crop, candidate, label)
            await self._revalidate(value, prepared, node)
            await hit_test(prepared.handle, crop, candidate)
            digest = hashlib.sha256(png).hexdigest()
            proof = VisualBinding(
                ticket=hashlib.sha256((uuid.uuid4().hex+digest+candidate.model_dump_json()).encode()).hexdigest(),
                crop=crop, candidate=candidate, png_sha256=digest, provider=provider.name,
                provider_revision=provider.revision, url=url, expires=time.monotonic()+60,
            )
            verify_pixels(proof, await self._capture(value, crop), page.url)
            return replace(prepared, visual=proof), proof.ticket, candidate

    async def discard(self, prepared: object) -> None:
        if isinstance(prepared, BrowserPrepared):
            try:
                if prepared.drag is not None:
                    await prepared.drag.destination.dispose()
            finally:
                await prepared.handle.dispose()

    @staticmethod
    async def _exact_identity_probe(locator: Any, node: UINode, held: Any = None) -> bool | None:
        """One read of uniqueness, ancestry and, after preparation, held DOM identity.

        None means the normalized accessible-name route did not match; the
        existing complete-snapshot structural fallback must still prove identity.
        False is a distinct, exact but replaced element and must not fall back.
        """
        probe = await locator.evaluate_all(
            "(elements, held) => { if (elements.length !== 1) return null; "
            "const el = elements[0]; return [(" + ANCESTOR_IDS_JS
            + ")(el), (held === null || el === held) && el.isConnected]; }", held,
        )
        if (
            isinstance(probe, list) and len(probe) == 2 and isinstance(probe[0], list)
            and tuple(probe[0]) == node.ancestors
        ):
            return probe[1] is True
        return None

    async def _structural_identity(self, value: BrowserBinding, scope: Any, prepared: BrowserPrepared, node: UINode) -> bool:
        # Keep the existing strict locator/snapshot fallback for accessible
        # names that contain redacted editable descendants.
        locator = await self._live_locator(value, scope, node)
        current = await locator.element_handle(timeout=1000)
        if current is None:
            raise NotDispatched("interaction_stale_target", "Browser element disappeared.")
        try:
            same = await prepared.handle.evaluate("(el, candidate) => el === candidate && el.isConnected", current)
        finally:
            await current.dispose()
        actual = await prepared.handle.evaluate(ANCESTOR_IDS_JS)
        return bool(same and isinstance(actual, list) and tuple(actual) == node.ancestors)

    async def _revalidate(self, value: BrowserBinding, prepared: BrowserPrepared, node: UINode) -> Any:
        page = self._page(value)
        if self.manager.semantic_generation(value.session_id) != prepared.generation:
            raise NotDispatched("interaction_stale_target", "Browser generation changed.")
        try:
            scope = await self._scope(value, page, node.frame)
            if scope is not prepared.scope:
                raise NotDispatched("interaction_stale_target", "Prepared frame identity changed.")
            same = await self._exact_identity_probe(_locator(scope, _node_locator(node)), node, prepared.handle)
            if same is None:
                same = await self._structural_identity(value, scope, prepared, node)
            if not same:
                raise NotDispatched("interaction_stale_target", "Browser element or structural ancestry changed.")
            # Settle both native reads before the final password check, preserving error order.
            states = await asyncio.gather(prepared.handle.is_visible(), prepared.handle.is_enabled(), return_exceptions=True)
            for state in states:
                if isinstance(state, BaseException):
                    raise state
                if not state:
                    raise NotDispatched("interaction_stale_target", "Browser element identity or actionability changed.")
            if await prepared.handle.get_attribute("type") == "password":
                raise NotDispatched("interaction_sensitive_target", "Password controls require separate authorization.")
        except Exception as exc:
            _raise_stale_if_playwright(exc)
            raise
        return page

    @staticmethod
    async def _check_capability(
        prepared: BrowserPrepared, node: UINode, request: ActionRequest, origin: tuple[str, str, int],
    ) -> None:
        roles = {
            "click": {"button", "link"},
            "confirm_accept": {"button"}, "confirm_dismiss": {"button"}, "drag": {"button"}, "upload": {"unknown"}, "download": {"link"},
            "visual_click": {"unknown"},
            "double_click": {"button", "link"},
            "right_click": {"button", "link"},
            "hover": {"button", "link"},
            "fill": {"textbox"},
            "type": {"textbox"},
            "clear": {"textbox"},
            "press": {"textbox", "button", "link", "combobox", "checkbox", "radio"},
            "scroll": {"button", "link", "textbox", "combobox", "checkbox", "radio"},
            "select": {"combobox"},
            "toggle": {"checkbox", "radio"},
            "focus": {"button", "link", "textbox", "combobox", "checkbox", "radio"},
        }
        if node.role not in roles.get(request.verb, set()):
            raise NotDispatched("interaction_unsupported", "The semantic verb is unsupported for this control.")
        if request.verb in {"confirm_accept", "confirm_dismiss"} and node.frame:
            raise NotDispatched("interaction_dialog_scope", "Confirmation requires a root-page trigger.")
        if request.verb in {"fill", "type", "clear"} and not await prepared.handle.is_editable():
            raise NotDispatched("interaction_unsupported", "Native browser control is not editable.")
        if node.role == "link" and request.verb in {"click", "double_click", "press", "download"}:
            href = await prepared.handle.evaluate("(el) => el instanceof HTMLAnchorElement ? el.href : null")
            if not isinstance(href, str) or _origin(href) != origin:
                raise NotDispatched("interaction_origin_forbidden", "Link target leaves the allowed browser origin.")
        if request.expected.property == "url":
            try:
                valid = BrowserOpen(url=request.expected.equals)
                same_origin = _origin(valid.url) == origin
            except ValueError:
                same_origin = False
            if not same_origin:
                raise NotDispatched("interaction_origin_forbidden", "Expected navigation must remain on the allowed origin.")
        if request.verb == "toggle":
            kind = await prepared.handle.get_attribute("type")
            if kind not in {"checkbox", "radio"} or (kind == "radio" and request.value != "true"):
                raise NotDispatched("interaction_unsupported", "Only native checkbox and radio state changes are supported.")
        if request.verb == "upload" and not await prepared.handle.evaluate(
            "(el) => el instanceof HTMLInputElement && el.type === 'file' && !el.multiple && isSecureContext && !!crypto.subtle",
        ):
            raise NotDispatched("interaction_upload_unsupported", "Upload requires a single native file input in a secure context.")
        if request.verb == "select" and not await prepared.handle.evaluate("(el) => el instanceof HTMLSelectElement"):
            raise NotDispatched("interaction_unsupported", "Selection requires a native select element.")

    @staticmethod
    async def _perform(prepared: BrowserPrepared, request: ActionRequest, timeout_ms: int) -> None:
        handle = prepared.handle
        match request.verb:
            case "click":
                await handle.click(timeout=timeout_ms)
            case "confirm_accept" | "confirm_dismiss":
                assert request.value is not None
                await confirm_click(handle, request.value, accept=request.verb == "confirm_accept", timeout_ms=timeout_ms)
            case "drag":
                assert prepared.drag is not None
                await prepared.drag.perform(timeout_ms)
            case "upload":
                assert prepared.upload is not None
                await upload_bytes(handle, prepared.upload, timeout_ms)
            case "double_click":
                await handle.dblclick(timeout=timeout_ms)
            case "right_click":
                await handle.click(button="right", timeout=timeout_ms)
            case "fill" | "clear":
                await handle.fill(request.value if request.verb == "fill" else "", timeout=timeout_ms)
            case "type":
                await handle.type(request.value, timeout=timeout_ms)
            case "press":
                await handle.press(request.value, timeout=timeout_ms)
            case "scroll":
                await handle.scroll_into_view_if_needed(timeout=timeout_ms)
            case "select":
                await handle.select_option(value=request.value, timeout=timeout_ms)
            case "toggle":
                await handle.set_checked(request.value == "true", timeout=timeout_ms)
            case "hover":
                await handle.hover(timeout=timeout_ms)
            case "focus":
                await asyncio.wait_for(handle.focus(), timeout=timeout_ms / 1000)
            case _:
                raise RuntimeError("Unsupported verb after capability validation")

    async def _check_precondition(
        self, value: BrowserBinding, page: Any, request: ActionRequest, deadline: float, held: Any = None,
    ) -> None:
        if request.expected.property not in {"text", "value", "checked", "focused", "url", "in_viewport"}:
            raise NotDispatched("interaction_expectation_unsupported", "Unsupported browser state predicate.")
        try:
            scope = await self._scope(value, page, request.expected.locator.frame)
            matched = await _matches_expected(scope, request.expected, max(1, int((deadline-time.monotonic())*1000)), held)
        except TimeoutError:
            # This function is called exclusively before the durable dispatch
            # checkpoint. The same timeout in postcondition verification is
            # still uncertain and must never authorize a replay.
            raise NotDispatched("interaction_precondition_failed", "Browser precondition read exceeded its deadline.") from None
        if matched:
            raise NotDispatched("interaction_expectation_already_true", "Expected state is already true.")

    async def _verify_transition(
        self, value: BrowserBinding, page: Any, request: ActionRequest, deadline: float, held: Any = None,
    ) -> None:
        consecutive = 0
        quick_misses = 3
        while time.monotonic() < deadline:
            self._page(value)
            scope = await self._scope(value, page, request.expected.locator.frame)
            matched = await _matches_expected(scope, request.expected, max(1, int((deadline-time.monotonic())*1000)), held)
            consecutive = consecutive + 1 if matched else 0
            if consecutive >= 2:
                return
            # A bounded fast start avoids a full polling interval after an
            # asynchronous effect is first observed as absent. Keep the
            # existing 50ms separation of the two successful observations.
            if not matched and quick_misses:
                quick_misses -= 1
                await asyncio.sleep(.01)
            else:
                await asyncio.sleep(.05)
        raise TimeoutError("Expected browser transition was not observed.")

    async def dispatch(self, binding: object, prepared: object, node: UINode, request: ActionRequest, receipt: ActionReceipt) -> None:
        if not isinstance(prepared, BrowserPrepared):
            raise NotDispatched("interaction_invalid_target", "Invalid prepared browser target.")
        if not OPERATION_RECOVERY.enabled:
            raise NotDispatched("interaction_recovery_required", "Enable the existing recovery journal before mutation.")
        value = self._binding(binding)
        deadline = time.monotonic() + request.timeout_sec
        # Distinct output predicates (submit status, navigation, etc.) must
        # remain distinct. Only bind same-control editable/selection state.
        held = prepared.handle if (
            request.verb in {"fill", "type", "clear", "select", "toggle"}
            and request.expected.property in {"value", "checked"}
            and (request.expected.locator.frame or "") == (node.frame or "")
            and request.expected.locator.matches(node)
        ) else None
        async with self.manager.session(value.session_id, scope_token=value.token):
            try:
                page = await self._revalidate(value, prepared, node)
                await self._check_capability(prepared, node, request, value.origin)
                if request.verb in {"confirm_accept", "confirm_dismiss"} and len(page.frames) != 1:
                    raise NotDispatched("interaction_dialog_scope", "Confirmation requires a page without child frames.")
                if request.verb == "drag":
                    if prepared.drag is None or prepared.drag.identifier != request.value:
                        raise NotDispatched("interaction_drag_scope", "The exact approved drag destination was not prepared.")
                    await prepared.drag.points()
                if request.verb == "visual_click":
                    await self._check_visual(value, page, prepared, request)
                destination = None
                download_url = None
                if request.verb == "upload":
                    assert request.value is not None
                    prepared = replace(prepared, upload=get_upload(value.uploads, request.value))
                if request.verb == "download":
                    if not request.expected.locator.matches(node):
                        raise NotDispatched("interaction_download_scope", "Digest predicate must bind the exact download link.")
                    download_url = await prepared.handle.evaluate("""(el) =>
                        el.getRootNode() === document && el instanceof HTMLAnchorElement &&
                        el.hasAttribute('download') && !el.target ? el.href : null
                    """)
                    if not isinstance(download_url, str) or _origin(download_url) != value.origin:
                        raise NotDispatched("interaction_download_scope", "An exact same-origin native download link is required.")
                    destination = download_path(receipt.surface.owner, receipt.request_id)
                    if destination.exists() or destination.is_symlink():
                        raise NotDispatched("interaction_download_exists", "Download artifact already exists.")
                else:
                    await self._check_precondition(value, page, request, deadline, held)
                await self._revalidate(value, prepared, node)
                if time.monotonic() >= deadline:
                    raise NotDispatched("interaction_deadline", "Action deadline expired before dispatch.")
            except asyncio.CancelledError:
                raise CancelledBeforeDispatch from None
            except Exception as exc:
                _raise_stale_if_playwright(exc)
                raise
            with RUNTIME_LIFECYCLE.mutation("interaction_browser_action"):
                started = time.monotonic()
                operation = OPERATION_RECOVERY.begin(
                    "interaction_browser_action", interaction_request=(receipt.surface.owner, receipt.request_id),
                    interaction_payload=request.model_dump_json().encode("utf-8"),
                )
                if operation is None:
                    raise NotDispatched("interaction_recovery_required", "Could not record browser dispatch intent.")
                OPERATION_RECOVERY.checkpoint_interaction_browser(operation)
                try:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Deadline expired after durable dispatch intent.")
                    if destination is not None:
                        assert request.value is not None and download_url is not None
                        if await prepared.handle.evaluate("(el) => el.href") != download_url:
                            raise RuntimeError("Prepared download link changed.")
                        size = await download_verified(
                            prepared.handle, destination, request.value, download_url, max(1, int((deadline-time.monotonic())*1000)),
                        )
                        self._page(value)
                        self.manager.record_download_bytes(size)
                        self.manager.invalidate_semantics(value.session_id)
                    else:
                        if request.verb == "upload":
                            assert request.value is not None
                            value.uploads.pop(request.value, None)
                        if request.verb == "visual_click":
                            point = await self._check_visual(value, page, prepared, request)
                            await prepared.handle.click(
                                position={"x": point[0], "y": point[1]}, timeout=max(1, int((deadline-time.monotonic())*1000)),
                            )
                        else:
                            await self._perform(prepared, request, max(1, int((deadline - time.monotonic()) * 1000)))
                        self.manager.invalidate_semantics(value.session_id)
                        await self._verify_transition(value, page, request, deadline, held)
                    OPERATION_RECOVERY.finish(
                        operation, known_result="verified", interaction_elapsed_ms=(time.monotonic() - started) * 1000,
                    )
                except BaseException as exc:
                    if isinstance(exc, asyncio.CancelledError):
                        OPERATION_RECOVERY.mark_uncertain(operation, "interaction_cancelled_after_dispatch")
                        raise
                    OPERATION_RECOVERY.mark_uncertain(operation, "interaction_browser_effect_unverified")
                    # Once the durable intent is written, do not claim a later failure was pre-dispatch.
                    raise ToolError("interaction_effect_uncertain", "Browser effect could not be verified.") from None

    async def _check_visual(
        self, value: BrowserBinding, page: Any, prepared: BrowserPrepared, request: ActionRequest,
    ) -> tuple[float, float]:
        proof = prepared.visual
        if proof is None or proof.ticket != request.value or value.origin[1] != "127.0.0.1" or len(page.frames) != 1:
            raise NotDispatched("interaction_visual_scope", "Exact local staged visual proof is required.")
        verify_pixels(proof, await self._capture(value, proof.crop), page.url)
        return await hit_test(prepared.handle, proof.crop, proof.candidate)

    async def capture_vision(self, binding: object, crop: PixelBox) -> bytes:
        value = self._binding(binding)
        async with self.manager.session(value.session_id, scope_token=value.token):
            return await self._capture(value, crop)

    async def _capture(self, value: BrowserBinding, crop: PixelBox) -> bytes:
        page = self._page(value)
        url = page.url
        size = await page.evaluate("() => [window.innerWidth, window.innerHeight]")
        width, height = size
        if width * height > MAX_PIXELS or crop.x + crop.width > width or crop.y + crop.height > height:
            raise ToolError("interaction_vision_geometry", "Authorized crop is outside a bounded viewport.")
        # Mask all frame contents and editable controls at screenshot time.
        # Arbitrary page text is not a general secret detector; this
        # local-only operation requires a trusted explicitly chosen crop.
        mask = page.locator(
            "input,textarea,select,iframe,[contenteditable],[role=textbox],[role=combobox],[aria-hidden=true],[inert]"
        )
        png = await page.screenshot(scale="css", mask=[mask], mask_color="#000000", caret="hide", timeout=5000)
        self._page(value)
        if page.url != url or await page.evaluate("() => [window.innerWidth, window.innerHeight]") != size:
            raise ToolError("interaction_stale_snapshot", "Viewport changed during capture.")
        return crop_redacted_png(png, crop)

    @staticmethod
    def _allowed_page(value: BrowserBinding, page: Any) -> bool:
        try:
            return _origin(page.url) == value.origin
        except ValueError:
            return False

    async def list_tabs(self, binding: object) -> tuple[SurfaceTab, ...]:
        value = self._binding(binding)
        items = await self.manager.list_owned_tabs(
            value.session_id, value.token, value.page, lambda page: self._allowed_page(value, page)
        )
        return tuple(SurfaceTab(page_id=page_id, active=active) for page_id, active in items)

    async def activate_tab(self, binding: object, page_id: str) -> BrowserBinding:
        value = self._binding(binding)
        page = await self.manager.select_owned_tab(
            value.session_id, value.token, value.page, lambda candidate: self._allowed_page(value, candidate), page_id
        )
        return replace(value, page=page, frames={})

    async def close(self, binding: object) -> None:
        value = self._binding(binding)
        await self.manager.close(value.session_id, scope_token=value.token)

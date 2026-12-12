"""Semantic Windows UI Automation with bounded locator-based traversal."""

from __future__ import annotations

import logging
import os
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any, Protocol, TypeVar, cast

import psutil

from core.errors import NativeUIAFailure, ToolError
from core.interaction.engine import NotDispatched
from core.recovery import OPERATION_RECOVERY, native_uia_mutation
from core.recovery_models import NativeUIATarget
from tools.desktop.admission import desktop_input_admission
from tools.desktop.interaction_deadline import action_deadline, remaining_budget


class UIABackend(Protocol):
    def windows(self) -> list[Any]: ...
    def children(self, element: Any) -> list[Any]: ...
    def properties(self, element: Any) -> dict[str, Any]: ...
    def runtime_id(self, element: Any) -> list[int]: ...
    def invoke(self, element: Any) -> None: ...
    def set_value(self, element: Any, value: str) -> None: ...
    def select(self, element: Any) -> None: ...


@dataclass(frozen=True, slots=True)
class WindowLocator:
    title: str | None = None
    title_contains: str | None = None
    pid: int | None = None
    handle: int | None = None
    modal_parent_handle: int | None = None


@dataclass(frozen=True, slots=True)
class ElementLocator:
    name: str | None = None
    name_contains: str | None = None
    automation_id: str | None = None
    control_type: str | None = None
    class_name: str | None = None
    ancestors: tuple[str, ...] | None = None


class NativeUIABackend:
    """Lazy adapter around uiautomation so non-Windows startup stays portable."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise ToolError("windows_only", "Semantic UI Automation requires Windows.")
        try:
            import uiautomation as automation
        except ImportError as exc:
            raise ToolError("uiautomation_not_installed", "Install uiautomation to use semantic desktop tools.") from exc
        self._automation = automation

    def windows(self) -> list[Any]:
        return list(self._automation.GetRootControl().GetChildren())

    def window_from_handle(self, handle: int, pid: int) -> Any:
        """Resolve exactly one top-level HWND without global UIA enumeration."""
        import win32gui
        import win32process

        def valid() -> bool:
            return (
                bool(win32gui.IsWindow(handle)) and win32gui.GetAncestor(handle, 2) == handle
                and win32process.GetWindowThreadProcessId(handle)[1] == pid
            )

        try:
            if not valid():
                raise ToolError("uia_window_not_found", "Bound window identity changed.")
            root = self._automation.ControlFromHandle(handle)
            if root is None or not valid():
                raise ToolError("uia_window_not_found", "Bound window identity changed.")
            return root
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError("uia_window_not_found", "Bound window is unavailable.") from exc

    def children(self, element: Any) -> list[Any]:
        return list(element.GetChildren())

    def properties(self, element: Any) -> dict[str, Any]:
        rect = element.BoundingRectangle
        return {
            "name": str(element.Name or ""),
            "automation_id": str(element.AutomationId or ""),
            "control_type": str(element.ControlTypeName or ""),
            "class_name": str(element.ClassName or ""),
            "pid": int(element.ProcessId or 0),
            "handle": int(element.NativeWindowHandle or 0),
            "enabled": bool(element.IsEnabled),
            "rect": {
                "left": int(rect.left),
                "top": int(rect.top),
                "right": int(rect.right),
                "bottom": int(rect.bottom),
            },
        }

    def semantic_observation_properties(self, element: Any) -> dict[str, Any]:
        """N04 qualification only: omit four unused property reads per child.

        Native identity, full capture geometry and mutation preparation never
        use this compact projection. These are property accesses, not measured
        COM RPC counts; provider implementation may batch or cache internally.
        """
        return {
            "name": str(element.Name or ""),
            "automation_id": str(element.AutomationId or ""),
            "control_type": str(element.ControlTypeName or ""),
            "enabled": bool(element.IsEnabled),
        }

    def cached_observation_reader(self) -> Callable[[Any], dict[str, Any]]:
        # The installed uiautomation implementation exposes its COM client
        # and Control.Element. Keep this experiment in the existing one-shot
        # apartment; never cache a COM element across operations or threads.
        from uiautomation import uiautomation as auto

        return _cached_semantic_reader(auto)

    def invoke(self, element: Any) -> None:
        try:
            element.GetInvokePattern().Invoke()
        except Exception as exc:
            raise ToolError("uia_pattern_unsupported", "Element does not support the Invoke pattern.") from exc

    def runtime_id(self, element: Any) -> list[int]:
        try:
            return list(element.GetRuntimeId())
        except Exception as exc:
            raise ToolError("uia_identity_unavailable", "Could not read the UIA element identity.") from exc

    def set_value(self, element: Any, value: str) -> None:
        try:
            element.GetValuePattern().SetValue(value)
        except Exception as exc:
            raise ToolError("uia_pattern_unsupported", "Element does not support the Value pattern.") from exc

    def select(self, element: Any) -> None:
        try:
            element.GetSelectionItemPattern().Select()
        except Exception as exc:
            raise ToolError("uia_pattern_unsupported", "Element does not support the SelectionItem pattern.") from exc


def _cached_semantic_reader(automation: Any) -> Callable[[Any], dict[str, Any]]:
    client = automation._AutomationClient.instance().IUIAutomation
    request = client.CreateCacheRequest()
    request.TreeScope = 1  # TreeScope_Element only, never unbounded subtree cache.
    request.TreeFilter = client.RawViewCondition
    request.AutomationElementMode = 0  # Cache-only result; no actionable COM identity.
    properties = automation.PropertyId
    for property_id in (
        properties.NameProperty, properties.AutomationIdProperty, properties.ControlTypeProperty,
        properties.IsEnabledProperty, properties.IsPasswordProperty, properties.IsOffscreenProperty,
    ):
        request.AddProperty(property_id)

    def read(element: Any) -> dict[str, Any]:
        cached = element.Element.BuildUpdatedCache(request)
        if not cached:
            raise ToolError("interaction_uia_cache_unavailable", "Native property cache could not be established.")
        password = bool(cached.CachedIsPassword)
        return {
            "name": "" if password else str(cached.CachedName or ""),
            "automation_id": str(cached.CachedAutomationId or ""),
            "control_type": automation.ControlTypeNames[cached.CachedControlType],
            "enabled": bool(cached.CachedIsEnabled),
            "_cached_password": password,
            "_cached_offscreen": bool(cached.CachedIsOffscreen),
        }

    return read


_UIA_RESULT = TypeVar("_UIA_RESULT")


def _uia_thread(fn: Callable[..., _UIA_RESULT]) -> Callable[..., _UIA_RESULT]:
    """Initialize UIA COM in the worker thread that actually uses the controls."""

    @wraps(fn)
    def wrapped(self: UIAutomationService, *args: Any, **kwargs: Any) -> _UIA_RESULT:
        backend = self.backend
        if not isinstance(backend, NativeUIABackend):
            return fn(self, *args, **kwargs)
        # UI Automation controls are apartment-bound. Sync MCP tools can run
        # on different threads, so initialization at import time is insufficient.
        backend._automation.InitializeUIAutomationInCurrentThread()
        try:
            return fn(self, *args, **kwargs)
        finally:
            backend._automation.UninitializeUIAutomationInCurrentThread()

    return cast(Callable[..., _UIA_RESULT], wrapped)


def _transient_uia_error(exc: Exception) -> bool:
    # A destroyed/inaccessible *unrelated* desktop element must not abort an
    # otherwise valid bounded enumeration. Never discard ToolError or defects.
    return not isinstance(exc, ToolError) and (
        isinstance(exc, OSError) or type(exc).__name__ in {"COMError", "ElementNotAvailableError"}
    )


class UIAutomationService:
    def __init__(self, backend: UIABackend | None = None) -> None:
        self._backend = backend

    @property
    def backend(self) -> UIABackend:
        if self._backend is None:
            self._backend = NativeUIABackend()
        return self._backend

    @staticmethod
    def _matches(values: dict[str, Any], locator: WindowLocator | ElementLocator) -> bool:
        if isinstance(locator, WindowLocator):
            return (
                (locator.title is None or values.get("name") == locator.title)
                and (locator.title_contains is None or locator.title_contains.casefold() in str(values.get("name", "")).casefold())
                and (locator.pid is None or values.get("pid") == locator.pid)
                and (locator.handle is None or values.get("handle") == locator.handle)
            )
        return (
            (locator.name is None or values.get("name") == locator.name)
            and (locator.name_contains is None or locator.name_contains.casefold() in str(values.get("name", "")).casefold())
            and (locator.automation_id is None or values.get("automation_id") == locator.automation_id)
            and (locator.control_type is None or str(values.get("control_type", "")).casefold() == locator.control_type.casefold())
            and (locator.class_name is None or values.get("class_name") == locator.class_name)
            and (locator.ancestors is None or values.get("_ancestors", ()) == locator.ancestors)
        )

    @staticmethod
    def _snapshot(values: dict[str, Any]) -> dict[str, Any]:
        allowed = {"name", "automation_id", "control_type", "class_name", "pid", "handle", "enabled", "rect"}
        return {key: value for key, value in values.items() if key in allowed}

    def _windows(self, locator: WindowLocator | None = None) -> list[tuple[Any, dict[str, Any]]]:
        matches: list[tuple[Any, dict[str, Any]]] = []
        for window in self.backend.windows():
            try:
                values = self.backend.properties(window)
            except Exception as exc:
                if not _transient_uia_error(exc):
                    raise
                continue
            if locator is None or self._matches(values, locator):
                matches.append((window, values))
        return matches

    @_uia_thread
    def list_windows(self, locator: WindowLocator | None = None, *, offset: int = 0, limit: int = 100) -> dict[str, Any]:
        matches = self._windows(locator)
        page = matches[offset:offset + limit]
        return {
            "items": [self._snapshot(values) for _, values in page],
            "count": len(page),
            "total_count": len(matches),
            "offset": offset,
            "has_more": offset + len(page) < len(matches),
        }

    def _resolve_window(self, locator: WindowLocator) -> Any:
        matches = self._windows(locator)
        if not matches:
            raise ToolError("uia_window_not_found", "No window matched the locator.")
        if len(matches) != 1:
            raise ToolError("uia_window_ambiguous", f"Window locator matched {len(matches)} windows; refine it.")
        return matches[0][0]

    def _interaction_root(self, locator: WindowLocator) -> tuple[Any, dict[str, Any]]:
        backend = self.backend
        if isinstance(backend, NativeUIABackend) and locator.handle is not None and locator.pid is not None:
            if locator.modal_parent_handle is not None:
                from tools.desktop.interaction_window import verify_modal_owner

                verify_modal_owner(locator.pid, locator.handle, locator.modal_parent_handle)
            root = backend.window_from_handle(locator.handle, locator.pid)
        else:
            root = self._resolve_window(locator)
        values = backend.properties(root)
        if not self._matches(values, locator):
            raise ToolError("uia_window_not_found", "Bound window identity changed.")
        return root, values

    @_uia_thread
    def interaction_verify_window(self, locator: WindowLocator) -> None:
        self._interaction_root(locator)

    def _find_raw(
        self,
        window: WindowLocator,
        locator: ElementLocator,
        *,
        max_depth: int = 12,
        max_nodes: int = 5_000,
        offset: int = 0,
        limit: int | None = None,
        interaction: bool = False,
        semantic_observation_only: bool = False,
        cache_observation_properties: bool = False,
    ) -> tuple[list[tuple[Any, dict[str, Any]]], int]:
        """Count every match but retain only the requested bounded result window."""
        if semantic_observation_only and (not interaction or locator != ElementLocator()):
            raise ValueError("Compact property projection is only for full read-only observation")
        backend = self.backend
        if cache_observation_properties:
            if not semantic_observation_only or not isinstance(backend, NativeUIABackend):
                raise ValueError("CacheRequest is limited to the native compact observation experiment")
            child_properties = backend.cached_observation_reader()
        else:
            child_properties = (
                backend.semantic_observation_properties
                if semantic_observation_only and isinstance(backend, NativeUIABackend) else backend.properties
            )
        if interaction:
            root, window_values = self._interaction_root(window)
        else:
            root = self._resolve_window(window)
            window_values = self.backend.properties(root)
        queue: deque[tuple[Any, int, tuple[str, ...]]] = deque([(root, 0, ())])
        matches: list[tuple[Any, dict[str, Any]]] = []
        visited = 0
        total = 0
        while queue:
            element, depth, ancestors = queue.popleft()
            visited += 1
            if visited > max_nodes:
                raise ToolError("uia_traversal_limit", f"UI traversal exceeded {max_nodes} nodes.")
            try:
                values = window_values if depth == 0 else child_properties(element)
            except Exception as exc:
                if interaction or not _transient_uia_error(exc):
                    raise
                continue
            if interaction:
                values = {**values, "_ancestors": ancestors}
            if depth > 0 and self._matches(values, locator):
                if total >= offset and (limit is None or total - offset < limit):
                    matches.append((element, {
                        **values, "_window_pid": window_values.get("pid"), "_window_handle": window_values.get("handle"),
                    }))
                total += 1
            if depth < max_depth or interaction:
                try:
                    children = self.backend.children(element)
                except Exception as exc:
                    if interaction or depth == 0 or not _transient_uia_error(exc):
                        raise
                    continue
                if depth >= max_depth and children:
                    raise ToolError("uia_traversal_limit", "Interaction UI traversal depth exceeded its bound.")
                # Every queued node consumes the budget even when stale.
                if len(children) > max_nodes - visited - len(queue):
                    raise ToolError("uia_traversal_limit", f"UI traversal exceeded {max_nodes} nodes.")
                child_path = self._child_path(values, ancestors) if interaction and depth and children else ancestors
                queue.extend((child, depth + 1, child_path) for child in children)
        return matches, total

    @staticmethod
    def _child_path(values: dict[str, Any], ancestors: tuple[str, ...]) -> tuple[str, ...]:
        identifier = values.get("automation_id")
        if not identifier:
            return ancestors
        if not isinstance(identifier, str) or len(identifier) > 500 or len(ancestors) >= 16:
            raise ToolError("uia_traversal_limit", "Interaction ancestor identity exceeds its bound.")
        return (*ancestors, identifier)

    @_uia_thread
    def find_elements(
        self,
        window: WindowLocator,
        locator: ElementLocator,
        *,
        offset: int = 0,
        limit: int = 100,
        max_depth: int = 12,
        max_nodes: int = 5_000,
    ) -> dict[str, Any]:
        page, total = self._find_raw(
            window, locator, max_depth=max_depth, max_nodes=max_nodes, offset=offset, limit=limit,
        )
        return {
            "items": [self._snapshot(values) for _, values in page],
            "count": len(page),
            "total_count": total,
            "offset": offset,
            "has_more": offset + len(page) < total,
        }

    @_uia_thread
    def get_element(self, window: WindowLocator, locator: ElementLocator) -> dict[str, Any]:
        element, values = self._resolve_element(window, locator)
        del element
        return self._snapshot(values)

    def _resolve_element(
        self, window: WindowLocator, locator: ElementLocator, *, interaction: bool = False,
    ) -> tuple[Any, dict[str, Any]]:
        matches, total = self._find_raw(window, locator, limit=1, max_depth=32 if interaction else 12, interaction=interaction)
        if not total:
            raise ToolError("uia_element_not_found", "No element matched the locator.")
        if total != 1:
            raise ToolError("uia_element_ambiguous", f"Element locator matched {total} elements; refine it.")
        return matches[0]

    @_uia_thread
    def invoke(self, window: WindowLocator, locator: ElementLocator) -> dict[str, Any]:
        with desktop_input_admission():
            element, values = self._resolve_element(window, locator)
            with native_uia_mutation("ui_invoke", self._recovery_target(element, values)):
                self.backend.invoke(element)
            return {"ok": True, "element": self._snapshot(values), "action": "invoke"}

    @_uia_thread
    def set_value(self, window: WindowLocator, locator: ElementLocator, value: str) -> dict[str, Any]:
        with desktop_input_admission():
            element, values = self._resolve_element(window, locator)
            with native_uia_mutation("ui_set_value", self._recovery_target(element, values)):
                self.backend.set_value(element, value)
            return {"ok": True, "element": self._snapshot(values), "action": "set_value", "value_chars": len(value)}

    @_uia_thread
    def select(self, window: WindowLocator, locator: ElementLocator) -> dict[str, Any]:
        with desktop_input_admission():
            element, values = self._resolve_element(window, locator)
            with native_uia_mutation("ui_select", self._recovery_target(element, values)):
                self.backend.select(element)
            return {"ok": True, "element": self._snapshot(values), "action": "select"}

    @staticmethod
    def _interaction_boolean_state(element: Any, property_name: str) -> bool | None:
        try:
            if property_name == "checked":
                state = int(element.GetTogglePattern().ToggleState)
                return bool(state) if state in {0, 1} else None
            if property_name == "selected":
                return bool(element.GetSelectionItemPattern().IsSelected)
            if property_name == "expanded":
                state = int(element.GetExpandCollapsePattern().ExpandCollapseState)
                return bool(state) if state in {0, 1} else None
        except Exception:
            return None
        return None

    @staticmethod
    def _interaction_pattern(element: Any, method: str) -> Any:
        try:
            pattern = getattr(element, method)()
            if pattern is None:
                raise ValueError("Unavailable UIA pattern")
            return pattern
        except Exception:
            raise NotDispatched("interaction_unsupported", "The requested native UIA pattern is unavailable.") from None

    def _interaction_pattern_action(self, element: Any, verb: str, value: str | None) -> tuple[str, Callable[[], Any]]:
        if verb == "focus":
            if not element.IsKeyboardFocusable:
                raise NotDispatched("interaction_unsupported", "The native UIA element cannot receive keyboard focus.")
            return "interaction_ui_focus", element.SetFocus
        if verb == "scroll":
            pattern = self._interaction_pattern(element, "GetScrollItemPattern")
            return "interaction_ui_scroll", lambda: pattern.ScrollIntoView(waitTime=0)
        if verb == "click":
            return "ui_invoke", self._interaction_pattern(element, "GetInvokePattern").Invoke
        if verb == "fill" and value is not None:
            pattern = self._interaction_pattern(element, "GetValuePattern")
            if pattern.IsReadOnly:
                raise NotDispatched("interaction_unsupported", "The native UIA value is read-only.")
            return "ui_set_value", lambda: pattern.SetValue(value)
        if verb == "select":
            pattern = self._interaction_pattern(element, "GetSelectionItemPattern")
            if pattern.IsSelected:
                raise NotDispatched("interaction_expectation_already_true", "The native item is already selected.")
            return "ui_select", pattern.Select
        if verb == "toggle" and value in {"true", "false"}:
            pattern = self._interaction_pattern(element, "GetTogglePattern")
            state = int(pattern.ToggleState)
            if state not in {0, 1}:
                raise NotDispatched("interaction_unsupported", "An indeterminate native toggle requires explicit operator handling.")
            if bool(state) == (value == "true"):
                raise NotDispatched("interaction_expectation_already_true", "The native toggle already has the desired state.")
            return "interaction_ui_toggle", pattern.Toggle
        if verb in {"expand", "collapse"}:
            pattern = self._interaction_pattern(element, "GetExpandCollapsePattern")
            state = int(pattern.ExpandCollapseState)
            if state not in {0, 1}:
                raise NotDispatched("interaction_unsupported", "Only definite expanded or collapsed native controls are supported.")
            if bool(state) == (verb == "expand"):
                raise NotDispatched("interaction_expectation_already_true", "The native control already has the desired state.")
            return ("interaction_ui_expand", pattern.Expand) if verb == "expand" else ("interaction_ui_collapse", pattern.Collapse)
        raise NotDispatched("interaction_unsupported", "Unsupported native UIA action.")

    @_uia_thread
    def interaction_snapshot(
        self, window: WindowLocator, *, limit: int, semantic_only: bool = False, cache_properties: bool = False,
    ) -> dict[str, Any]:
        """Native observation without exposing editable values or password names."""
        page, total = self._find_raw(window, ElementLocator(), limit=limit, max_depth=32, interaction=True,
                                     semantic_observation_only=semantic_only, cache_observation_properties=cache_properties)
        items = []
        for element, values in page:
            item = self._snapshot(values)
            item["ancestors"] = values["_ancestors"]
            password = bool(element.IsPassword)
            offscreen = bool(element.IsOffscreen)
            if cache_properties and (values.get("_cached_password") != password or values.get("_cached_offscreen") != offscreen):
                raise ToolError("interaction_uia_cache_stale", "Cached visibility or sensitivity changed during observation.")
            item["is_password"] = password
            item["offscreen"] = offscreen
            if password:
                item["name"] = ""
            else:
                role = item.get("control_type")
                if role == "CheckBoxControl":
                    item["checked"] = self._interaction_boolean_state(element, "checked")
                if role in {"ListItemControl", "RadioButtonControl", "TabItemControl", "TreeItemControl"}:
                    item["selected"] = self._interaction_boolean_state(element, "selected")
                if role in {"TreeItemControl", "ComboBoxControl"}:
                    item["expanded"] = self._interaction_boolean_state(element, "expanded")
            items.append(item)
        return {"items": items, "has_more": len(items) < total}

    def _interaction_target(
        self, window: WindowLocator, locator: ElementLocator, *, allow_offscreen_scroll: bool = False,
    ) -> tuple[Any, NativeUIATarget]:
        element, values = self._resolve_element(window, locator, interaction=True)
        if not values.get("enabled") or element.IsPassword:
            raise NotDispatched("interaction_ineligible_target", "UIA target is disabled or sensitive.")
        if element.IsOffscreen:
            if (
                not allow_offscreen_scroll or not locator.automation_id
                or locator.control_type not in {"ListItemControl", "TreeItemControl"}
            ):
                raise NotDispatched("interaction_ineligible_target", "UIA target is offscreen.")
            self._interaction_pattern(element, "GetScrollItemPattern")
        target = self._recovery_target(element, values)
        if not target.pid or not target.process_created or not target.window_handle or not target.element_runtime_id:
            raise NotDispatched("interaction_identity_unavailable", "Complete UIA identity is required.")
        return element, target

    @_uia_thread
    def interaction_prepare(
        self, window: WindowLocator, locator: ElementLocator, *, allow_offscreen_scroll: bool = False,
    ) -> NativeUIATarget:
        return self._interaction_target(window, locator, allow_offscreen_scroll=allow_offscreen_scroll)[1]

    def _interaction_expected(
        self, window: WindowLocator, locator: ElementLocator, property_name: str, expected: str,
        *, identity: NativeUIATarget | None = None,
    ) -> bool:
        try:
            element, values = self._resolve_element(window, locator, interaction=True)
        except ToolError as exc:
            if exc.code == "uia_element_not_found":
                return False
            raise
        if element.IsPassword or (identity is not None and self._recovery_target(element, values) != identity):
            return False
        if property_name == "in_viewport":
            return not element.IsOffscreen if expected == "true" else bool(element.IsOffscreen)
        if element.IsOffscreen:
            return False
        if property_name == "focused":
            return bool(element.HasKeyboardFocus) == (expected == "true")
        if property_name == "value":
            return bool(element.GetValuePattern().Value == expected)
        if property_name in {"name", "text"}:
            return bool(values.get("name") == expected)
        if property_name in {"checked", "selected", "expanded"}:
            state = self._interaction_boolean_state(element, property_name)
            if state is None:
                raise NotDispatched("interaction_expectation_unsupported", "Native UIA state is unavailable or indeterminate.")
            return state == (expected == "true")
        raise NotDispatched("interaction_expectation_unsupported", "Unsupported UIA predicate.")

    @_uia_thread
    def interaction_check(self, window: WindowLocator, locator: ElementLocator, property_name: str, expected: str) -> bool:
        return self._interaction_expected(window, locator, property_name, expected)

    @staticmethod
    def _require_foreground(window: WindowLocator) -> None:
        from tools.desktop.native import foreground_identity

        if foreground_identity() != (window.handle, window.pid):
            raise NotDispatched("interaction_foreground_changed", "Focus requires the exact bound foreground window.")

    def _check_view_action(
        self, window: WindowLocator, locator: ElementLocator, prepared: NativeUIATarget, verb: str,
        property_name: str, expected: str,
    ) -> None:
        if property_name != ("focused" if verb == "focus" else "in_viewport") or expected != "true":
            raise NotDispatched("interaction_expectation_unsupported", "View actions require their exact positive predicate.")
        if verb == "focus":
            self._require_foreground(window)
        _, identity = self._interaction_target(window, locator, allow_offscreen_scroll=verb == "scroll")
        if identity != prepared:
            raise NotDispatched("interaction_expectation_unsupported", "View action predicate must refer to the exact prepared element.")

    def _interaction_window_target(self, window: WindowLocator) -> tuple[Any, NativeUIATarget]:
        root, values = self._interaction_root(window)
        target = self._recovery_target(root, {**values, "_window_pid": values.get("pid"), "_window_handle": values.get("handle")})
        if not target.pid or not target.process_created or not target.window_handle or not target.element_runtime_id:
            raise NotDispatched("interaction_identity_unavailable", "Complete root window identity is required.")
        return root, target

    @_uia_thread
    def interaction_prepare_window(self, window: WindowLocator) -> NativeUIATarget:
        return self._interaction_window_target(window)[1]

    @_uia_thread
    def interaction_physical_edit(
        self, window: WindowLocator, locator: ElementLocator, prepared: NativeUIATarget,
        *, verb: str, value: str, expected_locator: ElementLocator, expected: str, timeout_sec: float,
        interaction_request: tuple[str, str], interaction_payload: bytes,
    ) -> None:
        from contextlib import nullcontext

        from core.interaction.actions import PHYSICAL_EDIT_VERBS, PHYSICAL_KEY_VERBS
        from tools.desktop.interaction_physical import (
            key_guarded,
            last_input_tick,
            paste_guarded,
            require_edit_scope,
            require_focus,
            type_guarded,
        )

        if verb not in PHYSICAL_EDIT_VERBS:
            raise NotDispatched("interaction_unsupported", "Unsupported physical edit verb.")
        deadline = action_deadline(timeout_sec)
        with desktop_input_admission(timeout_sec=remaining_budget(deadline)):
            element, current = self._interaction_target(window, locator)
            _, expected_target = self._interaction_target(window, expected_locator)
            if (
                current != prepared or expected_target != current or not element.HasKeyboardFocus
                or locator.control_type != "EditControl" or element.GetValuePattern().IsReadOnly
            ):
                raise NotDispatched("interaction_input_scope", "Exact focused editable native text control required.")
            if self._interaction_expected(window, expected_locator, "value", expected, identity=current):
                raise NotDispatched("interaction_expectation_already_true", "Expected edit state already exists.")
            tick = require_edit_scope(current)
            if time.monotonic() >= deadline:
                raise NotDispatched("interaction_deadline", "Physical input preconditions consumed the deadline.")
            with native_uia_mutation(
                "interaction_physical_edit", current, interaction_request=interaction_request, interaction_payload=interaction_payload,
            ):
                if require_edit_scope(current) != tick or last_input_tick() != tick:
                    raise RuntimeError("Physical input activity changed at the dispatch barrier.")
                lease = paste_guarded(current, value, deadline) if verb == "physical_paste" else nullcontext(lambda: None)
                with lease as verify:
                    if verb == "physical_type":
                        type_guarded(current, value, deadline)
                    elif verb in PHYSICAL_KEY_VERBS:
                        key_guarded(current, verb, value, deadline)
                    consecutive = 0
                    while time.monotonic() < deadline:
                        require_focus(current)
                        verify()
                        matched = self._interaction_expected(window, expected_locator, "value", expected, identity=current)
                        consecutive = consecutive + 1 if matched else 0
                        if consecutive >= 2:
                            return
                        time.sleep(.05)
                    raise TimeoutError("Physical text effect was not verified.")

    @_uia_thread
    def interaction_physical_click(
        self, window: WindowLocator, locator: ElementLocator, prepared: NativeUIATarget,
        *, expected_locator: ElementLocator, property_name: str, expected: str, timeout_sec: float,
        interaction_request: tuple[str, str], interaction_payload: bytes,
    ) -> None:
        from tools.desktop.interaction_physical import (
            click_guarded,
            last_input_tick,
            pointer_coordinates,
            require_pointer_target,
        )

        if locator.control_type != "ButtonControl" or property_name not in {"name", "text"}:
            raise NotDispatched("interaction_input_scope", "Physical click requires a native button and text effect.")
        deadline = action_deadline(timeout_sec)
        with desktop_input_admission(timeout_sec=remaining_budget(deadline)), pointer_coordinates():
            _, current = self._interaction_target(window, locator)
            _, expected_target = self._interaction_target(window, expected_locator)
            if current != prepared or current == expected_target:
                raise NotDispatched("interaction_input_scope", "Exact button and distinct effect control required.")
            if self._interaction_expected(window, expected_locator, property_name, expected, identity=expected_target):
                raise NotDispatched("interaction_expectation_already_true", "Expected click effect already exists.")
            point = require_pointer_target(current)
            tick = last_input_tick()
            if time.monotonic() >= deadline:
                raise NotDispatched("interaction_deadline", "Pointer preconditions consumed the deadline.")
            with native_uia_mutation(
                "interaction_physical_click", current, interaction_request=interaction_request, interaction_payload=interaction_payload,
            ):
                _, fresh = self._interaction_target(window, locator)
                if fresh != current:
                    raise RuntimeError("Native button identity changed at dispatch.")
                click_guarded(current, point, tick, deadline)
                consecutive = 0
                while time.monotonic() < deadline:
                    if require_pointer_target(current) != point:
                        raise RuntimeError("Native pointer target changed during verification.")
                    matched = self._interaction_expected(window, expected_locator, property_name, expected, identity=expected_target)
                    consecutive = consecutive + 1 if matched else 0
                    if consecutive >= 2:
                        return
                    time.sleep(.05)
                raise TimeoutError("Physical click effect was not verified.")

    @_uia_thread
    def interaction_physical_drag(
        self, window: WindowLocator, locator: ElementLocator, prepared: NativeUIATarget,
        *, destination: ElementLocator, destination_identity: NativeUIATarget,
        expected_locator: ElementLocator, property_name: str, expected: str, timeout_sec: float,
        interaction_request: tuple[str, str], interaction_payload: bytes,
    ) -> None:
        from tools.desktop.interaction_physical import (
            DragCapturePending,
            drag_guarded,
            last_input_tick,
            pointer_coordinates,
            require_drag_targets,
        )

        if locator.control_type != "ButtonControl" or destination.control_type != "ButtonControl" or property_name not in {"name", "text"}:
            raise NotDispatched("interaction_drag_scope", "Physical drag pilot requires two native buttons and an exact text effect.")
        deadline = action_deadline(timeout_sec)
        with desktop_input_admission(timeout_sec=remaining_budget(deadline)), pointer_coordinates():
            _, current = self._interaction_target(window, locator)
            _, other = self._interaction_target(window, destination)
            _, oracle = self._interaction_target(window, expected_locator)
            if current != prepared or other != destination_identity or current == other or oracle in (current, other):
                raise NotDispatched("interaction_drag_scope", "Exact source, destination and separate effect identities required.")
            if self._interaction_expected(window, expected_locator, property_name, expected, identity=oracle):
                raise NotDispatched("interaction_expectation_already_true", "Expected drag effect already exists.")
            points = require_drag_targets(current, other)
            tick = last_input_tick()
            if time.monotonic() >= deadline:
                raise NotDispatched("interaction_deadline", "Drag preconditions consumed the deadline.")
            with native_uia_mutation(
                "interaction_physical_drag", current, interaction_request=interaction_request, interaction_payload=interaction_payload,
            ):
                stage = "revalidate"
                try:
                    _, fresh_source = self._interaction_target(window, locator)
                    _, fresh_destination = self._interaction_target(window, destination)
                    if fresh_source != current or fresh_destination != other:
                        raise RuntimeError("Drag endpoint identity changed at dispatch.")
                    stage = "dispatch"
                    drag_guarded(current, other, points, tick, deadline)
                    consecutive = 0
                    observed_capture = False
                    while time.monotonic() < deadline:
                        stage = "settle_scope"
                        try:
                            settled_points = require_drag_targets(current, other, settling_drag=True)
                        except DragCapturePending:
                            if not observed_capture:
                                logging.getLogger(__name__).warning("Physical drag waiting for capture state to settle")
                                observed_capture = True
                            consecutive = 0
                            time.sleep(.05)
                            continue
                        if settled_points != points:
                            raise RuntimeError("Drag endpoints changed during verification.")
                        stage = "effect_verification"
                        matched = self._interaction_expected(window, expected_locator, property_name, expected, identity=oracle)
                        consecutive = consecutive + 1 if matched else 0
                        if consecutive >= 2:
                            return
                        time.sleep(.05)
                    raise TimeoutError("Physical drag effect was not verified.")
                except Exception as exc:
                    # Report only fixed stages and existing bounded codes;
                    # never log UI text, paths, coordinates or exception text.
                    reason = exc.code if isinstance(exc, ToolError) else type(exc).__name__
                    logging.getLogger(__name__).warning("Physical drag stopped: %s (%s)", stage, reason)
                    raise

    @_uia_thread
    def interaction_save_notepad(
        self, window: WindowLocator, locator: ElementLocator, prepared: NativeUIATarget,
        *, expected_locator: ElementLocator, expected: str, timeout_sec: float,
        interaction_request: tuple[str, str], interaction_payload: bytes,
    ) -> None:
        from tools.desktop.interaction_notepad import prepare_save

        deadline = action_deadline(timeout_sec)
        with desktop_input_admission(timeout_sec=remaining_budget(deadline)):
            element, current = self._interaction_target(window, locator)
            _, expected_target = self._interaction_target(window, expected_locator)
            if current != prepared or expected_target != current:
                raise NotDispatched("interaction_stale_target", "Save must bind the exact current editor.")
            save = prepare_save(current, element, expected)
            if time.monotonic() >= deadline:
                raise NotDispatched("interaction_deadline", "Save deadline expired before dispatch.")
            with native_uia_mutation(
                "interaction_notepad_save", current, interaction_request=interaction_request, interaction_payload=interaction_payload,
            ):
                save.perform(deadline)

    @_uia_thread
    def interaction_dispatch(
        self, window: WindowLocator, locator: ElementLocator, prepared: NativeUIATarget,
        *, verb: str, value: str | None, expected_locator: ElementLocator,
        property_name: str, expected: str, timeout_sec: float,
        interaction_request: tuple[str, str] | None = None,
        interaction_payload: bytes | None = None, bind_expected_target: bool = False,
    ) -> None:
        """Revalidate native identity, dispatch once, and verify in the same COM apartment."""
        if not OPERATION_RECOVERY.enabled:
            raise NotDispatched("interaction_recovery_required", "Enable the existing recovery journal before mutation.")
        deadline = action_deadline(timeout_sec)
        with desktop_input_admission(timeout_sec=remaining_budget(deadline)):
            guarded = verb in {"focus", "scroll"}
            if guarded:
                self._check_view_action(window, expected_locator, prepared, verb, property_name, expected)
            elif bind_expected_target:
                _, expected_identity = self._interaction_target(window, expected_locator)
                if expected_identity != prepared:
                    raise NotDispatched("interaction_stale_target", "Expected UIA control identity changed.")
            identity = prepared if guarded or bind_expected_target else None
            if self._interaction_expected(window, expected_locator, property_name, expected, identity=identity):
                raise NotDispatched("interaction_expectation_already_true", "Expected state is already true.")
            element, current = self._interaction_target(window, locator, allow_offscreen_scroll=verb == "scroll")
            if current != prepared:
                raise NotDispatched("interaction_stale_target", "UIA target identity changed.")
            operation, perform = self._interaction_pattern_action(element, verb, value)
            if time.monotonic() >= deadline:
                raise NotDispatched("interaction_deadline", "Action deadline expired before dispatch.")
            if verb == "focus":
                self._require_foreground(window)
            with native_uia_mutation(
                operation, current, interaction_request=interaction_request, interaction_payload=interaction_payload,
                dispatch_deadline=deadline,
            ):
                stage = "dispatch"
                try:
                    if verb == "focus":
                        try:
                            self._require_foreground(window)
                        except NotDispatched as exc:
                            raise RuntimeError("Foreground changed at the dispatch barrier.") from exc
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Action budget expired at the dispatch barrier.")
                    acknowledged = perform()
                    stage = "verify"
                    if guarded and acknowledged is False:
                        raise RuntimeError("The native UIA provider did not acknowledge the effect.")
                    consecutive = 0
                    while time.monotonic() < deadline:
                        if verb == "focus":
                            try:
                                self._require_foreground(window)
                            except NotDispatched as exc:
                                raise RuntimeError("Foreground changed during focus verification.") from exc
                        matched = self._interaction_expected(
                            window, expected_locator, property_name, expected, identity=identity,
                        )
                        consecutive = consecutive + 1 if matched else 0
                        if consecutive >= 2:
                            return
                        time.sleep(.05)
                    raise TimeoutError("Expected UIA transition was not observed.")
                except Exception as exc:
                    if isinstance(exc, ToolError) and exc.code == "process_cleanup_incomplete":
                        raise
                    raise NativeUIAFailure(stage, exc) from None

    def _recovery_target(self, element: Any, values: dict[str, Any]) -> NativeUIATarget:
        pid = values.get("_window_pid") or None
        created = None
        if type(pid) is int and pid > 0:
            try:
                created = psutil.Process(pid).create_time()
            except psutil.Error:
                pass
        try:
            return NativeUIATarget(
                pid=pid, process_created=created,
                window_handle=values.get("_window_handle") or None,
                element_handle=values.get("handle") or None,
                element_runtime_id=tuple(self.backend.runtime_id(element)),
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise ToolError("invalid_native_recovery_metadata", "UIA target identity is unavailable or invalid.") from exc

    @_uia_thread
    def wait_for_element(
        self,
        window: WindowLocator,
        locator: ElementLocator,
        *,
        timeout_sec: float = 10,
        interval_sec: float = 0.1,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_sec
        while True:
            matches, total = self._find_raw(window, locator, limit=1)
            if total == 1:
                return self._snapshot(matches[0][1])
            if total > 1:
                raise ToolError("uia_element_ambiguous", f"Element locator matched {total} elements; refine it.")
            if time.monotonic() >= deadline:
                raise ToolError("uia_wait_timeout", f"Element did not appear within {timeout_sec:g} seconds.")
            time.sleep(interval_sec)


UI_AUTOMATION = UIAutomationService()

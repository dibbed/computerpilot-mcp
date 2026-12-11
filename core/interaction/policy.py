"""Bind native interaction to the existing deterministic route policy.

The router is advisory. Only the exact local approval gate and the native
driver's revalidation can authorize dispatch. External and raw fallbacks are
deliberately absent from this path.
"""
from __future__ import annotations

from collections.abc import Collection

from core.config import SETTINGS
from core.errors import ToolError
from core.execution_models import ExecutionIntent, RouteClass
from core.execution_router import ExecutionRouter
from core.interaction.actions import PHYSICAL_VERBS, ActionRequest
from core.interaction.models import SurfaceKind
from core.platform import detect_capabilities


class NativeInteractionPolicy:
    def __init__(self, router: ExecutionRouter) -> None:
        self.router = router

    def require_semantic(self, request: ActionRequest) -> RouteClass:
        browser = request.target.surface.kind == "browser"
        expected = RouteClass.SEMANTIC_BROWSER if browser else RouteClass.SEMANTIC_WINDOWS_UIA
        decision = self.router.recommend(
            ExecutionIntent(
                name="browser.interact" if browser else "desktop.semantic.interact",
                # Conservatively treat every effect as potentially destructive
                # until there is an app-specific, operator-authorized policy.
                destructive=True,
                allow_raw_desktop=False,
            ),
            explain=False,
        )
        if decision.get("ok") is not True or decision.get("selected_route") != expected.value:
            raise ToolError("interaction_route_unavailable", "No authorized semantic route is available for this surface.")
        return expected


    def require_physical(self, request: ActionRequest) -> RouteClass:
        if request.target.surface.kind != "desktop" or request.verb not in PHYSICAL_VERBS:
            raise ToolError("interaction_route_unavailable", "Only explicit scoped physical input is supported.")
        decision = self.router.recommend(
            ExecutionIntent(name="desktop.raw.interact", allow_raw_desktop=True, destructive=False), explain=False,
        )
        if decision.get("ok") is not True or decision.get("selected_route") != RouteClass.RAW_DESKTOP.value:
            raise ToolError("interaction_route_unavailable", "No authorized explicit raw route is available.")
        return RouteClass.RAW_DESKTOP


def native_policy(kinds: Collection[SurfaceKind], *, allow_physical_pilot: bool = False) -> NativeInteractionPolicy:
    # Representative tool names denote the existing direct services, not
    # actual MCP calls or a claim that a transport has registered these tools.
    services = set()
    if "browser" in kinds:
        services.add("browser_click_semantic")
    if "desktop" in kinds:
        services.add("ui_invoke")
        if allow_physical_pilot:
            services.add("mouse_click")
    return NativeInteractionPolicy(ExecutionRouter(
        registered_tools=services,
        capabilities=detect_capabilities(),
        enabled=SETTINGS.execution_router_enabled,
        policy_version=SETTINGS.execution_router_policy,
    ))

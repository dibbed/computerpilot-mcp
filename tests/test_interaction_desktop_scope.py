"""Desktop transport cannot admit arbitrary caller-provided Windows capabilities."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from mcp.types import CallToolResult

from core.client_auth import CURRENT_CLIENT, ClientIdentity
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import DesktopAttach, DesktopLaunch, DriverObservation, SurfaceRef, UINode
from core.workflow_store import WorkflowStore
from tools.interaction.registry import register


class Driver:
    def __init__(self) -> None:
        self.opened: list[object] = []
        self.closed = 0

    async def open(self, request: object) -> object:
        self.opened.append(request)
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=(UINode(ref="n1", role="text", name="Fixture", text="Fixture", provenance="uia"),))

    async def close(self, binding: object) -> None:
        self.closed += 1


def test_desktop_requires_host_review_and_exact_transport_surface(tmp_path: Path) -> None:
    async def exercise() -> None:
        driver = Driver()
        engine = InteractionEngine({"desktop": driver})
        store = WorkflowStore(tmp_path / "workflow.sqlite3")
        binding = DesktopAttach(pid=10, process_created=1.0, handle=20, session_id=1)
        requests: list[tuple[str, str]] = []

        async def authorize(owner: str, profile: str) -> DesktopAttach | DesktopLaunch | None:
            requests.append((owner, profile))
            return binding if (owner, profile) == ("alice", "fixture") else None

        async def deny(owner: str, request: ActionRequest) -> bool:
            return False

        server = ExtensionMCPServer(name="desktop-admission-test")
        register(server, lambda: engine, task_store=store, host_approve=deny, host_desktop=authorize)
        server.client_auth_required = True
        server.runtime_started = True

        async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
            result = await server.call_tool(name, args)
            assert isinstance(result, CallToolResult)
            assert result.structured_content is not None
            return result.structured_content

        token = CURRENT_CLIENT.set(ClientIdentity("alice", None))
        try:
            tools = {tool.name: tool for tool in await server.list_tools()}
            schema = tools["interaction_desktop_open"].model_dump(by_alias=True)["inputSchema"]
            assert set(schema["properties"]) == {"profile"}
            assert not (await call("interaction_desktop_open", {"profile": "unknown"}))["ok"]
            assert not driver.opened
            direct = await engine.open("alice", binding)
            assert not (await call("interaction_observe", {"surface": direct.model_dump(mode="json")}))["ok"]
            assert not (await call("interaction_close", {"surface": direct.model_dump(mode="json")}))["ok"]
            opened = await call("interaction_desktop_open", {"profile": "fixture"})
            assert opened["ok"], opened
            ref = SurfaceRef.model_validate(opened["surface"])
            assert driver.opened == [binding, binding]
            assert requests == [("alice", "unknown"), ("alice", "fixture")]
            assert (await call("interaction_observe", {"surface": opened["surface"]}))["ok"]
            plan = {"steps": [{"kind": "read", "surface": "app", "locator": {"name": "Fixture"}, "output": "read"}]}
            result = await call("interaction_run", {"plan": plan, "surfaces": {"app": opened["surface"]}})
            assert result["ok"] and result["result"]["reads"] == [{"output": "read", "text": "Fixture"}]
            other = CURRENT_CLIENT.set(ClientIdentity("bob", None))
            try:
                assert not (await call("interaction_observe", {"surface": opened["surface"]}))["ok"]
                assert not (await call("interaction_desktop_open", {"profile": "fixture"}))["ok"]
            finally:
                CURRENT_CLIENT.reset(other)
            assert (await call("interaction_close", {"surface": opened["surface"]}))["ok"]
            assert not (await call("interaction_observe", {"surface": ref.model_dump(mode="json")}))["ok"]
            assert driver.closed == 1
            assert await engine.close("alice", direct)
        finally:
            CURRENT_CLIENT.reset(token)
            await engine.shutdown()

    asyncio.run(exercise())


def test_desktop_requires_both_trusted_task_dependencies() -> None:
    async def authorize(owner: str, profile: str) -> None:
        return None

    with pytest.raises(ValueError, match="independent host"):
        register(ExtensionMCPServer(name="no-task-authority"), lambda: None, host_desktop=authorize)

"""Opt-in MCP preview: authentication, scoped refs and unchanged defaults."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from mcp.types import CallToolResult

from core.client_auth import CURRENT_CLIENT, ClientIdentity
from core.extensions.bridge import ExtensionMCPServer
from core.interaction.engine import InteractionEngine
from core.interaction.models import DriverObservation, UINode
from tools.interaction.registry import register


class Driver:
    opened = 0

    async def open(self, request: object) -> object:
        self.opened += 1
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=(UINode(ref="n1", role="text", name="Fixture", provenance="dom"),))

    async def close(self, binding: object) -> None:
        pass


def test_preview_owner_scope_and_no_self_approval() -> None:
    async def exercise() -> None:
        server = ExtensionMCPServer(name="interaction-preview-test")
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        register(server, lambda: engine)
        server.client_auth_required = True
        server.runtime_started = True

        async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
            result = await server.call_tool(name, args)
            assert isinstance(result, CallToolResult)
            assert result.structured_content is not None
            return result.structured_content

        token = CURRENT_CLIENT.set(ClientIdentity("alice", None))
        try:
            names = {tool.name for tool in await server.list_tools()}
            assert names == {
                "interaction_open", "interaction_observe", "interaction_find", "interaction_close",
                "interaction_act", "interaction_verify", "interaction_run", "interaction_query",
            }
            opened = await call("interaction_open", {"request": {"kind": "browser", "url": "https://example.test"}})
            assert opened["ok"], opened
            surface = opened["surface"]
            observed = await call("interaction_observe", {"surface": surface})
            assert observed["ok"], observed
            queried = await call("interaction_query", {
                "surface": surface, "snapshot_id": observed["observation"]["snapshot_id"], "locator": {"name": "Fixture"},
            })
            assert queried["ok"] and queried["page"]["total_matches"] == 1
            target = await call("interaction_find", {
                "surface": surface, "snapshot_id": observed["observation"]["snapshot_id"], "locator": {"name": "Fixture"},
            })
            assert target["ok"], target
            other = CURRENT_CLIENT.set(ClientIdentity("bob", None))
            try:
                assert not (await call("interaction_observe", {"surface": surface}))["ok"]
                assert not (await call("interaction_close", {"surface": surface}))["ok"]
            finally:
                CURRENT_CLIENT.reset(other)
            assert (await call("interaction_close", {"surface": surface}))["ok"]
        finally:
            CURRENT_CLIENT.reset(token)
            await engine.shutdown()
        assert driver.opened == 1

    asyncio.run(exercise())


@pytest.mark.parametrize("identity", [None, ClientIdentity("observer", frozenset({"server_health"}))])
def test_preview_rejects_non_owner(identity: ClientIdentity | None) -> None:
    async def exercise() -> None:
        server = ExtensionMCPServer(name="interaction-preview-test")
        driver = Driver()
        engine = InteractionEngine({"browser": driver})
        register(server, lambda: engine)
        server.runtime_started = True
        token = CURRENT_CLIENT.set(identity)
        try:
            result = await server.call_tool("interaction_open", {"request": {"url": "https://example.test"}})
            assert isinstance(result, CallToolResult)
            assert result.structured_content is not None and not result.structured_content["ok"]
            assert driver.opened == 0
        finally:
            CURRENT_CLIENT.reset(token)
            await engine.shutdown()

    asyncio.run(exercise())

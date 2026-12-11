"""Trusted Python host injection into the standard server registration."""
from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from pathlib import Path

import pytest

from core import registry
from core.errors import ToolError
from core.extensions.bridge import ExtensionMCPServer
from core.heartbeat import _start_interaction_preview, _stop_interaction_preview
from core.interaction.actions import ActionRequest
from core.workflow_store import WorkflowStore


async def deny(owner: str, request: ActionRequest) -> bool:
    return False


async def resolve(owner: str, profile: str) -> None:
    return None


def test_host_requires_explicit_preview_and_native_capability(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "SETTINGS", replace(registry.SETTINGS, interaction_preview_enabled=False))
    server = ExtensionMCPServer(name="host-disabled")
    with pytest.raises(ToolError, match="explicit full preview"):
        registry._register_interaction_preview(server, "full", ("browser",), host_approve=deny)
    monkeypatch.setattr(registry, "SETTINGS", replace(registry.SETTINGS, interaction_preview_enabled=True))
    with pytest.raises(ToolError, match="explicit full preview"):
        registry._register_interaction_preview(server, "observer", ("browser",), host_approve=deny)
    with pytest.raises(ToolError, match="native desktop capability"):
        registry._register_interaction_preview(server, "full", ("browser",), host_approve=deny, host_desktop=resolve)
    with pytest.raises(ToolError, match="independent action approval"):
        registry._register_interaction_preview(server, "full", ("browser", "desktop"), host_desktop=resolve)


def test_trusted_host_uses_existing_store_and_native_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = replace(registry.SETTINGS, interaction_preview_enabled=True)
    monkeypatch.setattr(registry, "SETTINGS", settings)
    store = WorkflowStore(tmp_path / "workflow.sqlite3")
    paths: list[Path] = []

    def existing(path: Path) -> WorkflowStore:
        paths.append(path)
        return store

    monkeypatch.setattr(registry, "workflow_store", existing)

    async def exercise() -> None:
        server = ExtensionMCPServer(name="host-enabled")
        desktop = os.name == "nt"
        registry._register_interaction_preview(
            server, "full", ("browser", "desktop") if desktop else ("browser",),
            host_approve=deny, host_desktop=resolve if desktop else None,
        )
        assert server.interaction_preview_enabled
        assert server.interaction_desktop_enabled is desktop
        assert paths == [settings.workflow_db]
        names = {tool.name for tool in await server.list_tools()}
        assert {"interaction_task_start", "interaction_task_run", "interaction_task_status"} <= names
        assert ("interaction_desktop_open" in names) is desktop
        _start_interaction_preview(server)
        try:
            assert server.interaction_engine is not None
            assert set(server.interaction_engine._drivers) == ({"browser", "desktop"} if desktop else {"browser"})
        finally:
            await _stop_interaction_preview(server)
        assert server.interaction_engine is None

    asyncio.run(exercise())

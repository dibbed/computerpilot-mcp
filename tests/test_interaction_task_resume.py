"""A retry after pause is a status read, not implicit resume."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast

import pytest
from mcp.types import CallToolResult

from core.extensions.bridge import ExtensionMCPServer
from core.interaction.actions import ActionRequest
from core.interaction.engine import InteractionEngine
from core.interaction.models import SurfaceRef
from core.workflow_store import WorkflowStore
from tools.interaction import task_registry


def test_paused_submission_requires_exact_resume_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def exercise() -> None:
        engine = cast(InteractionEngine, object())
        store = WorkflowStore(tmp_path / "workflow.sqlite3")
        server = ExtensionMCPServer(name="resume-contract")
        ref = SurfaceRef(surface_id="1" * 32, owner="fixture", epoch="2" * 32, kind="browser")
        paused = {"workflow_id": "3" * 32, "state": "paused", "version": 4, "current_step": 1}
        dispatched = 0

        def create(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return dict(paused)

        async def execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
            nonlocal dispatched
            dispatched += 1
            return {**paused, "state": "completed", "version": 5}

        async def approve(owner: str, action: ActionRequest) -> bool:
            return False

        monkeypatch.setattr(task_registry, "create_plan_task", create)
        monkeypatch.setattr(task_registry, "run_plan_task", execute)
        task_registry.register_task_transport(server, lambda: ("fixture", engine), store, approve,
                                               require_surface=lambda owner, surface: None)
        runtime = server.interaction_task_runtime
        assert runtime is not None
        arguments: dict[str, Any] = {
            "task_id": "4" * 32, "surfaces": {"page": ref.model_dump(mode="json")},
            "plan": {"steps": [{"kind": "read", "surface": "page",
                                "locator": {"identifier": "title"}, "output": "title"}]},
        }

        async def call(name: str, extra: dict[str, Any]) -> dict[str, Any]:
            response = await server.call_tool(name, {**arguments, **extra})
            assert isinstance(response, CallToolResult) and response.structured_content is not None
            return response.structured_content

        async with runtime.lifespan():
            for route in ("interaction_task_start", "interaction_task_run"):
                retry = await call(route, {})
                assert retry["state"] == "paused" and retry["active"] is False
                await asyncio.sleep(0)
                assert dispatched == 0
                assert not (await call(route, {"resume_version": 3}))["ok"]
                assert dispatched == 0
            result = await call("interaction_task_run", {"resume_version": 4})
            assert result["state"] == "completed" and dispatched == 1

    asyncio.run(exercise())

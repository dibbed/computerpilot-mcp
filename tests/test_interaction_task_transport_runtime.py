"""Lifecycle, deduplication and scope tests for detached transport waiters."""
from __future__ import annotations

import asyncio
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import pytest

from core.errors import ToolError
from core.lifecycle import RuntimeLifecycle
from tools.interaction import task_transport_runtime
from tools.interaction.task_transport_runtime import TaskTransportRuntime


def test_detached_runtime_isolates_context_and_holds_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    lifecycle = RuntimeLifecycle()
    lifecycle.configure(tmp_path / "control.json", tmp_path / "status.json")
    monkeypatch.setattr(task_transport_runtime, "RUNTIME_LIFECYCLE", lifecycle)
    request_context: ContextVar[str | None] = ContextVar("test_request", default=None)

    async def exercise() -> None:
        runtime = TaskTransportRuntime()
        entered, release = asyncio.Event(), asyncio.Event()
        calls = 0

        async def execute() -> dict[str, Any]:
            nonlocal calls
            calls += 1
            assert request_context.get() is None
            entered.set()
            await release.wait()
            return {"state": "completed"}

        with pytest.raises(ToolError, match="not running"):
            runtime.start("a", execute)
        token = request_context.set("private-request-scope")
        try:
            async with runtime.lifespan():
                task = runtime.start("a", execute)
                await asyncio.wait_for(entered.wait(), 2)
                assert runtime.start("a", execute) is task
                assert runtime.active("a") and calls == 1
                assert lifecycle.snapshot()["active_mutations"] == 1
                waiter = asyncio.ensure_future(asyncio.shield(task))
                waiter.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiter
                assert runtime.active("a") and not task.cancelled()
                release.set()
                assert await task == ({"state": "completed"}, None)
            assert not runtime.active("a") and not runtime.available
            assert lifecycle.snapshot()["active_mutations"] == 0
            assert calls == 1
        finally:
            request_context.reset(token)

    asyncio.run(exercise())


def test_detached_runtime_redacts_error_and_drains_on_exit() -> None:
    async def exercise() -> None:
        runtime = TaskTransportRuntime()
        finished = asyncio.Event()

        async def fail() -> dict[str, Any]:
            raise ToolError("fixture_denied", "synthetic-private-detail")

        async def drain() -> dict[str, Any]:
            await asyncio.sleep(.01)
            finished.set()
            return {"state": "completed"}

        async with runtime.lifespan():
            task = runtime.start("failed", fail)
            assert await task == (None, "fixture_denied")
            await asyncio.sleep(0)
            assert runtime.error("failed") == "fixture_denied"
            runtime.start("drain", drain)
        assert finished.is_set()
        assert not runtime.active("drain") and not runtime.available

    asyncio.run(exercise())

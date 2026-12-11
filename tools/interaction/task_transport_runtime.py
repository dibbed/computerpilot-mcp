"""Lifespan-owned waiters for the existing durable workflow executor.

This is transport lifetime management, not a second scheduler or authority.
The workflow ledger remains the only source of task/effect state.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import Context
from typing import Any

from core.errors import ToolError
from core.lifecycle import RUNTIME_LIFECYCLE

TaskOutcome = tuple[dict[str, Any] | None, str | None]


class TaskTransportRuntime:
    def __init__(self) -> None:
        self._group: asyncio.TaskGroup | None = None
        self._sealed = False
        self._active: dict[str, asyncio.Task[TaskOutcome]] = {}
        self._errors: OrderedDict[str, str] = OrderedDict()

    @property
    def available(self) -> bool:
        return self._group is not None and not self._sealed

    @property
    def sealed(self) -> bool:
        return self._sealed

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        if self._group is not None:
            raise RuntimeError("Interaction task transport already started")
        try:
            async with asyncio.TaskGroup() as group:
                self._sealed = False
                self._group = group
                try:
                    yield
                finally:
                    # Reject admission and reentry until all old waiters settle.
                    self._sealed = True
        finally:
            self._group = None
            self._errors.clear()

    def active(self, workflow_id: str) -> bool:
        task = self._active.get(workflow_id)
        return task is not None and not task.done()

    def error(self, workflow_id: str) -> str | None:
        return self._errors.get(workflow_id)

    async def _execute(self, run: Callable[[], Awaitable[dict[str, Any]]]) -> TaskOutcome:
        try:
            return await run(), None
        except ToolError as exc:
            return None, exc.code
        except Exception:
            return None, "interaction_task_transport_error"

    def start(
        self, workflow_id: str, run: Callable[[], Awaitable[dict[str, Any]]],
    ) -> asyncio.Task[TaskOutcome]:
        group = self._group
        if group is None or self._sealed:
            raise ToolError("interaction_task_unavailable", "The host task transport is not running.")
        previous = self._active.get(workflow_id)
        if previous is not None and not previous.done():
            return previous
        if len(self._active) >= 64:
            raise ToolError("interaction_task_capacity", "The live task transport capacity is reached.")
        # Hold admission across the detached lifetime, not just the HTTP call.
        # Release even if the group cancels the child before its first bytecode.
        admission = RUNTIME_LIFECYCLE.mutation("interaction_task_run")
        admission.__enter__()
        coroutine = self._execute(run)
        try:
            task = group.create_task(coroutine, context=Context())
        except BaseException:
            coroutine.close()
            admission.__exit__(None, None, None)
            raise
        self._errors.pop(workflow_id, None)
        self._active[workflow_id] = task

        def settled(done: asyncio.Task[TaskOutcome]) -> None:
            try:
                if self._active.get(workflow_id) is done:
                    self._active.pop(workflow_id, None)
                    error = "interaction_task_interrupted" if done.cancelled() else done.result()[1]
                    if error is not None:
                        self._errors[workflow_id] = error
                        while len(self._errors) > 128:
                            self._errors.popitem(last=False)
            finally:
                admission.__exit__(None, None, None)

        task.add_done_callback(settled, context=Context())
        return task

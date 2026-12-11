"""Native thread operations must settle before surface locks can be released."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from core.interaction.models import DesktopAttach, DriverObservation
from tools.desktop.interaction_adapter import DesktopBinding, DesktopInteractionDriver


def test_desktop_observation_cancellation_keeps_native_worker_owned(monkeypatch: pytest.MonkeyPatch) -> None:
    entered = threading.Event()
    release = threading.Event()
    completed = threading.Event()

    def observe(*args: Any) -> DriverObservation:
        entered.set()
        try:
            assert release.wait(5)
            return DriverObservation(nodes=())
        finally:
            completed.set()

    async def exercise() -> None:
        driver = DesktopInteractionDriver()
        monkeypatch.setattr(driver, "_observe", observe)
        binding = DesktopBinding(DesktopAttach(pid=1, process_created=1.0, handle=1, session_id=1))
        task = asyncio.create_task(driver.observe(binding, 10))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert not completed.is_set()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert completed.is_set()

    asyncio.run(exercise())

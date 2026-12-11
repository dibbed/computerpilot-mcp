"""Local exact confirm handling inside an already journaled browser dispatch."""
from __future__ import annotations

import asyncio
import time
from typing import Any

from core.interaction.concurrency import await_settled


async def confirm_click(handle: Any, message: str, *, accept: bool, timeout_ms: int) -> None:
    frame = await handle.owner_frame()
    if frame is None:
        raise RuntimeError("Prepared dialog trigger disappeared.")
    page = frame.page
    deadline = time.monotonic() + timeout_ms / 1000
    tasks: list[asyncio.Task[None]] = []
    matches: list[bool] = []
    arrived = asyncio.Event()

    def on_dialog(dialog: Any) -> None:
        exact = not matches and dialog.type == "confirm" and dialog.message == message
        matches.append(exact)
        # Never accept an unexpected prompt. Dismiss may still create a page
        # effect, so all mismatches after click remain uncertain.
        tasks.append(asyncio.create_task(dialog.accept() if exact and accept else dialog.dismiss()))
        arrived.set()

    async def drain() -> None:
        if tasks:
            # Even when the outer caller cancels, keep the page/session claim
            # while dialog responses settle. Native timeout stays bounded.
            results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=2)
            if any(isinstance(result, BaseException) for result in results):
                raise RuntimeError("Dialog response could not be settled.")

    page.on("dialog", on_dialog)
    try:
        await handle.click(timeout=timeout_ms)
        await asyncio.wait_for(arrived.wait(), timeout=max(.001, deadline - time.monotonic()))
        await await_settled(asyncio.create_task(drain()))
        if matches != [True]:
            raise RuntimeError("The exact authorized confirmation was not observed.")
    finally:
        page.remove_listener("dialog", on_dialog)
        await await_settled(asyncio.create_task(drain()))

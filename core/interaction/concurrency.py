"""Cancellation-safe draining of native work that cannot be interrupted safely."""

from __future__ import annotations

import asyncio
from typing import TypeVar

T = TypeVar("T")


class CancelledBeforeDispatch(asyncio.CancelledError):
    """Native driver proved cancellation preceded any effect attempt."""


async def await_settled(task: asyncio.Task[T]) -> T:
    """Keep waiting through repeated caller cancellation until native work settles.

    This does not impose a hard timeout on a COM call. Its caller must keep
    ownership and admission until return; a hung worker requires quarantine.
    """
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
        except BaseException as exc:
            if cancelled:
                raise asyncio.CancelledError from exc
            raise
        else:
            if cancelled:
                raise asyncio.CancelledError
            return result

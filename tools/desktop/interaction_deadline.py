"""Private shared monotonic deadline for an owned UIA worker.

The parent watchdog includes process startup and reply/cleanup overhead.
The child may only shorten the approved action budget; the original request
and recovery payload are unchanged. A COM call may still block, in which
case the watchdog and uncertain-effect fence remain authoritative.
"""
from __future__ import annotations

import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from core.interaction.engine import NotDispatched

WORKER_DEADLINE_ENV = "CP_PRIVATE_UIA_DEADLINE_NS"
REPLY_RESERVE_SECONDS = 0.5
_worker_deadline: ContextVar[float | None] = ContextVar("uia_worker_deadline", default=None)


def worker_cutoff(parent_deadline: float) -> int:
    cutoff = parent_deadline - REPLY_RESERVE_SECONDS
    if not math.isfinite(cutoff) or cutoff <= time.monotonic():
        raise NotDispatched("interaction_deadline", "No worker execution budget remains.")
    return int(cutoff * 1_000_000_000)


@contextmanager
def worker_budget(raw: str) -> Iterator[None]:
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 20:
        raise NotDispatched("interaction_deadline", "Invalid owned worker deadline.")
    cutoff = int(raw) / 1_000_000_000
    token = _worker_deadline.set(cutoff)
    try:
        remaining_budget(cutoff)
        yield
    finally:
        _worker_deadline.reset(token)


def remaining_budget(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if not math.isfinite(remaining) or remaining <= 0:
        raise NotDispatched("interaction_deadline", "Owned UIA action budget expired before dispatch.")
    return remaining


def action_deadline(timeout_sec: float) -> float:
    deadline = time.monotonic() + timeout_sec
    limit = _worker_deadline.get()
    if limit is not None:
        deadline = min(deadline, limit)
    remaining_budget(deadline)
    return deadline

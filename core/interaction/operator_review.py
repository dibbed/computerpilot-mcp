"""Bounded local console approval; never use a blocking input thread."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
from typing import Any


def _read_key() -> str | None:
    if sys.platform == "win32":
        import msvcrt

        return msvcrt.getwch() if msvcrt.kbhit() else None
    import select

    fd = sys.stdin.fileno()
    if not select.select([fd], [], [], 0)[0]:
        return None
    # In canonical mode the terminal releases a line after Enter. Reading
    # one byte after readiness also works without blocking in raw mode.
    return os.read(fd, 1).decode("ascii", errors="replace")


class ConsoleReview:
    """One exact challenge; lock waiting and input share the same deadline."""

    def __init__(self, timeout_sec: float = 25.0) -> None:
        if not 0 < timeout_sec <= 25:
            raise ValueError("Invalid local approval budget")
        self.timeout_sec = timeout_sec
        self.lock = asyncio.Lock()

    async def __call__(self, kind: str, payload: dict[str, Any]) -> bool:
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            return False
        try:
            async with asyncio.timeout(self.timeout_sec):
                async with self.lock:
                    nonce = secrets.token_hex(6)
                    print(json.dumps({"review": kind, "request": payload}, ensure_ascii=True), file=sys.stderr, flush=True)
                    print(f"Type {nonce} and Enter before approval expires:", file=sys.stderr, flush=True)
                    return await self._challenge(nonce)
        except (TimeoutError, OSError, ValueError):
            return False

    @staticmethod
    async def _challenge(nonce: str) -> bool:
        entered = ""
        while True:
            char = _read_key()
            if char is None:
                await asyncio.sleep(.05)
                continue
            if char in ("\r", "\n"):
                return secrets.compare_digest(entered, nonce)
            if char in ("\b", "\x7f"):
                entered = entered[:-1]
            elif char and char in "0123456789abcdef" and len(entered) < len(nonce):
                entered += char
            else:
                return False
            # A continuously readable terminal must not starve the timeout.
            await asyncio.sleep(0)

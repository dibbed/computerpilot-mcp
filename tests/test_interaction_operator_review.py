from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.interaction import operator_review


@pytest.mark.parametrize(("keys", "expected"), [
    ("0123456789ab\n", True), ("0123456789ac\n", False),
    ("0123456789ac\bb\n", True), ("0123456789abx\n", False), ("", False),
])
def test_exact_console_challenge(keys: str, expected: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operator_review.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(operator_review.sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(operator_review.secrets, "token_hex", lambda _: "0123456789ab")
    chars = iter(keys)
    monkeypatch.setattr(operator_review, "_read_key", lambda: next(chars, ""))
    assert asyncio.run(operator_review.ConsoleReview()("fixture", {"verb": "fill"})) is expected


def test_console_timeout_and_lock_wait_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operator_review.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(operator_review.sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(operator_review, "_read_key", lambda: None)

    async def exercise() -> None:
        review = operator_review.ConsoleReview(timeout_sec=.03)
        async with review.lock:
            assert not await asyncio.wait_for(review("fixture", {}), .2)
        assert not await asyncio.wait_for(review("fixture", {}), .2)
        assert not review.lock.locked()

    asyncio.run(exercise())


def test_noninteractive_console_never_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operator_review.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    monkeypatch.setattr(operator_review, "_read_key", lambda: pytest.fail("No TTY input allowed"))
    assert not asyncio.run(operator_review.ConsoleReview()("fixture", {}))

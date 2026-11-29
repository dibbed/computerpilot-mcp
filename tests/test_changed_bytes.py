from __future__ import annotations

import random

import pytest

from tools.filesystem.service import _changed_bytes


def _reference(before: bytes, after: bytes) -> int:
    common = min(len(before), len(after))
    prefix = 0
    while prefix < common and before[prefix] == after[prefix]:
        prefix += 1
    suffix = 0
    while suffix < common - prefix and before[-1 - suffix] == after[-1 - suffix]:
        suffix += 1
    return max(len(before) - prefix - suffix, len(after) - prefix - suffix)


@pytest.mark.parametrize("length", [0, 1, 65_535, 65_536, 65_537, 131_073, 262_144])
def test_changed_bytes_matches_reference_at_block_boundaries(length: int) -> None:
    before = b"a" * length
    for position in sorted({0, length // 2, length, min(length, 65_535), min(length, 65_536)}):
        for replacement in (b"", b"b", b"xy", b"a"):
            after = before[:position] + replacement + before[position + 1:]
            expected = _reference(before, after)
            assert _changed_bytes(before, after) == expected
            assert _changed_bytes(after, before) == expected


def test_changed_bytes_matches_reference_for_seeded_binary_edits() -> None:
    rng = random.Random(42)
    for _ in range(400):
        before = rng.randbytes(rng.randrange(0, 512))
        start = rng.randrange(len(before) + 1)
        end = rng.randrange(start, len(before) + 1)
        after = before[:start] + rng.randbytes(rng.randrange(0, 32)) + before[end:]
        assert _changed_bytes(before, after) == _reference(before, after)


def test_changed_bytes_counts_span_not_number_of_mismatches() -> None:
    assert _changed_bytes(b"abcde", b"AbcdE") == 5
    assert _changed_bytes(b"abcde", b"abXde") == 1
    assert _changed_bytes(b"abcde", b"abXYZde") == 3
    assert _changed_bytes(b"", b"abc") == 3

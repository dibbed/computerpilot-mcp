"""Pure numeric reference and explicit Rust experiments, not action coordinates."""
from __future__ import annotations

import struct
from collections.abc import Sequence

from core.native_acceleration import interaction_candidate_kernel

Rect = tuple[int, int, int, int]
Transform = tuple[int, int, int, int, int, int, int, int, int, int]
MAX_BATCH = 5000
COORD_LIMIT = 1_000_000


def validate_rect(rect: Rect) -> Rect:
    if (
        len(rect) != 4 or any(type(v) is not int or abs(v) > COORD_LIMIT for v in rect)
        or rect[0] >= rect[2] or rect[1] >= rect[3]
    ):
        raise ValueError("Invalid rectangle")
    return rect


def _clip(first: Rect, second: Rect) -> Rect | None:
    left, t, r, b = first
    x, y, w, h = second
    result = (max(left, x), max(t, y), min(r, w), min(b, h))
    return result if result[0] < result[2] and result[1] < result[3] else None


def _check_count(rows: Sequence[object]) -> None:
    if len(rows) > MAX_BATCH:
        raise ValueError("Geometry batch exceeds record budget")


def clip_rectangles(rows: Sequence[tuple[Rect, Rect]]) -> tuple[Rect | None, ...]:
    _check_count(rows)
    return tuple(_clip(validate_rect(first), validate_rect(second)) for first, second in rows)


def _checked_transform(row: Transform) -> Transform:
    if len(row) != 10 or any(type(v) is not int for v in row):
        raise ValueError("Invalid geometry transform")
    left, t, r, b, ox, oy, nx, dx, ny, dy = row
    validate_rect((left, t, r, b))
    if abs(ox) > COORD_LIMIT or abs(oy) > COORD_LIMIT or any(not 1 <= v <= 10000 for v in (nx, dx, ny, dy)):
        raise ValueError("Invalid geometry transform")
    return row


def transform_rectangles(rows: Sequence[Transform]) -> tuple[Rect, ...]:
    _check_count(rows)
    result = []
    for row in rows:
        left, t, r, b, ox, oy, nx, dx, ny, dy = _checked_transform(row)
        result.append(validate_rect((ox + left * nx // dx, oy + t * ny // dy,
                                     ox - (-r * nx // dx), oy - (-b * ny // dy))))
    return tuple(result)


def _native_rect(value: object) -> Rect:
    if not isinstance(value, (list, tuple)) or len(value) != 4 or any(type(v) is not int for v in value):
        raise ValueError("Invalid native rectangle")
    return validate_rect((value[0], value[1], value[2], value[3]))


def experimental_clip_rectangles(rows: Sequence[tuple[Rect, Rect]]) -> tuple[Rect | None, ...]:
    _check_count(rows)
    packet = b"".join(struct.pack("<8i", *validate_rect(first), *validate_rect(second)) for first, second in rows)
    raw = interaction_candidate_kernel("interaction_clip_rects_v1")(packet)
    if not isinstance(raw, list) or len(raw) != len(rows):
        raise ValueError("Invalid native intersection count")
    return tuple(None if value is None else _native_rect(value) for value in raw)


def experimental_transform_rectangles(rows: Sequence[Transform]) -> tuple[Rect, ...]:
    _check_count(rows)
    packet = b"".join(struct.pack("<10i", *_checked_transform(row)) for row in rows)
    raw = interaction_candidate_kernel("interaction_transform_rects_v1")(packet)
    if not isinstance(raw, list) or len(raw) != len(rows):
        raise ValueError("Invalid native transform count")
    return tuple(_native_rect(value) for value in raw)

"""Deferred exact parity and malformed-input tests for geometry and redaction."""
from __future__ import annotations

import io
import os
import random
import struct

import pytest
from PIL import Image

from core.interaction.geometry import (
    Rect,
    Transform,
    clip_rectangles,
    experimental_clip_rectangles,
    experimental_transform_rectangles,
    transform_rectangles,
)
from core.interaction.native_image_candidate import experimental_crop_redacted_png, experimental_redaction_mask, redaction_mask
from core.interaction.vision import PixelBox, crop_redacted_png
from core.native_acceleration import interaction_candidate_kernel

requires_rust = pytest.mark.skipif(os.getenv("CP_TEST_NATIVE_BACKEND") != "rust", reason="New candidate wheel required")


@requires_rust
@pytest.mark.parametrize("seed", range(32))
def test_geometry_differential(seed: int) -> None:
    rng = random.Random(seed)
    clips: list[tuple[Rect, Rect]] = []
    transforms: list[Transform] = []
    for _ in range(128):
        x, y = rng.randrange(-4000, 4000), rng.randrange(-4000, 4000)
        rect = (x, y, x + rng.randrange(1, 2000), y + rng.randrange(1, 2000))
        clips.append((rect, (-1920, -1080, 3840, 2160)))
        nx, dx = rng.choice(((1, 1), (5, 4), (3, 2), (2, 1), (7, 5)))
        ny, dy = rng.choice(((1, 1), (5, 4), (3, 2), (2, 1)))
        transforms.append((*rect, -1920, -1080, nx, dx, ny, dy))
    assert experimental_clip_rectangles(clips) == clip_rectangles(clips)
    assert experimental_transform_rectangles(transforms) == transform_rectangles(transforms)


def test_reference_half_open_geometry() -> None:
    assert clip_rectangles((((-2, -2, 2, 2), (2, 0, 5, 5)),)) == (None,)
    assert transform_rectangles(((-3, -1, 5, 3, -1920, 0, 5, 4, 3, 2),)) == ((-1924, -2, -1913, 5),)
    with pytest.raises(ValueError):
        transform_rectangles(((0, 0, 1, 1, 0, 0, 1, 0, 1, 1),))


@requires_rust
@pytest.mark.parametrize("seed", range(32))
def test_mask_differential_and_actual_pixel_privacy(seed: int) -> None:
    rng = random.Random(seed)
    width, height = 87, 63
    image = Image.frombytes("RGB", (width, height), rng.randbytes(width * height * 3))
    png = io.BytesIO()
    image.save(png, format="PNG")
    crop = PixelBox(x=9, y=7, width=65, height=49)
    masks = tuple(PixelBox(x=x, y=y, width=rng.randrange(1, width - x + 1),
                           height=rng.randrange(1, height - y + 1))
                  for x, y in ((rng.randrange(width), rng.randrange(height)) for _ in range(seed)))
    reference = crop_redacted_png(png.getvalue(), crop, masks)
    candidate = experimental_crop_redacted_png(png.getvalue(), crop, masks)
    with Image.open(io.BytesIO(candidate)) as actual, Image.open(io.BytesIO(reference)) as expected:
        assert actual.tobytes() == expected.tobytes()
        for y in range(crop.height):
            for x in range(crop.width):
                if any(m.x <= x + crop.x < m.x + m.width and m.y <= y + crop.y < m.y + m.height for m in masks):
                    assert actual.getpixel((x, y)) == (0, 0, 0)


@requires_rust
def test_mask_overlap_empty_and_limits() -> None:
    rows = ((0, 0, 2, 1), (1, 0, 3, 2))
    assert experimental_redaction_mask(3, 2, rows) == redaction_mask(3, 2, rows) == bytes([255, 255, 255, 0, 255, 255])
    assert experimental_redaction_mask(1, 1, ()) == b"\x00"
    with pytest.raises(ValueError):
        experimental_redaction_mask(8192, 8192, ())
    with pytest.raises(ValueError):
        experimental_redaction_mask(2, 2, ((0, 0, 3, 1),))


@requires_rust
def test_native_malformed_numeric_buffers() -> None:
    clip = interaction_candidate_kernel("interaction_clip_rects_v1")
    transform = interaction_candidate_kernel("interaction_transform_rects_v1")
    raster = interaction_candidate_kernel("interaction_redaction_mask_v1")
    for kernel, raw in (
        (clip, struct.pack("<8i", 0, 0, 1, 1, -1, -1, 1, 1)),
        (transform, struct.pack("<10i", 0, 0, 1, 1, -1920, 0, 5, 4, 3, 2)),
        (raster, struct.pack("<6I", 2, 2, 0, 0, 2, 2)),
    ):
        for invalid in (raw[:-1], raw + b"x"):
            with pytest.raises(ValueError):
                kernel(invalid)
    with pytest.raises(ValueError):
        raster(struct.pack("<II", 0xffffffff, 0xffffffff))
    with pytest.raises(ValueError):
        transform(struct.pack("<10i", 0, 0, 1, 1, 0, 0, 1, 0, 1, 1))


@pytest.mark.parametrize(
    ("dpi_percent", "num", "den", "monitor", "local_rect", "expected"),
    [
        (100, 1, 1, (0, 0, 1920, 1080), (10, 20, 110, 120), (10, 20, 110, 120)),
        (125, 5, 4, (-1920, -1080, 0, 0), (8, 12, 108, 92), (-1910, -1065, -1785, -965)),
        (150, 3, 2, (-2560, 0, 0, 1440), (10, 20, 110, 120), (-2545, 30, -2395, 180)),
        (200, 2, 1, (1920, -1080, 3840, 0), (15, 25, 65, 75), (1950, -1030, 2050, -930)),
    ],
)
def test_multimonitor_negative_origin_and_dpi_scales_roundtrip(
    dpi_percent: int, num: int, den: int, monitor: tuple[int, int, int, int],
    local_rect: tuple[int, int, int, int], expected: tuple[int, int, int, int],
) -> None:
    assert dpi_percent in {100, 125, 150, 200}
    transformed = transform_rectangles(((*local_rect, monitor[0], monitor[1], num, den, num, den),))
    assert transformed == (expected,)
    clipped = clip_rectangles(((expected, monitor),))
    assert clipped == (expected,)
    # Overlay / outside-monitor rejection (adjacent monitor border is excluded by half-open contract)
    outside = (monitor[2], monitor[1], monitor[2] + 50, monitor[1] + 50)
    assert clip_rectangles(((outside, monitor),)) == (None,)
    if os.getenv("CP_TEST_NATIVE_BACKEND") == "rust":
        assert experimental_transform_rectangles(((*local_rect, monitor[0], monitor[1], num, den, num, den),)) == (expected,)
        assert experimental_clip_rectangles(((expected, monitor),)) == (expected,)
        assert experimental_clip_rectangles(((outside, monitor),)) == (None,)

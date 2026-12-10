"""Read-only redaction qualification; native code sees mask geometry, not pixels."""
from __future__ import annotations

import io
import struct
from collections.abc import Sequence

from PIL import Image, ImageDraw, UnidentifiedImageError

from core.errors import ToolError
from core.interaction.geometry import Rect
from core.interaction.vision import MAX_PIXELS, MAX_PNG_BYTES, PixelBox
from core.native_acceleration import interaction_candidate_kernel


def relative_masks(crop: PixelBox, masks: Sequence[PixelBox]) -> tuple[Rect, ...]:
    if len(masks) > 5000:
        raise ToolError("interaction_vision_budget", "Capture exceeds the vision byte or mask budget.")
    crop = PixelBox.model_validate(crop.model_dump())
    rectangles: list[Rect] = []
    for mask in masks:
        mask = PixelBox.model_validate(mask.model_dump())
        left, t = max(0, mask.x - crop.x), max(0, mask.y - crop.y)
        r, b = min(crop.width, mask.x + mask.width - crop.x), min(crop.height, mask.y + mask.height - crop.y)
        if left < r and t < b:
            rectangles.append((left, t, r, b))
    return tuple(rectangles)


def _validate_mask(width: int, height: int, rectangles: Sequence[Rect]) -> None:
    if (
        type(width) is not int or type(height) is not int or not 1 <= width <= 8192
        or not 1 <= height <= 8192 or width * height > MAX_PIXELS or len(rectangles) > 5000
    ):
        raise ValueError("Invalid redaction dimensions or mask budget")
    for rect in rectangles:
        if len(rect) != 4 or any(type(v) is not int for v in rect):
            raise ValueError("Invalid redaction rectangle")
        left, t, r, b = rect
        if not (0 <= left < r <= width and 0 <= t < b <= height):
            raise ValueError("Redaction rectangle is outside the authorized crop")


def _mask_packet(width: int, height: int, rectangles: Sequence[Rect]) -> bytes:
    _validate_mask(width, height, rectangles)
    data = bytearray(struct.pack("<II", width, height))
    for rect in rectangles:
        data.extend(struct.pack("<4I", *rect))
    return bytes(data)


def redaction_mask(width: int, height: int, rectangles: Sequence[Rect]) -> bytes:
    _validate_mask(width, height, rectangles)
    mask = Image.new("L", (width, height))
    draw = ImageDraw.Draw(mask)
    for left, t, r, b in rectangles:
        draw.rectangle((left, t, r - 1, b - 1), fill=255)
    return mask.tobytes()


def experimental_redaction_mask(width: int, height: int, rectangles: Sequence[Rect]) -> bytes:
    packet = _mask_packet(width, height, rectangles)
    raw = interaction_candidate_kernel("interaction_redaction_mask_v1")(packet)
    if type(raw) is not bytes or len(raw) != width * height:
        raise ValueError("Invalid native redaction plane")
    return raw


def experimental_crop_redacted_png(png: bytes, crop: PixelBox, masks: Sequence[PixelBox] = ()) -> bytes:
    """Compare actual PNG preprocessing without ever exposing an unredacted pixel.

    Production Pillow remains authoritative. Its independent mask is applied
    as well: a candidate that under-masks can never expose extra pixels.
    Any differing mask is rejected, not silently retried.
    """
    if len(png) > MAX_PNG_BYTES or len(masks) > 5000:
        raise ToolError("interaction_vision_budget", "Capture exceeds the vision byte or mask budget.")
    try:
        rectangles = relative_masks(crop, masks)
        with Image.open(io.BytesIO(png)) as image:
            width, height = image.size
            if (image.format != "PNG" or width * height > MAX_PIXELS
                    or crop.x + crop.width > width or crop.y + crop.height > height):
                raise ToolError("interaction_vision_geometry", "Capture does not match the authorized region.")
            result = image.convert("RGB").crop((crop.x, crop.y, crop.x + crop.width, crop.y + crop.height))
            native = experimental_redaction_mask(crop.width, crop.height, rectangles)
            reference = redaction_mask(crop.width, crop.height, rectangles)
            if native != reference:
                raise ToolError("interaction_native_parity", "Redaction candidate differed from the independent reference.")
            result.paste((0, 0, 0), (0, 0, crop.width, crop.height),
                         Image.frombytes("L", (crop.width, crop.height), reference))
            output = io.BytesIO()
            result.save(output, format="PNG")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ToolError("interaction_vision_invalid_image", "Invalid bounded PNG capture.") from None
    data = output.getvalue()
    if len(data) > MAX_PNG_BYTES:
        raise ToolError("interaction_vision_budget", "Redacted capture exceeds the byte limit.")
    return data

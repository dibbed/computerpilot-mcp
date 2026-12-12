"""Synthetic, read-only OCR apartment comparison; not a release qualification."""
from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from core.errors import ToolError
from core.interaction import vision


def run() -> list[dict[str, Any]]:
    if os.name != "nt":
        raise RuntimeError("The synthetic OCR probe requires Windows.")
    image = Image.new("RGB", (600, 180), "white")
    ImageDraw.Draw(image).text((30, 45), "APPLY FIXTURE", fill="black",
                               font=ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts/arial.ttf"), 36))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    png = buf.getvalue()
    crop = vision.PixelBox(x=0, y=0, width=600, height=180)
    original = vision.spawn_owned_process
    rows: list[dict[str, Any]] = []
    # ABBA order reduces simple warm-up/order confounding. Each worker is fresh.
    for apartment in ("Sta", "Mta", "Mta", "Sta"):
        def launch(command: Any, *, mode: str = apartment, **kwargs: Any) -> Any:
            return original([command[0], "-" + mode, *command[1:]], **kwargs)

        started = time.monotonic()
        row: dict[str, Any] = {"apartment": apartment, "iteration": len(rows) + 1}
        with patch.object(vision, "spawn_owned_process", launch):
            try:
                matches, truncated = vision.WindowsOCR._recognize(png, crop, "APPLY FIXTURE", 15)
                row.update(ok=len(matches) == 1 and not truncated, matches=len(matches), truncated=truncated)
            except ToolError as exc:
                if exc.code not in {"interaction_vision_timeout", "interaction_vision_unavailable"}:
                    raise
                # These messages are fixed stage-only diagnostics, not raw stderr.
                row.update(ok=False, code=exc.code, reason=exc.message)
        row["elapsed_seconds"] = round(time.monotonic() - started, 3)
        rows.append(row)
        print(json.dumps(row), flush=True)
    return rows


if __name__ == "__main__":
    run()

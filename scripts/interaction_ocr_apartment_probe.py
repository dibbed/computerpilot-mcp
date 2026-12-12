"""Synthetic, read-only OCR apartment comparison; not a release qualification."""
from __future__ import annotations

import argparse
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


def run(compare_stream: bool = False) -> list[dict[str, Any]]:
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
    modes = ("winrt", "managed", "managed", "winrt") if compare_stream else ("Sta", "Mta", "Mta", "Sta")
    baseline = vision._OCR_SCRIPT
    managed = baseline
    if compare_stream:
        start = baseline.index("Stage 'stream'")
        end = baseline.index("Stage 'decode'", start)
        # Compare Microsoft's managed MemoryStream adapter without writing an image
        # to disk. Keep the same decoder, engine, bounds, timeout and job ownership.
        managed = baseline[:start] + (
            "Stage 'stream'\n"
            "$memory=[System.IO.MemoryStream]::new($bytes,$false)\n"
            "$stream=[System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)\n"
            "$stream.Seek(0)\n"
        ) + baseline[end:]
        managed = managed.replace("$stream.Dispose()", "$stream.Dispose()\n$memory.Dispose()")
    for mode in modes:
        def launch(command: Any, *, apartment: str = "Sta" if compare_stream else mode, **kwargs: Any) -> Any:
            return original([command[0], "-" + apartment, *command[1:]], **kwargs)

        started = time.monotonic()
        row: dict[str, Any] = {"stream" if compare_stream else "apartment": mode, "iteration": len(rows) + 1}
        script = managed if mode == "managed" else baseline
        with patch.object(vision, "spawn_owned_process", launch), patch.object(vision, "_OCR_SCRIPT", script):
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare-stream", action="store_true")
    run(parser.parse_args().compare_stream)

"""Synthetic, read-only OCR apartment comparison; not a release qualification."""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from core.errors import ToolError
from core.interaction import vision

_OCR_SCRIPT = r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
function Stage($name) { [Console]::Error.WriteLine('CP_OCR_STAGE:'+$name) }
Stage 'initialize'
[void][System.Reflection.Assembly]::LoadWithPartialName('System.Runtime.WindowsRuntime')
Stage 'types'
[void][Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
[void][Windows.Storage.Streams.DataWriter,Windows.Storage.Streams,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
Stage 'reflection'
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1
} | Select-Object -First 1
function Wait-Result($operation,$type) {
  $task=$asTask.MakeGenericMethod($type).Invoke($null,@($operation))
  $task.GetAwaiter().GetResult()
}
Stage 'input'
$bytes=[Convert]::FromBase64String([Console]::In.ReadToEnd())
Stage 'stream'
$stream=New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
Stage 'writer'
$writer=New-Object Windows.Storage.Streams.DataWriter($stream)
$writer.WriteBytes($bytes)
Stage 'store'
[void](Wait-Result ($writer.StoreAsync()) ([uint32]))
Stage 'flush'
[void](Wait-Result ($writer.FlushAsync()) ([bool]))
[void]$writer.DetachStream()
$writer.Dispose()
$stream.Seek(0)
Stage 'decode'
$decoder=Wait-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Wait-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
Stage 'engine'
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language('en-US')))
if($null -eq $engine){throw 'OCR language unavailable'}
Stage 'recognize'
$result=Wait-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
Stage 'serialize'
$count=0
$lines=@(foreach($line in $result.Lines){
  $words=@(foreach($word in $line.Words){
    $count++
    if($count -gt 2000){throw 'OCR output budget exceeded'}
    [ordered]@{text=$word.Text;x=$word.BoundingRect.X;y=$word.BoundingRect.Y;w=$word.BoundingRect.Width;h=$word.BoundingRect.Height}
  })
  @{words=$words}
})
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
ConvertTo-Json -Compress -Depth 5 -InputObject $lines
$bitmap.Dispose()
$stream.Dispose()
Stage 'complete'
"""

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
    rows: list[dict[str, Any]] = []
    # ABBA order reduces simple warm-up/order confounding. Each worker is fresh.
    modes = ("winrt", "managed", "managed", "winrt") if compare_stream else ("Sta", "Mta", "Mta", "Sta")
    baseline = _OCR_SCRIPT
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
        started = time.monotonic()
        row: dict[str, Any] = {"stream" if compare_stream else "apartment": mode, "iteration": len(rows) + 1}
        script = managed if mode == "managed" else baseline
        apartment = "Sta" if compare_stream else mode
        exe = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        command = [str(exe), "-" + apartment, "-NoProfile", "-NonInteractive", "-EncodedCommand",
                   base64.b64encode(script.encode("utf-16le")).decode("ascii")]
        try:
            output = vision._run_ocr_command(command, Path(__file__).resolve().parents[1],
                                             base64.b64encode(png), started + 15)
            matches, truncated = vision._parse_ocr_output(output, crop, "APPLY FIXTURE")
            row.update(ok=len(matches) == 1 and not truncated, matches=len(matches), truncated=truncated)
        except ToolError as exc:
            if exc.code not in {"interaction_vision_timeout", "interaction_vision_unavailable"}:
                raise
            row.update(ok=False, code=exc.code, reason=exc.message)
        row["elapsed_seconds"] = round(time.monotonic() - started, 3)
        rows.append(row)
        print(json.dumps(row), flush=True)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare-stream", action="store_true")
    run(parser.parse_args().compare_stream)

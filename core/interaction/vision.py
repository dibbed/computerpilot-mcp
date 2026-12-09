"""Read-only local visual grounding. Candidates never authorize input."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import os
import platform
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal, Protocol

from PIL import Image, ImageDraw, UnidentifiedImageError
from pydantic import Field, model_validator

from core.errors import ToolError
from core.interaction.concurrency import await_settled
from core.interaction.models import Contract, OpaqueId, SurfaceRef
from core.process_ownership import spawn_owned_process

MAX_PIXELS = 4_000_000
MAX_PNG_BYTES = 8_388_608
_MAX_OUTPUT = 1_048_576


class PixelBox(Contract):
    x: Annotated[int, Field(ge=0, le=8192)]
    y: Annotated[int, Field(ge=0, le=8192)]
    width: Annotated[int, Field(gt=0, le=8192)]
    height: Annotated[int, Field(gt=0, le=8192)]

    @model_validator(mode="after")
    def check_area(self) -> PixelBox:
        if self.width * self.height > MAX_PIXELS or self.x + self.width > 8192 or self.y + self.height > 8192:
            raise ValueError("Vision region exceeds its pixel budget")
        return self


class GroundCandidate(Contract):
    box: PixelBox
    label: Annotated[str, Field(min_length=1, max_length=256)]
    confidence: Annotated[float | None, Field(ge=0, le=1, allow_inf_nan=False)] = None


class GroundResult(Contract):
    schema_version: Literal[1] = 1
    surface: SurfaceRef
    snapshot_id: OpaqueId
    revision: Annotated[int, Field(ge=1)]
    coordinate_space: Literal["viewport_css", "window_client_physical"]
    crop: PixelBox
    provider: Annotated[str, Field(min_length=1, max_length=128)]
    provider_revision: Annotated[str, Field(min_length=1, max_length=128)]
    candidates: Annotated[tuple[GroundCandidate, ...], Field(max_length=20)]
    truncated: bool = False
    dispatch_allowed: Literal[False] = False


class GroundingProvider(Protocol):
    name: str
    revision: str

    async def ground(self, png: bytes, crop: PixelBox, target: str, *, timeout_sec: float) -> tuple[tuple[GroundCandidate, ...], bool]: ...


def crop_redacted_png(png: bytes, crop: PixelBox, masks: Sequence[PixelBox] = ()) -> bytes:
    """Bound the decoded image and crop/mask before handing bytes to a provider."""
    if len(png) > MAX_PNG_BYTES or len(masks) > 5000:
        raise ToolError("interaction_vision_budget", "Capture exceeds the vision byte or mask budget.")
    try:
        with Image.open(io.BytesIO(png)) as image:
            width, height = image.size
            if (
                image.format != "PNG" or width * height > MAX_PIXELS
                or crop.x + crop.width > width or crop.y + crop.height > height
            ):
                raise ToolError("interaction_vision_geometry", "Capture does not match the authorized region.")
            result = image.convert("RGB").crop((crop.x, crop.y, crop.x + crop.width, crop.y + crop.height))
            draw = ImageDraw.Draw(result)
            for mask in masks:
                left, top = max(0, mask.x - crop.x), max(0, mask.y - crop.y)
                right = min(crop.width, mask.x + mask.width - crop.x)
                bottom = min(crop.height, mask.y + mask.height - crop.y)
                if left < right and top < bottom:
                    draw.rectangle((left, top, right - 1, bottom - 1), fill="black")
            output = io.BytesIO()
            result.save(output, format="PNG")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ToolError("interaction_vision_invalid_image", "Invalid bounded PNG capture.") from None
    data = output.getvalue()
    if len(data) > MAX_PNG_BYTES:
        raise ToolError("interaction_vision_budget", "Redacted capture exceeds the byte limit.")
    return data


# Fixed trusted worker program. The only input is already-cropped PNG bytes
# over stdin. No raw scripts, paths, credentials or capabilities from a model.
_OCR_SCRIPT = r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[void][System.Reflection.Assembly]::LoadWithPartialName('System.Runtime.WindowsRuntime')
[void][Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
[void][Windows.Storage.Streams.DataWriter,Windows.Storage.Streams,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1
} | Select-Object -First 1
function Wait-Result($operation,$type) {
  $task=$asTask.MakeGenericMethod($type).Invoke($null,@($operation))
  $task.GetAwaiter().GetResult()
}
$bytes=[Convert]::FromBase64String([Console]::In.ReadToEnd())
$stream=New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$writer=New-Object Windows.Storage.Streams.DataWriter($stream)
$writer.WriteBytes($bytes)
[void](Wait-Result ($writer.StoreAsync()) ([uint32]))
[void](Wait-Result ($writer.FlushAsync()) ([bool]))
[void]$writer.DetachStream()
$writer.Dispose()
$stream.Seek(0)
$decoder=Wait-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Wait-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language('en-US')))
if($null -eq $engine){throw 'OCR language unavailable'}
$result=Wait-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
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
"""


class _Word(Contract):
    text: Annotated[str, Field(min_length=1, max_length=256)]
    x: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    y: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    w: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    h: Annotated[float, Field(gt=0, allow_inf_nan=False)]


class _Line(Contract):
    words: Annotated[list[_Word], Field(max_length=2000)]


def _match_lines(lines: list[_Line], crop: PixelBox, target: str) -> tuple[tuple[GroundCandidate, ...], bool]:
    wanted = target.casefold().split()
    if not wanted or len(wanted) > 16:
        raise ToolError("interaction_vision_target", "OCR target must contain 1 to 16 words.")
    candidates: list[GroundCandidate] = []
    for line in lines:
        words = line.words
        for word in words:
            if word.x + word.w > crop.width or word.y + word.h > crop.height:
                raise ToolError("interaction_vision_geometry", "OCR output lies outside the scoped capture.")
        for start in range(len(words) - len(wanted) + 1):
            group = words[start:start + len(wanted)]
            if [word.text.casefold() for word in group] != wanted:
                continue
            if len(candidates) == 20:
                return tuple(candidates), True
            left, top = math.floor(min(w.x for w in group)), math.floor(min(w.y for w in group))
            right, bottom = math.ceil(max(w.x + w.w for w in group)), math.ceil(max(w.y + w.h for w in group))
            candidates.append(GroundCandidate(
                box=PixelBox(x=crop.x + left, y=crop.y + top, width=right-left, height=bottom-top),
                label=target, confidence=None,
            ))
    return tuple(candidates), False


class WindowsOCR:
    """Actual Windows Runtime OCR, local only, currently en-US.

    WinRT does not expose a calibrated word confidence; None is deliberate.
    Absence of the OS language pack is a capability failure, not a fake result.
    """

    name = "windows_winrt_ocr"
    revision = "en-US:" + platform.version()

    @staticmethod
    def _recognize(png: bytes, crop: PixelBox, target: str, timeout_sec: float) -> tuple[tuple[GroundCandidate, ...], bool]:
        if os.name != "nt":
            raise ToolError("interaction_vision_unavailable", "Windows OCR requires Windows and the en-US language pack.")
        if not 0 < timeout_sec <= 15 or not 1 <= len(target) <= 256:
            raise ToolError("interaction_vision_budget", "Invalid OCR target or deadline.")
        # Validate even direct callers, and strip metadata before invoking OCR.
        png = crop_redacted_png(png, PixelBox(x=0, y=0, width=crop.width, height=crop.height))
        exe = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if not exe.is_file():
            raise ToolError("interaction_vision_unavailable", "Windows OCR worker is unavailable.")
        command = [str(exe), "-NoProfile", "-NonInteractive", "-EncodedCommand",
                   base64.b64encode(_OCR_SCRIPT.encode("utf-16le")).decode("ascii")]
        env = {k: v for k, v in os.environ.items() if k.casefold() in {
            "systemroot", "windir", "path", "temp", "tmp", "userprofile", "appdata", "localappdata",
            "programfiles", "programfiles(x86)", "programdata", "homedrive", "homepath", "systemdrive",
        }}
        proc = spawn_owned_process(
            command, cwd=Path(__file__).resolve().parents[2], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=0x08000000, require_native=True,
        )
        try:
            try:
                output, _ = proc.process.communicate(base64.b64encode(png), timeout=timeout_sec)
            except subprocess.TimeoutExpired:
                raise ToolError("interaction_vision_timeout", "Local OCR worker exceeded its deadline.") from None
            if proc.returncode != 0:
                raise ToolError("interaction_vision_unavailable", "Local OCR worker or language capability failed.")
        finally:
            proc.close_ownership()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
        if len(output) > _MAX_OUTPUT:
            raise ToolError("interaction_vision_budget", "OCR output exceeds its byte limit.")
        try:
            raw = json.loads(output)
            if not isinstance(raw, list) or len(raw) > 2000:
                raise ValueError
            lines = [_Line.model_validate(item) for item in raw]
            if sum(len(line.words) for line in lines) > 2000:
                raise ValueError
        except (ValueError, TypeError):
            raise ToolError("interaction_vision_invalid_result", "Local OCR returned invalid bounded output.") from None
        return _match_lines(lines, crop, target)

    async def ground(self, png: bytes, crop: PixelBox, target: str, *, timeout_sec: float) -> tuple[tuple[GroundCandidate, ...], bool]:
        return await await_settled(asyncio.create_task(asyncio.to_thread(self._recognize, png, crop, target, timeout_sec)))

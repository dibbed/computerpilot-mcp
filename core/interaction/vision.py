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
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Literal, Protocol

from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat, UnidentifiedImageError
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


def _ocr_stage(raw: bytes) -> str:
    allowed = {b"initialize", b"types", b"reflection", b"input", b"stream", b"writer", b"store",
               b"flush", b"decode", b"engine", b"recognize", b"serialize", b"complete"}
    prefix = b"CP_OCR_STAGE:"
    stage = "startup"
    for line in raw.splitlines():
        if line.startswith(prefix) and line[len(prefix):] in allowed:
            stage = line[len(prefix):].decode("ascii")
    return stage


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
        deadline = time.monotonic() + timeout_sec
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
        payload = base64.b64encode(png)
        if time.monotonic() >= deadline:
            raise ToolError("interaction_vision_timeout", "Local OCR preparation exceeded its deadline.")
        # Stderr may contain OS errors. Only return fixed stage identifiers,
        # never raw stderr, image text, paths or interpreter diagnostics.
        with tempfile.TemporaryFile() as diagnostic:
            proc = spawn_owned_process(
                command, cwd=Path(__file__).resolve().parents[2], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=diagnostic, creationflags=0x08000000, require_native=True,
            )
            timed_out = False
            output = b""
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout_sec)
                output, _ = proc.process.communicate(payload, timeout=remaining)
                timed_out = time.monotonic() >= deadline
                failed = proc.returncode != 0
            except subprocess.TimeoutExpired:
                timed_out = True
                failed = True
            finally:
                proc.close_ownership()
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        stream.close()
            if timed_out or failed:
                diagnostic.seek(0)
                stage = _ocr_stage(diagnostic.read(8192))
                if timed_out:
                    raise ToolError("interaction_vision_timeout", f"Local OCR worker exceeded its deadline (stage: {stage}).")
                raise ToolError("interaction_vision_unavailable", f"Local OCR worker or language capability failed (stage: {stage}).")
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


def _decode_png_luma(png: bytes, *, max_bytes: int, max_pixels: int) -> tuple[int, int, bytes]:
    if len(png) > max_bytes:
        raise ToolError("interaction_vision_budget", "Capture exceeds the vision byte budget.")
    try:
        with Image.open(io.BytesIO(png)) as img:
            width, height = img.size
            if img.format != "PNG" or width <= 0 or height <= 0 or width * height > max_pixels:
                raise ToolError("interaction_vision_geometry", "Capture geometry is outside supported vision bounds.")
            luma = img.convert("L")
            return width, height, luma.tobytes()
    except ToolError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ToolError("interaction_vision_invalid_image", "Invalid bounded PNG image.") from None


def _coarse_sample_points(tpl_bytes: bytes, tw: int, th: int) -> list[tuple[int, int, int]]:
    min_v, max_v = min(tpl_bytes), max(tpl_bytes)
    span = max_v - min_v
    if span < 16:
        return []
    bg_pole = (tpl_bytes[0] + tpl_bytes[tw - 1] + tpl_bytes[(th - 1) * tw] + tpl_bytes[th * tw - 1]) / 4.0
    fg_all = [i for i, v in enumerate(tpl_bytes) if abs(v - bg_pole) >= span * 0.35]
    bg_all = [i for i, v in enumerate(tpl_bytes) if abs(v - bg_pole) <= span * 0.15]
    if not fg_all:
        return []
    if not bg_all:
        bg_all = [0, tw - 1, (th - 1) * tw, th * tw - 1]
    fg_pts = [fg_all[(k * len(fg_all)) // 8] for k in range(8)]
    bg_pts = [bg_all[(k * len(bg_all)) // 8] for k in range(8)]
    return [(idx % tw, idx // tw, tpl_bytes[idx]) for idx in (*fg_pts, *bg_pts)]


def _scan_luma_scale(
    hay_img: Image.Image, hay: bytes, hw: int, hh: int, tpl_img: Image.Image, min_confidence: float, deadline: float,
) -> list[tuple[PixelBox, float]]:
    tw, th = tpl_img.size
    if tw > hw or th > hh or tw < 4 or th < 4:
        return []
    samples = _coarse_sample_points(tpl_img.tobytes(), tw, th)
    if not samples:
        return []

    coarse_hits: list[tuple[int, int]] = []
    step = max(1, min(tw, th) // 16)
    max_err = int((1.0 - max(0.45, min_confidence - 0.20)) * 255.0 * len(samples))
    for oy in range(0, hh - th + 1, step):
        if time.monotonic() >= deadline:
            raise ToolError("interaction_vision_timeout", "Local icon matcher exceeded its deadline.")
        for ox in range(0, hw - tw + 1, step):
            if sum(abs(hay[(oy + py) * hw + (ox + px)] - pv) for px, py, pv in samples) <= max_err:
                coarse_hits.append((ox, oy))
    if not coarse_hits:
        return []

    matches: list[tuple[PixelBox, float]] = []
    checked: set[tuple[int, int]] = set()
    area = 255.0 * tw * th
    for cx, cy in coarse_hits:
        if time.monotonic() >= deadline:
            raise ToolError("interaction_vision_timeout", "Local icon matcher exceeded its deadline.")
        for oy in range(max(0, cy - step), min(hh - th + 1, cy + step + 1)):
            for ox in range(max(0, cx - step), min(hw - tw + 1, cx + step + 1)):
                if (ox, oy) in checked:
                    continue
                checked.add((ox, oy))
                patch = hay_img.crop((ox, oy, ox + tw, oy + th))
                pmin, pmax = ImageStat.Stat(patch).extrema[0]
                if pmax - pmin < 24:
                    continue
                score = 1.0 - ImageStat.Stat(ImageChops.difference(patch, tpl_img)).sum[0] / area
                if score >= min_confidence:
                    matches.append((PixelBox(x=ox, y=oy, width=tw, height=th), round(score, 4)))
    return matches


def _overlap_iou(a: PixelBox, b: PixelBox) -> float:
    ix0, iy0 = max(a.x, b.x), max(a.y, b.y)
    ix1, iy1 = min(a.x + a.width, b.x + b.width), min(a.y + a.height, b.y + b.height)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    union = a.width * a.height + b.width * b.height - inter
    return inter / union if union > 0 else 0.0


class LocalIconTemplateMatcher:
    """Read-only non-text/icon local visual grounding backed by reviewed Pillow templates.

    Accepts only bounded redacted PNG images, returns calibrated confidence
    scores in [0.0, 1.0], and abstains cleanly when no match meets threshold
    or multiple duplicate icons exist.
    """

    name = "local_icon_template"
    revision = "pillow-template-v1"

    def __init__(
        self,
        templates: Mapping[str, bytes],
        *,
        min_confidence: float = 0.85,
        scales: Sequence[float] = (1.0, 1.25, 1.5, 2.0),
    ) -> None:
        if not 0.0 < min_confidence <= 1.0 or not templates or len(templates) > 32:
            raise ValueError("Invalid icon template configuration")
        self._min_confidence = float(min_confidence)
        self._scales = tuple(s for s in scales if 0.5 <= s <= 4.0)
        if not self._scales:
            raise ValueError("At least one bounded scale is required")
        decoded: dict[str, tuple[Image.Image, Image.Image]] = {}
        for label, raw in templates.items():
            if not 1 <= len(label) <= 256 or len(raw) > 262_144:
                raise ValueError("Invalid bounded template entry")
            w, h, luma_bytes = _decode_png_luma(raw, max_bytes=262_144, max_pixels=256 * 256)
            base_img = Image.frombytes("L", (w, h), luma_bytes)
            inv_img = ImageOps.invert(base_img)
            # Reject flat constant sprites so blank crops cannot falsely match everything
            extrema = base_img.getextrema()
            if extrema[0] == extrema[1]:
                raise ValueError("Template must contain non-constant icon features")
            decoded[label] = (base_img, inv_img)
        self._templates = decoded

    def _recognize(
        self, png: bytes, crop: PixelBox, target: str, timeout_sec: float,
    ) -> tuple[tuple[GroundCandidate, ...], bool]:
        if not 0 < timeout_sec <= 15 or not 1 <= len(target) <= 256:
            raise ToolError("interaction_vision_budget", "Invalid icon target or deadline.")
        if target not in self._templates:
            return (), False
        deadline = time.monotonic() + timeout_sec
        hw, hh, hay = _decode_png_luma(png, max_bytes=MAX_PNG_BYTES, max_pixels=MAX_PIXELS)
        if hw != crop.width or hh != crop.height:
            raise ToolError("interaction_vision_geometry", "Capture dimensions do not match crop bounds.")
        hay_img = Image.frombytes("L", (hw, hh), hay)
        base_img, inv_img = self._templates[target]
        raw_hits: list[tuple[PixelBox, float]] = []
        for scale in self._scales:
            tw = max(4, round(base_img.width * scale))
            th = max(4, round(base_img.height * scale))
            if tw > hw or th > hh or tw * th > 256 * 256:
                continue
            for variant in (base_img, inv_img):
                resized = variant if (tw == variant.width and th == variant.height) else variant.resize((tw, th), Image.Resampling.BILINEAR)
                raw_hits.extend(_scan_luma_scale(hay_img, hay, hw, hh, resized, self._min_confidence, deadline))
        kept: list[tuple[PixelBox, float]] = []
        for box, score in sorted(raw_hits, key=lambda item: (-item[1], item[0].y, item[0].x)):
            if any(_overlap_iou(box, existing[0]) > 0.45 for existing in kept):
                continue
            kept.append((box, score))
            if len(kept) >= 20:
                return tuple(
                    GroundCandidate(
                        box=PixelBox(x=crop.x + b.x, y=crop.y + b.y, width=b.width, height=b.height),
                        label=target, confidence=s,
                    )
                    for b, s in kept
                ), True
        return tuple(
            GroundCandidate(
                box=PixelBox(x=crop.x + b.x, y=crop.y + b.y, width=b.width, height=b.height),
                label=target, confidence=s,
            )
            for b, s in kept
        ), False

    async def ground(
        self, png: bytes, crop: PixelBox, target: str, *, timeout_sec: float,
    ) -> tuple[tuple[GroundCandidate, ...], bool]:
        return await await_settled(asyncio.create_task(asyncio.to_thread(self._recognize, png, crop, target, timeout_sec)))

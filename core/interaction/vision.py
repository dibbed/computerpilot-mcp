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


# Fixed worker source, shipped with the Python module. Only the trusted source
# is compiled. Redacted PNG data is supplied to the resulting worker via stdin,
# never written to a file or passed to the compiler.
_OCR_SOURCE = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Windows.Foundation;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage.Streams;

internal static class OcrWorker {
    const int MaxPng = 8388608;
    const int MaxBase64 = ((MaxPng + 2) / 3) * 4;
    const int MaxWords = 2000;
    const int MaxOutput = 1048576;

    static void Stage(string name) { Console.Error.WriteLine("CP_OCR_STAGE:" + name); }

    static T Wait<T>(IAsyncOperation<T> operation) {
        while (operation.Status == AsyncStatus.Started) Thread.Sleep(2);
        return operation.GetResults();
    }

    static byte[] ReadImage() {
        var input = new char[MaxBase64 + 1];
        int length = 0;
        while (length < input.Length) {
            int read = Console.In.Read(input, length, input.Length - length);
            if (read == 0) break;
            length += read;
        }
        if (length == 0 || length > MaxBase64) throw new InvalidDataException();
        var bytes = Convert.FromBase64CharArray(input, 0, length);
        if (bytes.Length == 0 || bytes.Length > MaxPng) throw new InvalidDataException();
        return bytes;
    }

    static string Recognize(SoftwareBitmap bitmap) {
        Stage("engine");
        var engine = OcrEngine.TryCreateFromLanguage(new Language("en-US"));
        if (engine == null) throw new InvalidOperationException();
        Stage("recognize");
        var result = Wait(engine.RecognizeAsync(bitmap));
        Stage("serialize");
        var lines = new List<object>();
        int count = 0;
        foreach (var line in result.Lines) {
            var words = new List<object>();
            foreach (var word in line.Words) {
                if (++count > MaxWords || word.Text.Length > 256) throw new InvalidDataException();
                var rect = word.BoundingRect;
                words.Add(new { text = word.Text, x = rect.X, y = rect.Y,
                                w = rect.Width, h = rect.Height });
            }
            if (lines.Count >= MaxWords) throw new InvalidDataException();
            lines.Add(new { words = words });
        }
        var serializer = new JavaScriptSerializer { MaxJsonLength = MaxOutput };
        string json = serializer.Serialize(lines);
        if (Encoding.UTF8.GetByteCount(json) > MaxOutput) throw new InvalidDataException();
        return json;
    }

    [STAThread]
    static int Main() {
        try {
            Stage("input");
            var bytes = ReadImage();
            Stage("stream");
            using (var stream = new InMemoryRandomAccessStream()) {
                Stage("writer");
                using (var writer = new DataWriter(stream)) {
                    writer.WriteBytes(bytes);
                    Stage("store");
                    Wait(writer.StoreAsync());
                    Stage("flush");
                    Wait(writer.FlushAsync());
                    writer.DetachStream();
                }
                stream.Seek(0);
                Stage("decode");
                var decoder = Wait(BitmapDecoder.CreateAsync(stream));
                if (decoder.PixelWidth == 0 || decoder.PixelHeight == 0 ||
                    (ulong)decoder.PixelWidth * decoder.PixelHeight > 4000000) return 2;
                using (var bitmap = Wait(decoder.GetSoftwareBitmapAsync())) {
                    Console.OutputEncoding = new UTF8Encoding(false);
                    Console.Write(Recognize(bitmap));
                }
            }
            Stage("complete");
            return 0;
        } catch (Exception) {
            // Fixed stage markers only. Never return exception text or image content
            // outside the bounded OCR response.
            return 1;
        }
    }
}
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


def _ocr_environment() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.casefold() in {
        "systemroot", "windir", "path", "temp", "tmp", "userprofile", "appdata", "localappdata",
        "programfiles", "programfiles(x86)", "programdata", "homedrive", "homepath", "systemdrive",
    }}


def _require_ocr_budget(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise ToolError("interaction_vision_timeout", "Local OCR preparation exceeded its deadline.")


def _run_ocr_command(command: list[str], cwd: Path, payload: bytes | None, deadline: float,
                     *, compiling: bool = False) -> bytes:
    _require_ocr_budget(deadline)
    with tempfile.TemporaryFile() as diagnostic:
        proc = spawn_owned_process(
            command, cwd=cwd, env=_ocr_environment(),
            stdin=subprocess.DEVNULL if compiling else subprocess.PIPE,
            stdout=subprocess.DEVNULL if compiling else subprocess.PIPE,
            stderr=diagnostic, creationflags=0x08000000, require_native=True,
        )
        timed_out = False
        output = b""
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, 0)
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
        if timed_out or time.monotonic() >= deadline or failed:
            diagnostic.seek(0)
            stage = "compile" if compiling else _ocr_stage(diagnostic.read(8192))
            if timed_out or time.monotonic() >= deadline:
                raise ToolError("interaction_vision_timeout", f"Local OCR worker exceeded its deadline (stage: {stage}).")
            raise ToolError("interaction_vision_unavailable", f"Local OCR worker or language capability failed (stage: {stage}).")
    return output or b""


def _compile_ocr_worker(directory: Path, deadline: float) -> Path:
    windir = Path(os.environ["WINDIR"])
    framework = windir / "Microsoft.NET/Framework64/v4.0.30319"
    metadata = windir / "System32/WinMetadata"
    compiler = framework / "csc.exe"
    refs = [framework / name for name in (
        "System.Runtime.WindowsRuntime.dll", "System.Runtime.dll", "System.Threading.Tasks.dll",
        "System.IO.dll", "System.Web.Extensions.dll",
    )]
    refs.extend(metadata / f"Windows.{name}.winmd" for name in (
        "Foundation", "Globalization", "Graphics", "Media", "Storage",
    ))
    if not compiler.is_file() or not all(path.is_file() for path in refs):
        raise ToolError("interaction_vision_unavailable", "Installed Windows OCR compiler or metadata is unavailable.")
    source = directory / "ocr.cs"
    executable = directory / "ocr.exe"
    source.write_text(_OCR_SOURCE, encoding="utf-8")
    command = [str(compiler), "/nologo", "/target:exe", "/platform:x64", f"/out:{executable}",
               *(f"/r:{path}" for path in refs), str(source)]
    _run_ocr_command(command, directory, None, deadline, compiling=True)
    if not executable.is_file():
        raise ToolError("interaction_vision_unavailable", "Windows OCR compiler produced no worker.")
    return executable


def _parse_ocr_output(output: bytes, crop: PixelBox, target: str) -> tuple[tuple[GroundCandidate, ...], bool]:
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


class WindowsOCR:
    """Actual Windows Runtime OCR, local only, currently en-US.

    WinRT does not expose a calibrated word confidence; None is deliberate.
    Absence of the OS language pack or compiler is a capability failure.
    """

    name = "windows_winrt_ocr"
    revision = "compiled-v1:en-US:" + platform.version()

    @staticmethod
    def _recognize(png: bytes, crop: PixelBox, target: str, timeout_sec: float) -> tuple[tuple[GroundCandidate, ...], bool]:
        if os.name != "nt":
            raise ToolError("interaction_vision_unavailable", "Windows OCR requires Windows and the en-US language pack.")
        if not 0 < timeout_sec <= 15 or not 1 <= len(target) <= 256:
            raise ToolError("interaction_vision_budget", "Invalid OCR target or deadline.")
        deadline = time.monotonic() + timeout_sec
        png = crop_redacted_png(png, PixelBox(x=0, y=0, width=crop.width, height=crop.height))
        payload = base64.b64encode(png)
        _require_ocr_budget(deadline)
        # A fresh user-private temporary directory avoids a persistent executable
        # cache, cross-run replacement, and stale compiler/metadata results.
        with tempfile.TemporaryDirectory(prefix="cp-ocr-") as directory:
            root = Path(directory)
            executable = _compile_ocr_worker(root, deadline)
            output = _run_ocr_command([str(executable)], root, payload, deadline)
        _require_ocr_budget(deadline)
        return _parse_ocr_output(output, crop, target)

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

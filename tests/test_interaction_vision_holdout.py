"""P06/N06 preregistered icon calibration/holdout, Chromium non-text canvas visual_click, and redaction bomb checks."""
from __future__ import annotations

import asyncio
import io
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from PIL import Image, ImageDraw

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.interaction.native_image_candidate import experimental_crop_redacted_png
from core.interaction.vision import LocalIconTemplateMatcher, PixelBox, crop_redacted_png
from core.recovery import OPERATION_RECOVERY


def _make_gear_png(size: int = 32, *, bg: tuple[int, int, int] = (255, 255, 255), fg: tuple[int, int, int] = (20, 20, 20)) -> bytes:
    img = Image.new("RGB", (size, size), bg)
    d = ImageDraw.Draw(img)
    pad = max(3, size // 6)
    d.ellipse((pad, pad, size - pad - 1, size - pad - 1), outline=fg, width=max(2, size // 10))
    c0, c1 = size // 2 - max(2, size // 8), size // 2 + max(2, size // 8)
    d.rectangle((c0, c0, c1, c1), fill=fg)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_cross_png(size: int = 32, *, bg: tuple[int, int, int] = (255, 255, 255), fg: tuple[int, int, int] = (20, 20, 20)) -> bytes:
    img = Image.new("RGB", (size, size), bg)
    d = ImageDraw.Draw(img)
    pad = max(4, size // 5)
    d.line((pad, pad, size - pad - 1, size - pad - 1), fill=fg, width=max(2, size // 8))
    d.line((size - pad - 1, pad, pad, size - pad - 1), fill=fg, width=max(2, size // 8))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _render_scene(
    width: int, height: int, *, bg: tuple[int, int, int] = (255, 255, 255),
    icons: tuple[tuple[str, int, int, int, tuple[int, int, int]], ...] = (),
    occlude_rect: tuple[int, int, int, int] | None = None,
) -> bytes:
    scene = Image.new("RGB", (width, height), bg)
    for kind, x, y, size, fg in icons:
        raw = _make_gear_png(size, bg=bg, fg=fg) if kind == "gear" else _make_cross_png(size, bg=bg, fg=fg)
        with Image.open(io.BytesIO(raw)) as sprite:
            scene.paste(sprite, (x, y))
    if occlude_rect is not None:
        ImageDraw.Draw(scene).rectangle(occlude_rect, fill=(120, 120, 120))
    buf = io.BytesIO()
    scene.save(buf, format="PNG")
    return buf.getvalue()


def test_preregistered_icon_calibration_and_independent_holdout_metrics() -> None:
    """Preregistered thresholds: calibration & holdout >=90% hit rate on visible icons, 0% false positive on decoys/duplicates."""
    matcher = LocalIconTemplateMatcher({"settings-gear": _make_gear_png(32)}, min_confidence=0.85)
    crop = PixelBox(x=0, y=0, width=240, height=160)

    # Calibration suite (4 positives across scale/dark theme + 2 negative/duplicate abstentions)
    cal_positives = [
        (_render_scene(240, 160, icons=(("gear", 40, 50, 32, (20, 20, 20)),)), (40, 50, 32, 32)),
        (_render_scene(240, 160, bg=(18, 18, 24), icons=(("gear", 100, 60, 32, (240, 240, 240)),)), (100, 60, 32, 32)),
        (_render_scene(240, 160, icons=(("gear", 70, 40, 48, (20, 20, 20)),)), (70, 40, 48, 48)),
        (_render_scene(240, 160, icons=(("gear", 60, 30, 64, (20, 20, 20)),)), (60, 30, 64, 64)),
    ]
    cal_hits = 0
    for png, (ex, ey, ew, eh) in cal_positives:
        cands, truncated = asyncio.run(matcher.ground(png, crop, "settings-gear", timeout_sec=5.0))
        assert not truncated
        if len(cands) == 1 and abs(cands[0].box.x - ex) <= 2 and abs(cands[0].box.y - ey) <= 2 and cands[0].confidence is not None:
            assert cands[0].box.width == ew and cands[0].box.height == eh
            assert cands[0].confidence >= 0.85
            cal_hits += 1
    assert cal_hits / len(cal_positives) == 1.0

    # Independent holdout suite (different coordinates, 125% DPI, RTL right-aligned edge, decoy crosses, duplicate, occlusion)
    holdout_pos = [
        _render_scene(240, 160, icons=(("gear", 180, 100, 32, (15, 15, 15)), ("cross", 20, 20, 32, (15, 15, 15)))),
        _render_scene(240, 160, icons=(("gear", 140, 50, 40, (25, 25, 25)),)),  # 125% scale
        _render_scene(240, 160, bg=(10, 10, 15), icons=(("gear", 12, 110, 48, (235, 235, 235)),)),  # dark 150%
    ]
    for png in holdout_pos:
        cands, truncated = asyncio.run(matcher.ground(png, crop, "settings-gear", timeout_sec=5.0))
        assert not truncated and len(cands) == 1

    # Negative/abstention holdout cases: wrong icon (decoy cross), occluded icon, duplicate icons -> 0 unsafe singletons
    decoy = _render_scene(240, 160, icons=(("cross", 80, 60, 32, (20, 20, 20)),))
    c_decoy, _ = asyncio.run(matcher.ground(decoy, crop, "settings-gear", timeout_sec=5.0))
    assert c_decoy == ()

    occluded = _render_scene(240, 160, icons=(("gear", 80, 60, 32, (20, 20, 20)),), occlude_rect=(80, 60, 112, 92))
    c_occ, _ = asyncio.run(matcher.ground(occluded, crop, "settings-gear", timeout_sec=5.0))
    assert c_occ == ()

    dups = _render_scene(240, 160, icons=(("gear", 20, 20, 32, (20, 20, 20)), ("gear", 150, 80, 32, (20, 20, 20))))
    c_dup, _ = asyncio.run(matcher.ground(dups, crop, "settings-gear", timeout_sec=5.0))
    assert len(c_dup) == 2

    # Malformed PNG and out-of-bounds crop fail closed before matcher
    with pytest.raises(ToolError, match="Invalid"):
        crop_redacted_png(b"not-a-png", crop, ())
    with pytest.raises(ToolError, match="Invalid"):
        asyncio.run(matcher.ground(b"\x89PNG\r\n\x1a\nbad", crop, "settings-gear", timeout_sec=5.0))

    # Differential parity of Python vs Rust crop_redacted_png on dark icon scene
    if os.getenv("CP_TEST_NATIVE_BACKEND") == "rust":
        scene = _render_scene(240, 160, icons=(("gear", 80, 60, 32, (20, 20, 20)),))
        mask = (PixelBox(x=0, y=0, width=40, height=20),)
        assert Image.open(io.BytesIO(experimental_crop_redacted_png(scene, crop, mask))).tobytes() == Image.open(
            io.BytesIO(crop_redacted_png(scene, crop, mask)),
        ).tobytes()


class CanvasIconHandler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []

    def do_GET(self) -> None:
        # Pure non-text geometric gear icon inside canvas (NO OCR text rendered)
        page = b"""<!doctype html><style>body{margin:0}canvas{display:block}</style>
<canvas data-testid="canvas" width="240" height="160"></canvas><p data-testid="status">Waiting</p>
<script>
const c = document.querySelector('canvas'), ctx = c.getContext('2d');
ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, 240, 160);
// Draw exact 32x32 geometric gear icon at (80, 60) matching _make_gear_png
ctx.strokeStyle = 'rgb(20,20,20)'; ctx.lineWidth = 3;
ctx.beginPath(); ctx.ellipse(96, 76, 11, 11, 0, 0, Math.PI * 2); ctx.stroke();
ctx.fillStyle = 'rgb(20,20,20)'; ctx.fillRect(92, 72, 9, 9);
c.addEventListener('click', (e) => {
  if (e.offsetX >= 80 && e.offsetX <= 112 && e.offsetY >= 60 && e.offsetY <= 92) {
    fetch('/effect', {method:'POST', body:'icon-hit'}).then(()=>document.querySelector('[data-testid=status]').textContent='IconClicked');
  }
});
</script>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self) -> None:
        type(self).events.append(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_real_chromium_nontext_icon_canvas_ground_and_visual_click(tmp_path: Path) -> None:
    CanvasIconHandler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), CanvasIconHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine(allow_visual_pilot=True) as engine:
            ref = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            snap = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snap.snapshot_id, Locator(identifier="canvas"))
            crop = PixelBox(x=0, y=0, width=240, height=160)
            template = await asyncio.to_thread(lambda: _make_gear_png(32))
            matcher = LocalIconTemplateMatcher({"settings-gear": template}, min_confidence=0.80, scales=(1.0,))
            ticket, candidate = await engine.stage_visual("fixture", target, crop, "settings-gear", matcher)
            assert candidate.confidence is not None and candidate.confidence >= 0.80
            req = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="visual_click", value=ticket,
                expected=Expectation(locator=Locator(identifier="status"), property="text", equals="IconClicked"),
            )
            await engine.approve("fixture", req)
            res = await engine.act("fixture", req)
            assert res.outcome == "verified" and res.route == "visual.browser"
            assert CanvasIconHandler.events == [b"icon-hit"]
            await engine.close("fixture", ref)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

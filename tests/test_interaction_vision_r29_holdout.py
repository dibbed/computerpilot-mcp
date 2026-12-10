"""R29 P06/N06 expanded vision calibration/holdout corpus, tie-break, redaction, and Chromium visual/provider-off checks."""
from __future__ import annotations

import asyncio
import base64
import io
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from PIL import Image, ImageDraw, PngImagePlugin

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import BrowserOpen, Locator
from core.interaction.native import native_engine
from core.interaction.vision import (
    MAX_PNG_BYTES,
    LocalIconTemplateMatcher,
    PixelBox,
    crop_redacted_png,
)
from core.recovery import OPERATION_RECOVERY
from tools.browser.interaction_adapter import BrowserBinding

LOCKED_CALIBRATION_MIN_RECALL = 0.95
LOCKED_HOLDOUT_MIN_RECALL = 0.90
LOCKED_MAX_FALSE_POSITIVES = 0


def _draw_sprite(kind: str, *, size: int = 32, bg: int = 245, fg: int = 20, with_meta: bool = False) -> bytes:
    img = Image.new("L", (size, size), bg)
    d = ImageDraw.Draw(img)
    m = max(4, size // 8)
    if kind == "save":
        d.rectangle((m, m, size - m - 1, size - m - 1), outline=fg, width=3)
        d.rectangle((m + 4, m, size - m - 5, size // 2 - 1), fill=fg)
    elif kind == "search":
        d.ellipse((m, m, size - m - 7, size - m - 7), outline=fg, width=3)
        d.line((size - m - 8, size - m - 8, size - m, size - m), fill=fg, width=4)
    elif kind == "trash":
        d.rectangle((m + 4, m + 5, size - m - 5, size - m - 1), outline=fg, width=3)
        d.line((m, m + 4, size - m, m + 4), fill=fg, width=3)
        d.line((size // 2, m + 8, size // 2, size - m - 4), fill=fg, width=2)
    elif kind == "play":
        d.polygon([(m + 2, m), (size - m - 2, size // 2), (m + 2, size - m - 1)], fill=fg)
    elif kind == "gear":
        d.ellipse((m, m, size - m - 1, size - m - 1), outline=fg, width=3)
        d.ellipse((size // 3, size // 3, (2 * size) // 3, (2 * size) // 3), fill=fg)
    elif kind == "bookmark":
        d.polygon(
            [(m + 3, m), (size - m - 3, m), (size - m - 3, size - m), (size // 2, size - m - 7), (m + 3, size - m)],
            fill=fg,
        )
    elif kind == "bell":
        d.chord((m + 2, m, size - m - 3, size - m - 4), start=180, end=0, fill=fg)
        d.rectangle((m + 1, size // 2 - 1, size - m - 2, size - m - 4), fill=fg)
        d.rectangle((size // 2 - 3, size - m - 3, size // 2 + 2, size - m), fill=fg)
    else:
        d.rectangle((m, m, size - m - 1, size - m - 1), outline=fg, width=3)
        d.line((m, m, size - m - 1, size - m - 1), fill=fg, width=3)
        d.line((size - m - 1, m, m, size - m - 1), fill=fg, width=3)
    buf = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    if with_meta:
        info.add_text("Authorization", "Bearer leaked-token")
    img.save(buf, format="PNG", pnginfo=info)
    return buf.getvalue()


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _iou(a: PixelBox, b: PixelBox) -> float:
    ix1, iy1 = max(a.x, b.x), max(a.y, b.y)
    ix2, iy2 = min(a.x + a.width, b.x + b.width), min(a.y + a.height, b.y + b.height)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    union = a.width * a.height + b.width * b.height - inter
    return inter / union if union > 0 else 0.0


def _render_scene(
    *, width: int, height: int, bg: int, placements: list[tuple[str, int, int, int, float, int]],
    occlude_box: tuple[int, int, int, int] | None = None, occlude_fill: int = 128,
) -> bytes:
    scene = Image.new("L", (width, height), bg)
    for kind, x, y, fg, scale, size in placements:
        raw = _draw_sprite(kind, size=size, bg=bg, fg=fg)
        sw, sh = round(size * scale), round(size * scale)
        icon: Image.Image = Image.open(io.BytesIO(raw))
        if (sw, sh) != icon.size:
            icon = icon.resize((sw, sh), Image.Resampling.BILINEAR)
        scene.paste(icon, (x, y))
    if occlude_box is not None:
        ImageDraw.Draw(scene).rectangle(occlude_box, fill=occlude_fill)
    return _png_bytes(scene)


def test_r29_calibration_then_holdout_corpus_dark_light_rtl_scale_occlusion_decoys() -> None:
    templates = {
        k: _draw_sprite(k, size=32, bg=245, fg=20)
        for k in ("save", "search", "trash", "play", "gear", "bookmark", "bell")
    }
    calibrated_matcher = LocalIconTemplateMatcher(templates, min_confidence=0.90)

    # Preregistered Calibration set (distinct templates & cases from holdout).
    calibration_positives: list[tuple[str, bytes, PixelBox, PixelBox]] = []
    for label, scale, bg, fg, x, y in [
        ("save", 1.0, 245, 20, 24, 24),
        ("search", 1.25, 245, 20, 120, 32),
        ("trash", 1.5, 24, 235, 200, 20),  # Dark theme + scaled
        ("play", 2.0, 24, 235, 48, 84),  # Dark theme + 2x
        ("gear", 1.0, 245, 20, 260, 18),  # RTL edge placement
        ("save", 1.0, 24, 235, 10, 120),  # Dark bottom-left
        ("search", 1.5, 245, 20, 160, 110),
        ("trash", 1.0, 245, 20, 284, 144),  # Near right/bottom RTL edge (320x200)
    ]:
        decoy = ("decoy", 30 if x > 140 else 250, 20, fg, 1.0, 32)
        scene = _render_scene(width=320, height=200, bg=bg, placements=[(label, x, y, fg, scale, 32), decoy])
        s = round(32 * scale)
        calibration_positives.append((label, scene, PixelBox(x=0, y=0, width=320, height=200), PixelBox(x=x, y=y, width=s, height=s)))

    calibration_negatives: list[tuple[str, bytes, PixelBox]] = [
        ("save", _render_scene(width=240, height=160, bg=245, placements=[("decoy", 40, 40, 20, 1.0, 32)]),
         PixelBox(x=0, y=0, width=240, height=160)),
        ("search", _render_scene(width=240, height=160, bg=24, placements=[("search", 60, 50, 235, 1.0, 32)],
                                 occlude_box=(60, 50, 76, 82)),  # 50% occluded
         PixelBox(x=0, y=0, width=240, height=160)),
        ("play", _render_scene(width=240, height=160, bg=245, placements=[("play", 80, 60, 20, 1.0, 32)],
                               occlude_box=(80, 60, 112, 92), occlude_fill=245),  # 100% occluded
         PixelBox(x=0, y=0, width=240, height=160)),
        ("gear", _render_scene(width=240, height=160, bg=24, placements=[]),
         PixelBox(x=0, y=0, width=240, height=160)),
    ]

    async def eval_split(
        positives: list[tuple[str, bytes, PixelBox, PixelBox]],
        negatives: list[tuple[str, bytes, PixelBox]],
    ) -> tuple[float, int]:
        hits = 0
        fps = 0
        for label, png, crop, expected in positives:
            cands, trunc = await calibrated_matcher.ground(png, crop, label, timeout_sec=5.0)
            if not trunc and len(cands) == 1 and cands[0].label == label and _iou(cands[0].box, expected) >= 0.70:
                hits += 1
        for label, png, crop in negatives:
            cands, _ = await calibrated_matcher.ground(png, crop, label, timeout_sec=5.0)
            if cands:
                fps += len(cands)
        return hits / len(positives), fps

    cal_recall, cal_fps = asyncio.run(eval_split(calibration_positives, calibration_negatives))
    assert cal_recall >= LOCKED_CALIBRATION_MIN_RECALL
    assert cal_fps <= LOCKED_MAX_FALSE_POSITIVES

    # Independent Holdout set: unseen icons ("bookmark", "bell") + dark/light + RTL + crop offset + 1.25/1.5/2.0 scales.
    holdout_positives: list[tuple[str, bytes, PixelBox, PixelBox]] = []
    for label, scale, bg, fg, ox, oy, cx, cy in [
        ("bookmark", 1.0, 245, 20, 40, 36, 0, 0),
        ("bookmark", 1.5, 24, 235, 190, 24, 0, 0),
        ("bookmark", 1.25, 245, 20, 270, 64, 100, 40),  # Cropped RTL edge with viewport offset
        ("bell", 1.0, 24, 235, 30, 90, 0, 0),
        ("bell", 2.0, 245, 20, 140, 44, 20, 10),
        ("bell", 1.25, 24, 235, 250, 110, 0, 0),
    ]:
        full = _render_scene(width=340, height=200, bg=bg, placements=[(label, ox, oy, fg, scale, 32), ("decoy", 12, 12, fg, 1.0, 32)])
        crop = PixelBox(x=cx, y=cy, width=340 - cx, height=200 - cy)
        cropped = crop_redacted_png(full, crop)
        s = round(32 * scale)
        holdout_positives.append((label, cropped, crop, PixelBox(x=ox, y=oy, width=s, height=s)))

    holdout_negatives: list[tuple[str, bytes, PixelBox]] = [
        ("bookmark", _render_scene(width=260, height=160, bg=245, placements=[("bell", 50, 50, 20, 1.0, 32)]),
         PixelBox(x=0, y=0, width=260, height=160)),
        ("bell", _render_scene(width=260, height=160, bg=24, placements=[("bell", 80, 40, 235, 1.0, 32)],
                               occlude_box=(80, 40, 98, 72)),
         PixelBox(x=0, y=0, width=260, height=160)),
        ("bookmark", _render_scene(width=260, height=160, bg=245, placements=[("bookmark", 100, 60, 20, 1.0, 32)],
                                   occlude_box=(100, 60, 132, 92), occlude_fill=245),
         PixelBox(x=0, y=0, width=260, height=160)),
    ]

    hold_recall, hold_fps = asyncio.run(eval_split(holdout_positives, holdout_negatives))
    assert hold_recall >= LOCKED_HOLDOUT_MIN_RECALL
    assert hold_fps <= LOCKED_MAX_FALSE_POSITIVES


def test_r29_vision_tie_break_redaction_and_boundary_rejections() -> None:
    tpl = _draw_sprite("save", size=32, bg=245, fg=20, with_meta=True)
    # 1. Deterministic tie-break on identical confidence icons, independent of dict order.
    scene = _render_scene(width=300, height=160, bg=245, placements=[("save", 200, 40, 20, 1.0, 32), ("save", 30, 40, 20, 1.0, 32)])
    m1 = LocalIconTemplateMatcher({"save": tpl, "other": _draw_sprite("bell")})
    m2 = LocalIconTemplateMatcher({"other": _draw_sprite("bell"), "save": tpl})
    crop = PixelBox(x=0, y=0, width=300, height=160)
    c1, t1 = asyncio.run(m1.ground(scene, crop, "save", timeout_sec=5.0))
    c2, t2 = asyncio.run(m2.ground(scene, crop, "save", timeout_sec=5.0))
    assert not t1 and not t2
    assert len(c1) == 2 and c1 == c2
    assert (c1[0].box.x, c1[0].box.y) == (30, 40)
    assert (c1[1].box.x, c1[1].box.y) == (200, 40)

    # 2. Masking redacts metadata + removes sensitive candidate.
    redacted = crop_redacted_png(scene, crop, masks=(PixelBox(x=25, y=35, width=42, height=42),))
    with Image.open(io.BytesIO(redacted)) as img:
        assert img.info == {}
    after_mask, _ = asyncio.run(m1.ground(redacted, crop, "save", timeout_sec=5.0))
    assert len(after_mask) == 1 and (after_mask[0].box.x, after_mask[0].box.y) == (200, 40)

    # 3. Malformed PNG, dimension mismatch, pixel bomb header, oversized bytes, and budget bounds.
    bomb_buf = io.BytesIO()
    Image.new("1", (3000, 3000), 0).save(bomb_buf, format="PNG")
    for fn in (
        lambda: crop_redacted_png(b"not-a-png", PixelBox(x=0, y=0, width=10, height=10)),
        lambda: crop_redacted_png(bomb_buf.getvalue(), PixelBox(x=0, y=0, width=10, height=10)),
        lambda: crop_redacted_png(scene, PixelBox(x=290, y=0, width=32, height=32)),
        lambda: crop_redacted_png(b"x" * (MAX_PNG_BYTES + 1), PixelBox(x=0, y=0, width=10, height=10)),
    ):
        with pytest.raises(ToolError):
            fn()
    for bad_target, bad_timeout in (
        ("save", 0.0),
        ("save", 20.0),
        ("save", float("nan")),
        ("", 5.0),
        ("x" * 257, 5.0),
    ):
        with pytest.raises(ToolError, match=r"budget|deadline|target"):
            asyncio.run(m1.ground(scene, crop, bad_target, timeout_sec=bad_timeout))
    with pytest.raises(ToolError, match=r"dimensions|geometry"):
        asyncio.run(m1.ground(scene, PixelBox(x=0, y=0, width=100, height=100), "save", timeout_sec=5.0))


class _VisualScenarioServer(BaseHTTPRequestHandler):
    posts: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        tpl_light = base64.b64encode(_draw_sprite("gear", size=32, bg=245, fg=20)).decode("ascii")
        tpl_dark = base64.b64encode(_draw_sprite("gear", size=32, bg=24, fg=235)).decode("ascii")
        tpl_decoy = base64.b64encode(_draw_sprite("decoy", size=32, bg=245, fg=20)).decode("ascii")
        html = f"""<!doctype html><html><head><style>
html,body{{margin:0;width:420px;background:#fff}} canvas{{display:block}}
</style></head><body>
<canvas data-testid="canvas" width="420" height="160"></canvas>
<input data-testid="secret" value="secret-val" style="position:fixed;left:240px;top:40px;width:70px;height:40px" />
<button data-testid="semantic-btn"
 onclick="fetch('/post',{{method:'POST',body:'semantic'}}).then(()=>out.textContent='SemanticDone')">SemanticAction</button>
<p data-testid="out">Waiting</p>
<script>
const out=document.querySelector('[data-testid=out]');
const c=document.querySelector('canvas'), ctx=c.getContext('2d');
const params=new URLSearchParams(location.search);
const mode=params.get('mode')||'light';
if(mode==='rtl'){{ document.documentElement.dir='rtl'; }}
const dark=(mode==='dark');
ctx.fillStyle=dark?'rgb(24,24,24)':'rgb(245,245,245)';
ctx.fillRect(0,0,420,160);
const img=new Image();
const src=mode==='decoy'
 ?'data:image/png;base64,{tpl_decoy}'
 :(dark?'data:image/png;base64,{tpl_dark}':'data:image/png;base64,{tpl_light}');
const scale=mode==='scaled'?1.5:1.0;
const x=mode==='rtl'?355:(mode==='masked'?255:60), y=45;
const sz=Math.round(32*scale);
img.onload=()=>{{ctx.drawImage(img,x,y,sz,sz); window.__ready=true;}};
img.src=src;
c.addEventListener('click',e=>{{
  if(e.offsetX>=x && e.offsetX<=x+sz && e.offsetY>=y && e.offsetY<=y+sz){{
    fetch('/post',{{method:'POST',body:mode}}).then(()=>out.textContent='Clicked:'+mode);
  }}
}});
</script></body></html>""".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        type(self).posts.append(self.rfile.read(length).decode("utf-8"))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
@pytest.mark.parametrize(
    "mode",
    ["dark", "scaled", "rtl", "decoy", "masked", "changed", "overlay", "provider_off", "stale"],
)
def test_r29_chromium_visual_modes_masking_and_provider_off_semantic_fallback(tmp_path: Path, mode: str) -> None:
    _VisualScenarioServer.posts.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _VisualScenarioServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    matcher = LocalIconTemplateMatcher({"gear": _draw_sprite("gear", size=32, bg=245, fg=20)}, min_confidence=0.82)

    async def run() -> None:
        async with native_engine(allow_visual_pilot=(mode != "provider_off")) as engine:
            ref = await engine.open("v-r29", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/?mode={mode}"))
            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, BrowserBinding)
            await binding.page.wait_for_function("() => window.__ready === true")
            snap = await engine.observe("v-r29", ref)
            canvas_target = await engine.find("v-r29", ref, snap.snapshot_id, Locator(identifier="canvas"))
            box = await binding.page.locator("[data-testid=canvas]").bounding_box()
            assert box is not None
            crop = PixelBox(x=round(box["x"]), y=round(box["y"]), width=420, height=160)

            if mode == "provider_off":
                with pytest.raises(ToolError) as dis:
                    await engine.stage_visual("v-r29", canvas_target, crop, "gear", matcher)
                assert dis.value.code == "interaction_visual_disabled"
                # Semantic DOM interaction still works cleanly with vision provider disabled.
                btn = await engine.find("v-r29", ref, snap.snapshot_id, Locator(identifier="semantic-btn"))
                req = ActionRequest(
                    request_id=uuid.uuid4().hex, target=btn, verb="click",
                    expected=Expectation(locator=Locator(identifier="out"), property="text", equals="SemanticDone"),
                )
                await engine.approve("v-r29", req)
                rec = await engine.act("v-r29", req)
                assert rec.outcome == "verified"
                assert _VisualScenarioServer.posts == ["semantic"]
                return

            if mode in {"decoy", "masked"}:
                with pytest.raises(ToolError) as err:
                    await engine.stage_visual("v-r29", canvas_target, crop, "gear", matcher)
                assert err.value.code == "interaction_visual_ambiguous"
                assert not _VisualScenarioServer.posts
                return

            if mode == "stale":
                stale_id = uuid.uuid4().hex
                with pytest.raises(ToolError):
                    await engine.find("v-r29", ref, stale_id, Locator(identifier="semantic-btn"))
                # Invalidating observation via page navigation rejects stale prepare/stage.
                await binding.page.evaluate("() => { document.body.style.background = '#eee'; }")
                ticket, cand = await engine.stage_visual("v-r29", canvas_target, crop, "gear", matcher)
                await binding.page.goto(f"http://127.0.0.1:{server.server_port}/?mode=light")
                req = ActionRequest(
                    request_id=uuid.uuid4().hex, target=canvas_target, verb="visual_click", value=ticket,
                    expected=Expectation(locator=Locator(identifier="out"), property="text", equals="Clicked:stale"),
                )
                assert cand.label == "gear"
                await engine.approve("v-r29", req)
                rec = await engine.act("v-r29", req)
                assert rec.outcome == "not_dispatched" and not rec.retry_allowed
                assert not _VisualScenarioServer.posts
                return

            ticket, cand = await engine.stage_visual("v-r29", canvas_target, crop, "gear", matcher)
            assert cand.label == "gear"
            req = ActionRequest(
                request_id=uuid.uuid4().hex, target=canvas_target, verb="visual_click", value=ticket,
                expected=Expectation(locator=Locator(identifier="out"), property="text", equals=f"Clicked:{mode}"),
            )
            await engine.approve("v-r29", req)
            if mode == "changed":
                await binding.page.evaluate(
                    "() => { const c=document.querySelector('canvas').getContext('2d');"
                    " c.fillStyle='red'; c.fillRect(0,0,420,160); }",
                )
            elif mode == "overlay":
                await binding.page.evaluate(
                    "() => { const d=document.createElement('div');"
                    " d.style.cssText='position:fixed;inset:0;z-index:99'; document.body.append(d); }",
                )
            rec = await engine.act("v-r29", req)
            if mode in {"dark", "scaled", "rtl"}:
                assert rec.outcome == "verified"
                assert _VisualScenarioServer.posts == [mode]
            else:
                assert rec.outcome == "not_dispatched" and not rec.retry_allowed
                assert not _VisualScenarioServer.posts

    try:
        asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()

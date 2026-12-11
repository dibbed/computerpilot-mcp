"""Opt-in local canvas pilot: reviewed OCR, exact pixels and native hit test.

Only the trusted embedding host may stage evidence. No arbitrary selectors,
screen coordinates, raw-input fallback, network provider or durable replay.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Any

from core.interaction.engine import NotDispatched
from core.interaction.vision import GroundCandidate, PixelBox


@dataclass(frozen=True)
class VisualBinding:
    ticket: str
    crop: PixelBox
    candidate: GroundCandidate
    png_sha256: str
    provider: str
    provider_revision: str
    url: str
    expires: float


def validate_candidate(crop: PixelBox, candidate: GroundCandidate, label: str) -> None:
    box = candidate.box
    if (
        candidate.label != label
        or box.x < crop.x or box.y < crop.y
        or box.x + box.width > crop.x + crop.width or box.y + box.height > crop.y + crop.height
    ):
        raise NotDispatched("interaction_vision_geometry", "Grounding result does not match the authorized region.")


async def hit_test(handle: Any, crop: PixelBox, candidate: GroundCandidate) -> tuple[float, float]:
    box = candidate.box
    result = await handle.evaluate("""(el, args) => {
        if (!(el instanceof HTMLCanvasElement) || el.getRootNode() !== document ||
            !el.isConnected || el.closest('[hidden],[aria-hidden=true],[inert],[contenteditable]') ||
            el.getAttribute('aria-disabled') === 'true' || visualViewport.scale !== 1) return null;
        const r=el.getBoundingClientRect(), style=getComputedStyle(el), c=args.crop, b=args.box;
        if (style.transform !== 'none' || style.pointerEvents === 'none' ||
            style.visibility !== 'visible' || style.display === 'none' ||
            c.x < r.left || c.y < r.top || c.x+c.width > r.right || c.y+c.height > r.bottom ||
            r.left<0 || r.top<0 || r.right>innerWidth || r.bottom>innerHeight) return null;
        const x=b.x+b.width/2, y=b.y+b.height/2;
        for (const [px,py] of [[x,y],[b.x,b.y],[b.x+b.width-1,b.y],
                              [b.x,b.y+b.height-1],[b.x+b.width-1,b.y+b.height-1]]) {
            if (document.elementFromPoint(px,py) !== el) return null;
        }
        // Playwright position is relative to the padding box. For this pilot
        // reject all nonzero border/padding and ancestor transforms.
        for (const k of ['borderTopWidth','borderRightWidth','borderBottomWidth','borderLeftWidth',
                         'paddingTop','paddingRight','paddingBottom','paddingLeft'])
            if (parseFloat(style[k])!==0) return null;
        for (let p=el.parentElement;p;p=p.parentElement)
            if (getComputedStyle(p).transform !== 'none') return null;
        return [x-r.left,y-r.top];
    }""", {"crop": crop.model_dump(), "box": box.model_dump()})
    if not isinstance(result, list) or len(result) != 2:
        raise NotDispatched("interaction_visual_hit_test", "Exact canvas point is not safely actionable.")
    return float(result[0]), float(result[1])


def verify_pixels(proof: VisualBinding, png: bytes, url: str) -> None:
    if (
        time.monotonic() >= proof.expires or proof.url != url
        or hashlib.sha256(png).hexdigest() != proof.png_sha256
    ):
        raise NotDispatched("interaction_visual_stale", "Reviewed canvas pixels, URL or evidence lifetime changed.")

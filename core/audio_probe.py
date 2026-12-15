"""Fixed, non-sensitive WAV fixture for MCP client audio acceptance."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from mcp.types import AudioContent, CallToolResult

from core.errors import ToolError

_FIXTURE = Path(__file__).with_name("audio_probe.wav")
_FIXTURE_BYTES = 254_892
_FIXTURE_SHA256 = "80089cef82ae6e18f88a70b6e8594d61dd07ef93cf019f1e4dc6871b62f82c9f"


def audio_delivery_probe() -> CallToolResult:
    """Return one verified synthetic WAV; never accept arbitrary file paths."""

    try:
        with _FIXTURE.open("rb") as stream:
            raw = stream.read(_FIXTURE_BYTES + 1)
    except OSError as exc:
        raise ToolError("audio_probe_unavailable", "The packaged audio probe fixture is unavailable.") from exc
    if len(raw) != _FIXTURE_BYTES or hashlib.sha256(raw).hexdigest() != _FIXTURE_SHA256:
        raise ToolError("audio_probe_invalid", "The packaged audio probe fixture failed integrity validation.")
    return CallToolResult(content=[
        AudioContent(type="audio", mime_type="audio/wav", data=base64.b64encode(raw).decode("ascii"))
    ])

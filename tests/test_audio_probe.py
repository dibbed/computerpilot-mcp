from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import wave
from dataclasses import replace
from pathlib import Path

import pytest
from mcp import Client
from mcp.types import AudioContent, CallToolResult

from core import audio_probe, registry
from core.errors import ToolError
from scripts.build_mcpb import included
from scripts.stage_pypi import runtime_file


def test_probe_returns_verified_wav_without_text_or_metadata() -> None:
    result = audio_probe.audio_delivery_probe()
    assert result.structured_content is None
    assert len(result.content) == 1
    item = result.content[0]
    assert isinstance(item, AudioContent)
    assert item.mime_type == "audio/wav"
    raw = base64.b64decode(item.data, validate=True)
    assert hashlib.sha256(raw).hexdigest() == audio_probe._FIXTURE_SHA256
    with wave.open(io.BytesIO(raw), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 16_000
        assert wav.getsampwidth() == 2
        assert 0 < wav.getnframes() / wav.getframerate() < 12


def test_probe_rejects_missing_or_modified_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "fixture.wav"
    monkeypatch.setattr(audio_probe, "_FIXTURE", target)
    with pytest.raises(ToolError, match="unavailable"):
        audio_probe.audio_delivery_probe()
    target.write_bytes(b"bad")
    with pytest.raises(ToolError, match="integrity"):
        audio_probe.audio_delivery_probe()


def test_default_mcp_audio_probe_and_binary_read_guard() -> None:
    async def scenario() -> None:
        async with Client(registry.create_server(), raise_exceptions=True) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            probe = tools["test_audio_delivery"]
            assert probe.input_schema["properties"] == {}
            assert probe.annotations is not None and probe.annotations.read_only_hint
            result = await client.call_tool("test_audio_delivery", {})
            assert not result.is_error
            assert result.structured_content is None
            assert len(result.content) == 1
            assert isinstance(result.content[0], AudioContent)
            assert result.content[0].mime_type == "audio/wav"
            assert base64.b64decode(result.content[0].data) == audio_probe._FIXTURE.read_bytes()
            binary = await client.call_tool("read_file", {"path": str(audio_probe._FIXTURE)})
            assert binary.structured_content is not None
            assert binary.structured_content["error"] == "binary_file"

    asyncio.run(scenario())


@pytest.mark.parametrize("profile", ["observer", "read_batch", "coding_core", "sandbox"])
def test_probe_does_not_expand_restricted_profiles(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "SETTINGS", replace(
        registry.SETTINGS, tool_profile=profile, extensions_enabled=False, native_read_batch_enabled=False,
    ))

    async def scenario() -> None:
        server = registry.create_server()
        assert "test_audio_delivery" not in {tool.name for tool in await server.list_tools()}
        result = await server.call_tool("test_audio_delivery", {})
        assert isinstance(result, CallToolResult)
        assert result.is_error

    asyncio.run(scenario())


def test_packaging_includes_only_specific_probe_asset() -> None:
    assert runtime_file("core/audio_probe.wav")
    assert included("core/audio_probe.wav")
    for path in ("core/arbitrary.wav", ".agent_state/audio-probe/challenge-answer.local.json"):
        assert not runtime_file(path)
        assert not included(path)

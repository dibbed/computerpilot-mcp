from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from scripts.registry_candidate import metadata


def bundle(path: Path, platforms: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({
            "name": "computerpilot-mcp", "version": "0.11.0", "server": {"type": "uv"},
            "compatibility": {"platforms": platforms},
        }))
    return path


def test_registry_metadata_hashes_actual_bytes(tmp_path: Path) -> None:
    path = bundle(tmp_path / "computerpilot.mcpb", ["win32", "linux"])
    result = metadata(path, "0.11.0")
    assert result["packages"][0]["fileSha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result["packages"][0]["identifier"].endswith("/v0.11.0/computerpilot.mcpb")


def test_registry_rejects_macos_and_version_mismatch(tmp_path: Path) -> None:
    path = bundle(tmp_path / "computerpilot.mcpb", ["darwin"])
    with pytest.raises(ValueError, match="Windows/Linux"):
        metadata(path, "0.11.0")
    with pytest.raises(ValueError, match="mismatch"):
        metadata(path, "0.12.0")

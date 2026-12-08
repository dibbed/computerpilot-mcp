from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from scripts.build_mcpb import REQUIRED
from scripts.verify_mcpb import extract_bundle


def test_bundle_extraction_rejects_unexpected_files(tmp_path: Path) -> None:
    bundle = tmp_path / "source.mcpb"
    with zipfile.ZipFile(bundle, "w") as archive:
        for name in REQUIRED | {"manifest.json", "SOURCE-COMMIT.txt", "../unexpected.py"}:
            archive.writestr(name, "fixture")
    with pytest.raises(ValueError, match="Unexpected bundle entry"):
        extract_bundle(bundle, tmp_path / "extracted")
    assert not (tmp_path / "unexpected.py").exists()

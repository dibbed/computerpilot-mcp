from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

import pytest

from scripts.build_mcpb import REQUIRED, build, included, manifest
from scripts.bundle_entrypoint import ROOT, configure


def test_bundle_manifest_and_allowlist() -> None:
    data = manifest("0.11.0")
    assert data["compatibility"]["platforms"] == ["win32", "linux"]
    assert data["user_config"]["profile"]["default"] == "observer"
    assert included("core/jobs.py")
    assert not included("core/.secrets/token.py")
    assert not included("scripts/../private.py")
    assert not included("core/private.json")
    assert not included(".agent_state/private.py")


def test_bundle_is_deterministic_and_does_not_package_untracked_files(tmp_path: Path) -> None:
    root = tmp_path / "source"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for name in REQUIRED | {"core/test.py", ".secrets/secret.txt"}:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('version = "0.11.0"\n' if name == "pyproject.toml" else "fixture", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"],
        cwd=root, check=True,
    )
    (root / "core/untracked.py").write_text("private", encoding="utf-8")
    first = tmp_path / "a.mcpb"
    second = tmp_path / "b.mcpb"
    build(root, "HEAD", "0.11.0", first)
    build(root, "HEAD", "0.11.0", second)
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as archive:
        assert set(archive.namelist()) == REQUIRED | {"core/test.py", "manifest.json", "SOURCE-COMMIT.txt"}
    with pytest.raises(FileExistsError):
        build(root, "HEAD", "0.11.0", first)


def test_bundle_refuses_checkout_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPUTERPILOT_BUNDLE_STATE_DIR", str(ROOT / "state"))
    with pytest.raises(RuntimeError, match="outside"):
        configure()

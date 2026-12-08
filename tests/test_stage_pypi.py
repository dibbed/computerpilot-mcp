from pathlib import Path

import pytest

from scripts.stage_pypi import metadata, runtime_file

ROOT = Path(__file__).resolve().parents[1]


def test_metadata_preserves_project_and_uses_secure_python_floor() -> None:
    raw = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    version = next(line.split('"')[1] for line in raw.splitlines() if line.startswith("version = "))
    staged = metadata(raw, version)
    assert 'requires-python = ">=3.11"' in staged
    assert '"Pillow>=13,<14",' in staged
    assert "Pillow>=12" not in staged
    assert 'computerpilot-mcp = "computerpilot_mcp.pypi_entrypoint:main"' in staged
    assert 'packages = ["src/computerpilot_mcp"]' in staged
    with pytest.raises(ValueError, match="version"):
        metadata(raw, "0.0.0")


@pytest.mark.parametrize("name", ["main.py", "core/config.py", "tools/panel/index.html", "scripts/job_worker.py"])
def test_accepts_runtime(name: str) -> None:
    assert runtime_file(name)


@pytest.mark.parametrize("name", [
    ".env", ".agent_state/jobs.sqlite3", "memory/private.json", "core/__pycache__/x.py",
    "tools/../private.py", "scripts/bootstrap.ps1", "scripts/tunnel_runtime.py", "native/bin.dll",
])
def test_excludes_non_runtime(name: str) -> None:
    assert not runtime_file(name)


def test_staging_rejects_legacy_python_floor() -> None:
    raw = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    version = next(line.split('"')[1] for line in raw.splitlines() if line.startswith("version = "))
    with pytest.raises(ValueError, match="dependency policy"):
        metadata(raw.replace('requires-python = ">=3.11"', 'requires-python = ">=3.10"'), version)

"""Release candidates must be explicit, normalized and isolated from stable channels."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from scripts.build_mcpb import manifest
from scripts.package_release import validate_version
from scripts.registry_candidate import metadata as registry_metadata
from scripts.release_version import python_version, release_outputs
from scripts.stage_pypi import metadata

ROOT = Path(__file__).resolve().parents[1]
RC = "0.12.0-rc.1"
PYTHON_RC = "0.12.0rc1"


def _metadata(version: str) -> str:
    raw = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return re.sub(r'^version = "[^"]+"$', f'version = "{version}"', raw, count=1, flags=re.M)


def test_rc_package_metadata_is_canonical() -> None:
    assert f'version = "{PYTHON_RC}"' in metadata(_metadata(PYTHON_RC), RC)
    with pytest.raises(ValueError, match="version"):
        metadata(_metadata("0.12.0"), RC)


def test_rc_bundle_version_is_semver() -> None:
    assert manifest(RC)["version"] == RC
    assert manifest("0.11.0")["version"] == "0.11.0"


def test_registry_refuses_rc_even_before_reading_artifact(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="stable"):
        registry_metadata(tmp_path / "not-present.mcpb", RC)


def test_release_packager_accepts_only_consistent_rc_pair(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "core").mkdir()
    (root / "core/config.py").write_text(f'class Settings:\n    version: str = "{RC}"\n', encoding="utf-8")
    (root / "pyproject.toml").write_text(f'[project]\nversion = "{PYTHON_RC}"\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "core/config.py", "pyproject.toml"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=Tests", "-c", "user.email=tests@example.invalid",
                    "commit", "-qm", "rc fixture"], cwd=root, check=True)
    validate_version(root, "HEAD", RC)
    with pytest.raises(RuntimeError, match="Release version mismatch"):
        validate_version(root, "HEAD", "0.12.0")


@pytest.mark.parametrize("version, normalized, prerelease", [
    ("0.11.0", "0.11.0", "false"),
    (RC, PYTHON_RC, "true"),
    ("1.2.3-rc.12", "1.2.3rc12", "true"),
])
def test_exact_release_trigger(version: str, normalized: str, prerelease: str) -> None:
    assert python_version(version) == normalized
    assert release_outputs(f"release: v{version}") == {
        "publish": "true", "version": version, "tag": f"v{version}",
        "python_version": normalized, "prerelease": prerelease,
    }


@pytest.mark.parametrize("version", [
    "0.12.0rc1", "0.12.0-rc.0", "0.12.0-rc.01", "0.12.0-alpha.1", "01.2.3",
    "0.12.0+build", "0.12.0-rc.1\nversion=0.12.0", "0.12.0 (#130)",
])
def test_invalid_release_trigger_fails_closed(version: str) -> None:
    with pytest.raises(ValueError, match="Invalid release version"):
        python_version(version)
    assert release_outputs(f"release: v{version}") == {"publish": "false"}
    assert release_outputs(f"feat: v{RC}") == {"publish": "false"}


def test_v012_stable_requires_explicit_publication_dispatch() -> None:
    assert release_outputs("release: v0.12.0") == {"publish": "false"}
    assert release_outputs("release: v0.12.0", manual_v012=True) == {
        "publish": "true", "version": "0.12.0", "tag": "v0.12.0",
        "python_version": "0.12.0", "prerelease": "false",
    }
    assert release_outputs("release: v0.11.0", manual_v012=True) == {"publish": "false"}
    assert release_outputs("release: v0.12.0-rc.1", manual_v012=True) == {"publish": "false"}


def test_v012_publication_workflow_checks_evidence_before_release() -> None:
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    gate = workflow.index("- name: Require independently approved v0.12.0 exact-source qualification")
    publish = workflow.index("- name: Publish GitHub release")
    assert gate < publish < workflow.index("gh release create")
    assert "steps.release.outputs.version == '0.12.0'" in workflow[gate:publish]
    assert 'python -m scripts.interaction_release_gates --publication-sha "$SHA" --verification-run "$VERIFY_RUN"' in workflow[gate:publish]
    assert "github.actor == github.repository_owner" in workflow
    assert "github.triggering_actor == github.repository_owner" in workflow
    assert "inputs.candidate_sha == github.sha" in workflow
    assert '--subject="release: v0.12.0" --manual-v012' in workflow

from __future__ import annotations

import base64
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from packaging.tags import Tag

from scripts import native_wheel_bootstrap as bootstrap
from scripts.native_wheel_artifact import WORKFLOW_PATH, WheelPayload

_FIXTURE_LICENSE = b"fixture license\n"
_FIXTURE_NOTICE = b"fixture notice\n"
_FIXTURE_LOCK = b"fixture cargo lock\n"
_FIXTURE_POLICY = json.dumps({
    "schema_version": 1, "cargo_lock_sha256": hashlib.sha256(_FIXTURE_LOCK).hexdigest(),
    "license_sha256": hashlib.sha256(_FIXTURE_LICENSE).hexdigest(),
    "notice_sha256": hashlib.sha256(_FIXTURE_NOTICE).hexdigest(), "rustsec_revision": "a" * 40,
}).encode()

TAG = Tag("cp311", "abi3", "win_amd64")
FILENAME = "computerpilot_native-0.1.0-cp311-abi3-win_amd64.whl"


def _wheel() -> bytes:
    prefix = "computerpilot_native-0.1.0.dist-info"
    files = {
        "computerpilot_native/__init__.py": b"# fixture, never executed\n",
        "computerpilot_native/computerpilot_native.pyd": b"not a loadable extension",
        f"{prefix}/METADATA": b"Name: computerpilot-native\nVersion: 0.1.0\nLicense-Expression: Apache-2.0\n"
                             b"License-File: LICENSE\nLicense-File: NOTICE.txt\n",
        f"{prefix}/licenses/LICENSE": _FIXTURE_LICENSE,
        f"{prefix}/licenses/NOTICE.txt": _FIXTURE_NOTICE,
        f"{prefix}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: cp311-abi3-win_amd64\n",
    }
    rows = [f"{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()},{len(data)}"
            for name, data in files.items()]
    files[f"{prefix}/RECORD"] = ("\n".join([*rows, f"{prefix}/RECORD,,"]) + "\n").encode()
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return result.getvalue()


def _fixture(root: Path) -> tuple[dict[str, Any], WheelPayload]:
    data = _wheel()
    digest = hashlib.sha256(data).hexdigest()
    path = root / "native/wheels" / FILENAME
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    (root / "native/Cargo.toml").write_text('[package]\nversion = "0.1.0"\n', encoding="utf-8")
    (root / "native/pyproject.toml").write_text('[project]\nversion = "0.1.0"\n', encoding="utf-8")
    for name, content in (("LICENSE", _FIXTURE_LICENSE), ("NOTICE.txt", _FIXTURE_NOTICE),
                          ("Cargo.lock", _FIXTURE_LOCK), ("license-inventory.json", _FIXTURE_POLICY)):
        (root / "native" / name).write_bytes(content)
    manifest = {
        "schema_version": 2, "project": "computerpilot-mcp", "version": "0.9.0",
        "source_commit": "a" * 40, "target": "windows-amd64",
        "native_wheel": {
            "distribution": "computerpilot-native", "version": "0.1.0", "path": "native/wheels/" + FILENAME,
            "size_bytes": len(data), "sha256": digest, "source_commit": "a" * 40, "target": "windows-amd64",
            "provenance": {"workflow": WORKFLOW_PATH, "repository_id": 1, "run_id": 2,
                           "run_attempt": 1, "artifact_id": 3, "artifact_sha256": "b" * 64},
        },
    }
    _manifest(root, manifest)
    return manifest, WheelPayload(FILENAME, digest, data)


def _manifest(root: Path, manifest: dict[str, Any]) -> None:
    (root / "RELEASE-MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_source_only_and_legacy_manifest(tmp_path: Path) -> None:
    assert bootstrap.read_bundled_wheel(tmp_path, project_version="0.9.0") is None
    manifest, _ = _fixture(tmp_path)
    manifest.pop("native_wheel")
    manifest["schema_version"] = 1
    _manifest(tmp_path, manifest)
    assert bootstrap.read_bundled_wheel(tmp_path, project_version="0.9.0") is None


def test_compatible_and_incompatible_tags(tmp_path: Path) -> None:
    _, payload = _fixture(tmp_path)
    assert bootstrap.read_bundled_wheel(tmp_path, project_version="0.9.0", supported_tags=[TAG]) == payload
    assert bootstrap.read_bundled_wheel(tmp_path, project_version="0.9.0",
                                       supported_tags=[Tag("cp311", "abi3", "musllinux_1_2_x86_64")]) is None


@pytest.mark.parametrize("case", ["version", "sha", "path", "target", "provenance", "missing", "size", "tampered", "schema"])
def test_invalid_bundle_is_not_incompatibility(tmp_path: Path, case: str) -> None:
    manifest, payload = _fixture(tmp_path)
    native = manifest["native_wheel"]
    if case == "version":
        manifest["version"] = "9.9.9"
    elif case == "sha":
        native["source_commit"] = "b" * 40
    elif case == "path":
        native["path"] = "../" + payload.filename
    elif case == "target":
        native["target"] = "linux-amd64"
    elif case == "provenance":
        native["provenance"]["run_attempt"] = 0
    elif case == "missing":
        manifest.pop("native_wheel")
    elif case == "size":
        native["size_bytes"] += 1
    elif case == "tampered":
        (tmp_path / native["path"]).write_bytes(b"x" * len(payload.data))
    else:
        manifest["schema_version"] = 3
    _manifest(tmp_path, manifest)
    with pytest.raises(ValueError):
        bootstrap.read_bundled_wheel(tmp_path, project_version="0.9.0", supported_tags=[])


def test_staging_is_private_verified_and_reused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, payload = _fixture(tmp_path)
    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").touch()
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(bootstrap, "sys_tags", lambda: iter([TAG]))
    calls: list[list[str]] = []

    def run(command: list[str]) -> int:
        calls.append(command)
        assert {"--isolated", "--no-index", "--no-deps", "--no-compile"} <= set(command)
        destination = Path(command[command.index("--target") + 1])
        with zipfile.ZipFile(command[-1]) as archive:
            archive.extractall(destination)
        return 0

    path = bootstrap.stage_bundled_wheel(tmp_path, project_version="0.9.0", run=run)
    assert path == venv / "managed-native" / payload.sha256
    assert len(calls) == 1
    assert bootstrap.stage_bundled_wheel(tmp_path, project_version="0.9.0", run=run) == path
    assert len(calls) == 1
    assert path is not None
    (path / "computerpilot_native/__init__.py").write_bytes(b"changed")
    with pytest.raises(ValueError, match="contents differ"):
        bootstrap.stage_bundled_wheel(tmp_path, project_version="0.9.0", run=run)
    assert len(calls) == 1


def test_incompatible_bundle_does_not_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fixture(tmp_path)
    monkeypatch.setattr(bootstrap, "sys_tags", lambda: iter([]))
    assert bootstrap.stage_bundled_wheel(tmp_path, project_version="0.9.0",
                                         run=lambda command: pytest.fail("unexpected pip")) is None
    assert not (tmp_path / ".venv").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="fixture wheel has Windows ABI tag")
def test_real_offline_pip_staging_does_not_import_native(tmp_path: Path) -> None:
    _, payload = _fixture(tmp_path)
    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").touch()
    # Default-native full-suite runs may already have imported a source wheel.
    # Use a fresh process to prove the real offline staging itself never imports
    # the deliberately non-executable fixture or modifies the import path.
    script = (
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "assert 'computerpilot_native' not in sys.modules\n"
        "from scripts import native_wheel_bootstrap as bootstrap\n"
        "root = Path(sys.argv[1]).resolve(strict=True)\n"
        "venv = root / '.venv'\n"
        "sys.prefix = str(venv)\n"
        "before = list(sys.path)\n"
        "assert 'computerpilot_native' not in sys.modules\n"
        "path = bootstrap.stage_bundled_wheel(root, project_version='0.9.0', "
        "run=lambda command: subprocess.run(command, check=False, timeout=30, capture_output=True).returncode)\n"
        "assert path == venv / 'managed-native' / sys.argv[2]\n"
        "assert sys.path == before and 'computerpilot_native' not in sys.modules\n"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(tmp_path), payload.sha256],
        cwd=Path(__file__).resolve().parents[1], check=False, timeout=60, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (venv / "managed-native" / payload.sha256 / "computerpilot_native/__init__.py").is_file()


def test_source_version_mismatch_is_refused(tmp_path: Path) -> None:
    _fixture(tmp_path)
    (tmp_path / "native/Cargo.toml").write_text('[package]\nversion = "0.2.0"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="version differs"):
        bootstrap.read_bundled_wheel(tmp_path, project_version="0.9.0", supported_tags=[TAG])


def test_failed_staging_never_publishes_partial_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, payload = _fixture(tmp_path)
    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").touch()
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(bootstrap, "sys_tags", lambda: iter([TAG]))

    def fail(command: list[str]) -> int:
        destination = Path(command[command.index("--target") + 1])
        destination.mkdir()
        (destination / "partial.py").touch()
        return 1

    with pytest.raises(RuntimeError, match="installation failed"):
        bootstrap.stage_bundled_wheel(tmp_path, project_version="0.9.0", run=fail)
    assert not (venv / "managed-native" / payload.sha256).exists()
    assert not list((venv / "managed-native").iterdir())


def test_wheel_link_is_refused(tmp_path: Path) -> None:
    manifest, _ = _fixture(tmp_path)
    path = tmp_path / manifest["native_wheel"]["path"]
    outside = tmp_path / "other.whl"
    path.rename(outside)
    try:
        path.symlink_to(outside)
    except OSError:
        pytest.skip("host cannot create file symlinks")
    with pytest.raises(ValueError, match="link or non-regular"):
        bootstrap.read_bundled_wheel(tmp_path, project_version="0.9.0", supported_tags=[TAG])


def test_bundle_fingerprint_tracks_same_size_manifest_and_refuses_corrupt_wheel(tmp_path: Path) -> None:
    manifest, payload = _fixture(tmp_path)
    before = bootstrap.bundle_fingerprint(tmp_path, project_version="0.9.0")
    manifest["native_wheel"]["provenance"]["run_id"] = 3
    _manifest(tmp_path, manifest)
    assert bootstrap.bundle_fingerprint(tmp_path, project_version="0.9.0") != before
    (tmp_path / manifest["native_wheel"]["path"]).write_bytes(b"x" * len(payload.data))
    with pytest.raises(ValueError, match="digest"):
        bootstrap.bundle_fingerprint(tmp_path, project_version="0.9.0")


def test_verified_managed_package_refuses_stale_digest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fixture(tmp_path)
    monkeypatch.setattr(bootstrap, "sys_tags", lambda: iter([TAG]))
    with pytest.raises(ValueError, match="selection differs"):
        bootstrap.verified_managed_package(tmp_path, project_version="0.9.0", digest="f" * 64)


def test_changed_source_license_policy_refuses_bundle(tmp_path: Path) -> None:
    _fixture(tmp_path)
    (tmp_path / "native/Cargo.lock").write_bytes(b"changed lock")
    with pytest.raises(ValueError, match="license inventory"):
        bootstrap.read_bundled_wheel(tmp_path, project_version="0.9.0", supported_tags=[TAG])

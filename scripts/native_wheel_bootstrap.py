"""Preflight and private offline staging of a bundled native wheel.

The enclosing release archive must already have been authenticated by the
operator. Its manifest alone is integrity metadata, not a signature.
No native code is imported here, and staging never changes sys.path.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import sys
import tempfile
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path

from packaging.tags import Tag, sys_tags
from packaging.utils import parse_wheel_filename

from scripts.native_wheel_artifact import (
    MAX_ARCHIVE_BYTES,
    PLATFORM_PATTERNS,
    WORKFLOW_PATH,
    WheelPayload,
    validate_wheel_payload,
    verify_wheel_licenses,
)

MAX_MANIFEST_BYTES = 64 * 1024


def _regular(path: Path, *, directory: bool = False) -> None:
    info = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if not check(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Native bundle contains a link or non-regular path")


def _read(root: Path, relative: str, maximum: int) -> bytes:
    """Reject links/junctions at each component of an operator-owned tree."""
    parts = relative.split("/")
    if not all(part and part not in {".", ".."} and "\\" not in part and ":" not in part for part in parts):
        raise ValueError("Invalid native bundle path")
    path = root
    for part in parts[:-1]:
        path = path / part
        _regular(path, directory=True)
    path = path / parts[-1]
    _regular(path)
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("Native bundle exceeds size limit")
    return data


def _hex(value: object, length: int) -> bool:
    return isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{length}}}", value) is not None


def _read_bundle(root: Path, *, project_version: str) -> tuple[bytes, WheelPayload | None]:
    """Read and validate the manifest and wheel independently of host compatibility."""
    root = root.resolve(strict=True)
    try:
        raw = _read(root, "RELEASE-MANIFEST.json", MAX_MANIFEST_BYTES)
    except FileNotFoundError:
        return b"", None
    manifest = json.loads(raw)
    if (not isinstance(manifest, dict) or manifest.get("project") != "computerpilot-mcp"
            or manifest.get("version") != project_version
            or not _hex(manifest.get("source_commit"), 40)
            or not isinstance(manifest.get("target"), str) or manifest["target"] not in PLATFORM_PATTERNS
            or type(manifest.get("schema_version")) is not int):
        raise ValueError("Invalid release manifest identity")
    if manifest["schema_version"] == 1 and "native_wheel" not in manifest:
        return raw, None
    if manifest["schema_version"] != 2:
        raise ValueError("Unsupported native release manifest")
    native = manifest.get("native_wheel")
    if not isinstance(native, dict):
        raise ValueError("Missing native wheel manifest")
    version, path, digest, size = (native.get(k) for k in ("version", "path", "sha256", "size_bytes"))
    provenance = native.get("provenance")
    if (native.get("distribution") != "computerpilot-native"
            or native.get("source_commit") != manifest["source_commit"] or native.get("target") != manifest["target"]
            or not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
            or not isinstance(path, str) or not re.fullmatch(r"native/wheels/[A-Za-z0-9_.-]+\.whl", path)
            or not isinstance(digest, str) or not _hex(digest, 64)
            or type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES
            or not isinstance(provenance, dict) or provenance.get("workflow") != WORKFLOW_PATH
            or not _hex(provenance.get("artifact_sha256"), 64)
            or not all(type(provenance.get(k)) is int and provenance[k] > 0
                       for k in ("repository_id", "run_id", "run_attempt", "artifact_id"))):
        raise ValueError("Invalid native wheel manifest identity")
    for source in ("native/Cargo.toml", "native/pyproject.toml"):
        text = _read(root, source, MAX_MANIFEST_BYTES).decode("utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
        if match is None or match.group(1) != version:
            raise ValueError("Native bundle version differs from source")
    filename = path.split("/")[-1]
    data = _read(root, path, size)
    if len(data) != size:
        raise ValueError("Native wheel size mismatch")
    payload = WheelPayload(filename, digest, data)
    validate_wheel_payload(payload, target=manifest["target"], native_version=version)
    verify_wheel_licenses(payload, version=version, source_license=_read(root, "native/LICENSE", 256 * 1024),
                          notice=_read(root, "native/NOTICE.txt", 256 * 1024), cargo_lock=_read(root, "native/Cargo.lock", 256 * 1024),
                          policy_bytes=_read(root, "native/license-inventory.json", MAX_MANIFEST_BYTES))
    name, wheel_version, build, _ = parse_wheel_filename(filename)
    if name != "computerpilot-native" or str(wheel_version) != version or build:
        raise ValueError("Native wheel filename identity mismatch")
    return raw, payload


def read_bundled_wheel(root: Path, *, project_version: str,
                       supported_tags: Iterable[Tag] | None = None) -> WheelPayload | None:
    """A malformed bundle fails; an incompatible ABI/libc or source-only release falls back."""
    _, payload = _read_bundle(root, project_version=project_version)
    if payload is None:
        return None
    _, _, _, tags = parse_wheel_filename(payload.filename)
    if tags.isdisjoint(sys_tags() if supported_tags is None else supported_tags):
        return None
    return payload


def bundle_fingerprint(root: Path, *, project_version: str) -> str:
    raw, payload = _read_bundle(root, project_version=project_version)
    digest = hashlib.sha256(raw)
    if payload is not None:
        digest.update(bytes.fromhex(payload.sha256))
    return digest.hexdigest()


def _verified_install(path: Path, payload: WheelPayload) -> None:
    """Verify installed code against the accepted wheel, not its mutable RECORD."""
    _regular(path, directory=True)
    with zipfile.ZipFile(io.BytesIO(payload.data)) as wheel:
        expected = {info.filename for info in wheel.infolist() if not info.is_dir()}
        record = next(name for name in expected if name.endswith(".dist-info/RECORD"))
        metadata = record.removesuffix("/RECORD")
        for name in expected - {record}:
            data = wheel.read(name)
            if _read(path, name, len(data)) != data:
                raise ValueError("Installed native wheel contents differ")
        allowed = expected | {f"{metadata}/{name}" for name in ("INSTALLER", "REQUESTED", "direct_url.json")}
        actual: set[str] = set()
        # Walk without traversing a symlink or a Windows reparse point.
        stack = [path]
        visited = 0
        while stack:
            directory = stack.pop()
            for child in directory.iterdir():
                visited += 1
                if visited > 256:
                    raise ValueError("Installed native wheel inventory exceeds limit")
                info = child.lstat()
                if stat.S_ISDIR(info.st_mode):
                    _regular(child, directory=True)
                    stack.append(child)
                else:
                    _regular(child)
                    actual.add(child.relative_to(path).as_posix())
        if not expected <= actual <= allowed:
            raise ValueError("Unexpected installed native wheel inventory")


def _managed_venv(root: Path) -> Path:
    venv = root / ".venv"
    _regular(venv, directory=True)
    _regular(venv / "pyvenv.cfg")
    if Path(sys.prefix).resolve() != venv or sys.prefix == sys.base_prefix:
        raise ValueError("Native wheel staging requires the project virtual environment")
    return venv


def verified_managed_package(root: Path, *, project_version: str, digest: str) -> Path:
    """Revalidate the staged install on first use, never import an old site wheel."""
    root = root.resolve(strict=True)
    payload = read_bundled_wheel(root, project_version=project_version)
    if payload is None or payload.sha256 != digest:
        raise ValueError("Managed native selection differs from the compatible release wheel")
    base = _managed_venv(root) / "managed-native"
    _regular(base, directory=True)
    target = base / digest
    _verified_install(target, payload)
    return target / "computerpilot_native"


def stage_bundled_wheel(root: Path, *, project_version: str,
                        run: Callable[[list[str]], int]) -> Path | None:
    """Stage under the managed venv, never overwrite a live site-packages tree.

    Caller must hold the startup validation lock. The runner owns subprocess
    timeout and process-tree cleanup. Invalid cached installs fail closed.
    This is a staging primitive, not automatic runtime activation.
    """
    root = root.resolve(strict=True)
    payload = read_bundled_wheel(root, project_version=project_version)
    if payload is None:
        return None
    base = _managed_venv(root) / "managed-native"
    base.mkdir(exist_ok=True)
    _regular(base, directory=True)
    target = base / payload.sha256
    if target.exists() or target.is_symlink():
        _verified_install(target, payload)
        return target
    with tempfile.TemporaryDirectory(prefix=".native-", dir=base) as directory:
        stage = Path(directory)
        wheel_path = stage / payload.filename
        wheel_path.write_bytes(payload.data)
        install = stage / "install"
        command = [
            sys.executable, "-m", "pip", "--isolated", "install", "--no-index", "--no-deps",
            "--no-compile", "--disable-pip-version-check", "--target", str(install), str(wheel_path),
        ]
        if run(command):
            raise RuntimeError("Offline native wheel installation failed")
        _verified_install(install, payload)
        if target.exists() or target.is_symlink():
            raise ValueError("Native staging target appeared during installation")
        os.rename(install, target)
    return target

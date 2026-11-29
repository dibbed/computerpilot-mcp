"""Deterministic cross-platform release packaging from tracked Git contents."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, cast

from scripts.native_wheel_artifact import WORKFLOW_PATH, VerifiedReleaseWheel, validate_wheel_payload, verify_wheel_licenses
from scripts.native_wheel_fetch import GitHubArtifactAPI, collect_release_wheels

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SUPPORTED_TARGETS = (
    "windows-amd64",
    "linux-amd64",
    "linux-arm64",
    "macos-amd64",
    "macos-arm64",
)
_FORBIDDEN_UPSTREAM_ROOT_FILES = frozenset({
    "cloudflared",
    "cloudflared.exe",
    "cloudflared-manifest.json",
    "tunnel-client",
    "tunnel-client.exe",
    "tunnel-client-runtime",
    "tunnel-client-runtime.exe",
    "tunnel-client-runtime-cloudflared",
    "tunnel-client-runtime-cloudflared.exe",
})
_FORBIDDEN_UPSTREAM_ROOT_PREFIXES = (
    "tunnel-client-runtime-",
    "tunnel-client-runtime-cloudflared-",
)
_FORBIDDEN_PARTS = frozenset({
    ".agent_state",
    ".secrets",
    ".venv",
    ".pytest_cache",
    ".pytest-tmp",
    "__pycache__",
    "dist",
    "output",
})
_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


@dataclass(frozen=True, slots=True)
class GitEntry:
    path: str
    mode: int


@dataclass(frozen=True, slots=True)
class ArtifactResult:
    target: str
    path: Path
    sha256: str
    size_bytes: int
    file_count: int

    def to_dict(self) -> dict[str, str | int]:
        return {
            "target": self.target,
            "name": self.path.name,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "file_count": self.file_count,
        }


def _git(root: Path, *args: str, text: bool = False) -> bytes | str:
    result = subprocess.run(
        ["git", "--no-replace-objects", *args],
        cwd=root,
        capture_output=True,
        check=False,
        text=text,
    )
    if result.returncode:
        stderr = result.stderr if text else result.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"git {' '.join(args)} failed: {stderr[-1000:]}")
    return result.stdout


def _resolve_commit(root: Path, ref: str) -> str:
    commit = _git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}", text=True)
    assert isinstance(commit, str)
    commit = commit.strip()
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise RuntimeError("Could not resolve an immutable source commit.")
    return commit


def tracked_entries(root: Path, ref: str = "HEAD") -> list[GitEntry]:
    raw = _git(root, "ls-tree", "-rz", ref)
    assert isinstance(raw, bytes)
    entries: list[GitEntry] = []
    seen: set[str] = set()
    for record in raw.split(b"\0"):
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode_raw, kind, _sha = metadata.split(b" ", 2)
        path = raw_path.decode("utf-8", errors="strict")
        if kind != b"blob" or mode_raw not in (b"100644", b"100755"):
            raise RuntimeError(f"Non-regular tracked entry: {path!r}")
        parts = path.split("/")
        if (any(not part or part in {".", ".."} or part.endswith((".", " ")) for part in parts)
                or any(ord(char) < 32 or char in '<>:"\\|?*' for char in path)
                or any(re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part, re.IGNORECASE) for part in parts)
                or path.casefold() in seen):
            raise RuntimeError(f"Unsafe tracked path: {path!r}")
        seen.add(path.casefold())
        if path.casefold() == "release-manifest.json" or path.casefold().split("/")[:2] == ["native", "wheels"]:
            raise RuntimeError(f"Reserved generated release path is tracked: {path!r}")
        if any(part in _FORBIDDEN_PARTS for part in parts):
            raise RuntimeError(f"Forbidden runtime/build path is tracked: {path!r}")
        if len(parts) == 1:
            root_name = parts[0].casefold()
            if (
                root_name in _FORBIDDEN_UPSTREAM_ROOT_FILES
                or any(root_name.startswith(prefix) for prefix in _FORBIDDEN_UPSTREAM_ROOT_PREFIXES)
            ):
                raise RuntimeError(f"Bundled upstream tunnel runtime file must not be tracked: {path!r}")
        entries.append(GitEntry(path=path, mode=int(mode_raw, 8)))
    return sorted(entries, key=lambda item: item.path)


def file_bytes(root: Path, ref: str, path: str) -> bytes:
    value = _git(root, "show", f"{ref}:{path}")
    assert isinstance(value, bytes)
    return value


def _project_versions(root: Path, ref: str) -> tuple[str, str]:
    config = file_bytes(root, ref, "core/config.py").decode("utf-8")
    pyproject = file_bytes(root, ref, "pyproject.toml").decode("utf-8")
    config_match = re.search(r'^\s*version:\s*str\s*=\s*"([^"]+)"', config, re.MULTILINE)
    project_match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
    if config_match is None or project_match is None:
        raise RuntimeError("Could not resolve project versions from tracked source.")
    return config_match.group(1), project_match.group(1)


def validate_version(root: Path, ref: str, version: str) -> None:
    if not _VERSION_RE.fullmatch(version):
        raise ValueError(f"Invalid release version: {version!r}")
    config_version, project_version = _project_versions(root, ref)
    if config_version != version or project_version != version:
        raise RuntimeError(
            "Release version mismatch: "
            f"requested={version}, core/config.py={config_version}, pyproject.toml={project_version}"
        )


def _entries_for_target(entries: list[GitEntry], target: str) -> list[GitEntry]:
    if target not in SUPPORTED_TARGETS:
        raise ValueError(f"Unsupported target: {target}")
    return entries


def _native_version(root: Path, ref: str) -> str:
    versions = []
    for path in ("native/pyproject.toml", "native/Cargo.toml"):
        raw = file_bytes(root, ref, path).decode("utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', raw, re.MULTILINE)
        if match is None or not _VERSION_RE.fullmatch(match.group(1)):
            raise RuntimeError("Could not resolve native version from tracked source.")
        versions.append(match.group(1))
    if versions[0] != versions[1]:
        raise RuntimeError("Native project and Cargo versions differ.")
    return versions[0]


def _native_manifest(root: Path, ref: str, target: str, wheel: VerifiedReleaseWheel) -> dict[str, Any]:
    version = _native_version(root, ref)
    if (wheel.source_commit != ref or wheel.target != target
            or not all(type(value) is int and value > 0 for value in (
                wheel.repository_id, wheel.run_id, wheel.run_attempt, wheel.artifact_id
            ))
            or not re.fullmatch(r"[0-9a-f]{64}", wheel.artifact_sha256)):
        raise ValueError("Native wheel source, target or provenance mismatch.")
    validate_wheel_payload(wheel.payload, target=target, native_version=version)
    verify_wheel_licenses(wheel.payload, version=version, source_license=file_bytes(root, ref, "native/LICENSE"),
                          notice=file_bytes(root, ref, "native/NOTICE.txt"), cargo_lock=file_bytes(root, ref, "native/Cargo.lock"),
                          policy_bytes=file_bytes(root, ref, "native/license-inventory.json"))
    return {
        "distribution": "computerpilot-native",
        "version": version,
        "path": f"native/wheels/{wheel.payload.filename}",
        "sha256": wheel.payload.sha256,
        "size_bytes": len(wheel.payload.data),
        "target": target,
        "source_commit": ref,
        "provenance": {
            "workflow": WORKFLOW_PATH,
            "repository_id": wheel.repository_id,
            "run_id": wheel.run_id,
            "run_attempt": wheel.run_attempt,
            "artifact_id": wheel.artifact_id,
            "artifact_sha256": wheel.artifact_sha256,
        },
    }


def _manifest(
    *,
    source_commit: str,
    version: str,
    target: str,
    entries: list[GitEntry],
    native: dict[str, Any] | None = None,
) -> bytes:
    payload: dict[str, Any] = {
        "schema_version": 2 if native is not None else 1,
        "project": "computerpilot-mcp",
        "version": version,
        "target": target,
        "source_commit": source_commit,
        "file_count": len(entries) + int(native is not None),
        "bundled_tunnel_runtime_included": False,
        "managed_tunnel_runtime": True,
        "tunnel_runtime_download_on_first_use": True,
    }
    if native is not None:
        payload["native_wheel"] = native
    return (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _archive_prefix(version: str) -> str:
    return f"computerpilot-mcp-v{version}"


def _write_zip(
    root: Path,
    ref: str,
    output: Path,
    *,
    prefix: str,
    entries: list[GitEntry],
    generated: dict[str, bytes],
) -> None:
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for entry in entries:
            info = zipfile.ZipInfo(f"{prefix}/{entry.path}", date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (entry.mode & 0xFFFF) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, file_bytes(root, ref, entry.path), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        for path, data in sorted(generated.items()):
            info = zipfile.ZipInfo(f"{prefix}/{path}", date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _tar_info(name: str, *, mode: int, size: int, kind: bytes = tarfile.REGTYPE) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.mode = mode & 0o7777
    info.size = size
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.type = kind
    return info


def _write_tar_gz(
    root: Path,
    ref: str,
    output: Path,
    *,
    prefix: str,
    entries: list[GitEntry],
    generated: dict[str, bytes],
) -> None:
    with output.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as compressed:
            with tarfile.open(fileobj=cast(BinaryIO, compressed), mode="w", format=tarfile.PAX_FORMAT) as archive:
                for entry in entries:
                    data = file_bytes(root, ref, entry.path)
                    info = _tar_info(f"{prefix}/{entry.path}", mode=entry.mode, size=len(data))
                    archive.addfile(info, io.BytesIO(data))
                for path, data in sorted(generated.items()):
                    info = _tar_info(f"{prefix}/{path}", mode=0o100644, size=len(data))
                    archive.addfile(info, io.BytesIO(data))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_artifact(
    root: Path,
    *,
    version: str,
    target: str,
    output_dir: Path,
    ref: str = "HEAD",
    native_wheel: VerifiedReleaseWheel | None = None,
) -> ArtifactResult:
    ref = _resolve_commit(root, ref)
    validate_version(root, ref, version)
    entries = _entries_for_target(tracked_entries(root, ref), target)
    native = _native_manifest(root, ref, target, native_wheel) if native_wheel is not None else None
    generated = {"RELEASE-MANIFEST.json": _manifest(source_commit=ref, version=version, target=target, entries=entries, native=native)}
    if native is not None and native_wheel is not None:
        generated[native["path"]] = native_wheel.payload.data
    prefix = _archive_prefix(version)
    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = ".zip" if target.startswith("windows-") else ".tar.gz"
    output = output_dir / f"{prefix}-{target}{suffix}"
    # Never expose a half-written archive or follow an existing output-file symlink.
    with tempfile.TemporaryDirectory(prefix=".release-", dir=output_dir) as directory:
        staged = Path(directory) / output.name
        if suffix == ".zip":
            _write_zip(root, ref, staged, prefix=prefix, entries=entries, generated=generated)
        else:
            _write_tar_gz(root, ref, staged, prefix=prefix, entries=entries, generated=generated)
        digest, size = _sha256(staged), staged.stat().st_size
        os.replace(staged, output)
    return ArtifactResult(
        target=target,
        path=output,
        sha256=digest,
        size_bytes=size,
        file_count=len(entries) + len(generated),
    )


def write_checksums(results: list[ArtifactResult], output_dir: Path) -> Path:
    path = output_dir / "SHA256SUMS.txt"
    lines = [f"{result.sha256}  {result.path.name}" for result in sorted(results, key=lambda item: item.path.name)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--target", action="append", choices=SUPPORTED_TARGETS)
    parser.add_argument("--all", action="store_true", help="Build every supported release target.")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "dist")
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--native-run-id", type=int, help="Embed wheels from one trusted same-SHA main-push acceptance run.")
    parser.add_argument("--json", action="store_true")
    return parser


def _collect_native(root: Path, source_commit: str, run_id: int) -> dict[str, VerifiedReleaseWheel]:
    repository = os.getenv("GITHUB_REPOSITORY", "")
    repository_id = os.getenv("GITHUB_REPOSITORY_ID", "")
    token = os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN") or ""
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
            or any(part in {".", ".."} for part in repository.split("/"))
            or not re.fullmatch(r"[1-9][0-9]*", repository_id) or run_id <= 0 or not token):
        raise ValueError("Native release collection requires trusted GitHub repository identity, run ID and token.")
    api = GitHubArtifactAPI(token)
    workflow = api.metadata(f"/repos/{repository}/actions/workflows/native-backend-acceptance.yml")
    if workflow.get("path") != WORKFLOW_PATH or type(workflow.get("id")) is not int or workflow["id"] <= 0:
        raise ValueError("Native acceptance workflow identity mismatch.")
    return collect_release_wheels(api, repository=repository, repository_id=int(repository_id),
                                  workflow_id=workflow["id"], run_id=run_id, source_commit=source_commit,
                                  native_version=_native_version(root, source_commit))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.all and args.target:
        raise SystemExit("Use --all or --target, not both.")
    targets = list(SUPPORTED_TARGETS if args.all else (args.target or ()))
    if not targets:
        raise SystemExit("At least one --target or --all is required.")
    output_dir = args.output_dir if args.output_dir.is_absolute() else PROJECT_ROOT / args.output_dir
    source_commit = _resolve_commit(PROJECT_ROOT, args.ref)
    if args.native_run_id is not None:
        if not args.all:
            raise SystemExit("--native-run-id requires --all.")
        validate_version(PROJECT_ROOT, source_commit, args.version)
        wheels = _collect_native(PROJECT_ROOT, source_commit, args.native_run_id)
        if set(wheels) != set(SUPPORTED_TARGETS):
            raise RuntimeError("Incomplete native release wheel matrix.")
        # Validate every wheel before writing the first archive.
        for target in targets:
            _native_manifest(PROJECT_ROOT, source_commit, target, wheels[target])
        results = [
            build_artifact(PROJECT_ROOT, version=args.version, target=target, output_dir=output_dir,
                           ref=source_commit, native_wheel=wheels[target])
            for target in targets
        ]
    else:
        results = [
            build_artifact(PROJECT_ROOT, version=args.version, target=target, output_dir=output_dir, ref=source_commit)
            for target in targets
        ]
    checksum_path = write_checksums(results, output_dir)
    payload = {
        "version": args.version,
        "ref": args.ref,
        "source_commit": source_commit,
        "artifacts": [result.to_dict() for result in results],
        "checksums": str(checksum_path),
    }
    print(json.dumps(payload, separators=(",", ":") if args.json else None, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

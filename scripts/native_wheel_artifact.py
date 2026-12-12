"""Validate bounded native acceptance archives before any wheel is staged or installed.

Release identity metadata must come from an authenticated GitHub API read. This
module checks that metadata and bytes agree; caller-supplied JSON is not proof
of authenticity. License/advisory checks remain separate release gates.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import stat
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from email.parser import BytesParser
from typing import Any

MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
MAX_MEMBERS = 128
WORKFLOW_PATH = ".github/workflows/native-backend-acceptance.yml"
# Official release targets are narrower than legacy wheel compatibility.
RELEASE_TARGETS = ("windows-amd64", "linux-amd64", "linux-arm64")
PLATFORM_PATTERNS = {
    "windows-amd64": r"win_amd64",
    "linux-amd64": r"manylinux_[0-9]+_[0-9]+_x86_64",
    "linux-arm64": r"manylinux_[0-9]+_[0-9]+_aarch64",
    "macos-amd64": r"macosx_[0-9]+_[0-9]+_x86_64",
    "macos-arm64": r"macosx_[0-9]+_[0-9]+_arm64",
}


@dataclass(frozen=True, slots=True)
class WheelPayload:
    filename: str
    sha256: str
    data: bytes


@dataclass(frozen=True, slots=True)
class VerifiedReleaseWheel:
    payload: WheelPayload
    target: str
    source_commit: str
    repository_id: int
    run_id: int
    run_attempt: int
    artifact_id: int
    artifact_sha256: str


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def archive_inventory(archive: zipfile.ZipFile, *, max_members: int = MAX_MEMBERS) -> set[str]:
    members = archive.infolist()
    _require(len(members) <= max_members, "Too many archive members")
    _require(sum(info.file_size for info in members) <= MAX_UNCOMPRESSED_BYTES, "Archive exceeds expansion limit")
    names: set[str] = set()
    folded: set[str] = set()
    prefixes: dict[str, tuple[str, bool]] = {}
    for info in members:
        name = info.filename.rstrip("/")
        mode = stat.S_IFMT(info.external_attr >> 16)
        parts = name.split("/")
        _require(bool(name) and info.orig_filename == info.filename
                 and all(p and p not in {".", ".."} and not p.endswith((".", " ")) for p in parts)
                 and not any(ord(c) < 32 or c in '<>:"\\|?*' for c in name)
                 and not any(re.fullmatch(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])",
                                          p.split(".", 1)[0].rstrip(" "), re.IGNORECASE) for p in parts)
                 and "\x00" not in info.orig_filename,
                 "Unsafe archive member path")
        _require(mode in {0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG}, "Non-regular archive member")
        _require(not info.flag_bits & 1 and name.casefold() not in folded, "Encrypted or duplicate archive member")
        folded.add(name.casefold())
        for count in range(1, len(parts) + 1):
            prefix = "/".join(parts[:count])
            directory = count < len(parts) or info.is_dir()
            identity = (prefix, directory)
            _require(prefixes.setdefault(prefix.casefold(), identity) == identity,
                     "Conflicting archive path or ancestor")
        if info.is_dir():
            _require(info.file_size == 0, "Invalid archive directory")
        else:
            names.add(name)
    return names


def _json(archive: zipfile.ZipFile, name: str) -> dict[str, Any]:
    value = json.loads(archive.read(name))
    if not isinstance(value, dict):
        raise ValueError("Invalid acceptance report")
    return value


def _verify_record(wheel: zipfile.ZipFile, names: set[str], record: str) -> None:
    seen: set[str] = set()
    rows = csv.reader(io.StringIO(wheel.read(record).decode("utf-8")), strict=True)
    for row in rows:
        _require(len(row) == 3, "Malformed wheel RECORD")
        name, digest, size = row
        _require(name in names and name not in seen, "Unexpected or duplicate wheel RECORD member")
        seen.add(name)
        if name == record:
            _require(digest == size == "", "Invalid wheel RECORD self-entry")
            continue
        data = wheel.read(name)
        encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
        _require(digest == f"sha256={encoded}" and size == str(len(data)), "Wheel RECORD digest or size mismatch")
    _require(seen == names, "Incomplete wheel RECORD")


def _wheel_metadata(data: bytes, filename: str, target: str, version: str) -> None:
    prefix = f"computerpilot_native-{version}-cp311-abi3-"
    _require(filename.startswith(prefix) and filename.endswith(".whl"), "Unexpected wheel name or ABI")
    platforms = filename[len(prefix):-4].split(".")
    _require(all(re.fullmatch(PLATFORM_PATTERNS[target], part) for part in platforms), "Incompatible wheel platform")
    tags = {f"cp311-abi3-{part}" for part in platforms}
    info = f"computerpilot_native-{version}.dist-info"
    with zipfile.ZipFile(io.BytesIO(data)) as wheel:
        names = archive_inventory(wheel)
        extension = "computerpilot_native.pyd" if target.startswith("windows-") else "computerpilot_native.abi3.so"
        required = {
            f"{info}/METADATA", f"{info}/WHEEL", f"{info}/RECORD",
            "computerpilot_native/__init__.py", f"computerpilot_native/{extension}",
        }
        _require(required <= names, "Missing wheel metadata or native extension")
        optional = {f"{info}/sboms/computerpilot-native.cyclonedx.json"}
        # No .pth, .data, entry points, unrelated modules or additional executables.
        # Allow conventional text license/notice files, not arbitrary dist-info payloads.
        license_pattern = re.compile(re.escape(info) + r"/(?:licenses/)?(?:LICENSE|NOTICE|COPYING)(?:[-_.][A-Za-z0-9_-]+)*")
        _require(all(name in required or name in optional or license_pattern.fullmatch(name) for name in names),
                 "Unexpected wheel install payload")
        _verify_record(wheel, names, f"{info}/RECORD")
        metadata = BytesParser().parsebytes(wheel.read(f"{info}/METADATA"))
        wheel_info = BytesParser().parsebytes(wheel.read(f"{info}/WHEEL"))
        _require(metadata.get_all("Name") == ["computerpilot-native"] and metadata.get_all("Version") == [version],
                 "Wheel distribution identity mismatch")
        _require(wheel_info.get_all("Wheel-Version") == ["1.0"] and wheel_info.get_all("Root-Is-Purelib") == ["false"],
                 "Expected a native wheel")
        _require(set(wheel_info.get_all("Tag", [])) == tags, "Wheel metadata tag mismatch")
        _require(not metadata.get_all("Requires-Dist"), "Unexpected native wheel dependency")


def validate_wheel_payload(payload: WheelPayload, *, target: str, native_version: str) -> None:
    """Recheck the immutable wheel bytes and target metadata at the packaging boundary."""
    _require(target in PLATFORM_PATTERNS and bool(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", native_version)),
             "Invalid target or version")
    _require(0 < len(payload.data) <= MAX_ARCHIVE_BYTES and _sha256(payload.data) == payload.sha256,
             "Wheel digest or size mismatch")
    try:
        _wheel_metadata(payload.data, payload.filename, target, native_version)
    except (KeyError, TypeError, OverflowError, zipfile.BadZipFile, UnicodeError, csv.Error) as exc:
        raise ValueError("Malformed wheel payload") from exc


def verify_wheel_licenses(payload: WheelPayload, *, version: str, source_license: bytes,
                          notice: bytes, cargo_lock: bytes, policy_bytes: bytes) -> None:
    """Bind redistribution notices and reviewed lock identity to the actual wheel.

    The checked RustSec revision records the audit snapshot, not perpetual
    vulnerability clearance. Release approval still requires current review.
    """
    policy = json.loads(policy_bytes)
    if not isinstance(policy, dict):
        raise ValueError("Invalid native license policy")
    _require(policy.get("schema_version") == 1
             and policy.get("cargo_lock_sha256") == _sha256(cargo_lock)
             and policy.get("license_sha256") == _sha256(source_license)
             and policy.get("notice_sha256") == _sha256(notice)
             and isinstance(policy.get("rustsec_revision"), str)
             and bool(re.fullmatch(r"[0-9a-f]{40}", policy["rustsec_revision"])),
             "Native license inventory does not match source")
    prefix = f"computerpilot_native-{version}.dist-info"
    try:
        with zipfile.ZipFile(io.BytesIO(payload.data)) as wheel:
            _require(wheel.read(f"{prefix}/licenses/LICENSE") == source_license
                     and wheel.read(f"{prefix}/licenses/NOTICE.txt") == notice,
                     "Native wheel license contents differ from source")
            metadata = BytesParser().parsebytes(wheel.read(f"{prefix}/METADATA"))
            _require(metadata.get_all("License-Expression") == ["Apache-2.0"]
                     and set(metadata.get_all("License-File", [])) == {"LICENSE", "NOTICE.txt"},
                     "Native wheel license metadata mismatch")
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ValueError("Native wheel redistribution notices missing") from exc


def _acceptance_reports(archive: zipfile.ZipFile, source_commit: str) -> None:
    report = _json(archive, "native-acceptance.json")
    _require(report.get("source_commit") == source_commit and report.get("output_parity") is True,
             "Acceptance source or output parity mismatch")
    for name, version in (("native-parity-311.json", "3.11."), ("native-parity-312.json", "3.12.")):
        report = _json(archive, name)
        counts = report.get("verification")
        _require(report.get("runtime_opt_in_verified") is True and str(report.get("python", "")).startswith(version)
                 and isinstance(counts, dict) and all(type(counts.get(k)) is int and counts[k] > 0 for k in ("span_cases", "depth_cases")),
                 "Incomplete Python parity report")
    xml = archive.read("native-pytest.xml").decode("utf-8")
    _require("<!DOCTYPE" not in xml.upper() and "<!ENTITY" not in xml.upper(), "Unsafe pytest XML")
    root = ET.fromstring(xml)
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    _require(bool(suites), "Missing pytest suite")
    for suite in suites:
        _require(int(suite.attrib["tests"]) > int(suite.attrib["skipped"]) >= 0
                 and int(suite.attrib["failures"]) == int(suite.attrib["errors"]) == 0, "Failed or empty pytest suite")


def inspect_acceptance_payload(archive_bytes: bytes, *, target: str, native_version: str,
                               source_commit: str, archive_sha256: str) -> WheelPayload:
    """Inspect payload integrity and evidence; this does not authorize a release."""
    _require(target in PLATFORM_PATTERNS and bool(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", native_version)),
             "Invalid target or version")
    _require(bool(re.fullmatch(r"[0-9a-f]{40}", source_commit)), "Invalid source commit")
    _require(0 < len(archive_bytes) <= MAX_ARCHIVE_BYTES and _sha256(archive_bytes) == archive_sha256,
             "Artifact digest or size mismatch")
    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            names = archive_inventory(archive)
            first = sorted(n for n in names if n.startswith("native/dist/first/") and n.endswith(".whl"))
            second = sorted(n for n in names if n.startswith("native/dist/second/") and n.endswith(".whl"))
            _require(len(first) == len(second) == 1, "Expected two independent wheel builds")
            filename = first[0].removeprefix("native/dist/first/")
            _require("/" not in filename and second[0] == f"native/dist/second/{filename}", "Wheel filenames differ")
            data = archive.read(first[0])
            digest = _sha256(data)
            _require(data == archive.read(second[0]), "Independent wheel builds differ")
            report = _json(archive, "native-wheel-reproducibility.json")
            _require(report.get("identical") is True and report.get("filenames") == [filename, filename]
                     and report.get("sha256") == [digest, digest], "Reproducibility report mismatch")
            _acceptance_reports(archive, source_commit)
            payload = WheelPayload(filename, digest, data)
            validate_wheel_payload(payload, target=target, native_version=native_version)
            return payload
    except (KeyError, TypeError, OverflowError, zipfile.BadZipFile, ET.ParseError, UnicodeError, csv.Error) as exc:
        raise ValueError("Malformed native acceptance archive") from exc


def verify_release_artifact(run: Mapping[str, Any], artifact: Mapping[str, Any], archive_bytes: bytes, *,
                            source_commit: str, target: str, native_version: str,
                            repository_id: int, workflow_id: int) -> VerifiedReleaseWheel:
    """Require the trusted main-push workflow and its exact attempt's artifact."""
    run_id, attempt, artifact_id = run.get("id"), run.get("run_attempt"), artifact.get("id")
    _require(all(type(x) is int and x > 0 for x in (repository_id, workflow_id, run_id, attempt, artifact_id)),
             "Invalid GitHub identity")
    path, repository, head_repository = run.get("path"), run.get("repository"), run.get("head_repository")
    if not isinstance(path, str) or not isinstance(repository, dict) or not isinstance(head_repository, dict):
        raise ValueError("Missing GitHub run metadata")
    _require(run.get("workflow_id") == workflow_id and path.split("@", 1)[0] == WORKFLOW_PATH
             and run.get("head_sha") == source_commit and run.get("head_branch") == "main"
             and run.get("event") == "push" and run.get("status") == "completed" and run.get("conclusion") == "success"
             and repository.get("id") == repository_id and head_repository.get("id") == repository_id,
             "Untrusted or unsuccessful native acceptance run")
    _require(artifact.get("name") == f"native-acceptance-{target}-attempt-{attempt}" and artifact.get("expired") is False
             and artifact.get("size_in_bytes") == len(archive_bytes), "Wrong or expired native acceptance artifact")
    identity = artifact.get("workflow_run")
    if not isinstance(identity, dict):
        raise ValueError("Missing GitHub artifact metadata")
    _require(identity.get("id") == run_id and identity.get("repository_id") == repository_id
             and identity.get("head_repository_id") == repository_id and identity.get("head_branch") == "main"
             and identity.get("head_sha") == source_commit, "Artifact source identity mismatch")
    digest = artifact.get("digest")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Missing GitHub artifact digest")
    payload = inspect_acceptance_payload(archive_bytes, target=target, native_version=native_version,
                                         source_commit=source_commit, archive_sha256=digest[7:])
    # Narrow the runtime-validated identities for static type checkers as well.
    assert isinstance(run_id, int) and isinstance(attempt, int) and isinstance(artifact_id, int)
    return VerifiedReleaseWheel(payload, target, source_commit, repository_id, run_id, attempt, artifact_id, digest[7:])

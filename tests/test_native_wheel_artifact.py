from __future__ import annotations

import base64
import hashlib
import io
import json
import stat
import zipfile
from typing import Any

import pytest

from scripts.native_wheel_artifact import WORKFLOW_PATH, inspect_acceptance_payload, verify_release_artifact

SHA = "a" * 40
VERSION = "0.1.0"
TARGET = "linux-amd64"
FILENAME = f"computerpilot_native-{VERSION}-cp310-abi3-manylinux_2_34_x86_64.whl"
FIRST = f"native/dist/first/{FILENAME}"
SECOND = f"native/dist/second/{FILENAME}"


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _zip(members: dict[str, bytes], *, extra: tuple[zipfile.ZipInfo, bytes] | None = None) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, data in members.items():
            archive.writestr(path, data)
        if extra is not None:
            archive.writestr(*extra)
    return output.getvalue()


def _json(value: Any) -> bytes:
    return json.dumps(value).encode()


def _members(tag: str = "cp310-abi3-manylinux_2_34_x86_64", *, bad_record: bool = False) -> dict[str, bytes]:
    prefix = f"computerpilot_native-{VERSION}.dist-info"
    wheel_members = {
        f"{prefix}/METADATA": b"Name: computerpilot-native\nVersion: 0.1.0\n",
        f"{prefix}/WHEEL": f"Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: {tag}\n".encode(),
        "computerpilot_native/computerpilot_native.abi3.so": b"fixture, not an executable wheel",
    }
    rows = [f"{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode('ascii')},{len(data)}"
            for name, data in wheel_members.items()]
    record = f"{prefix}/RECORD"
    wheel_members[record] = ("\n".join([*rows, f"{record},,"]) + "\n").encode()
    if bad_record:
        wheel_members[f"{prefix}/METADATA"] += b"Summary: modified after RECORD\n"
    wheel = _zip(wheel_members)
    members = {
        FIRST: wheel, SECOND: wheel,
        "native-wheel-reproducibility.json": _json({"identical": True, "filenames": [FILENAME, FILENAME],
                                                     "sha256": [_digest(wheel)] * 2}),
        "native-acceptance.json": _json({"source_commit": SHA, "output_parity": True}),
        "native-pytest.xml": b'<testsuites><testsuite tests="2" skipped="0" errors="0" failures="0"/></testsuites>',
    }
    for suffix, version in (("310", "3.10.1"), ("312", "3.12.1")):
        members[f"native-parity-{suffix}.json"] = _json({"python": version, "runtime_opt_in_verified": True,
                                                        "verification": {"span_cases": 1, "depth_cases": 1}})
    return members


def _inspect(data: bytes, target: str = TARGET, digest: str | None = None) -> Any:
    return inspect_acceptance_payload(data, target=target, native_version=VERSION, source_commit=SHA,
                                      archive_sha256=digest or _digest(data))


def _identity(data: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    return ({
        "id": 11, "run_attempt": 2, "workflow_id": 13, "path": WORKFLOW_PATH + "@refs/heads/main",
        "head_sha": SHA, "head_branch": "main", "event": "push", "status": "completed", "conclusion": "success",
        "repository": {"id": 17}, "head_repository": {"id": 17},
    }, {
        "id": 19, "name": f"native-acceptance-{TARGET}-attempt-2", "expired": False,
        "size_in_bytes": len(data), "digest": f"sha256:{_digest(data)}",
        "workflow_run": {"id": 11, "repository_id": 17, "head_repository_id": 17, "head_branch": "main", "head_sha": SHA},
    })


def _release(run: dict[str, Any], artifact: dict[str, Any], data: bytes) -> Any:
    return verify_release_artifact(run, artifact, data, source_commit=SHA, target=TARGET, native_version=VERSION,
                                   repository_id=17, workflow_id=13)


def test_payload_and_exact_attempt_identity() -> None:
    members = _members()
    data = _zip(members)
    payload = _inspect(data)
    assert payload.filename == FILENAME and payload.data == members[FIRST] and payload.sha256 == _digest(members[FIRST])
    run, artifact = _identity(data)
    verified = _release(run, artifact, data)
    assert verified.payload == payload and verified.run_id == 11 and verified.run_attempt == 2
    assert verified.source_commit == SHA and verified.artifact_id == 19 and verified.artifact_sha256 == _digest(data)


@pytest.mark.parametrize(("field", "value"), [
    ("event", "pull_request"), ("conclusion", "failure"), ("status", "in_progress"), ("head_sha", "b" * 40),
    ("head_branch", "feature"), ("workflow_id", 14), ("path", ".github/workflows/other.yml"),
    ("head_repository", {"id": 18}), ("run_attempt", 3),
])
def test_untrusted_run_is_refused(field: str, value: Any) -> None:
    data = _zip(_members())
    run, artifact = _identity(data)
    run[field] = value
    with pytest.raises(ValueError):
        _release(run, artifact, data)


@pytest.mark.parametrize(("field", "value"), [
    ("name", "native-acceptance-linux-amd64-attempt-1"), ("expired", True),
    ("digest", "sha256:" + "b" * 64), ("size_in_bytes", 1),
    ("workflow_run", {"id": 12}),
])
def test_mismatched_artifact_is_refused(field: str, value: Any) -> None:
    data = _zip(_members())
    run, artifact = _identity(data)
    artifact[field] = value
    with pytest.raises(ValueError):
        _release(run, artifact, data)


@pytest.mark.parametrize("missing", [SECOND, "native-wheel-reproducibility.json", "native-parity-310.json", "native-pytest.xml"])
def test_incomplete_evidence_is_refused(missing: str) -> None:
    members = _members()
    del members[missing]
    with pytest.raises(ValueError):
        _inspect(_zip(members))


@pytest.mark.parametrize(("name", "replacement"), [
    (SECOND, b"different wheel"),
    ("native-wheel-reproducibility.json", b'{"identical": false}'),
    ("native-acceptance.json", b'{"source_commit": "wrong", "output_parity": true}'),
    ("native-pytest.xml", b'<testsuite tests="2" skipped="0" errors="0" failures="1"/>'),
    ("native-pytest.xml", b'<!DOCTYPE testsuite [<!ENTITY x "test">]><testsuite/>'),
    ("native-parity-310.json", b'{"runtime_opt_in_verified": false}'),
])
def test_failed_or_inconsistent_evidence_is_refused(name: str, replacement: bytes) -> None:
    members = _members()
    members[name] = replacement
    with pytest.raises(ValueError):
        _inspect(_zip(members))


@pytest.mark.parametrize("name", ["../escape", "/absolute", "C:/drive", "a\\b", FIRST.upper()])
def test_unsafe_or_duplicate_archive_path_is_refused(name: str) -> None:
    members = _members()
    # zipfile normalizes backslashes on Windows when writing. Inject the raw
    # name into both ZIP headers instead of testing a sanitized fixture.
    if name == "a\\b":
        members["a/b"] = b"unsafe"
        data = _zip(members)
        assert data.count(b"a/b") == 2
        data = data.replace(b"a/b", b"a\\b")
    else:
        members[name] = b"unsafe"
        data = _zip(members)
    with pytest.raises(ValueError):
        _inspect(data)


def test_normalized_zip_name_does_not_hide_backslash(monkeypatch: pytest.MonkeyPatch) -> None:
    members = _members()
    members["a/b"] = b"unsafe"
    data = _zip(members)
    assert data.count(b"a/b") == 2
    data = data.replace(b"a/b", b"a\\b")
    original = zipfile.ZipInfo.__init__

    def normalized(info: zipfile.ZipInfo, *args: Any, **kwargs: Any) -> None:
        original(info, *args, **kwargs)
        info.filename = info.filename.replace("\\", "/")

    monkeypatch.setattr(zipfile.ZipInfo, "__init__", normalized)
    with pytest.raises(ValueError, match="Unsafe archive member path"):
        _inspect(data)


def test_symlink_member_is_refused() -> None:
    info = zipfile.ZipInfo("link")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ValueError, match="Non-regular"):
        _inspect(_zip(_members(), extra=(info, b"outside")))


def test_wrong_target_or_metadata_tag_is_refused() -> None:
    with pytest.raises(ValueError, match="platform"):
        _inspect(_zip(_members()), "linux-arm64")
    with pytest.raises(ValueError, match="tag mismatch"):
        _inspect(_zip(_members("cp312-cp312-manylinux_2_34_x86_64")))


def test_corrupt_digest_and_archive_are_refused() -> None:
    with pytest.raises(ValueError, match="digest"):
        _inspect(_zip(_members()), digest="b" * 64)
    with pytest.raises(ValueError, match="Malformed"):
        _inspect(b"not a zip")


def test_archive_limits_are_enforced_before_reading_members(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import native_wheel_artifact

    monkeypatch.setattr(native_wheel_artifact, "MAX_UNCOMPRESSED_BYTES", 1)
    with pytest.raises(ValueError, match="expansion limit"):
        _inspect(_zip(_members()))


def test_wheel_record_must_match_contents() -> None:
    with pytest.raises(ValueError, match="RECORD digest"):
        _inspect(_zip(_members(bad_record=True)))

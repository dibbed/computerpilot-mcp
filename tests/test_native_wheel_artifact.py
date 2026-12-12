from __future__ import annotations

import base64
import hashlib
import io
import json
import stat
import subprocess
import tarfile
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from scripts.native_wheel_artifact import WORKFLOW_PATH, inspect_acceptance_payload, verify_release_artifact
from scripts.native_wheel_fetch import GitHubArtifactAPI, collect_release_wheels
from scripts.package_release import SUPPORTED_TARGETS, build_artifact

_FIXTURE_LICENSE = b"fixture license\n"
_FIXTURE_NOTICE = b"fixture notice\n"
_FIXTURE_LOCK = b"fixture cargo lock\n"
_FIXTURE_POLICY = json.dumps({
    "schema_version": 1, "cargo_lock_sha256": hashlib.sha256(_FIXTURE_LOCK).hexdigest(),
    "license_sha256": hashlib.sha256(_FIXTURE_LICENSE).hexdigest(),
    "notice_sha256": hashlib.sha256(_FIXTURE_NOTICE).hexdigest(), "rustsec_revision": "a" * 40,
}).encode()

SHA = "a" * 40
VERSION = "0.1.0"
TARGET = "linux-amd64"
FILENAME = f"computerpilot_native-{VERSION}-cp311-abi3-manylinux_2_34_x86_64.whl"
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


def _members(tag: str = "cp311-abi3-manylinux_2_34_x86_64", *, bad_record: bool = False,
             filename: str = FILENAME, extension: str = ".abi3.so",
             extra_wheel: dict[str, bytes] | None = None) -> dict[str, bytes]:
    prefix = f"computerpilot_native-{VERSION}.dist-info"
    wheel_members = {
        f"{prefix}/METADATA": b"Name: computerpilot-native\nVersion: 0.1.0\nLicense-Expression: Apache-2.0\n"
                             b"License-File: LICENSE\nLicense-File: NOTICE.txt\n",
        f"{prefix}/licenses/LICENSE": _FIXTURE_LICENSE,
        f"{prefix}/licenses/NOTICE.txt": _FIXTURE_NOTICE,
        f"{prefix}/WHEEL": f"Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: {tag}\n".encode(),
        "computerpilot_native/__init__.py": b"from .computerpilot_native import *\n",
        f"computerpilot_native/computerpilot_native{extension}": b"fixture, not an executable wheel",
    }
    wheel_members.update(extra_wheel or {})
    rows = [f"{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode('ascii')},{len(data)}"
            for name, data in wheel_members.items()]
    record = f"{prefix}/RECORD"
    wheel_members[record] = ("\n".join([*rows, f"{record},,"]) + "\n").encode()
    if bad_record:
        wheel_members[f"{prefix}/METADATA"] += b"Summary: modified after RECORD\n"
    wheel = _zip(wheel_members)
    members = {
        f"native/dist/first/{filename}": wheel, f"native/dist/second/{filename}": wheel,
        "native-wheel-reproducibility.json": _json({"identical": True, "filenames": [filename, filename],
                                                     "sha256": [_digest(wheel)] * 2}),
        "native-acceptance.json": _json({"source_commit": SHA, "output_parity": True}),
        "native-pytest.xml": b'<testsuites><testsuite tests="2" skipped="0" errors="0" failures="0"/></testsuites>',
    }
    for suffix, version in (("311", "3.11.1"), ("312", "3.12.1")):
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


@pytest.mark.parametrize("missing", [SECOND, "native-wheel-reproducibility.json", "native-parity-311.json", "native-pytest.xml"])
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
    ("native-parity-311.json", b'{"runtime_opt_in_verified": false}'),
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


_MATRIX_TAGS = {
    "windows-amd64": "win_amd64",
    "linux-amd64": "manylinux_2_34_x86_64",
    "linux-arm64": "manylinux_2_34_aarch64",
}


class _MatrixAPI:
    def __init__(self) -> None:
        self.run, _ = _identity(b"fixture")
        self.jobs: list[dict[str, Any]] = [
            {"name": f"Native acceptance ({target})", "status": "completed", "conclusion": "success",
             "head_sha": SHA, "run_id": 11, "run_attempt": 2}
            for target in _MATRIX_TAGS
        ]
        self.artifacts: list[dict[str, Any]] = []
        self.archives: dict[int, bytes] = {}
        self.downloads: list[int] = []
        self.run_reads = 0
        self.rerun = False
        self.incomplete_inventory = False
        for index, (target, platform) in enumerate(_MATRIX_TAGS.items(), 20):
            tag = f"cp311-abi3-{platform}"
            filename = f"computerpilot_native-{VERSION}-{tag}.whl"
            data = _zip(_members(tag, filename=filename, extension=".pyd" if target == "windows-amd64" else ".abi3.so"))
            _, artifact = _identity(data)
            artifact.update(id=index, name=f"native-acceptance-{target}-attempt-2")
            self.artifacts.append(artifact)
            self.archives[index] = data

    def metadata(self, path: str) -> dict[str, Any]:
        assert path.startswith("/repos/owner/repo/actions/runs/11")
        if path.endswith("/attempts/2/jobs?per_page=100"):
            return {"total_count": len(self.jobs), "jobs": self.jobs}
        if path.endswith("/artifacts?per_page=100"):
            return {"total_count": len(self.artifacts) + int(self.incomplete_inventory), "artifacts": self.artifacts}
        assert path.endswith("/runs/11")
        self.run_reads += 1
        if self.rerun and self.run_reads > 1:
            return {**self.run, "run_attempt": 3}
        return self.run

    def archive(self, path: str, size: int) -> bytes:
        artifact_id = int(path.split("/")[-2])
        self.downloads.append(artifact_id)
        data = self.archives[artifact_id]
        assert len(data) == size
        return data


def _collect(api: _MatrixAPI) -> Any:
    return collect_release_wheels(api, repository="owner/repo", repository_id=17, workflow_id=13,
                                  run_id=11, source_commit=SHA, native_version=VERSION)


@pytest.mark.parametrize("diagnostic", [False, True])
def test_collect_requires_all_three_same_attempt_wheels(diagnostic: bool) -> None:
    api = _MatrixAPI()
    if diagnostic:
        api.jobs.append({**api.jobs[0], "name": "Exact-source ARM64 diagnostic (not release acceptance)", "conclusion": "skipped"})
    api.artifacts.append({**api.artifacts[0], "id": 100, "name": "native-acceptance-windows-amd64-attempt-1"})
    wheels = _collect(api)
    assert set(wheels) == set(_MATRIX_TAGS)
    assert all(wheel.run_attempt == 2 and wheel.source_commit == SHA for wheel in wheels.values())
    assert api.downloads == list(range(20, 23))
    assert api.run_reads == 2


@pytest.mark.parametrize("case", ["missing_job", "unexpected_macos_job", "failed_job", "wrong_job_attempt", "wrong_job_sha",
                                  "diagnostic_ran", "duplicate_diagnostic", "skipped_acceptance",
                                  "missing_artifact", "duplicate_artifact", "duplicate_id", "wrong_origin",
                                  "oversize", "missing_digest", "expired", "incomplete_inventory", "wrong_run"])
def test_collect_rejects_invalid_matrix_before_downloading(case: str) -> None:
    api = _MatrixAPI()
    if case == "missing_job":
        api.jobs.pop()
    elif case in {"diagnostic_ran", "duplicate_diagnostic", "skipped_acceptance"}:
        diagnostic = {**api.jobs[0], "name": "Exact-source ARM64 diagnostic (not release acceptance)", "conclusion": "skipped"}
        if case == "diagnostic_ran":
            diagnostic["conclusion"] = "success"
        elif case == "duplicate_diagnostic":
            api.jobs.append(dict(diagnostic))
        else:
            api.jobs[0]["conclusion"] = "skipped"
        api.jobs.append(diagnostic)
    elif case == "unexpected_macos_job":
        api.jobs.append({**api.jobs[0], "name": "Native acceptance (macos-arm64)"})
    elif case == "failed_job":
        api.jobs[-1]["conclusion"] = "failure"
    elif case == "wrong_job_attempt":
        api.jobs[-1]["run_attempt"] = 1
    elif case == "wrong_job_sha":
        api.jobs[-1]["head_sha"] = "b" * 40
    elif case == "missing_artifact":
        api.artifacts.pop()
    elif case == "duplicate_artifact":
        api.artifacts.append(dict(api.artifacts[-1]))
    elif case == "duplicate_id":
        api.artifacts[-1]["id"] = api.artifacts[0]["id"]
    elif case == "wrong_origin":
        api.artifacts[-1]["workflow_run"] = {"id": 12}
    elif case == "oversize":
        api.artifacts[-1]["size_in_bytes"] = 100_000_000
    elif case == "missing_digest":
        del api.artifacts[-1]["digest"]
    elif case == "expired":
        api.artifacts[-1]["expired"] = True
    elif case == "incomplete_inventory":
        api.incomplete_inventory = True
    else:
        api.run["id"] = 12
    with pytest.raises(ValueError):
        _collect(api)
    assert api.downloads == []


@pytest.mark.parametrize(("target", "platform"), [
    ("macos-amd64", "macosx_10_12_x86_64"),
    ("macos-arm64", "macosx_11_0_arm64"),
])
def test_legacy_macos_wheel_validation_remains_available(target: str, platform: str) -> None:
    tag = f"cp311-abi3-{platform}"
    filename = f"computerpilot_native-{VERSION}-{tag}.whl"
    assert _inspect(_zip(_members(tag, filename=filename)), target=target).filename == filename


def test_collect_refuses_attempt_change_during_download() -> None:
    api = _MatrixAPI()
    api.rerun = True
    with pytest.raises(ValueError, match="attempt changed"):
        _collect(api)
    assert len(api.downloads) == 3


def test_download_does_not_forward_token_to_signed_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from email.message import Message
    from urllib.error import HTTPError
    from urllib.request import Request

    api = GitHubArtifactAPI("fixture-token")
    headers = Message()
    headers["Location"] = "https://example.invalid/signed?secret=fixture"
    requests: list[Request] = []

    def open_request(request: Request, **kwargs: Any) -> Any:
        requests.append(request)
        if len(requests) == 1:
            raise HTTPError(request.full_url, 302, "Found", headers, io.BytesIO())
        return io.BytesIO(b"zip")

    monkeypatch.setattr(api._opener, "open", open_request)
    assert api.archive("/repos/owner/repo/actions/artifacts/20/zip", 3) == b"zip"
    assert requests[0].get_header("Authorization") == "Bearer fixture-token"
    assert requests[1].get_header("Authorization") is None
    assert requests[1].full_url == headers["Location"]


@pytest.mark.parametrize("location", ["http://example.invalid/a", "https://user@example.invalid/a", "https://example.invalid:444/a"])
def test_download_rejects_unsafe_redirect(monkeypatch: pytest.MonkeyPatch, location: str) -> None:
    from email.message import Message
    from urllib.error import HTTPError
    from urllib.request import Request

    api = GitHubArtifactAPI("fixture-token")
    headers = Message()
    headers["Location"] = location
    calls: list[str] = []

    def open_request(request: Request, **kwargs: Any) -> Any:
        calls.append(request.full_url)
        raise HTTPError(request.full_url, 302, "Found", headers, io.BytesIO())

    monkeypatch.setattr(api._opener, "open", open_request)
    with pytest.raises(ValueError, match="Unsafe GitHub artifact download redirect"):
        api.archive("/repos/owner/repo/actions/artifacts/20/zip", 3)
    assert len(calls) == 1


def _release_git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _commit_fixture(root: Path) -> str:
    _release_git(root, "add", ".")
    _release_git(root, "-c", "user.name=Tests", "-c", "user.email=tests@example.invalid", "commit", "-m", "fixture")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


@pytest.fixture
def native_release_repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "source"
    root.mkdir()
    _release_git(root, "init")
    (root / "core").mkdir()
    (root / "native").mkdir()
    (root / "core/config.py").write_text('class Settings:\n    version: str = "0.2.7"\n', encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nversion = "0.2.7"\n', encoding="utf-8")
    (root / "native/pyproject.toml").write_text('[project]\nversion = "0.1.0"\n', encoding="utf-8")
    (root / "native/Cargo.toml").write_text('[package]\nversion = "0.1.0"\n', encoding="utf-8")
    for name, data in (("LICENSE", _FIXTURE_LICENSE), ("NOTICE.txt", _FIXTURE_NOTICE),
                       ("Cargo.lock", _FIXTURE_LOCK), ("license-inventory.json", _FIXTURE_POLICY)):
        (root / "native" / name).write_bytes(data)
    return root, _commit_fixture(root)


def _archive_members(path: Path) -> dict[str, bytes]:
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            return {name: archive.read(name) for name in archive.namelist()}
    with tarfile.open(path, "r:gz") as archive:
        result = {}
        for member in archive.getmembers():
            stream = archive.extractfile(member)
            assert stream is not None
            result[member.name] = stream.read()
        return result


@pytest.mark.parametrize("target", SUPPORTED_TARGETS)
def test_release_embeds_one_verified_target_wheel(native_release_repo: tuple[Path, str], tmp_path: Path, target: str) -> None:
    root, sha = native_release_repo
    wheel = replace(_collect(_MatrixAPI())[target], source_commit=sha)
    first = build_artifact(root, version="0.2.7", target=target, output_dir=tmp_path / "one", ref=sha, native_wheel=wheel)
    second = build_artifact(root, version="0.2.7", target=target, output_dir=tmp_path / "two", ref=sha, native_wheel=wheel)
    assert first.sha256 == second.sha256
    prefix = "computerpilot-mcp-v0.2.7/"
    contents = _archive_members(first.path)
    manifest = json.loads(contents[prefix + "RELEASE-MANIFEST.json"])
    native = manifest["native_wheel"]
    assert manifest["schema_version"] == 2 and manifest["source_commit"] == sha
    assert native["source_commit"] == sha and native["target"] == target
    assert native["sha256"] == wheel.payload.sha256 and native["size_bytes"] == len(wheel.payload.data)
    assert native["provenance"]["artifact_sha256"] == wheel.artifact_sha256
    assert native["provenance"]["run_id"] == 11 and native["provenance"]["run_attempt"] == 2
    assert [name for name in contents if name.endswith(".whl")] == [prefix + native["path"]]
    assert contents[prefix + native["path"]] == wheel.payload.data
    assert manifest["file_count"] + 1 == len(contents) == first.file_count


@pytest.mark.parametrize("case", ["wrong_sha", "wrong_target", "corrupt", "bad_path", "bad_provenance"])
def test_release_refuses_untrusted_wheel_before_writing(
    native_release_repo: tuple[Path, str], tmp_path: Path, case: str,
) -> None:
    root, sha = native_release_repo
    wheel = replace(_collect(_MatrixAPI())["windows-amd64"], source_commit=sha)
    if case == "wrong_sha":
        wheel = replace(wheel, source_commit="b" * 40)
    elif case == "wrong_target":
        wheel = replace(wheel, target="linux-amd64")
    elif case == "corrupt":
        wheel = replace(wheel, payload=replace(wheel.payload, data=b"corrupted"))
    elif case == "bad_path":
        wheel = replace(wheel, payload=replace(wheel.payload, filename="../" + wheel.payload.filename))
    else:
        wheel = replace(wheel, run_attempt=0)
    output = tmp_path / "refused"
    with pytest.raises(ValueError):
        build_artifact(root, version="0.2.7", target="windows-amd64", output_dir=output, ref=sha, native_wheel=wheel)
    assert not output.exists()


@pytest.mark.parametrize("path", ["RELEASE-MANIFEST.json", "native/WHEELS/forged.whl"])
def test_release_rejects_reserved_tracked_paths(native_release_repo: tuple[Path, str], tmp_path: Path, path: str) -> None:
    root, _ = native_release_repo
    tracked = root / path
    tracked.parent.mkdir(parents=True, exist_ok=True)
    tracked.write_bytes(b"untrusted")
    sha = _commit_fixture(root)
    with pytest.raises(RuntimeError, match="Reserved generated"):
        build_artifact(root, version="0.2.7", target="windows-amd64", output_dir=tmp_path / "refused", ref=sha)


def test_release_rejects_git_symlink_entry(native_release_repo: tuple[Path, str], tmp_path: Path) -> None:
    root, _ = native_release_repo
    blob = subprocess.check_output(["git", "hash-object", "-w", "--stdin"], input=b"../outside", cwd=root).decode().strip()
    _release_git(root, "update-index", "--add", "--cacheinfo", f"120000,{blob},link")
    _release_git(root, "-c", "user.name=Tests", "-c", "user.email=tests@example.invalid", "commit", "-m", "symlink")
    with pytest.raises(RuntimeError, match="Non-regular"):
        build_artifact(root, version="0.2.7", target="windows-amd64", output_dir=tmp_path / "refused")


def test_native_release_cli_requires_complete_matrix(
    native_release_repo: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import package_release

    root, sha = native_release_repo
    monkeypatch.setattr(package_release, "PROJECT_ROOT", root)
    output = tmp_path / "refused"
    monkeypatch.setattr(package_release, "_collect_native", lambda *args: {})
    with pytest.raises(RuntimeError, match="Incomplete native"):
        package_release.main(["--version", "0.2.7", "--all", "--native-run-id", "11", "--ref", sha, "--output-dir", str(output)])
    assert not output.exists()
    with pytest.raises(SystemExit, match="requires --all"):
        package_release.main(["--version", "0.2.7", "--target", "windows-amd64", "--native-run-id", "11"])


def test_native_release_cli_embeds_complete_matrix(
    native_release_repo: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from scripts import package_release

    root, sha = native_release_repo
    monkeypatch.setattr(package_release, "PROJECT_ROOT", root)
    wheels = {target: replace(wheel, source_commit=sha) for target, wheel in _collect(_MatrixAPI()).items()}
    monkeypatch.setattr(package_release, "_collect_native", lambda *args: wheels)
    output = tmp_path / "packages"
    assert package_release.main([
        "--version", "0.2.7", "--all", "--native-run-id", "11", "--ref", sha, "--output-dir", str(output), "--json",
    ]) == 0
    results = json.loads(capsys.readouterr().out)["artifacts"]
    assert {result["target"] for result in results} == set(SUPPORTED_TARGETS)
    for result in results:
        contents = _archive_members(output / result["name"])
        wheel = wheels[result["target"]].payload
        assert contents["computerpilot-mcp-v0.2.7/native/wheels/" + wheel.filename] == wheel.data


@pytest.mark.parametrize("paths", [
    ["CON.txt"], ["aux .txt"], ["COM¹.bin"], ["CONOUT$"],
    ["dir/name."], ["dir/name "], ["dir/a?b"], ["dir/a|b"],
    ["parent", "parent/child"], ["parent/child", "parent"],
    ["Parent/one", "parent/two"], ["parent/", "Parent/file"],
])
def test_archive_refuses_windows_aliases_and_ancestor_conflicts(paths: list[str]) -> None:
    members = _members()
    for name in paths:
        members[name] = b"" if name.endswith("/") else b"unsafe"
    with pytest.raises(ValueError, match=r"Unsafe archive member path|Conflicting archive path"):
        _inspect(_zip(members))


@pytest.mark.parametrize("name", [
    "startup.pth", "sitecustomize.py", "computerpilot_native/extra.py",
    "computerpilot_native/other.abi3.so",
    "computerpilot_native-0.1.0.data/scripts/run",
    "computerpilot_native-0.1.0.dist-info/entry_points.txt",
])
def test_wheel_rejects_unexpected_install_payload_even_with_valid_record(name: str) -> None:
    with pytest.raises(ValueError, match="Unexpected wheel install payload"):
        _inspect(_zip(_members(extra_wheel={name: b"fixture"})))


def test_wheel_refuses_unexpected_runtime_dependency() -> None:
    metadata = b"Name: computerpilot-native\nVersion: 0.1.0\nRequires-Dist: another-package\n"
    with pytest.raises(ValueError, match="Unexpected native wheel dependency"):
        _inspect(_zip(_members(extra_wheel={"computerpilot_native-0.1.0.dist-info/METADATA": metadata})))


def test_wheel_permits_conventional_license_and_sbom_payload() -> None:
    extras = {
        "computerpilot_native-0.1.0.dist-info/licenses/LICENSE": b"license fixture",
        "computerpilot_native-0.1.0.dist-info/licenses/NOTICE.txt": b"notice fixture",
        "computerpilot_native-0.1.0.dist-info/sboms/computerpilot-native.cyclonedx.json": b"{}",
    }
    members = _members(extra_wheel=extras)
    assert _inspect(_zip(members)).data == members[FIRST]


def test_native_release_requires_notice_matching_tracked_source(native_release_repo: tuple[Path, str], tmp_path: Path) -> None:
    root, _ = native_release_repo
    (root / "native/NOTICE.txt").write_bytes(b"modified notice")
    sha = _commit_fixture(root)
    wheel = replace(_collect(_MatrixAPI())["windows-amd64"], source_commit=sha)
    output = tmp_path / "refused"
    with pytest.raises(ValueError, match="license inventory"):
        build_artifact(root, version="0.2.7", target="windows-amd64", output_dir=output, ref=sha, native_wheel=wheel)
    assert not output.exists()

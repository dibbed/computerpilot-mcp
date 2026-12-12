"""Collect a complete native acceptance matrix through authenticated GitHub HTTPS.

This release-only helper never installs wheels or extracts archive members.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scripts.native_wheel_artifact import (
    MAX_ARCHIVE_BYTES,
    RELEASE_TARGETS,
    WORKFLOW_PATH,
    VerifiedReleaseWheel,
    verify_release_artifact,
)

API_ROOT = "https://api.github.com"
MAX_METADATA_BYTES = 4 * 1024 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


class ArtifactAPI(Protocol):
    def metadata(self, path: str) -> dict[str, Any]: ...
    def archive(self, path: str, size: int) -> bytes: ...


class GitHubArtifactAPI:
    """Fixed-origin API client; never forward authorization to signed download URLs."""

    def __init__(self, token: str, *, timeout: float = 30.0) -> None:
        if not token or any(c.isspace() for c in token) or timeout <= 0:
            raise ValueError("A valid GitHub token and positive timeout are required")
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ComputerPilot-release-packager",
        }
        self._timeout = timeout
        self._opener = build_opener(_NoRedirect())

    def _request(self, path: str) -> Request:
        if not path.startswith("/repos/") or "#" in path or any(c.isspace() for c in path):
            raise ValueError("Invalid GitHub API path")
        return Request(API_ROOT + path, headers=self._headers)

    def metadata(self, path: str) -> dict[str, Any]:
        try:
            with self._opener.open(self._request(path), timeout=self._timeout) as response:
                data = response.read(MAX_METADATA_BYTES + 1)
        except (URLError, OSError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            raise ValueError("GitHub metadata request failed") from None
        if len(data) > MAX_METADATA_BYTES:
            raise ValueError("GitHub metadata exceeds limit")
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError("Invalid GitHub metadata response")
        return value

    def archive(self, path: str, size: int) -> bytes:
        if type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES:
            raise ValueError("Invalid artifact download size")
        try:
            with self._opener.open(self._request(path), timeout=self._timeout):
                raise ValueError("Expected GitHub artifact download redirect")
        except HTTPError as exc:
            try:
                location = exc.headers.get("Location") if exc.code == 302 else None
            finally:
                exc.close()
        except (URLError, OSError):
            raise ValueError("GitHub artifact request failed") from None
        if not location:
            raise ValueError("Missing GitHub artifact download redirect")
        # Location comes from the authenticated API, not from artifact metadata.
        # Reject unsafe schemes/userinfo and do not follow further redirects.
        try:
            url = urlsplit(location)
            valid = (url.scheme == "https" and bool(url.hostname) and url.port in (None, 443)
                     and url.username is None and url.password is None and not url.fragment)
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Unsafe GitHub artifact download redirect")
        try:
            with self._opener.open(Request(location), timeout=self._timeout) as response:
                data = response.read(size + 1)
        except (URLError, OSError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            # Signed URLs and credentials must not appear in exceptions/logs.
            raise ValueError("GitHub artifact download failed") from None
        if len(data) != size:
            raise ValueError("GitHub artifact size mismatch")
        return data


def _complete_rows(response: Mapping[str, Any], field: str) -> list[dict[str, Any]]:
    rows = response.get(field)
    if (not isinstance(rows, list) or type(response.get("total_count")) is not int
            or response["total_count"] != len(rows) or not all(isinstance(row, dict) for row in rows)):
        raise ValueError(f"Incomplete or invalid GitHub {field} inventory")
    return rows


def _require_run(run: Mapping[str, Any], *, run_id: int, repository_id: int,
                 workflow_id: int, source_commit: str) -> int:
    attempt = run.get("run_attempt")
    repository, head_repository = run.get("repository"), run.get("head_repository")
    path = run.get("path")
    if (run.get("id") != run_id or type(attempt) is not int or attempt < 1
            or run.get("workflow_id") != workflow_id or not isinstance(path, str)
            or path.split("@", 1)[0] != WORKFLOW_PATH or run.get("head_sha") != source_commit
            or run.get("head_branch") != "main" or run.get("event") != "push"
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or not isinstance(repository, dict) or repository.get("id") != repository_id
            or not isinstance(head_repository, dict) or head_repository.get("id") != repository_id):
        raise ValueError("Untrusted or unsuccessful native acceptance run")
    return attempt


def collect_release_wheels(api: ArtifactAPI, *, repository: str, repository_id: int,
                           workflow_id: int, run_id: int, source_commit: str,
                           native_version: str) -> dict[str, VerifiedReleaseWheel]:
    """Return all supported verified wheels or fail without staging a partial matrix."""
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
            or any(part in {".", ".."} for part in repository.split("/"))
            or not re.fullmatch(r"[0-9a-f]{40}", source_commit)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", native_version)
            or not all(type(i) is int and i > 0 for i in (repository_id, workflow_id, run_id))):
        raise ValueError("Invalid release source identity")
    base = f"/repos/{repository}/actions"
    run_path = f"{base}/runs/{run_id}"

    def check_run(value: Mapping[str, Any]) -> int:
        return _require_run(value, run_id=run_id, repository_id=repository_id,
                            workflow_id=workflow_id, source_commit=source_commit)

    run = api.metadata(run_path)
    attempt = check_run(run)
    jobs = _complete_rows(api.metadata(f"{run_path}/attempts/{attempt}/jobs?per_page=100"), "jobs")
    expected = {f"Native acceptance ({target})" for target in RELEASE_TARGETS}
    # GitHub includes the dispatch-only diagnostic as skipped on ordinary runs.
    # Never exclude a required acceptance target, a running diagnostic, or an unknown job.
    diagnostics = [job for job in jobs if job.get("name") == "Exact-source ARM64 diagnostic (not release acceptance)"]
    if len(diagnostics) == 1:
        diagnostic = diagnostics[0]
        if (diagnostic.get("status") == "completed" and diagnostic.get("conclusion") == "skipped"
                and diagnostic.get("run_id") == run_id and diagnostic.get("run_attempt") == attempt
                and diagnostic.get("head_sha") == source_commit):
            jobs.remove(diagnostic)
    if (len(jobs) != len(expected) or any(not isinstance(j.get("name"), str) for j in jobs)
            or {j.get("name") for j in jobs} != expected or any(
                j.get("status") != "completed" or j.get("conclusion") != "success" or j.get("head_sha") != source_commit
                or j.get("run_id") != run_id or j.get("run_attempt") != attempt for j in jobs
            )):
        raise ValueError("Incomplete or unsuccessful exact-attempt native matrix")
    artifacts = _complete_rows(api.metadata(f"{run_path}/artifacts?per_page=100"), "artifacts")
    selected: dict[str, dict[str, Any]] = {}
    ids: set[int] = set()
    for target in RELEASE_TARGETS:
        name = f"native-acceptance-{target}-attempt-{attempt}"
        candidates = [row for row in artifacts if row.get("name") == name]
        if len(candidates) != 1:
            raise ValueError(f"Expected one exact-attempt artifact for {target}")
        item = candidates[0]
        artifact_id, size, digest, origin = item.get("id"), item.get("size_in_bytes"), item.get("digest"), item.get("workflow_run")
        if (type(artifact_id) is not int or artifact_id <= 0 or artifact_id in ids
                or type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES or item.get("expired") is not False
                or not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                or not isinstance(origin, dict) or origin.get("id") != run_id
                or origin.get("repository_id") != repository_id or origin.get("head_repository_id") != repository_id
                or origin.get("head_branch") != "main" or origin.get("head_sha") != source_commit):
            raise ValueError(f"Invalid artifact identity for {target}")
        ids.add(artifact_id)
        selected[target] = item
    wheels: dict[str, VerifiedReleaseWheel] = {}
    for target, item in selected.items():
        data = api.archive(f"{base}/artifacts/{item['id']}/zip", item["size_in_bytes"])
        wheels[target] = verify_release_artifact(run, item, data, source_commit=source_commit, target=target,
                                                 native_version=native_version, repository_id=repository_id,
                                                 workflow_id=workflow_id)
    # Refuse a rerun started while collection was underway.
    if check_run(api.metadata(run_path)) != attempt:
        raise ValueError("Native acceptance attempt changed during collection")
    return wheels

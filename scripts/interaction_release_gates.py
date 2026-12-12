"""Read-only, exact-source GitHub evidence for the v0.12 release decision.

Workflow success is machine evidence, not independent human sign-off or owner
publication authorization. No local boolean attestation can satisfy a gate.
"""
from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

REPO = "dibbed/computerpilot-mcp"
MAX_API_BYTES = 16 * 1024 * 1024
API = Callable[[str], Any]


@dataclass(frozen=True)
class WorkflowRequirement:
    path: str
    jobs: frozenset[str]
    artifacts: tuple[str, ...] = ()


def _matrix(prefix: str, values: tuple[str, ...]) -> frozenset[str]:
    return frozenset(f"{prefix} ({value})" for value in values)


_PLATFORMS = ("windows-latest", "ubuntu-latest")
_PYTHONS = ("3.11", "3.12")
_TARGETS = ("windows-amd64", "linux-amd64", "linux-arm64")
_BACKENDS = ("python", "rust")
_FORMAL_SUITES = ("formal", "formal-foreground", "formal-explorer")
_INTERACTION = ".github/workflows/interaction-soak.yml"
WORKFLOWS = {
    "ci": WorkflowRequirement(".github/workflows/ci.yml", _matrix(
        "Test & Validate", tuple(f"{platform}, Python {python}" for platform in ("Windows", "Linux") for python in _PYTHONS),
    )),
    "native": WorkflowRequirement(".github/workflows/native-backend-acceptance.yml", _matrix("Native acceptance", _TARGETS),
                                  tuple(f"native-acceptance-{target}-attempt-{{attempt}}" for target in _TARGETS)),
    "platform": WorkflowRequirement(".github/workflows/platform-validation.yml",
                                    _matrix("Release Gate", ("Windows, Python 3.12", "Linux, Python 3.12"))),
    "packaging": WorkflowRequirement(".github/workflows/release-packaging.yml", frozenset({"package"})),
    "pypi": WorkflowRequirement(".github/workflows/pypi-validation.yml",
                                _matrix("verify-wheel", tuple(f"{os}, {py}" for os in _PLATFORMS for py in _PYTHONS)),
                                tuple(f"pypi-{os}-py{py}" for os in _PLATFORMS for py in _PYTHONS)),
    "mcpb": WorkflowRequirement(".github/workflows/mcpb-validation.yml",
                                _matrix("verify-bundle", tuple(f"{os}, {py}" for os in _PLATFORMS for py in _PYTHONS)),
                                tuple(f"mcpb-{os}-py{py}" for os in _PLATFORMS for py in _PYTHONS)),
    "formal": WorkflowRequirement(
        _INTERACTION, _matrix("qualification", tuple(f"{b}, {s}" for b in _BACKENDS for s in _FORMAL_SUITES))
        | {"aggregate-formal"},
        (*tuple(f"interaction-{s}-{b}-attempt-{{attempt}}" for b in _BACKENDS for s in _FORMAL_SUITES),
         "interaction-formal-aggregate-attempt-{attempt}"),
    ),
    "soak": WorkflowRequirement(
        _INTERACTION, _matrix("qualification", tuple(f"{b}, soak" for b in _BACKENDS)),
        tuple(f"interaction-soak-{b}-attempt-{{attempt}}" for b in _BACKENDS),
    ),
    "measurements": WorkflowRequirement(
        _INTERACTION, frozenset({"paired-performance", "model-and-tokenizer", "dependency-audit", "desktop-reproduction"}),
        tuple(f"interaction-{name}-attempt-{{attempt}}" for name in
              ("paired-performance", "model-context", "dependency-audit", "desktop-reproduction")),
    ),
}


def _github_api(path: str) -> Any:
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "--method", "GET", path],
        capture_output=True, check=True, timeout=30,
    )
    if not 0 < len(result.stdout) <= MAX_API_BYTES:
        raise ValueError("GitHub evidence response exceeds inspection budget")
    return json.loads(result.stdout)


def _positive_id(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError("Evidence requires a positive numeric GitHub ID")
    return value


def _complete_rows(data: Any, key: str) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        raise ValueError("Invalid GitHub evidence response")
    rows = data.get(key)
    if (not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
            or len(rows) != data.get("total_count") or len(rows) > 100):
        raise ValueError("Incomplete or oversized GitHub evidence response")
    return rows


def _verify_run(key: str, run_id: int, sha: str, fetch: API) -> None:
    spec = WORKFLOWS[key]
    base = f"repos/{REPO}/actions/runs/{run_id}"
    run = fetch(base)
    if (not isinstance(run, dict) or run.get("id") != run_id or run.get("head_sha") != sha
            or run.get("path") != spec.path or run.get("event") not in {"workflow_dispatch", "push"}
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or (run.get("repository") or {}).get("full_name") != REPO
            or (run.get("head_repository") or {}).get("full_name") != REPO):
        raise ValueError(f"{key}: wrong source/workflow or unsuccessful GitHub run")
    attempt = _positive_id(run.get("run_attempt"))
    jobs = _complete_rows(fetch(f"{base}/attempts/{attempt}/jobs?per_page=100"), "jobs")
    for name in spec.jobs:
        matches = [job for job in jobs if job.get("name") == name]
        if len(matches) != 1 or matches[0].get("status") != "completed" or matches[0].get("conclusion") != "success":
            raise ValueError(f"{key}: required job did not pass: {name}")
    if spec.artifacts:
        artifacts = _complete_rows(fetch(f"{base}/artifacts?per_page=100"), "artifacts")
        for template in spec.artifacts:
            name = template.format(attempt=attempt)
            matches = [row for row in artifacts if row.get("name") == name]
            if (len(matches) != 1 or matches[0].get("expired") is not False
                    or not isinstance(matches[0].get("size_in_bytes"), int) or matches[0]["size_in_bytes"] <= 0):
                raise ValueError(f"{key}: missing, expired or duplicate artifact: {name}")


_REVIEW_KEYS = ("human_review", "docs", "rollback", "soak_resources")


def _review_attestations(
    config: Any, sha: str, runs: dict[str, int], fetch: API,
) -> dict[str, bool]:
    result = dict.fromkeys(_REVIEW_KEYS, False)
    if config is None:
        return result
    if not isinstance(config, dict) or set(config) != {"pr", "review_id"}:
        raise ValueError("Independent review evidence requires PR and review IDs")
    base = f"repos/{REPO}/pulls/{_positive_id(config['pr'])}"
    pr = fetch(base)
    if (not isinstance(pr, dict) or (pr.get("head") or {}).get("sha") != sha
            or ((pr.get("head") or {}).get("repo") or {}).get("full_name") != REPO):
        raise ValueError("Independent review PR is not bound to the exact candidate")
    review_id = _positive_id(config["review_id"])
    reviews = fetch(f"{base}/reviews?per_page=100")
    if not isinstance(reviews, list) or len(reviews) >= 100 or not all(isinstance(row, dict) for row in reviews):
        raise ValueError("Incomplete independent review history")
    matches = [row for row in reviews if row.get("id") == review_id]
    if len(matches) != 1:
        raise ValueError("Independent review not found")
    review = matches[0]
    user = review.get("user") or {}
    login = user.get("login")
    if (review.get("state") != "APPROVED" or review.get("commit_id") != sha
            or review.get("author_association") not in {"OWNER", "MEMBER", "COLLABORATOR"}
            or user.get("type") != "User" or not isinstance(login, str) or not login
            or login.casefold().endswith("[bot]") or login.casefold() == str((pr.get("user") or {}).get("login", "")).casefold()):
        raise ValueError("Review is stale, non-independent or not an authorized approval")
    if any((row.get("user") or {}).get("login") == login and row.get("id", 0) > review_id
           and row.get("state") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"} for row in reviews):
        raise ValueError("Independent approval has been superseded")
    lines = str(review.get("body") or "").splitlines()
    if f"ComputerPilot-v0.12.0-qualification: {sha}" not in lines:
        raise ValueError("Independent approval lacks the explicit qualification scope")
    for name in _REVIEW_KEYS:
        prefix = f"{name}: approved "
        links = [line[len(prefix):] for line in lines if line.startswith(prefix)]
        if len(links) != 1 or not re.fullmatch(r"https://[^\s]+", links[0]):
            continue
        if name == "soak_resources":
            expected = f"https://github.com/{REPO}/actions/runs/{runs.get('soak', 0)}"
            if links[0] != expected:
                continue
        result[name] = True
    return result


def validate_release_evidence(evidence: Any, sha: str, *, fetch: API = _github_api) -> dict[str, bool]:
    if (not isinstance(evidence, dict) or set(evidence) - {"source_sha", "runs", "review"}
            or evidence.get("source_sha") != sha or not re.fullmatch(r"[a-f0-9]{40}", sha)):
        raise ValueError("Release evidence is not bound to the exact candidate")
    raw_runs = evidence.get("runs")
    if not isinstance(raw_runs, dict) or set(raw_runs) - WORKFLOWS.keys():
        raise ValueError("Unknown or invalid release workflow evidence")
    runs = {key: _positive_id(value) for key, value in raw_runs.items()}
    for key, run_id in runs.items():
        _verify_run(key, run_id, sha, fetch)
    review = _review_attestations(evidence.get("review"), sha, runs, fetch)
    return {
        "ci": "ci" in runs,
        "native": "native" in runs,
        "installation": {"pypi", "mcpb", "platform", "packaging"} <= runs.keys(),
        "security": "measurements" in runs and "native" in runs,
        "soak": "soak" in runs and review["soak_resources"],
        "docs": review["docs"],
        "human_review": review["human_review"],
        "rollback": review["rollback"],
        "formal_run": "formal" in runs,
        "measurements_run": "measurements" in runs,
    }

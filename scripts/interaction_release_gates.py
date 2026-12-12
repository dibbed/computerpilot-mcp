"""Read-only, exact-source GitHub evidence for the v0.12 release decision.

Workflow success is machine evidence, not independent human sign-off or owner
publication authorization. No local boolean attestation can satisfy a gate.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from scripts.native_wheel_artifact import archive_inventory, inspect_acceptance_payload

REPO = "dibbed/computerpilot-mcp"
MAX_API_BYTES = 16 * 1024 * 1024
API = Callable[[str], Any]
REQUIRED_RELEASE_GATES = (
    "soak", "native", "ci", "security", "docs", "installation", "human_review",
    "performance", "context", "rollback", "both_backends",
)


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
    ), tuple(f"ci-{platform}-{py}-attempt-{{attempt}}" for platform in ("Windows", "Linux") for py in _PYTHONS)),
    "native": WorkflowRequirement(".github/workflows/native-backend-acceptance.yml", _matrix("Native acceptance", _TARGETS),
                                  tuple(f"native-acceptance-{target}-attempt-{{attempt}}" for target in _TARGETS)),
    "platform": WorkflowRequirement(".github/workflows/platform-validation.yml",
                                    _matrix("Release Gate", ("Windows, Python 3.12", "Linux, Python 3.12")),
                                    ("rollback-Windows-attempt-{attempt}", "rollback-Linux-attempt-{attempt}")),
    "packaging": WorkflowRequirement(".github/workflows/release-packaging.yml", frozenset({"package"}),
                                     ("packaging-attempt-{attempt}",)),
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
    return result.stdout if path.endswith("/zip") else json.loads(result.stdout)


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


def _download(row: dict[str, Any], run_id: int, sha: str, fetch: API) -> dict[str, bytes]:
    size, origin = row.get("size_in_bytes"), row.get("workflow_run")
    if (type(size) is not int or not 0 < size <= MAX_API_BYTES or not isinstance(origin, dict)
            or origin.get("id") != run_id or origin.get("head_sha") != sha):
        raise ValueError("Invalid archive size or originating run")
    artifact_id = _positive_id(row.get("id"))
    data = fetch(f"repos/{REPO}/actions/artifacts/{artifact_id}/zip")
    if (not isinstance(data, bytes) or len(data) != size
            or row.get("digest") != "sha256:" + hashlib.sha256(data).hexdigest()):
        raise ValueError("GitHub artifact size or SHA-256 mismatch")
    if row["name"].startswith("native-acceptance-"):
        target = row["name"].removeprefix("native-acceptance-").split("-attempt-")[0]
        inspect_acceptance_payload(data, target=target, native_version="0.1.0", source_commit=sha,
                                   archive_sha256=row["digest"].removeprefix("sha256:"))
        return {}
    # No extraction. The largest partition contains 159 trials, with XML, log,
    # fixture and sometimes pytest's identical 'current' alias for each.
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive_inventory(archive, max_members=1024)
        return {name: archive.read(name) for name in names}


def _member(files: dict[str, bytes], basename: str) -> bytes:
    matches = [data for path, data in files.items() if path.split("/")[-1] == basename]
    if len(matches) != 1 or not matches[0]:
        raise ValueError(f"Missing, empty or ambiguous artifact member: {basename}")
    return matches[0]


def _formal_archive(files: dict[str, bytes], name: str, sha: str, digests: set[str]) -> None:
    raw = _member(files, "formal-report.json")
    report = json.loads(raw)
    if (report.get("before", {}).get("head") != sha or report.get("source_clean") is not True
            or report.get("source_unchanged_during_run") is not True):
        raise ValueError("Formal archive source mismatch")
    if name.startswith("interaction-formal-aggregate-"):
        if (report.get("formal_trials_certified") is not True or report.get("passed_trials") != 180
                or report.get("release_gates", {}).get("both_backends") is not True):
            raise ValueError("Formal aggregate did not certify both backends")
        return
    backend = report.get("backend_requested")
    suite = {"non-foreground": "formal", "dedicated-foreground": "formal-foreground",
             "dedicated-explorer": "formal-explorer"}.get(report.get("scope"))
    rows = report["executed"]["trial_records"]
    if not name.startswith(f"interaction-{suite}-{backend}-attempt-") or not rows:
        raise ValueError("Formal artifact scope or backend mismatch")
    for row in rows:
        log = row["log_path"]
        for path, digest in ((log, row["log_sha256"]), (log.removesuffix(".log") + ".xml", row["junit_sha256"]),
                             (row["evidence_path"], row["evidence_sha256"])):
            data = files.get("cp-interaction-formal/" + path)
            if not data or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("Missing or mismatched raw GitHub trial evidence")
    digests.add(hashlib.sha256(raw).hexdigest())


def _soak_archive(files: dict[str, bytes], name: str, sha: str) -> None:
    from scripts.interaction_soak_evidence import validate

    raw = _member(files, "events.jsonl")
    rows = [json.loads(line) for line in raw.splitlines()]
    backend = name.split("-")[2]
    result = validate(rows, source_sha=sha, backend=backend, hours=1)
    result["events_sha256"] = hashlib.sha256(raw).hexdigest()
    if rows[0].get("resource_schema") != 2 or result != json.loads(_member(files, "validation.json")):
        raise ValueError("Raw soak evidence differs from validation")


def _measurements(files: dict[str, bytes], name: str, run_id: int, sha: str, digests: set[str]) -> None:
    if name.startswith("interaction-paired-performance-"):
        raw = _member(files, "summary.json")
        summary = json.loads(raw)
        if summary.get("run_id") != str(run_id):
            raise ValueError("Performance evidence belongs to another run")
        for i, label in enumerate(("baseline", "candidate", "candidate", "baseline")):
            path = f"{i}-{label}.json"
            if hashlib.sha256(_member(files, path)).hexdigest() != summary["reports"].get(path):
                raise ValueError("GitHub ABBA report mismatch")
        digests.add(hashlib.sha256(raw).hexdigest())
    elif name.startswith("interaction-model-context-"):
        suite = ET.fromstring(_member(files, "junit.xml")).find("testsuite")
        if (suite is None or suite.get("tests") != "2" or len(suite.findall("testcase")) != 2
                or any(suite.get(k) != "0" for k in ("skipped", "errors", "failures"))):
            raise ValueError("Incomplete model/tokenizer test run")
        # Upload may include the same file via pytest's 'current' link.
        contexts = {v for k, v in files.items() if k.endswith("/context-bench.json")}
        models = {v for k, v in files.items() if k.endswith("/model-evidence.json")}
        if len(contexts) != 1 or len(models) != 1 or json.loads(models.pop()).get("cleanup") is not True:
            raise ValueError("Missing or inconsistent model/tokenizer evidence")
        digests.add(hashlib.sha256(contexts.pop()).hexdigest())
    elif name.startswith("interaction-desktop-reproduction-"):
        from scripts.interaction_backend_benchmark import pair_order, validate_member

        report = json.loads(_member(files, "report.json"))
        pairs = [json.loads(line) for line in _member(files, "pairs.jsonl").splitlines()]
        if (report["source"]["head"] != sha or report["source_stable"] is not True or report["workload"] != "desktop"
                or report["samples"] != pairs or len(pairs) != 31):
            raise ValueError("Desktop benchmark evidence mismatch")
        for i, pair in enumerate(pairs):
            if pair["index"] != i or pair["order"] != list(pair_order(i)) or pair["warmup_pair"] is not (i == 0):
                raise ValueError("Invalid desktop pair order or warmup")
            for backend in _BACKENDS:
                validate_member(pair[backend], backend, f"cp-pair-{i:03d}")
    else:
        audit = json.loads(_member(files, "cp-final-osv.json"))
        if (not audit["results"] or len(audit["results"]) != audit["package_count"]
                or any(row["advisory_ids"] != [] for row in audit["results"])):
            raise ValueError("Incomplete or unsuccessful dependency evidence")


def _packaging(files: dict[str, bytes], sha: str) -> None:
    import tarfile

    checksums = _member(files, "SHA256SUMS.txt").decode("ascii").splitlines()
    if len(checksums) != len(_TARGETS):
        raise ValueError("Missing or repeated source checksums")
    for target in _TARGETS:
        prefix = "computerpilot-mcp-v0.12.0"
        suffix = ".zip" if target.startswith("windows") else ".tar.gz"
        name = f"{prefix}-{target}{suffix}"
        payload = _member(files, name)
        if f"{hashlib.sha256(payload).hexdigest()}  {name}" not in checksums:
            raise ValueError("Source archive checksum mismatch")
        path = f"{prefix}/RELEASE-MANIFEST.json"
        if suffix == ".zip":
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                count = len(archive_inventory(archive, max_members=4096)) - 1
                manifest = json.loads(archive.read(path))
        else:
            with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tar:
                members = tar.getmembers()
                count = sum(item.isfile() for item in members) - 1
                if len(members) > 4096 or sum(item.size for item in members) > 32 * 1024 * 1024:
                    raise ValueError("Oversized source archive")
                stream = tar.extractfile(path)
                if stream is None:
                    raise ValueError("Missing source manifest")
                manifest = json.load(stream)
        if (manifest.get("version") != "0.12.0" or manifest.get("target") != target or manifest.get("source_commit") != sha
                or count <= 0 or manifest.get("file_count") != count or manifest.get("bundled_tunnel_runtime_included") is not False):
            raise ValueError("Source manifest mismatch")


def _check_archive(key: str, name: str, files: dict[str, bytes], run_id: int, sha: str, digests: set[str]) -> None:
    if key == "ci":
        root = ET.fromstring(_member(files, ".pytest-results.xml"))
        if root.tag != "testsuites" or len(root) != 1 or root[0].tag != "testsuite":
            raise ValueError("Invalid CI test report")
        cases = root[0].findall("testcase")
        skipped = sum(case.find("skipped") is not None for case in cases)
        if (len(cases) <= skipped or root[0].get("tests") != str(len(cases)) or root[0].get("skipped") != str(skipped)
                or any(root[0].get(k) != "0" for k in ("failures", "errors"))
                or root.find(".//failure") is not None or root.find(".//error") is not None):
            raise ValueError("Empty, failing or inconsistent CI test report")
    elif key == "formal":
        _formal_archive(files, name, sha, digests)
    elif key == "measurements":
        _measurements(files, name, run_id, sha, digests)
    elif key == "soak":
        _soak_archive(files, name, sha)
    elif key == "platform":
        proof = json.loads(_member(files, "rollback.json"))
        if (proof.get("candidate") != sha or proof.get("stable") != "144788c0b6691177ff2ecba8a25e5f542d57210c"
                or proof.get("reopened") is not True or proof.get("activated") is not False
                or proof.get("jobs") != 1 or proof.get("workflows") != 1
                or not {"jobs.sqlite3", "workflows.sqlite3"} <= proof.get("backup", {}).keys()):
            raise ValueError("Disposable rollback proof missing or incomplete")
    elif key == "packaging":
        _packaging(files, sha)
    elif key in {"pypi", "mcpb"}:
        wheel = key == "pypi"
        report = json.loads(_member(files, "verification.json" if wheel else "bundle-verification.json"))
        packages = [v for k, v in files.items() if k.endswith(".whl" if wheel else ".mcpb")]
        if (report.get("source_commit") != sha or report.get("ok") is not True or len(packages) != 1
                or report.get("wheel_sha256" if wheel else "sha256") != hashlib.sha256(packages[0]).hexdigest()):
            raise ValueError("Installation report is not bound to the exact package")


def _verified_archives(
    key: str, spec: WorkflowRequirement, run_id: int, sha: str, fetch: API,
    *, attempts: dict[str, int] | None = None, events: tuple[str, ...] = ("workflow_dispatch", "push"),
) -> Iterator[tuple[str, dict[str, bytes]]]:
    base = f"repos/{REPO}/actions/runs/{run_id}"
    run = fetch(base)
    if (not isinstance(run, dict) or run.get("id") != run_id or run.get("head_sha") != sha
            or run.get("path") != spec.path or run.get("event") not in events
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or (run.get("repository") or {}).get("full_name") != REPO
            or (run.get("head_repository") or {}).get("full_name") != REPO):
        raise ValueError(f"{key}: wrong source/workflow or unsuccessful GitHub run")
    attempt = _positive_id(run.get("run_attempt"))
    jobs = _complete_rows(fetch(f"{base}/attempts/{attempt}/jobs?per_page=100"), "jobs")
    for name in spec.jobs:
        matches = [job for job in jobs if job.get("name") == name]
        if (len(matches) != 1 or matches[0].get("status") != "completed" or matches[0].get("conclusion") != "success"
                or matches[0].get("head_sha") != sha or matches[0].get("run_id") != run_id or matches[0].get("run_attempt") != attempt):
            raise ValueError(f"{key}: required job did not pass: {name}")
    if spec.artifacts:
        artifacts = _complete_rows(fetch(f"{base}/artifacts?per_page=100"), "artifacts")
        for template in spec.artifacts:
            name = template.format(attempt=attempt)
            matches = [row for row in artifacts if row.get("name") == name]
            if (len(matches) != 1 or matches[0].get("expired") is not False
                    or not isinstance(matches[0].get("size_in_bytes"), int) or matches[0]["size_in_bytes"] <= 0):
                raise ValueError(f"{key}: missing, expired or duplicate artifact: {name}")
            yield name, _download(matches[0], run_id, sha, fetch)
    latest = fetch(base)
    if latest.get("run_attempt") != attempt or latest.get("status") != "completed" or latest.get("conclusion") != "success":
        raise ValueError(f"{key}: run changed while inspecting evidence")
    if attempts is not None:
        attempts[key] = attempt


def _verify_run(
    key: str, run_id: int, sha: str, fetch: API, digests: set[str], *, attempts: dict[str, int] | None = None,
) -> None:
    for name, files in _verified_archives(key, WORKFLOWS[key], run_id, sha, fetch, attempts=attempts):
        _check_archive(key, name, files, run_id, sha, digests)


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


def validate_release_evidence(
    evidence: Any, sha: str, *, input_digests: set[str] | None = None, fetch: API = _github_api,
    verified_attempts: dict[str, int] | None = None,
) -> dict[str, bool]:
    if (not isinstance(evidence, dict) or set(evidence) - {"source_sha", "runs", "review"}
            or evidence.get("source_sha") != sha or not re.fullmatch(r"[a-f0-9]{40}", sha)):
        raise ValueError("Release evidence is not bound to the exact candidate")
    raw_runs = evidence.get("runs")
    if not isinstance(raw_runs, dict) or set(raw_runs) - WORKFLOWS.keys():
        raise ValueError("Unknown or invalid release workflow evidence")
    runs = {key: _positive_id(value) for key, value in raw_runs.items()}
    digests: set[str] = set()
    for key, run_id in runs.items():
        _verify_run(key, run_id, sha, fetch, digests, attempts=verified_attempts)
    expected = 6 * int("formal" in runs) + 2 * int("measurements" in runs)
    if len(digests) != expected or digests != (input_digests or set()):
        raise ValueError("Local inputs differ from the raw artifacts of the verified GitHub runs")
    review = _review_attestations(evidence.get("review"), sha, runs, fetch)
    return {
        "ci": "ci" in runs,
        "native": "native" in runs,
        "installation": {"pypi", "mcpb", "platform", "packaging"} <= runs.keys(),
        "security": "measurements" in runs and "native" in runs,
        "soak": "soak" in runs and review["soak_resources"],
        "docs": review["docs"],
        "human_review": review["human_review"],
        "rollback": "platform" in runs and review["rollback"],
        "formal_run": "formal" in runs,
        "measurements_run": "measurements" in runs,
    }


def require_publication_evidence(sha: str, run_id: int, *, fetch: API = _github_api) -> None:
    """Require the exact hosted, independently reviewed aggregate before publication."""
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Invalid publication source")
    run_id = _positive_id(run_id)
    spec = WorkflowRequirement(_INTERACTION, frozenset({"verify-evidence"}), ("reviewed-inputs-attempt-{attempt}",))
    archives = dict(_verified_archives("publication", spec, run_id, sha, fetch, events=("workflow_dispatch",)))
    raw = _member(next(iter(archives.values())), "formal-report.json")
    report = json.loads(raw)
    if not isinstance(report, dict):
        raise ValueError("Invalid publication report")
    before = report.get("before")
    if (not isinstance(before, dict) or before.get("head") != sha or before.get("clean") is not True
            or before != report.get("after") or report.get("source_clean") is not True
            or report.get("source_unchanged_during_run") is not True
            or report.get("scope") != "aggregate-only" or report.get("backend_requested") != "rust"
            or report.get("passed_trials") != 180 or report.get("formal_trials_certified") is not True
            or report.get("formal_release_ready") is not True):
        raise ValueError("Publication report did not qualify the exact source")
    gates = report.get("release_gates")
    if not isinstance(gates, dict) or set(gates) != set(REQUIRED_RELEASE_GATES) or any(
        value is not True for value in gates.values()
    ):
        raise ValueError("Publication report has open or missing gates")
    executed = report.get("executed")
    if not isinstance(executed, dict):
        raise ValueError("Missing authenticated aggregate inputs")
    evidence = executed.get("external_release_evidence")
    if (not isinstance(evidence, dict) or not isinstance(evidence.get("runs"), dict)
            or set(evidence["runs"]) != set(WORKFLOWS) or "review" not in evidence):
        raise ValueError("Publication requires all nine runs and independent review")
    digests = executed.get("external_input_digests")
    attempts = executed.get("external_run_attempts")
    if (not isinstance(digests, list) or len(digests) != 8
            or any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value) for value in digests)
            or len(set(digests)) != 8 or not isinstance(attempts, dict) or set(attempts) != set(WORKFLOWS)
            or any(type(value) is not int or value < 1 for value in attempts.values())):
        raise ValueError("Publication inputs lack exact archive digests or run attempts")
    current_attempts: dict[str, int] = {}
    verified = validate_release_evidence(evidence, sha, input_digests=set(digests),
                                         fetch=fetch, verified_attempts=current_attempts)
    if not all(verified.values()) or current_attempts != attempts:
        raise ValueError("Publication evidence or independent approval changed since aggregation")


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publication-sha", required=True)
    parser.add_argument("--verification-run", required=True, type=int)
    args = parser.parse_args()
    require_publication_evidence(args.publication_sha, args.verification_run)
    print("Exact-source publication evidence verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

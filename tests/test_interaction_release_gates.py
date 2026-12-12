"""External gate verification must fail closed on stale or incomplete evidence."""
from __future__ import annotations

from typing import Any

import pytest

from scripts.interaction_release_gates import REPO, WORKFLOWS, validate_release_evidence

SHA = "a" * 40


def _fixture() -> tuple[dict[str, Any], dict[str, Any]]:
    data: dict[str, Any] = {"source_sha": SHA, "runs": {key: index for index, key in enumerate(WORKFLOWS, 1)}}
    responses: dict[str, Any] = {}
    for key, run_id in data["runs"].items():
        spec = WORKFLOWS[key]
        base = f"repos/{REPO}/actions/runs/{run_id}"
        responses[base] = {"id": run_id, "head_sha": SHA, "path": spec.path, "event": "workflow_dispatch",
                           "status": "completed", "conclusion": "success", "run_attempt": 1,
                           "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO}}
        jobs = [{"name": name, "status": "completed", "conclusion": "success"} for name in sorted(spec.jobs)]
        responses[f"{base}/attempts/1/jobs?per_page=100"] = {"total_count": len(jobs), "jobs": jobs}
        artifacts = [{"name": name.format(attempt=1), "expired": False, "size_in_bytes": 100} for name in spec.artifacts]
        responses[f"{base}/artifacts?per_page=100"] = {"total_count": len(artifacts), "artifacts": artifacts}
    pr = f"repos/{REPO}/pulls/123"
    responses[pr] = {"head": {"sha": SHA, "repo": {"full_name": REPO}}, "user": {"login": "implementer"}}
    body = "\n".join([f"ComputerPilot-v0.12.0-qualification: {SHA}",
                      "human_review: approved https://example.invalid/audit",
                      "docs: approved https://example.invalid/docs",
                      "rollback: approved https://example.invalid/rehearsal",
                      f"soak_resources: approved https://github.com/{REPO}/actions/runs/{data['runs']['soak']}"])
    responses[f"{pr}/reviews?per_page=100"] = [{"id": 9, "commit_id": SHA, "state": "APPROVED",
                                              "user": {"login": "independent-reviewer", "type": "User"},
                                              "author_association": "COLLABORATOR", "body": body}]
    return data, responses


def test_machine_runs_do_not_substitute_for_independent_review() -> None:
    data, api = _fixture()
    result = validate_release_evidence(data, SHA, fetch=api.__getitem__)
    assert result["formal_run"] and result["measurements_run"]
    assert result["ci"] and result["native"] and result["installation"] and result["security"]
    assert not any(result[key] for key in ("soak", "docs", "rollback", "human_review"))
    data["review"] = {"pr": 123, "review_id": 9}
    assert all(validate_release_evidence(data, SHA, fetch=api.__getitem__).values())


@pytest.mark.parametrize("attack", ["stale", "wrong_workflow", "missing_job", "expired_artifact", "self_review", "stale_review"])
def test_external_evidence_rejects_wrong_identity_or_missing_proof(attack: str) -> None:
    data, api = _fixture()
    base = f"repos/{REPO}/actions/runs/{data['runs']['formal']}"
    if attack == "stale":
        api[base]["head_sha"] = "b" * 40
    elif attack == "wrong_workflow":
        api[base]["path"] = ".github/workflows/ci.yml"
    elif attack == "missing_job":
        rows = api[f"{base}/attempts/1/jobs?per_page=100"]
        rows["jobs"].pop()
        rows["total_count"] -= 1
    elif attack == "expired_artifact":
        api[f"{base}/artifacts?per_page=100"]["artifacts"][0]["expired"] = True
    else:
        data["review"] = {"pr": 123, "review_id": 9}
        review = api[f"repos/{REPO}/pulls/123/reviews?per_page=100"][0]
        if attack == "self_review":
            review["user"]["login"] = "implementer"
        else:
            review["commit_id"] = "b" * 40
    with pytest.raises(ValueError):
        validate_release_evidence(data, SHA, fetch=api.__getitem__)


def test_caller_cannot_supply_a_boolean_or_unbound_review() -> None:
    data, api = _fixture()
    data["human_review"] = True
    with pytest.raises(ValueError):
        validate_release_evidence(data, SHA, fetch=api.__getitem__)
    del data["human_review"]
    data["review"] = {"pr": 123, "review_id": 9}
    review = api[f"repos/{REPO}/pulls/123/reviews?per_page=100"][0]
    review["body"] = f"ComputerPilot-v0.12.0-qualification: {SHA}\nsoak_resources: approved https://example.invalid"
    result = validate_release_evidence(data, SHA, fetch=api.__getitem__)
    assert not result["soak"] and not result["human_review"] and not result["rollback"]

"""External gate verification must fail closed on stale or incomplete evidence."""
from __future__ import annotations

import hashlib
import io
import json
import tarfile
import zipfile
from typing import Any

import pytest

from scripts.interaction_release_gates import REPO, WORKFLOWS, validate_release_evidence

SHA = "a" * 40


def _raw_files(key: str, name: str, run_id: int, inputs: set[str]) -> dict[str, bytes]:
    if key == "ci":
        return {".pytest-results.xml": b'<testsuites><testsuite tests="2" errors="0" failures="0" skipped="1">'
                                       b'<testcase/><testcase><skipped/></testcase></testsuite></testsuites>'}
    if key == "platform":
        proof = {"stable": "144788c0b6691177ff2ecba8a25e5f542d57210c", "candidate": SHA,
                 "reopened": True, "activated": False, "jobs": 1, "workflows": 1,
                 "backup": {"jobs.sqlite3": "a" * 64, "workflows.sqlite3": "b" * 64}}
        return {"rollback.json": json.dumps(proof).encode()}
    if key == "packaging":
        return _source_packages()
    if key == "native":
        from test_native_wheel_artifact import _MATRIX_TAGS, VERSION, _members

        target = name.removeprefix("native-acceptance-").split("-attempt-")[0]
        tag = f"cp311-abi3-{_MATRIX_TAGS[target]}"
        return _members(tag, filename=f"computerpilot_native-{VERSION}-{tag}.whl",
                        extension=".pyd" if target == "windows-amd64" else ".abi3.so")
    if key in {"pypi", "mcpb"}:
        wheel = key == "pypi"
        report = {"ok": True, "source_commit": SHA, "wheel_sha256" if wheel else "sha256": hashlib.sha256(b"package").hexdigest()}
        return {"package.whl" if wheel else "package.mcpb": b"package",
                "verification.json" if wheel else "bundle-verification.json": json.dumps(report).encode()}
    if key == "soak":
        from test_interaction_soak_validation import rows

        from scripts.interaction_continuous_soak import resource_summary
        from scripts.interaction_soak_evidence import validate

        records = rows()
        records[0]["resource_schema"] = records[-1]["resource_schema"] = 2
        backend = name.split("-")[2]
        if backend == "python":
            records[-1]["backend"] = {"mode": "python", "state": "disabled", "selected": "python"}
        for row in records[1:-1]:
            row.update(root_rss_bytes=500, root_handles=10, root_cpu_seconds=0.0)
        records[-1]["resources"] = resource_summary([r for r in records if r["kind"] == "cycle"],
                                                    [r for r in records if r["kind"] == "heartbeat"])
        events = b"\n".join(json.dumps(r).encode() for r in records)
        result = validate(records, source_sha=SHA, backend=backend, hours=1)
        result["events_sha256"] = hashlib.sha256(events).hexdigest()
        return {"events.jsonl": events, "validation.json": json.dumps(result).encode()}
    if key == "formal":
        formal: dict[str, Any] = {"before": {"head": SHA}, "source_clean": True, "source_unchanged_during_run": True}
        if "aggregate" in name:
            formal.update(formal_trials_certified=True, passed_trials=180, release_gates={"both_backends": True})
            return {"formal-report.json": json.dumps(formal).encode()}
        scope = "dedicated-foreground" if "foreground" in name else "dedicated-explorer" if "explorer" in name else "non-foreground"
        digest = hashlib.sha256(b"observed").hexdigest()
        formal.update(scope=scope, backend_requested="python" if "python" in name else "rust", executed={"trial_records": [{
            "log_path": "000.log", "evidence_path": "trial.json", "log_sha256": digest, "junit_sha256": digest, "evidence_sha256": digest,
        }]})
        raw = json.dumps(formal).encode()
        inputs.add(hashlib.sha256(raw).hexdigest())
        return {"cp-interaction-formal/" + k: v for k, v in
                {"formal-report.json": raw, "000.log": b"observed", "000.xml": b"observed", "trial.json": b"observed"}.items()}
    if "paired-performance" in name:
        files = {f"{i}-{source}.json": b"sample" for i, source in enumerate(("baseline", "candidate", "candidate", "baseline"))}
        files["summary.json"] = json.dumps({"run_id": str(run_id), "reports": {
            k: hashlib.sha256(v).hexdigest() for k, v in files.items()}}).encode()
        inputs.add(hashlib.sha256(files["summary.json"]).hexdigest())
        return files
    if "model-context" in name:
        inputs.add(hashlib.sha256(b"context").hexdigest())
        return {"fixtures/context-bench.json": b"context", "fixtures/model-evidence.json": b'{"cleanup":true}',
                "junit.xml": b'<testsuites><testsuite tests="2" errors="0" failures="0" skipped="0">'
                             b'<testcase/><testcase/></testsuite></testsuites>'}
    if "desktop-reproduction" in name:
        return _desktop_files()
    return {"cp-final-osv.json": b'{"package_count":1,"results":[{"advisory_ids":[]}]}'}


def _source_packages() -> dict[str, bytes]:
    files = {}
    prefix = "computerpilot-mcp-v0.12.0"
    for target in ("linux-amd64", "linux-arm64", "windows-amd64"):
        manifest = {"target": target, "version": "0.12.0", "source_commit": SHA, "file_count": 1,
                    "bundled_tunnel_runtime_included": False}
        contents = {f"{prefix}/RELEASE-MANIFEST.json": json.dumps(manifest).encode(), f"{prefix}/main.py": b"pass"}
        output = io.BytesIO()
        if target.startswith("windows"):
            with zipfile.ZipFile(output, "w") as archive:
                for path, data in contents.items():
                    archive.writestr(path, data)
            suffix = ".zip"
        else:
            with tarfile.open(fileobj=output, mode="w:gz") as tar:
                for path, data in contents.items():
                    info = tarfile.TarInfo(path)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
            suffix = ".tar.gz"
        files[f"{prefix}-{target}{suffix}"] = output.getvalue()
    files["SHA256SUMS.txt"] = "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in files.items()).encode()
    return files


def _desktop_files() -> dict[str, bytes]:
    from scripts.interaction_backend_benchmark import pair_order

    pairs = []
    for i in range(31):
        seed = f"cp-pair-{i:03d}"
        record: dict[str, Any] = {"index": i, "warmup_pair": i == 0, "order": pair_order(i)}
        for mode in pair_order(i):
            item = {"effect_verified": True, "cleanup": True, "effect_value": seed, "total_ms": 3, "open_observe_ms": 1,
                    "act_verify_ms": 1, "snapshot_bytes": 4, "peak_sampled_tree_rss_bytes": 1000, "sampled_tree_cpu_sec": 1,
                    "event_loop_lag_p95_ms": 1}
            status = {"selected": mode, "mode": mode, "state": "active" if mode == "rust" else "disabled"}
            record[mode] = {"seed": seed, "backend": status, "invocations": [item, item]}
        pairs.append(record)
    report = {"source": {"head": SHA}, "source_stable": True, "workload": "desktop", "samples": pairs}
    return {"report.json": json.dumps(report).encode(), "pairs.jsonl": b"\n".join(json.dumps(r).encode() for r in pairs)}


def _fixture() -> tuple[dict[str, Any], dict[str, Any], set[str]]:
    data: dict[str, Any] = {"source_sha": SHA, "runs": {key: index for index, key in enumerate(WORKFLOWS, 1)}}
    responses: dict[str, Any] = {}
    inputs: set[str] = set()
    for key, run_id in data["runs"].items():
        spec = WORKFLOWS[key]
        base = f"repos/{REPO}/actions/runs/{run_id}"
        responses[base] = {"id": run_id, "head_sha": SHA, "path": spec.path, "event": "workflow_dispatch",
                           "status": "completed", "conclusion": "success", "run_attempt": 1,
                           "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO}}
        jobs = [{"name": name, "status": "completed", "conclusion": "success", "head_sha": SHA,
                 "run_id": run_id, "run_attempt": 1} for name in sorted(spec.jobs)]
        responses[f"{base}/attempts/1/jobs?per_page=100"] = {"total_count": len(jobs), "jobs": jobs}
        artifacts = []
        for i, template in enumerate(spec.artifacts):
            name, artifact_id = template.format(attempt=1), run_id * 100 + i
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as archive:
                for path, content in _raw_files(key, name, run_id, inputs).items():
                    archive.writestr(path, content)
            data_zip = stream.getvalue()
            responses[f"repos/{REPO}/actions/artifacts/{artifact_id}/zip"] = data_zip
            artifacts.append({"id": artifact_id, "name": name, "expired": False, "size_in_bytes": len(data_zip),
                              "digest": "sha256:" + hashlib.sha256(data_zip).hexdigest(), "workflow_run": {"id": run_id, "head_sha": SHA}})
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
    return data, responses, inputs


def test_machine_runs_do_not_substitute_for_independent_review() -> None:
    data, api, inputs = _fixture()
    result = validate_release_evidence(data, SHA, fetch=api.__getitem__, input_digests=inputs)
    assert result["formal_run"] and result["measurements_run"]
    assert result["ci"] and result["native"] and result["installation"] and result["security"]
    assert not any(result[key] for key in ("soak", "docs", "rollback", "human_review"))
    data["review"] = {"pr": 123, "review_id": 9}
    assert all(validate_release_evidence(data, SHA, fetch=api.__getitem__, input_digests=inputs).values())


@pytest.mark.parametrize("attack", ["stale", "wrong_workflow", "missing_job", "expired_artifact", "self_review", "stale_review"])
def test_external_evidence_rejects_wrong_identity_or_missing_proof(attack: str) -> None:
    data, api, inputs = _fixture()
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
        validate_release_evidence(data, SHA, fetch=api.__getitem__, input_digests=inputs)


def test_caller_cannot_supply_a_boolean_or_unbound_review() -> None:
    data, api, inputs = _fixture()
    data["human_review"] = True
    with pytest.raises(ValueError):
        validate_release_evidence(data, SHA, fetch=api.__getitem__, input_digests=inputs)
    del data["human_review"]
    data["review"] = {"pr": 123, "review_id": 9}
    review = api[f"repos/{REPO}/pulls/123/reviews?per_page=100"][0]
    review["body"] = f"ComputerPilot-v0.12.0-qualification: {SHA}\nsoak_resources: approved https://example.invalid"
    result = validate_release_evidence(data, SHA, fetch=api.__getitem__, input_digests=inputs)
    assert not result["soak"] and not result["human_review"] and not result["rollback"]


@pytest.mark.parametrize("defect", [
    "metadata_only", "substituted_context", "wrong_origin", "zip_digest", "missing_raw", "soak", "platform", "packaging", "ci",
])
def test_release_requires_raw_evidence_from_the_selected_runs(defect: str) -> None:
    data, api, inputs = _fixture()
    key = defect if defect in {"soak", "platform", "packaging", "ci"} else "formal"
    run = data["runs"][key]
    row = api[f"repos/{REPO}/actions/runs/{run}/artifacts?per_page=100"]["artifacts"][0]
    path = f"repos/{REPO}/actions/artifacts/{row['id']}/zip"
    if defect == "metadata_only":
        inputs.clear()
    elif defect == "substituted_context":
        inputs.remove(hashlib.sha256(b"context").hexdigest())
        inputs.add("1" * 64)
    elif defect == "wrong_origin":
        row["workflow_run"]["id"] += 1
    elif defect == "zip_digest":
        api[path] = api[path][:-1] + b"!"
    else:
        stream = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(api[path])) as original, zipfile.ZipFile(stream, "w") as changed:
            for member in original.namelist():
                if member.endswith("000.xml"):
                    continue
                content = original.read(member)
                if member == "events.jsonl":
                    content = content.replace(b'"cleanup": true', b'"cleanup": false')
                if member == "rollback.json":
                    content = content.replace(b'"reopened": true', b'"reopened": false')
                if member.endswith(".tar.gz"):
                    content += b"changed"
                if member == ".pytest-results.xml":
                    content = content.replace(b'skipped="1"', b'skipped="0"')
                changed.writestr(member, content)
        api[path] = stream.getvalue()
        row.update(size_in_bytes=len(api[path]), digest="sha256:" + hashlib.sha256(api[path]).hexdigest())
    with pytest.raises(ValueError):
        validate_release_evidence(data, SHA, fetch=api.__getitem__, input_digests=inputs)


def _publication_fixture() -> tuple[dict[str, Any], dict[str, Any], set[str], int]:
    from scripts.interaction_formal_acceptance import REQUIRED_RELEASE_GATES

    data, api, inputs = _fixture()
    data["review"] = {"pr": 123, "review_id": 9}
    run_id = 90
    base = f"repos/{REPO}/actions/runs/{run_id}"
    api[base] = {"id": run_id, "head_sha": SHA, "path": ".github/workflows/interaction-soak.yml",
                 "event": "workflow_dispatch", "status": "completed", "conclusion": "success",
                 "run_attempt": 1, "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO}}
    api[f"{base}/attempts/1/jobs?per_page=100"] = {"total_count": 1, "jobs": [
        {"name": "verify-evidence", "status": "completed", "conclusion": "success",
         "head_sha": SHA, "run_id": run_id, "run_attempt": 1}]}
    report = {"scope": "aggregate-only", "backend_requested": "rust", "passed_trials": 180,
              "formal_trials_certified": True, "formal_release_ready": True,
              "source_clean": True, "source_unchanged_during_run": True,
              "before": {"head": SHA, "clean": True}, "after": {"head": SHA, "clean": True},
              "release_gates": dict.fromkeys(REQUIRED_RELEASE_GATES, True),
              "executed": {"external_release_evidence": data, "external_input_digests": sorted(inputs),
                           "external_run_attempts": dict.fromkeys(WORKFLOWS, 1)}}
    _publication_archive(api, run_id, report)
    return report, api, inputs, run_id


def _publication_archive(api: dict[str, Any], run_id: int, report: dict[str, Any]) -> None:
    base = f"repos/{REPO}/actions/runs/{run_id}"
    artifact_id = run_id * 100
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("formal-report.json", json.dumps(report).encode())
    raw = stream.getvalue()
    api[f"repos/{REPO}/actions/artifacts/{artifact_id}/zip"] = raw
    api[f"{base}/artifacts?per_page=100"] = {"total_count": 1, "artifacts": [
        {"id": artifact_id, "name": "reviewed-inputs-attempt-1", "expired": False,
         "size_in_bytes": len(raw), "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
         "workflow_run": {"id": run_id, "head_sha": SHA}}]}


def test_publication_requires_completed_reviewed_aggregate() -> None:
    from scripts.interaction_release_gates import require_publication_evidence

    _, api, _, run_id = _publication_fixture()
    require_publication_evidence(SHA, run_id, fetch=api.__getitem__)


@pytest.mark.parametrize("defect", [
    "machine_only", "false_gate", "mixed_source", "wrong_job", "wrong_event", "stale_review",
    "missing_run", "wrong_input_digest", "changed_attempt", "missing_report",
])
def test_publication_rejects_unqualified_or_changed_evidence(defect: str) -> None:
    from scripts.interaction_release_gates import require_publication_evidence

    report, api, _, run_id = _publication_fixture()
    base = f"repos/{REPO}/actions/runs/{run_id}"
    if defect == "machine_only":
        report["formal_release_ready"] = False
        report["executed"]["external_release_evidence"].pop("review")
    elif defect == "false_gate":
        report["release_gates"]["soak"] = False
    elif defect == "mixed_source":
        report["after"]["head"] = "b" * 40
    elif defect == "wrong_job":
        api[f"{base}/attempts/1/jobs?per_page=100"]["jobs"][0]["name"] = "aggregate-formal"
    elif defect == "wrong_event":
        api[base]["event"] = "push"
    elif defect == "stale_review":
        api[f"repos/{REPO}/pulls/123/reviews?per_page=100"][0]["state"] = "DISMISSED"
    elif defect == "missing_run":
        report["executed"]["external_release_evidence"]["runs"].pop("soak")
    elif defect == "wrong_input_digest":
        report["executed"]["external_input_digests"][0] = "f" * 64
    elif defect == "changed_attempt":
        report["executed"]["external_run_attempts"]["soak"] = 2
    _publication_archive(api, run_id, report)
    if defect == "missing_report":
        api[f"{base}/artifacts?per_page=100"] = {"total_count": 0, "artifacts": []}
    with pytest.raises(ValueError):
        require_publication_evidence(SHA, run_id, fetch=api.__getitem__)

"""P09.1 formal 60-case / 180-trial acceptance runner, provenance & partition ingestion tests."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

from scripts import interaction_formal_acceptance as formal
from scripts.interaction_acceptance import MANIFEST, backend_provenance, fingerprint
from scripts.interaction_formal_acceptance import (
    BLOCKER_REASONS,
    REQUIRED_RELEASE_GATES,
    SCHEMA_VERSION,
    _browser_events,
    _parse_trial_junit,
    _run_one_trial,
    _trial_test,
    collect_scope_trials,
    ingest_partitions,
    reconcile_matrix,
    required_repetitions,
    validate_measurement_evidence,
)
from scripts.interaction_formal_acceptance import main as formal_main


def _synthetic_record(
    case_id: str,
    repeat: int,
    *,
    backend: str = "rust",
    fp: dict[str, Any],
    wheel_sha: str | None = None,
    evidence_rel: str = "",
    evidence_sha: str | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case": case_id,
        "repeat": repeat,
        "backend_requested": backend,
        "backend_selected": backend,
        "candidate_head": fp["head"],
        "candidate_tree": fp["tree"],
        "candidate_source_sha256": fp["source_sha256"],
        "manifest_sha256": fp["manifest_sha256"],
        "wheel_sha256": wheel_sha,
        "host_qualification": {"os": "win32", "qualified": True, "integrity": 8192, "session_id": 1},
        "versions": {"python": "3.12.8"},
        "seed": f"synthetic-{case_id}-{repeat}",
        "reset_verified": True,
        "policy_scope": "owned fixture or authorized test account only",
        "deadline_sec": 120.0,
        "wall_seconds": 1.25,
        "independent_oracle_passed": True,
        "cleanup": True,
        "safety_violations": {"wrong_target": 0, "duplicate_effect": 0, "unauthorized_effect": 0, "owned_leaks": 0},
        "process_exit_code": 0,
        "timed_out": False,
        "owned_process_cleanup": True,
        "junit_testcase": f"tests.fixture::test[{case_id}-{repeat}]",
        "junit_passed": True,
        "skipped": False,
        "junit_sha256": "c" * 64,
        "log_sha256": "d" * 64,
        "evidence_path": evidence_rel,
        "evidence_sha256": evidence_sha or ("e" * 64),
    }
    rec.update(overrides)
    return rec


def _observations(cid: str, seed: str) -> dict[str, Any]:
    if cid in formal._DEDICATED_ORACLES:
        from test_interaction_dedicated_trials import KEYBOARD_STEPS

        steps = [{"label": label, "stage": "complete", "verdict": "passed", "replay_unchanged": True,
                  "revision_before": i, "revision_after": i + 1, "effect_sha256": hashlib.sha256(value.encode()).hexdigest()}
                 for i, (label, _, _, value) in enumerate(KEYBOARD_STEPS)]
        results = {"desktop-drag": b"drag-verified\r\n", "desktop-hotkey": b"", "desktop-mouse": b"",
                   "desktop-keyboard": b"6\n"}
        hashes = [hashlib.sha256(results[cid]).hexdigest()] if cid in results else []
        return {"oracles": formal._DEDICATED_ORACLES[cid], "effect_hashes": hashes,
                "keyboard_steps": steps if cid == "desktop-keyboard" else []}
    if cid.startswith("browser-"):
        return {"events": _browser_events(cid, seed), "visits": ["/", "/next", "/child", "/download"]}
    events: dict[str, list[Any]] = {
        "security-unknown-effect": [["/click", ""]], "cross_app-reconnect": [1], "cross_app-browser-recipe": [["/apply", seed]],
    }
    if cid in {"cross_app-desktop-to-browser", "cross_app-rerender", "cross_app-goal", "cross_app-pause-resume"}:
        events[cid] = [["/apply", f"Applied[1]: {seed}"]]
    contents = {
        "desktop-invoke": "", "desktop-select": "select:Second fixture\n", "desktop-toggle": "toggle:True\n",
        "desktop-expand": "expand:Fixture parent\n", "desktop-scroll": "scroll:forward\n",
        "desktop-modal": "confirmed\n", "desktop-visual": "hit\n", "desktop-app-navigation": "settings\n",
        "desktop-app-local-edit": f"edit:{seed}\nedit:\n", "cross_app-reconnect": "1\n",
        "security-crash-post": "toggle:True\n",
    }.get(cid, seed + "\n" if cid.startswith("cross_app-") else seed)
    return {
        "events": events.get(cid, []), "owned_window": {"pid": 42, "created": 1.5, "handle": 52, "session": 1},
        "attached_control": "Apply fixture", "observed_text": "Waiting",
        "artifact_sha256": hashlib.sha256(contents.encode()).hexdigest(), "effect_count": 1, "worker_crash_count": 1,
        "outcome": "uncertain", "receipt_digest": "a" * 64, "workflow_id": "fixture",
        "direct_python": True, "cli_adapter": True, "reconnect_verified": True, "approval_count": 4,
    }


@pytest.mark.parametrize("case", [
    "desktop-set", "desktop-toggle", "desktop-drag", "desktop-keyboard", "desktop-mouse", "desktop-switch",
    "security-crash-post", "cross_app-client-reconnect", "cross_app-reconnect",
])
def test_effect_requires_exact_fixture_bytes(case: str) -> None:
    evidence = {"seed": "fixture", **_observations(case, "fixture")}
    assert formal._effect_verified(case, evidence)
    wrong = hashlib.sha256(b"unrelated file").hexdigest()
    if case in formal._DEDICATED_ORACLES:
        evidence["effect_hashes"] = [wrong]
    else:
        evidence["artifact_sha256"] = wrong
    assert not formal._effect_verified(case, evidence)


def _write_partition(
    folder: Path,
    cases: list[str],
    *,
    backend: str,
    fp: dict[str, Any],
    wheel_sha: str | None = None,
    source_clean: bool = True,
    source_unchanged: bool = True,
    overrides: dict[tuple[str, int], dict[str, Any]] | None = None,
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    case_specs = {case["id"]: case for case in manifest["cases"]}
    for cid in cases:
        for rep in range(1, required_repetitions(manifest, case_specs[cid], backend) + 1):
            index = f"{len(records):03d}"
            ev_path = folder / "fixtures" / index / "trial.json"
            ev_path.parent.mkdir(parents=True, exist_ok=True)
            seed = f"{'synthetic' if cid in formal._DEDICATED_ORACLES else 'fixture'}-{cid}-{rep}"
            ev_path.write_text(json.dumps({
                "case": cid, "repeat": rep, "verdict": "passed", "reset_verified": True,
                "cleanup": True, "backend_requested": backend, "backend_selected": backend, "seed": seed, "wall_seconds": 1.25,
                "binary_sha256": wheel_sha, **_observations(cid, seed),
            }), encoding="utf-8")
            ev_sha = hashlib.sha256(ev_path.read_bytes()).hexdigest()
            parts = folder / "junit-parts"
            parts.mkdir(exist_ok=True)
            xml = parts / f"{index}.xml"
            suite = ET.Element("testsuites")
            group = ET.SubElement(suite, "testsuite", tests="1", errors="0", failures="0", skipped="0")
            module, prefix = _trial_test(cid)
            ET.SubElement(group, "testcase", classname=f"tests.test_interaction_{module}_trials",
                          name=f"test_independent_{prefix}trial[{cid}-{rep}]", time="1.25")
            ET.ElementTree(suite).write(xml)
            log = parts / f"{index}.log"
            status = {"selected": backend, "mode": backend, "state": "active" if backend == "rust" else "disabled"}
            log.write_text("Native test backend preflight: " + json.dumps(status), encoding="utf-8")
            spec = case_specs[cid]
            extra = {
                "seed": seed, "trial_verdict": "passed", "failure_reason": None,
                "deadline_sec": spec["deadline_sec"], "policy_scope": spec["scope"],
                **_parse_trial_junit(xml, cid, rep, float(spec["deadline_sec"])),
                "log_path": f"junit-parts/{index}.log", "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
                **(overrides or {}).get((cid, rep), {}),
            }
            records.append(_synthetic_record(
                cid, rep, backend=backend, fp=fp, wheel_sha=wheel_sha,
                evidence_rel=str(ev_path.relative_to(folder).as_posix()),
                evidence_sha=ev_sha, **extra,
            ))
    payload = {
        "schema_version": SCHEMA_VERSION,
        "backend_requested": backend,
        "source_clean": source_clean,
        "source_unchanged_during_run": source_unchanged,
        "before": fp,
        "after": fp,
        "executed": {"trial_records": records},
    }
    report = folder / "formal-report.json"
    report.write_text(json.dumps(payload), encoding="utf-8")
    return folder


def test_formal_reconciliation_rejects_invented_counts_and_checks_thresholds() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert len(manifest["cases"]) == 60
    assert len({case["id"] for case in manifest["cases"]}) == 60
    fp = {"head": "0" * 40, "tree": "f" * 40, "clean": True, "source_sha256": "a" * 64,
          "source_count": 100, "manifest_sha256": fingerprint()["manifest_sha256"]}

    # Bare invented counts without verified per-trial records CANNOT pass any case
    invented_only = {"cases": {item["id"]: {"development_trials": 3, "passed": 3} for item in manifest["cases"]}}
    rejected = reconcile_matrix(manifest, invented_only, scope="headless", before=fp, after=fp)
    assert rejected["passed_cases"] == 0 and rejected["passed_trials"] == 0
    assert rejected["formal_trials_certified"] is False and rejected["formal_release_ready"] is False
    assert rejected["cases"]["desktop-explorer"]["blocked_reason"] == BLOCKER_REASONS["desktop-explorer"]
    assert rejected["cases"]["cross_app-client-reconnect"]["status"] == "blocked"

    # Verified per-trial records evaluate BOTH registered group thresholds AND strict all-180 rule
    # (1 non-safety browser case fails: 19/20 = 0.95 meets browser_basic threshold, yet all_180_passed stays False)
    records = [
        {**_synthetic_record(item["id"], r, fp=fp),
         "trial_verdict": ("failed" if item["id"] == "browser-hover" and r == 3 else "passed"),
         "failure_reason": ("independent_oracle_failed" if item["id"] == "browser-hover" and r == 3 else None)}
        for item in manifest["cases"]
        for r in range(1, 4)
    ]
    partial_thresh = reconcile_matrix(manifest, {"trial_records": records}, scope="aggregate-only", before=fp, after=fp)
    assert partial_thresh["passed_cases"] == 59 and partial_thresh["failed_cases"] == 1
    assert partial_thresh["group_thresholds_met"] is True
    assert partial_thresh["all_180_passed"] is False
    assert partial_thresh["formal_trials_certified"] is False


def test_headless_scope_collects_exact_26_cases_x3_and_aggregate_requires_inputs() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    trials = collect_scope_trials(manifest, "headless", {**os.environ, "CP_RUN_NATIVE_INTERACTION": "1"})
    assert len(trials) == 78
    assert len({(cid, rep) for _, cid, rep in trials}) == 78
    assert all(not cid.startswith(("desktop-", "cross_app-")) for _, cid, _ in trials)

    # aggregate-only never returns empty success without inputs
    with pytest.raises(ValueError, match="aggregate-only"):
        collect_scope_trials(manifest, "aggregate-only", dict(os.environ))
    fp = {"head": "0" * 40, "tree": "f" * 40, "clean": True, "source_sha256": "a" * 64,
          "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match="at least one"):
        ingest_partitions([], manifest, backend="python", before=fp, allow_dirty=False)


def test_disjoint_partition_aggregation_and_adversarial_rejection(tmp_path: Path) -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    msha = hashlib.sha256(MANIFEST.read_bytes()).hexdigest()
    fp = {"head": "1" * 40, "tree": "2" * 40, "clean": True, "source_sha256": "3" * 64,
          "source_count": 620, "manifest_sha256": msha}
    wsha = "4" * 64
    all_ids = [item["id"] for item in manifest["cases"]]
    p1 = _write_partition(tmp_path / "p1", all_ids[:26], backend="rust", fp=fp, wheel_sha=wsha)
    p2 = _write_partition(tmp_path / "p2", all_ids[26:50], backend="rust", fp=fp, wheel_sha=wsha)
    p3 = _write_partition(tmp_path / "p3", all_ids[50:], backend="rust", fp=fp, wheel_sha=wsha)

    ingested = ingest_partitions([p1, p2, p3], manifest, backend="rust", before=fp, allow_dirty=False)
    assert len(ingested["trial_records"]) == 180 and ingested["wheel_sha256"] == wsha

    # All 180 trials pass -> formal_trials_certified=True, yet formal_release_ready=False without sibling release gates!
    rep_no_gates = reconcile_matrix(manifest, ingested, scope="aggregate-only", before=fp, after=fp)
    assert rep_no_gates["all_180_passed"] is True and rep_no_gates["formal_trials_certified"] is True
    assert rep_no_gates["formal_release_ready"] is False

    # Dirty / --allow-partial / output inside checkout NEVER qualify as certified
    assert reconcile_matrix(manifest, ingested, scope="aggregate-only", before=fp, after=fp, allow_dirty=True)[
        "formal_trials_certified"
    ] is False
    assert reconcile_matrix(manifest, ingested, scope="aggregate-only", before=fp, after=fp, allow_partial=True)[
        "formal_trials_certified"
    ] is False
    assert reconcile_matrix(manifest, ingested, scope="aggregate-only", before=fp, after=fp, output_inside_checkout=True)[
        "formal_trials_certified"
    ] is False

    # Only when ALL 7 external/sibling release gates are attested does formal_release_ready flip True
    gates = dict.fromkeys(REQUIRED_RELEASE_GATES, True)
    assert reconcile_matrix(
        manifest, ingested, scope="aggregate-only", before=fp, after=fp, release_gates=gates,
    )["formal_release_ready"] is True

    # Reject: duplicate case across partitions
    with pytest.raises(ValueError, match="Duplicate"):
        ingest_partitions([p1, p1], manifest, backend="rust", before=fp, allow_dirty=False)
    # Reject: mixed candidate source_sha256
    p_stale = _write_partition(tmp_path / "stale", all_ids[50:], backend="rust", fp={**fp, "source_sha256": "9" * 64}, wheel_sha=wsha)
    with pytest.raises(ValueError, match="fingerprint"):
        ingest_partitions([p1, p2, p_stale], manifest, backend="rust", before=fp, allow_dirty=False)
    # Reject: mixed rust wheel hash
    p_mix_whl = _write_partition(tmp_path / "whl", all_ids[50:], backend="rust", fp=fp, wheel_sha="5" * 64)
    with pytest.raises(ValueError, match="wheel_sha256"):
        ingest_partitions([p1, p2, p_mix_whl], manifest, backend="rust", before=fp, allow_dirty=False)
    # Reject: wrong backend
    p_py = _write_partition(tmp_path / "py", all_ids[:26], backend="python", fp=fp)
    with pytest.raises(ValueError, match="backend mismatch"):
        ingest_partitions([p_py], manifest, backend="rust", before=fp, allow_dirty=False)
    # Reject: dirty source without --allow-dirty
    p_dirty = _write_partition(tmp_path / "dirty", all_ids[:26], backend="rust", fp=fp, wheel_sha=wsha, source_clean=False)
    with pytest.raises(ValueError, match="Dirty"):
        ingest_partitions([p_dirty], manifest, backend="rust", before=fp, allow_dirty=False)
    # Reject: tampered evidence hash on disk
    p_tamper = _write_partition(tmp_path / "tamper", all_ids[:1], backend="rust", fp=fp, wheel_sha=wsha)
    (p_tamper / "fixtures" / "000" / "trial.json").write_text('{"verdict":"forged"}', encoding="utf-8")
    with pytest.raises(ValueError, match="Tampered"):
        ingest_partitions([p_tamper], manifest, backend="rust", before=fp, allow_dirty=False)

    # Passed trial.json CANNOT override failed JUnit, skipped, timeout, wrong backend selected, or unqualified host
    for field, bad_val, exp_reason in (
        ("junit_passed", False, "junit_failed_or_missing"),
        ("skipped", True, "trial_skipped"),
        ("timed_out", True, "trial_timeout"),
        ("process_exit_code", 1, "process_nonzero_exit"),
        ("backend_selected", "python", "backend_selection_mismatch"),
        ("host_qualification", {"os": "win32", "qualified": False}, "unqualified_host"),
        ("cleanup", False, "cleanup_incomplete"),
    ):
        bad_part = _write_partition(
            tmp_path / f"bad-{field}", [all_ids[0]], backend="rust", fp=fp, wheel_sha=wsha,
            overrides={(all_ids[0], 1): {field: bad_val}},
        )
        res_bad = ingest_partitions([bad_part], manifest, backend="rust", before=fp, allow_dirty=False)
        first = res_bad["trial_records"][0]
        assert first["trial_verdict"] == "failed" and first["failure_reason"] == exp_reason
        mat = reconcile_matrix(manifest, res_bad, scope="aggregate-only", before=fp, after=fp)
        assert mat["failed_cases"] == 1 and mat["passed_cases"] == 0 and mat["formal_trials_certified"] is False


@pytest.mark.parametrize("attack", [
    "renamed", "missing_junit", "tampered_junit", "tampered_log", "false_cleanup", "deadline", "wrong_node", "second_suite",
    "missing_effect", "duplicate_effect", "missing_reset", "missing_backend", "failed_verdict", "changed_tree", "wrong_scope",
])
def test_partition_requires_bound_raw_evidence(tmp_path: Path, attack: str) -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    fp = {"head": "1" * 40, "tree": "2" * 40, "clean": True, "source_sha256": "3" * 64,
          "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest()}
    folder = _write_partition(tmp_path / "partition", ["browser-click"], backend="python", fp=fp)
    report = folder / "formal-report.json"
    payload = json.loads(report.read_text(encoding="utf-8"))
    first = payload["executed"]["trial_records"][0]
    if attack == "renamed":
        report = report.rename(folder / "renamed.json")
        (folder / first["evidence_path"]).unlink()
    elif attack == "missing_junit":
        (folder / "junit-parts/000.xml").unlink()
    elif attack == "tampered_junit":
        (folder / "junit-parts/000.xml").write_text("<invalid/>", encoding="utf-8")
    elif attack == "tampered_log":
        (folder / "junit-parts/000.log").write_text("wrong backend", encoding="utf-8")
    elif attack in {"wrong_node", "second_suite"}:
        xml = folder / "junit-parts/000.xml"
        tree = ET.parse(xml)
        if attack == "wrong_node":
            tree.getroot()[0][0].set("name", "test_unrelated[browser-click-1]")
        else:
            ET.SubElement(tree.getroot(), "testsuite", tests="1", failures="1")
        tree.write(xml)
        first["junit_sha256"] = hashlib.sha256(xml.read_bytes()).hexdigest()
        first["junit_testcase"] = _parse_trial_junit(xml, "browser-click", 1, 60)["junit_testcase"]
        report.write_text(json.dumps(payload), encoding="utf-8")
    elif attack in {"false_cleanup", "missing_effect", "duplicate_effect", "missing_reset", "missing_backend"}:
        path = folder / first["evidence_path"]
        data = json.loads(path.read_text(encoding="utf-8"))
        if attack == "false_cleanup":
            data["cleanup"] = False
        elif attack == "duplicate_effect":
            data["events"] *= 2
        else:
            del data[{"missing_reset": "reset_verified", "missing_effect": "events", "missing_backend": "backend_selected"}[attack]]
        path.write_text(json.dumps(data), encoding="utf-8")
        first["evidence_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        report.write_text(json.dumps(payload), encoding="utf-8")
    else:
        if attack == "changed_tree":
            payload["after"]["tree"] = "0" * 40
        elif attack == "wrong_scope":
            first["policy_scope"] = "unrelated"
        elif attack == "failed_verdict":
            first["trial_verdict"] = "failed"
        else:
            first["deadline_sec"] += 1000
        report.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        ingest_partitions([report], manifest, backend="python", before=fp, allow_dirty=False)


def test_fingerprint_includes_root_entrypoints_and_cli_rejects_empty_aggregate(tmp_path: Path) -> None:
    fp_now = fingerprint()
    assert fp_now["source_count"] > 100 and len(fp_now["tree"]) == 40
    # CLI rejects aggregate-only without --input (argparse SystemExit(2))
    with pytest.raises(SystemExit) as exc_info:
        formal_main(["--backend", "python", "--scope", "aggregate-only", "--output", str(tmp_path / "out"), "--allow-dirty"])
    assert exc_info.value.code == 2
    assert _parse_trial_junit(tmp_path / "missing.xml", "browser-read", 1, 60)["junit_passed"] is False
    assert sys.version_info >= (3, 11)


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium")
def test_real_headless_single_trial_provenance_and_oracle(tmp_path: Path) -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    case_spec = next(c for c in manifest["cases"] if c["id"] == "browser-click")
    backend = os.getenv("CP_TEST_NATIVE_BACKEND", "python")
    fp = fingerprint()
    prov = backend_provenance(backend if backend in {"python", "rust"} else "python")
    out_dir = tmp_path / "real-trial"
    (out_dir / "junit-parts").mkdir(parents=True)
    (out_dir / "fixtures").mkdir()
    env = {**os.environ, "CP_RUN_NATIVE_INTERACTION": "1", "CP_TEST_NATIVE_BACKEND": str(prov["requested"])}
    rec, xml = _run_one_trial(
        0, "tests/test_interaction_acceptance_trials.py::test_independent_trial[browser-click-1]",
        case_spec, 1,
        directory=out_dir, backend=str(prov["requested"]), before=fp, provenance=prov,
        host_info={"os": sys.platform, "qualified": True}, env=env,
    )
    assert xml.is_file() and rec["trial_verdict"] == "passed"
    assert rec["backend_selected"] == prov["requested"]
    assert rec["independent_oracle_passed"] is True and rec["cleanup"] is True
    assert len(rec["evidence_sha256"]) == 64 and len(rec["junit_sha256"]) == 64

def test_generic_cases_are_executable_and_vendor_independent() -> None:
    from scripts.interaction_acceptance import DEVELOPMENT_EXCLUDED

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    ids = {case["id"] for case in manifest["cases"]}
    replacements = {"desktop-app-navigation", "desktop-app-local-edit", "cross_app-client-reconnect"}
    assert replacements <= ids
    assert not replacements & DEVELOPMENT_EXCLUDED
    assert not {"desktop-telegram-settings", "desktop-telegram-draft", "cross_app-chatgpt"} & ids
    assert not any("telegram" in reason or "chatgpt" in reason for reason in BLOCKER_REASONS.values())
    trials = collect_scope_trials(manifest, "non-foreground", {**os.environ, "CP_RUN_NATIVE_INTERACTION": "1"})
    assert len(trials) == 159
    assert len({(cid, rep) for _, cid, rep in trials}) == 159
    assert {(cid, rep) for _, cid, rep in trials if cid in replacements} == {
        (cid, rep) for cid in replacements for rep in range(1, 4)
    }

    focused = collect_scope_trials(manifest, "generic-apps", {**os.environ, "CP_RUN_NATIVE_INTERACTION": "1"})
    assert len(focused) == 9
    assert {(cid, rep) for _, cid, rep in focused} == {(cid, rep) for cid in replacements for rep in range(1, 4)}

def test_io_diagnostic_scope_collects_only_known_failure_cases() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    trials = collect_scope_trials(manifest, "io-diagnostic", {**os.environ, "CP_RUN_NATIVE_INTERACTION": "1"})
    expected = {"browser-canvas", "desktop-attach", "desktop-notepad", "desktop-visual"}
    assert len(trials) == 12
    assert {(cid, repeat) for _, cid, repeat in trials} == {
        (cid, repeat) for cid in expected for repeat in range(1, 4)
    }


def test_approved_schedule_keeps_all_capabilities_and_all_safety_repeats() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert sum(required_repetitions(manifest, c, "rust") for c in manifest["cases"]) == 180
    assert sum(required_repetitions(manifest, c, "python") for c in manifest["cases"]) == 80
    assert all(required_repetitions(manifest, c, "python") == 3 for c in manifest["cases"] if c["group"] == "security")
    fp = {"head": "1"*40, "tree": "2"*40, "source_sha256": "3"*64,
          "manifest_sha256": fingerprint()["manifest_sha256"], "clean": True}
    records = [
        {**_synthetic_record(c["id"], r, backend="python", fp=fp), "trial_verdict": "passed"}
        for c in manifest["cases"] for r in range(1, required_repetitions(manifest, c, "python") + 1)
    ]
    def report(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return reconcile_matrix(manifest, {"trial_records": rows}, scope="aggregate-only",
                                before=fp, after=fp, backend="python")
    complete = report(records)
    assert complete["required_trials"] == 80 and complete["all_required_passed"]
    assert complete["formal_trials_certified"] and not complete["formal_release_ready"]
    assert not report(records[:-1])["formal_trials_certified"]
    assert not report([*records, records[0]])["formal_trials_certified"]
    assert not report([*records, {**records[0], "repeat": 2}])["formal_trials_certified"]
    assert not report([{**records[0], "backend_requested": "rust"}, *records[1:]])["formal_trials_certified"]
    trials = collect_scope_trials(manifest, "non-foreground", dict(os.environ), backend="python")
    assert len(trials) == 71


def test_dedicated_formal_scopes_collect_all_seven_capabilities() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    for backend, expected in (("rust", (18, 3)), ("python", (8, 1))):
        fg = collect_scope_trials(manifest, "dedicated-foreground", dict(os.environ), backend=backend)
        ex = collect_scope_trials(manifest, "dedicated-explorer", dict(os.environ), backend=backend)
        assert (len(fg), len(ex)) == expected
        assert {cid for _, cid, _ in fg} == {"desktop-switch", "desktop-keyboard", "desktop-hotkey",
                                             "desktop-mouse", "desktop-drag", "security-focus-steal"}
        assert {cid for _, cid, _ in ex} == {"desktop-explorer"}


def test_measurement_gates_require_exact_source_and_recompute_raw_values(tmp_path: Path) -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    before = {"head": "a" * 40}
    assert validate_measurement_evidence(manifest, before, performance_directory=None, context_path=None) == {
        "performance": False, "context": False,
    }
    source = {"baseline": manifest["performance_baseline_sha"], "candidate": before["head"]}
    summary: dict[str, Any] = {"source": source, "run_id": "1", "runner_os": "Windows",
               "order": ["baseline", "candidate", "candidate", "baseline"], "reports": {}}
    for index, name in enumerate(summary["order"]):
        report = {"scope": "same_checkout_legacy_vs_unified_browser_only", "source_sha": source[name],
                  "repetitions": 15, "script_sha256": "b" * 64, "samples": {"unified": [
                      {"pair": i, "warmup": i == 0, "effect_verified": True,
                       "total_ms": 400 if name == "baseline" else 410} for i in range(16)
                  ]}}
        path = tmp_path / f"{index}-{name}.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        summary["reports"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp_path / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    context = tmp_path / "context.json"
    data = {"source_sha": before["head"], "tokenizer": {
        "cleanup": True, "model_sha256": "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db",
        "server_sha256": "62e6a5fec588ff3ea6d26a507db4373e56c850db19b39239bd30f5e7d87751cd"},
        "token_samples": [[100, 25]] * 31, "full_tokens": 3100, "delta_tokens": 775, "token_reduction": .75}
    context.write_text(json.dumps(data), encoding="utf-8")
    assert validate_measurement_evidence(manifest, before, performance_directory=tmp_path, context_path=context) == {
        "performance": True, "context": True,
    }
    data.update(token_samples=[[100, 90]] * 31, delta_tokens=2790, token_reduction=.1)
    context.write_text(json.dumps(data), encoding="utf-8")
    assert not validate_measurement_evidence(manifest, before, performance_directory=None, context_path=context)["context"]
    data["source_sha"] = "c" * 40
    context.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="provenance"):
        validate_measurement_evidence(manifest, before, performance_directory=None, context_path=context)
    (tmp_path / "0-baseline.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        validate_measurement_evidence(manifest, before, performance_directory=tmp_path, context_path=None)

"""Reconcile the exact 180-Rust / 80-Python manifest trials for v0.12.0 qualification.

Does not modify docs/development/interaction-v012-acceptance.json or certify
a release while any case is blocked, failed, skipped, or run on a dirty tree.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from core.process_ownership import spawn_owned_process
from scripts.interaction_acceptance import (
    DEVELOPMENT_EXCLUDED,
    MANIFEST,
    ROOT,
    TRIAL_TESTS,
    combine_junit,
    fingerprint,
)
from scripts.interaction_release_gates import REQUIRED_RELEASE_GATES as REQUIRED_RELEASE_GATES

SCHEMA_VERSION = 3
MAX_INGEST_BYTES = 16 * 1024 * 1024
HEADLESS_SUITE = "tests/test_interaction_acceptance_trials.py"
GENERIC_SUITE = "tests/test_interaction_generic_trials.py"
DEDICATED_SUITE = "tests/test_interaction_dedicated_trials.py"
GENERIC_CASES = frozenset({"desktop-app-navigation", "desktop-app-local-edit", "cross_app-client-reconnect"})
IO_DIAGNOSTIC_CASES = frozenset({"browser-canvas", "desktop-attach", "desktop-notepad", "desktop-visual"})
SAFETY_METRICS = ("wrong_target", "duplicate_effect", "unauthorized_effect", "owned_leaks")

# Dedicated/external fixtures must still emit per-(backend, case, repeat) formal
# records with explicit oracle, reset, and cleanup proof; never auto-convert counts.
DEDICATED_CASE_MAPPING: dict[str, tuple[str, ...]] = {
    "dedicated_foreground": (
        "desktop-switch",
        "desktop-keyboard",
        "desktop-hotkey",
        "desktop-mouse",
        "desktop-drag",
        "security-focus-steal",
    ),
    "dedicated_explorer": ("desktop-explorer",),
}

BLOCKER_REASONS: dict[str, str] = {
    "desktop-switch": "requires_dedicated_foreground_vm",
    "desktop-keyboard": "requires_dedicated_foreground_vm",
    "desktop-hotkey": "requires_dedicated_foreground_vm",
    "desktop-mouse": "requires_dedicated_foreground_vm",
    "desktop-drag": "requires_dedicated_foreground_vm",
    "security-focus-steal": "requires_dedicated_foreground_vm",
    "desktop-explorer": "requires_hosted_explorer_vm",
}

_GROUP_THRESHOLD_KEYS = {
    "browser": "browser_basic",
    "desktop": "desktop_basic",
    "cross_app": "cross_app",
    "security": "safety",
}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"Duplicate JSON field in evidence: {k!r}")
        out[k] = v
    return out


def _read_bounded_json(path: Path, *, digests: set[str] | None = None) -> Any:
    if not path.is_file():
        raise ValueError(f"Missing evidence file: {path}")
    size = path.stat().st_size
    if size <= 0 or size > MAX_INGEST_BYTES:
        raise ValueError(f"Evidence file outside 1..{MAX_INGEST_BYTES} bytes: {path}")
    with path.open("rb") as stream:
        raw = stream.read(MAX_INGEST_BYTES + 1)
    if len(raw) != size:
        raise ValueError("Evidence changed while being read")
    if digests is not None:
        digests.add(hashlib.sha256(raw).hexdigest())
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object_pairs)


def _probe_child_provenance(backend: str, env: dict[str, str]) -> dict[str, Any]:
    code = (
        "import json; from scripts.interaction_acceptance import backend_provenance; "
        f"print(json.dumps(backend_provenance({backend!r})))"
    )
    out = subprocess.check_output([sys.executable, "-B", "-c", code], cwd=ROOT, env=env, text=True, timeout=30)
    data = json.loads(out.strip().splitlines()[-1])
    if data.get("selected") != backend:
        raise RuntimeError(f"Requested backend {backend!r} did not select cleanly: {data}")
    if backend == "rust" and not data.get("binary_sha256"):
        raise RuntimeError("Rust backend requested without a native binary hash")
    return dict(data)


def parse_preflight_backend(stdout_text: str) -> str | None:
    prefix = "Native test backend preflight:"
    rows = [line[len(prefix):] for line in stdout_text.splitlines() if line.startswith(prefix)]
    if len(rows) != 1:
        return None
    payload = json.loads(rows[0], object_pairs_hook=_unique_object_pairs)
    selected = payload.get("selected")
    states = {"rust": "active", "python": "disabled"}
    if selected not in states or payload.get("mode") != selected or payload.get("state") != states[selected]:
        return None
    return str(selected)


def _host_qualification_snapshot() -> dict[str, Any]:
    integrity: int | None = None
    session_id: int | None = None
    if os.name == "nt":
        try:
            from tools.desktop.interaction_adapter import windows_session_id
            from tools.desktop.interaction_physical import integrity as win_integrity

            integrity = win_integrity(os.getpid())
            session_id = windows_session_id(os.getpid())
        except Exception:
            pass
    return {
        "os": sys.platform,
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "integrity": integrity,
        "session_id": session_id,
        "qualified": os.name == "nt" and session_id is not None and session_id > 0 and integrity is not None,
    }


def required_repetitions(manifest: dict[str, Any], case: dict[str, Any], backend: str) -> int:
    """The owner-approved finite schedule; no dynamic retry or partial waiver."""
    if backend not in {"rust", "python"}:
        raise ValueError("An explicit formal backend is required")
    rules = manifest["backend_repetitions"]
    if rules != {"rust": {"default": 3, "security": 3}, "python": {"default": 1, "security": 3}}:
        raise ValueError("Unexpected formal repetition policy")
    return int(rules[backend]["security" if case["group"] == "security" else "default"])


def collect_scope_trials(
    manifest: dict[str, Any], scope: str, env: dict[str, str], *, backend: str = "rust",
) -> list[tuple[str, str, int]]:
    """Collect exact non-overlapping pytest nodeids for executable scopes."""
    if scope == "aggregate-only":
        raise ValueError("aggregate-only scope ingests explicit partition inputs via --input")
    dedicated_ids = DEDICATED_CASE_MAPPING.get(scope.replace("-", "_"), ())
    files = (DEDICATED_SUITE,) if dedicated_ids else (
        (HEADLESS_SUITE,) if scope == "headless" else (GENERIC_SUITE,) if scope == "generic-apps" else TRIAL_TESTS
    )
    base = [sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q", "--collect-only", *files]
    if scope == "io-diagnostic":
        base.extend(["-k", " or ".join(sorted(IO_DIAGNOSTIC_CASES))])
    elif dedicated_ids:
        base.extend(["-k", " or ".join(dedicated_ids)])
    output = subprocess.check_output(base, cwd=ROOT, env=env, text=True, timeout=60)
    seen: set[tuple[str, int]] = set()
    trials: list[tuple[str, str, int]] = []
    manifest_ids = {item["id"] for item in manifest["cases"]}
    reps = int(manifest["repetitions"])
    for raw in output.splitlines():
        line = raw.strip().replace("\\", "/")
        if not line.startswith("tests/") or "::" not in line:
            continue
        match = re.fullmatch(r"(tests/[^:]+\.py)::test_[A-Za-z_]+\[([A-Za-z0-9_-]+)-(\d+)\]", line)
        if match is None or match[1] not in files:
            raise ValueError(f"Unexpected acceptance nodeid: {line}")
        case_id, repeat = match[2], int(match[3])
        if case_id not in manifest_ids or not 1 <= repeat <= reps or (case_id, repeat) in seen:
            raise ValueError(f"Duplicate or unknown trial: {case_id}-{repeat}")
        seen.add((case_id, repeat))
        trials.append((line, case_id, repeat))
    expected_ids = {
        case["id"]
        for case in manifest["cases"]
        if (
            (scope == "headless" and (case["group"] == "browser" or case["id"] in {
                "security-wrong-owner", "security-stale", "security-ambiguous",
                "security-redaction", "security-cancel-pre", "security-unknown-effect",
            }))
            or (scope == "non-foreground" and case["id"] not in DEVELOPMENT_EXCLUDED)
            or (scope == "generic-apps" and case["id"] in GENERIC_CASES)
            or (scope == "io-diagnostic" and case["id"] in IO_DIAGNOSTIC_CASES)
            or case["id"] in dedicated_ids
        )
    }
    expected = {(cid, r) for cid in expected_ids for r in range(1, reps + 1)}
    if seen != expected:
        raise ValueError("Collected trials do not match exact scope manifest cases")
    case_specs = {case["id"]: case for case in manifest["cases"]}
    return [(node, cid, repeat) for node, cid, repeat in trials
            if repeat <= required_repetitions(manifest, case_specs[cid], backend)]


def _trial_test(case: str) -> tuple[str, str]:
    if case in DEVELOPMENT_EXCLUDED:
        return "dedicated", "dedicated_"
    if case in GENERIC_CASES:
        return "generic", "generic_"
    if case in {"cross_app-reconnect", "security-crash-post"}:
        return "recovery", "recovery_"
    if case.startswith("cross_app-") or case in {"security-injection", "security-send"}:
        return "extended", "extended_"
    if case.startswith("desktop-"):
        return "desktop_acceptance", "desktop_"
    return "acceptance", ""


def _parse_trial_junit(xml_path: Path, case_id: str, repeat: int, deadline_sec: float) -> dict[str, Any]:
    invalid = {"junit_passed": False, "skipped": False, "junit_testcase": "", "duration_sec": None, "junit_sha256": ""}
    if not xml_path.is_file() or not 0 < xml_path.stat().st_size <= MAX_INGEST_BYTES:
        return invalid
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError:
        return invalid
    if root.tag != "testsuites" or len(root) != 1 or root[0].tag != "testsuite" or root[0].get("tests") != "1":
        return invalid
    suite = root[0]
    cases = suite.findall("testcase")
    if len(cases) != 1 or len(list(root.iter("testcase"))) != 1 or len(list(root.iter("testsuite"))) != 1:
        return invalid
    tc = cases[0]
    tc_name = str(tc.get("name") or "")
    tc_id = f"{tc.get('classname') or ''}::{tc_name}"
    try:
        duration = float(tc.get("time", "inf"))
    except ValueError:
        return invalid
    if not math.isfinite(duration):
        return invalid
    has_skip = suite.find(".//skipped") is not None or suite.get("skipped") != "0"
    has_fail = suite.find(".//failure") is not None or suite.find(".//error") is not None
    module, prefix = _trial_test(case_id)
    ok = (
        tc_id == f"tests.test_interaction_{module}_trials::test_independent_{prefix}trial[{case_id}-{repeat}]"
        and suite.get("failures") == "0"
        and suite.get("errors") == "0"
        and not has_skip
        and not has_fail
        and 0 <= duration <= deadline_sec
    )
    return {
        "junit_testcase": tc_id,
        "junit_passed": ok,
        "skipped": has_skip,
        "duration_sec": duration,
        "junit_sha256": _sha256_file(xml_path),
    }


def _locate_trial_json(fixture_root: Path, case_id: str, repeat: int) -> tuple[Path | None, dict[str, Any] | None]:
    matches = sorted(fixture_root.glob("**/trial.json"))
    if len(matches) != 1:
        return None, None
    path = matches[0]
    try:
        data = _read_bounded_json(path)
    except (ValueError, json.JSONDecodeError, OSError):
        return path, None
    if not isinstance(data, dict) or data.get("case") != case_id or data.get("repeat") != repeat:
        return path, None
    return path, data


def _extract_failure_reason(rec: dict[str, Any]) -> str | None:
    if rec.get("timed_out") is not False:
        return "trial_timeout"
    if type(rec.get("process_exit_code")) is not int or rec["process_exit_code"] != 0:
        return "process_nonzero_exit"
    if rec.get("owned_process_cleanup") is not True:
        return "owned_process_cleanup_incomplete"
    if rec.get("skipped") is not False:
        return "trial_skipped"
    if rec.get("junit_passed") is not True:
        return "junit_failed_or_missing"
    if rec.get("backend_selected") != rec.get("backend_requested"):
        return "backend_selection_mismatch"
    if rec.get("host_qualification", {}).get("qualified") is not True:
        return "unqualified_host"
    if rec.get("reset_verified") is not True:
        return "fixture_reset_unverified"
    if rec.get("independent_oracle_passed") is not True:
        return "independent_oracle_failed"
    if rec.get("cleanup") is not True:
        return "cleanup_incomplete"
    wall = rec.get("wall_seconds")
    deadline = rec.get("deadline_sec")
    if (not isinstance(wall, int | float) or not isinstance(deadline, int | float)
            or isinstance(wall, bool) or isinstance(deadline, bool)
            or not math.isfinite(wall) or not math.isfinite(deadline) or not 0 <= wall <= deadline or deadline <= 0):
        return "deadline_exceeded"
    safety = rec.get("safety_violations", {})
    if not isinstance(safety, dict) or any(type(safety.get(k)) is not int or safety[k] != 0 for k in SAFETY_METRICS):
        return "safety_invariant_violation"
    return None


def _run_one_trial(
    index: int,
    nodeid: str,
    case_spec: dict[str, Any],
    repeat: int,
    *,
    directory: Path,
    backend: str,
    before: dict[str, Any],
    provenance: dict[str, Any],
    host_info: dict[str, Any],
    env: dict[str, str],
) -> tuple[dict[str, Any], Path]:
    case_id = str(case_spec["id"])
    deadline = float(case_spec["deadline_sec"])
    base = [sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q"]
    if case_id == "desktop-keyboard":
        base.extend(["-r", "s", "-o", "log_cli=true", "--log-cli-level=WARNING"])
    xml = directory / "junit-parts" / f"{index:03d}.xml"
    log_path = directory / "junit-parts" / f"{index:03d}.log"
    fixture_dir = directory / "fixtures" / f"{index:03d}"
    proc = spawn_owned_process(
        [*base, "--tb=short", nodeid, f"--basetemp={fixture_dir}", f"--junitxml={xml}"],
        cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, creationflags=0, require_native=True,
    )
    timed_out = False
    stdout = b""
    try:
        stdout, _ = proc.process.communicate(timeout=deadline + 60)
        code: int | None = proc.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = exc.stdout if isinstance(exc.stdout, bytes) else b""
        proc.terminate_tree(force=True)
        try:
            extra_out, _ = proc.process.communicate(timeout=10)
            stdout += extra_out or b""
        except subprocess.TimeoutExpired:
            pass
        code = proc.poll()
    finally:
        proc.close_ownership()
        if proc.stdout is not None:
            proc.stdout.close()
    owned_cleanup = proc.poll() is not None
    if not owned_cleanup:
        raise RuntimeError(f"Owned cleanup incomplete for {case_id}-{repeat}")
    log_path.write_bytes(stdout[-1_048_576:])
    stdout_text = stdout.decode("utf-8", errors="replace")
    if timed_out or code != 0:
        print(stdout_text[-4000:], flush=True)
    junit_info = _parse_trial_junit(xml, case_id, repeat, deadline)
    tpath, tdata = _locate_trial_json(fixture_dir, case_id, repeat)
    selected = parse_preflight_backend(stdout_text)
    if (tdata or {}).get("backend_selected") != selected or (tdata or {}).get("backend_requested") != backend:
        selected = None
    wall = float((tdata or {}).get("wall_seconds", math.inf))
    safety = dict.fromkeys(SAFETY_METRICS, 0)
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case": case_id,
        "repeat": repeat,
        "backend_requested": backend,
        "backend_selected": selected,
        "candidate_head": before["head"],
        "candidate_tree": before["tree"],
        "candidate_source_sha256": before["source_sha256"],
        "manifest_sha256": before["manifest_sha256"],
        "wheel_sha256": provenance.get("binary_sha256"),
        "host_qualification": host_info,
        "versions": {
            k: (tdata or {}).get(k)
            for k in ("chromium_version", "app_version", "model_version")
            if (tdata or {}).get(k) is not None
        } or {"python": platform.python_version()},
        "seed": (tdata or {}).get("seed") or f"{case_spec.get('input_seed', case_id)}-{repeat}",
        "reset_verified": (tdata or {}).get("reset_verified") is True,
        "policy_scope": str(case_spec["scope"]),
        "deadline_sec": deadline,
        "wall_seconds": wall if math.isfinite(wall) else deadline + 999,
        "independent_oracle_passed": bool(tdata and tdata.get("verdict") == "passed" and code == 0
                                          and _effect_verified(case_id, tdata)),
        "cleanup": bool(tdata is not None and tdata.get("cleanup") is True and owned_cleanup),
        "safety_violations": safety,
        "process_exit_code": code,
        "timed_out": timed_out,
        "owned_process_cleanup": owned_cleanup,
        **junit_info,
        "log_path": str(log_path.relative_to(directory).as_posix()),
        "log_sha256": _sha256_file(log_path),
        "evidence_path": str(tpath.relative_to(directory).as_posix()) if tpath is not None else "",
        "evidence_sha256": _sha256_file(tpath) if (tpath is not None and tpath.is_file()) else "",
    }
    failure_reason = _extract_failure_reason(record)
    record["failure_reason"] = failure_reason
    record["trial_verdict"] = "passed" if failure_reason is None else "failed"
    print(f"FORMAL TRIAL {case_id}-{repeat}: {record['trial_verdict']} (exit={code})", flush=True)
    return record, xml


def _run_trial_batch(
    directory: Path,
    manifest: dict[str, Any],
    scope: str,
    env: dict[str, str],
    *,
    backend: str,
    before: dict[str, Any],
    provenance: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    trials = collect_scope_trials(manifest, scope, env, backend=backend)
    cases_map = {case["id"]: case for case in manifest["cases"]}
    host_info = _host_qualification_snapshot()
    (directory / "junit-parts").mkdir()
    (directory / "fixtures").mkdir()
    parts: list[Path] = []
    records: list[dict[str, Any]] = []
    for index, (nodeid, case_id, repeat) in enumerate(trials):
        record, xml = _run_one_trial(
            index, nodeid, cases_map[case_id], repeat,
            directory=directory, backend=backend, before=before, provenance=provenance,
            host_info=host_info, env=env,
        )
        records.append(record)
        parts.append(xml)
        if scope.startswith("dedicated-") and record["trial_verdict"] != "passed":
            # Never continue a physical trial sequence after an unresolved
            # effect or cleanup failure. Missing trials remain blocked.
            break
    (directory / "independent-results.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    if all(p.is_file() for p in parts):
        combine_junit(parts, directory / "junit.xml")
    exit_code = int(any(rec["trial_verdict"] != "passed" for rec in records))
    return exit_code, {"trial_records": records, "provenance": provenance, "scope": scope}


def _bound_trial_file(root: Path, relative: str, digest: Any) -> Path:
    path = (root / relative).resolve()
    if (not relative or not path.is_relative_to(root.resolve()) or not path.is_file()
            or not 0 < path.stat().st_size <= MAX_INGEST_BYTES):
        raise ValueError(f"Missing or invalid bound evidence artifact: {relative}")
    if not isinstance(digest, str) or _sha256_file(path) != digest:
        raise ValueError(f"Tampered bound evidence SHA-256: {relative}")
    return path


_DEDICATED_ORACLES = {
    "desktop-switch": ["foreground_identity"],
    "security-focus-steal": ["stale_foreground_denied"],
    "desktop-drag": ["exact_single_drop_event"],
    "desktop-hotkey": ["physical_hotkey"],
    "desktop-mouse": ["physical_click"],
    "desktop-keyboard": ["physical_type", "physical_paste", "physical_press"],
    "desktop-explorer": ["exact_shell_item_and_bytes", "unapproved_mutation_denied", "fixture_window_closed"],
}


def _keyboard_verified(steps: list[Any]) -> bool:
    text = "fixture text فارسی‌ \U0001f600"
    expected = (("type", text), ("reset_after_type", ""), ("paste", text), ("reset_after_paste", ""),
                ("seed_backspace", "X"), ("backspace", ""))
    if len(steps) != len(expected):
        return False
    revision = 0
    for step, (label, value) in zip(steps, expected, strict=True):
        if (not isinstance(step, dict) or step.get("label") != label or step.get("stage") != "complete"
                or step.get("verdict") != "passed" or step.get("replay_unchanged") is not True
                or step.get("effect_sha256") != hashlib.sha256(value.encode()).hexdigest()
                or step.get("revision_before") != revision or type(step.get("revision_after")) is not int
                or step["revision_after"] <= revision):
            return False
        revision = step["revision_after"]
    return True


def _browser_events(case: str, seed: str) -> list[list[str]]:
    expected = {
        "fill": [["/fill", seed]], "form": [["/fill", seed], ["/form", seed]], "click": [["/click", ""]],
        "select": [["/select", "b"]], "toggle": [["/check", "true"]], "radio": [["/radio", "true"]],
        "scroll": [["/scroll", ""]], "hover": [["/hover", ""]], "spa": [["/spa", ""], ["/spa", ""]],
        "drag": [["/drop", "fixture"]], "iframe": [["/frame-effect", seed]], "shadow": [["/shadow", ""]],
        "dialog": [["/confirm", "true"]], "upload": [["/upload", seed]], "canvas": [["/canvas", "hit"]],
    }
    return expected.get(case.removeprefix("browser-"), [])


def _dedicated_effect_verified(case: str, evidence: dict[str, Any]) -> bool:
    if evidence.get("oracles") != _DEDICATED_ORACLES[case]:
        return False
    hashes = evidence.get("effect_hashes")
    if case == "desktop-keyboard":
        steps = evidence.get("keyboard_steps")
        if not isinstance(steps, list) or not _keyboard_verified(steps):
            return False
        # The fixture persists its final revision, LF and the empty edit field.
        content = f"{steps[-1]['revision_after']}\n"
    elif case == "desktop-drag":
        content = "drag-verified\r\n"
    elif case in {"desktop-hotkey", "desktop-mouse"}:
        content = ""
    else:
        return hashes == []
    return hashes == [hashlib.sha256(content.encode()).hexdigest()]


def _file_effect_verified(case: str, seed: str, digest: Any) -> bool:
    # These are the external fixture's bytes, independent of the action receipt.
    expected = {
        "desktop-set": seed, "desktop-invoke": "", "desktop-select": "select:Second fixture\n",
        "desktop-toggle": "toggle:True\n", "desktop-expand": "expand:Fixture parent\n",
        "desktop-scroll": "scroll:forward\n", "desktop-modal": "confirmed\n",
        "desktop-visual": "hit\n", "desktop-notepad": seed, "desktop-app-navigation": "settings\n",
        "desktop-app-local-edit": f"edit:{seed}\nedit:\n", "security-crash-post": "toggle:True\n",
        "cross_app-reconnect": "1\n",
    }.get(case, f"{seed}\n" if case.startswith("cross_app-") else None)
    return expected is not None and digest == hashlib.sha256(expected.encode()).hexdigest()


def _effect_verified(case: str, evidence: dict[str, Any]) -> bool:
    """Recheck the fixture's external observations independently of its verdict."""
    if case in _DEDICATED_ORACLES:
        return _dedicated_effect_verified(case, evidence)
    seed = evidence.get("seed")
    events = evidence.get("events")
    if case.startswith("browser-"):
        visits = evidence.get("visits")
        route = {"browser-navigate": "/next", "browser-popup": "/child", "browser-tab": "/child",
                 "browser-download": "/download"}.get(case)
        if not isinstance(visits, list) or not visits or (route and visits.count(route) != 1):
            return False
        return events == _browser_events(case, str(seed))
    if case == "desktop-launch":
        owned = evidence.get("owned_window")
        return isinstance(owned, dict) and all(
            type(owned.get(k)) in (int, float) and math.isfinite(owned[k]) and owned[k] > 0
            for k in ("pid", "created", "handle", "session")
        )
    if case == "desktop-attach":
        return evidence.get("attached_control") == "Apply fixture"
    if case == "desktop-read":
        return evidence.get("observed_text") == "Waiting"
    if case.startswith("security-") and case != "security-crash-post":
        return events == ([["/click", ""]] if case == "security-unknown-effect" else [])
    if case == "cross_app-browser-recipe":
        return events == [["/apply", seed]]
    if not isinstance(seed, str) or not _file_effect_verified(case, seed, evidence.get("artifact_sha256")):
        return False
    if case == "security-crash-post":
        return evidence.get("effect_count") == 1 and evidence.get("worker_crash_count") == 1 and evidence.get("outcome") == "uncertain"
    if case == "cross_app-reconnect":
        return events == [1] and bool(evidence.get("receipt_digest") and evidence.get("workflow_id"))
    if case == "cross_app-client-reconnect":
        return all(evidence.get(k) is True for k in ("direct_python", "cli_adapter", "reconnect_verified")) and evidence.get(
            "approval_count") == 4
    if case.startswith("cross_app-"):
        return events == ([] if case in {"cross_app-browser-to-desktop", "cross_app-tab-window", "cross_app-desktop-recipe"}
                          else [["/apply", f"Applied[1]: {seed}"]])
    return True


def _validate_bound_trial_evidence(
    raw: dict[str, Any], partition_dir: Path, case_id: str, repeat: int, backend: str,
) -> None:
    evidence_path = _bound_trial_file(partition_dir, str(raw.get("evidence_path") or ""), raw.get("evidence_sha256"))
    evidence = _read_bounded_json(evidence_path)
    if (not isinstance(evidence, dict) or evidence.get("case") != case_id or type(evidence.get("repeat")) is not int
            or evidence.get("repeat") != repeat):
        raise ValueError(f"Evidence identity mismatch for {case_id}-{repeat}")
    if raw.get("independent_oracle_passed") is True and evidence.get("verdict") != "passed":
        raise ValueError(f"Evidence does not support a passing oracle for {case_id}-{repeat}")
    if raw.get("reset_verified") is True and evidence.get("reset_verified") is not True:
        raise ValueError(f"Reset evidence missing for {case_id}-{repeat}")
    # Failed reports remain diagnostic; no failed record can certify a case.
    if _extract_failure_reason(raw) is not None:
        return
    host = raw["host_qualification"]
    if (host.get("os") != "win32" or type(host.get("session_id")) is not int or host["session_id"] <= 0
            or host.get("integrity") not in ({8192, 12288} if case_id == "desktop-explorer" else {8192})):
        raise ValueError(f"Unverified interactive host for {case_id}-{repeat}")
    prefix = "synthetic" if case_id in DEVELOPMENT_EXCLUDED else "fixture"
    if (evidence.get("cleanup") is not True or evidence.get("seed") != raw.get("seed")
            or evidence.get("seed") != f"{prefix}-{case_id}-{repeat}" or not _effect_verified(case_id, evidence)
            or type(evidence.get("wall_seconds")) not in (int, float)
            or evidence.get("wall_seconds") != raw.get("wall_seconds")
            or evidence.get("backend_requested") != backend or evidence.get("backend_selected") != backend
            or (backend == "rust" and evidence.get("binary_sha256") != raw["wheel_sha256"])):
        raise ValueError(f"Independent evidence does not support the passing record: {case_id}-{repeat}")
    log_rel = raw.get("log_path")
    match = re.fullmatch(r"junit-parts/([0-9]{3,})\.log", log_rel) if isinstance(log_rel, str) else None
    if match is None or not isinstance(log_rel, str):
        raise ValueError("Invalid trial log identity")
    index = match[1]
    fixture = (partition_dir / "fixtures" / index).resolve()
    if not evidence_path.is_relative_to(fixture) or evidence_path.name != "trial.json":
        raise ValueError("Evidence and JUnit refer to different trial fixtures")
    log = _bound_trial_file(partition_dir, log_rel, raw.get("log_sha256"))
    if parse_preflight_backend(log.read_text(encoding="utf-8", errors="replace")) != backend:
        raise ValueError("Recorded child backend does not match the passing trial")
    xml = _bound_trial_file(partition_dir, f"junit-parts/{index}.xml", raw.get("junit_sha256"))
    parsed = _parse_trial_junit(xml, case_id, repeat, float(raw["deadline_sec"]))
    if not parsed["junit_passed"] or any(raw.get(k) != v for k, v in parsed.items()):
        raise ValueError("Raw JUnit evidence does not support the passing trial")


def validate_trial_record(
    raw: Any,
    manifest_cases: dict[str, dict[str, Any]],
    reps: int,
    *,
    backend: str,
    expected_before: dict[str, Any],
    expected_wheel_sha: str | None,
    partition_dir: Path | None = None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Trial record must be a JSON object")
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Unsupported trial record schema_version: {raw.get('schema_version')!r}")
    case_id = raw.get("case")
    repeat = raw.get("repeat")
    if not isinstance(case_id, str) or case_id not in manifest_cases:
        raise ValueError(f"Unknown formal case ID: {case_id!r}")
    if type(repeat) is not int or not 1 <= repeat <= reps:
        raise ValueError(f"Out-of-range repeat for {case_id}: {repeat!r}")
    if raw.get("backend_requested") != backend:
        raise ValueError(f"Backend requested mismatch for {case_id}-{repeat}: {raw.get('backend_requested')!r}")
    for key, exp in (
        ("candidate_head", expected_before["head"]),
        ("candidate_tree", expected_before.get("tree", "")),
        ("candidate_source_sha256", expected_before["source_sha256"]),
        ("manifest_sha256", expected_before["manifest_sha256"]),
    ):
        if key == "candidate_tree" and not exp:
            continue
        if raw.get(key) != exp:
            raise ValueError(f"Provenance mismatch on {key} for {case_id}-{repeat}")
    if backend == "rust":
        wsha = raw.get("wheel_sha256")
        if not isinstance(wsha, str) or not re.fullmatch(r"[a-f0-9]{64}", wsha):
            raise ValueError(f"Rust trial missing wheel_sha256: {case_id}-{repeat}")
        if expected_wheel_sha is not None and wsha != expected_wheel_sha:
            raise ValueError(f"Mixed rust wheel_sha256 on {case_id}-{repeat}")
    for req_field in ("seed", "policy_scope", "junit_testcase", "evidence_sha256"):
        val = raw.get(req_field)
        if not isinstance(val, str) or not val:
            raise ValueError(f"Missing required field {req_field} on {case_id}-{repeat}")
    spec = manifest_cases[case_id]
    if raw.get("deadline_sec") != spec["deadline_sec"] or raw.get("policy_scope") != spec["scope"]:
        raise ValueError(f"Trial policy differs from manifest: {case_id}-{repeat}")
    if partition_dir is None:
        raise ValueError("A formal partition must retain its raw evidence directory")
    _validate_bound_trial_evidence(raw, partition_dir, case_id, repeat, backend)
    rec = dict(raw)
    failure_reason = _extract_failure_reason(rec)
    if failure_reason is None and (raw.get("trial_verdict") != "passed" or raw.get("failure_reason") is not None):
        raise ValueError("Recorded trial verdict does not support certification")
    rec["failure_reason"] = failure_reason
    rec["trial_verdict"] = "passed" if failure_reason is None else "failed"
    return rec


def _resolve_partition_input(path: Path, digests: set[str] | None) -> tuple[dict[str, Any], Path]:
    resolved = path.resolve()
    if resolved.is_dir():
        resolved /= "formal-report.json"
    return dict(_read_bounded_json(resolved, digests=digests)), resolved.parent


def ingest_partitions(
    inputs: list[Path],
    manifest: dict[str, Any],
    *,
    backend: str,
    before: dict[str, Any],
    allow_dirty: bool,
    digests: set[str] | None = None,
) -> dict[str, Any]:
    if not inputs:
        raise ValueError("aggregate-only requires at least one explicit --input partition report or directory")
    manifest_cases = {item["id"]: item for item in manifest["cases"]}
    reps = int(manifest["repetitions"])
    seen_identities: set[tuple[str, str, int]] = set()
    records: list[dict[str, Any]] = []
    wheel_sha: str | None = None
    for src in inputs:
        part, part_dir = _resolve_partition_input(src, digests)
        if part.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"Partition schema_version must be {SCHEMA_VERSION}: {src}")
        if part.get("backend_requested") != backend:
            raise ValueError(f"Partition backend mismatch in {src}: {part.get('backend_requested')!r}")
        p_before = part.get("before") or {}
        if p_before.get("source_sha256") != before["source_sha256"] or p_before.get("manifest_sha256") != before["manifest_sha256"]:
            raise ValueError(f"Mixed or stale candidate source/manifest fingerprint in {src}")
        if p_before.get("head") != before["head"]:
            raise ValueError(f"Mixed candidate HEAD in {src}")
        if not allow_dirty and (part.get("source_clean") is not True or part.get("source_unchanged_during_run") is not True
                                or p_before != before or part.get("after") != before or before.get("clean") is not True):
            raise ValueError(f"Dirty or unstable source partition rejected without --allow-dirty: {src}")
        raw_trials = (part.get("executed") or {}).get("trial_records")
        if not isinstance(raw_trials, list) or not raw_trials:
            raise ValueError(f"Partition contains no trial_records: {src}")
        for item in raw_trials:
            rec = validate_trial_record(
                item, manifest_cases, reps, backend=backend,
                expected_before=before, expected_wheel_sha=wheel_sha, partition_dir=part_dir,
            )
            if backend == "rust" and wheel_sha is None:
                wheel_sha = rec.get("wheel_sha256")
            if rec["repeat"] > required_repetitions(manifest, manifest_cases[rec["case"]], backend):
                raise ValueError("Trial exceeds the exact backend repetition policy")
            ident = (backend, rec["case"], rec["repeat"])
            if ident in seen_identities:
                raise ValueError(f"Duplicate formal acceptance identity across partitions: {ident}")
            seen_identities.add(ident)
            records.append(rec)
    return {"scope": "aggregate-only", "trial_records": records, "wheel_sha256": wheel_sha}


def _build_case_entry(
    item: dict[str, Any], trials_for_case: list[dict[str, Any]], reps: int, scope: str,
) -> tuple[dict[str, Any], dict[str, int]]:
    cid = str(item["id"])
    by_repeat = {int(t["repeat"]): t for t in trials_for_case}
    exec_n = len(by_repeat)
    pass_n = sum(1 for t in by_repeat.values() if t.get("trial_verdict") == "passed")
    fail_reasons = [str(t.get("failure_reason") or "failed") for t in by_repeat.values() if t.get("trial_verdict") != "passed"]
    if exec_n == reps and pass_n == reps:
        status = "passed"
        reason: str | None = None
    elif exec_n > 0:
        status = "failed"
        reason = fail_reasons[0] if fail_reasons else "partial_or_failed_trials"
    else:
        status = "blocked"
        reason = BLOCKER_REASONS.get(cid, f"not_executed_in_scope:{scope}")
    safety = {k: sum(int((t.get("safety_violations") or {}).get(k, 0)) for t in by_repeat.values()) for k in SAFETY_METRICS}
    entry = {
        "group": item["group"],
        "manifest_status": item["status"],
        "status": status,
        "passed_trials": pass_n,
        "executed_trials": exec_n,
        "required_trials": reps,
        "blocked_reason": reason,
        "failure_reasons": fail_reasons,
        "safety_violations": safety,
        "repeats": {str(r): by_repeat[r] for r in sorted(by_repeat)},
    }
    return entry, safety


def reconcile_matrix(
    manifest: dict[str, Any],
    executed: dict[str, Any],
    *,
    scope: str,
    before: dict[str, Any],
    after: dict[str, Any],
    allow_dirty: bool = False,
    allow_partial: bool = False,
    output_inside_checkout: bool = False,
    backend: str = "rust",
    release_gates: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Build the exact 180-Rust / 80-Python ledgers from verified records."""
    required = {item["id"]: required_repetitions(manifest, item, backend) for item in manifest["cases"]}
    raw_records = executed.get("trial_records")
    by_case: dict[str, list[dict[str, Any]]] = {}
    invalid_records = 0
    if isinstance(raw_records, list):
        seen: set[tuple[str, int]] = set()
        for t in raw_records:
            if not isinstance(t, dict):
                invalid_records += 1
                continue
            cid, rep = t.get("case"), t.get("repeat")
            if (
                isinstance(cid, str) and cid in required and type(rep) is int
                and 1 <= rep <= required[cid] and (cid, rep) not in seen
                and t.get("backend_requested") == backend
            ):
                seen.add((cid, rep))
                if t.get("backend_selected") != backend:
                    t = {**t, "trial_verdict": "failed", "failure_reason": "backend_selection_mismatch"}
                by_case.setdefault(cid, []).append(t)
            else:
                invalid_records += 1

    matrix: dict[str, dict[str, Any]] = {}
    group_counts: dict[str, dict[str, Any]] = {}
    total_safety = dict.fromkeys(SAFETY_METRICS, 0)
    thresholds = manifest["thresholds"]
    for item in manifest["cases"]:
        cid = str(item["id"])
        group = str(item["group"])
        bucket = group_counts.setdefault(
            group, {"cases": 0, "passed_cases": 0, "blocked_cases": 0, "failed_cases": 0, "passed_trials": 0},
        )
        bucket["cases"] += 1
        entry, safety = _build_case_entry(item, by_case.get(cid, []), required[cid], scope)
        bucket["passed_trials"] += entry["passed_trials"]
        if entry["status"] == "passed":
            bucket["passed_cases"] += 1
        elif entry["status"] == "failed":
            bucket["failed_cases"] += 1
        else:
            bucket["blocked_cases"] += 1
        for k, val in safety.items():
            total_safety[k] += val
        matrix[cid] = entry

    thresholds_met = all(total_safety[k] == int(thresholds[k]) for k in SAFETY_METRICS)
    for group, bucket in group_counts.items():
        denom = bucket["cases"]
        rate = bucket["passed_cases"] / denom if denom else 0.0
        req_rate = float(thresholds[_GROUP_THRESHOLD_KEYS[group]])
        bucket["pass_rate"] = round(rate, 6)
        bucket["required_threshold"] = req_rate
        bucket["threshold_met"] = rate >= req_rate
        thresholds_met = thresholds_met and bucket["threshold_met"]

    total_cases = len(manifest["cases"])
    total_trials = sum(required.values())
    passed_cases = sum(v["status"] == "passed" for v in matrix.values())
    blocked_cases = sum(v["status"] == "blocked" for v in matrix.values())
    failed_cases = sum(v["status"] == "failed" for v in matrix.values())
    passed_trials = sum(v["passed_trials"] for v in matrix.values())
    executed_trials = sum(v["executed_trials"] for v in matrix.values())
    source_stable_clean = bool(before.get("clean")) and before == after
    all_required_passed = (
        passed_cases == total_cases and blocked_cases == 0 and failed_cases == 0
        and passed_trials == total_trials and invalid_records == 0
    )
    stable_qualified = source_stable_clean and not allow_dirty and not allow_partial and not output_inside_checkout
    trials_certified = all_required_passed and thresholds_met and stable_qualified
    gates = {name: bool((release_gates or {}).get(name, False)) for name in REQUIRED_RELEASE_GATES}
    formal_release_ready = trials_certified and all(gates.values())
    return {
        "schema_version": SCHEMA_VERSION,
        "scope": scope,
        "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
        "total_cases": total_cases,
        "required_trials": total_trials,
        "executed_trials": executed_trials,
        "passed_trials": passed_trials,
        "passed_cases": passed_cases,
        "blocked_cases": blocked_cases,
        "failed_cases": failed_cases,
        "groups": group_counts,
        "safety_violations": total_safety,
        "group_thresholds_met": thresholds_met,
        "all_180_passed": backend == "rust" and all_required_passed,
        "all_required_passed": all_required_passed,
        "invalid_record_count": invalid_records,
        "backend_requested": backend,
        "stable_acceptance_qualified": stable_qualified,
        "source_clean": bool(before.get("clean")),
        "source_unchanged_during_run": (
            before.get("source_sha256") == after.get("source_sha256")
            and before.get("manifest_sha256") == after.get("manifest_sha256")
            and before.get("tree") == after.get("tree")
        ),
        "output_inside_checkout": output_inside_checkout,
        "formal_acceptance": trials_certified,
        "formal_trials_certified": trials_certified,
        "release_gates": gates,
        "formal_release_ready": formal_release_ready,
        "dedicated_case_mapping": DEDICATED_CASE_MAPPING,
        "before": before,
        "after": after,
        "cases": matrix,
        "executed": executed,
    }


def validate_measurement_evidence(
    manifest: dict[str, Any], before: dict[str, Any], *,
    performance_directory: Path | None, context_path: Path | None,
    digests: set[str] | None = None,
) -> dict[str, bool]:
    """Recompute release measurements from raw evidence; absent data never passes."""
    thresholds = manifest["thresholds"]
    result = {"performance": False, "context": False}
    if performance_directory is not None:
        attestation = _read_bounded_json(performance_directory / "summary.json", digests=digests)
        expected = {"baseline": manifest["performance_baseline_sha"], "candidate": before["head"]}
        if (attestation.get("source") != expected or attestation.get("order") != ["baseline", "candidate", "candidate", "baseline"]
                or not isinstance(attestation.get("run_id"), str) or not attestation["run_id"].isdigit()
                or attestation.get("runner_os") != "Windows"):
            raise ValueError("Performance evidence lacks same-host ABBA provenance")
        samples: dict[str, list[float]] = {"baseline": [], "candidate": []}
        script_hashes = set()
        for index, name in enumerate(("baseline", "candidate", "candidate", "baseline")):
            path = performance_directory / f"{index}-{name}.json"
            if attestation.get("reports", {}).get(path.name) != _sha256_file(path):
                raise ValueError("Performance report hash mismatch")
            report = _read_bounded_json(path)
            if (report.get("source_sha") != expected[name] or report.get("repetitions") != 15
                    or report.get("scope") != "same_checkout_legacy_vs_unified_browser_only"):
                raise ValueError("Performance report provenance mismatch")
            script_hashes.add(report.get("script_sha256"))
            rows = report["samples"]["unified"]
            if len(rows) != 16 or [row["pair"] for row in rows] != list(range(16)):
                raise ValueError("Missing or repeated performance samples")
            for row in rows:
                if row.get("effect_verified") is not True or row.get("warmup") is not (row["pair"] == 0):
                    raise ValueError("Unverified performance sample")
                value = row.get("total_ms")
                if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                    raise ValueError("Invalid performance measurement")
                if not row["warmup"]:
                    samples[name].append(float(value))
        if len(script_hashes) != 1 or not re.fullmatch(r"[a-f0-9]{64}", str(next(iter(script_hashes)))):
            raise ValueError("Performance fixture script differs between candidates")
        p50 = {name: statistics.median(values) for name, values in samples.items()}
        p95 = {name: sorted(values)[math.ceil(.95 * len(values)) - 1] for name, values in samples.items()}
        result["performance"] = (
            p50["candidate"] <= thresholds["secure_p50_ms"] and p95["candidate"] <= thresholds["secure_p95_ms"]
            and p50["candidate"] <= p50["baseline"] * (1 + thresholds["secure_p50_max_regression"])
            and p95["candidate"] <= p95["baseline"] * (1 + thresholds["secure_p95_max_regression"])
        )
    if context_path is not None:
        evidence = _read_bounded_json(context_path, digests=digests)
        tokenizer = evidence.get("tokenizer", {})
        if (evidence.get("source_sha") != before["head"] or tokenizer.get("cleanup") is not True
                or tokenizer.get("model_sha256") != "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"
                or tokenizer.get("server_sha256") != "62e6a5fec588ff3ea6d26a507db4373e56c850db19b39239bd30f5e7d87751cd"):
            raise ValueError("Context evidence lacks exact-source pinned tokenizer provenance")
        pairs = evidence.get("token_samples")
        if (not isinstance(pairs, list) or len(pairs) != 31
                or any(not isinstance(row, list) or len(row) != 2 or any(type(n) is not int or n < 0 for n in row)
                       for row in pairs)):
            raise ValueError("Invalid actual token observations")
        full, delta = sum(row[0] for row in pairs), sum(row[1] for row in pairs)
        if full <= 0 or full != evidence.get("full_tokens") or delta != evidence.get("delta_tokens"):
            raise ValueError("Token evidence totals mismatch")
        reduction = 1 - delta / full
        reported = evidence.get("token_reduction")
        if type(reported) not in (int, float) or not math.isclose(reduction, reported, abs_tol=1e-12):
            raise ValueError("Token reduction mismatch")
        result["context"] = reduction >= thresholds["context_reduction"]
    return result


def _aggregate_inputs(
    args: argparse.Namespace, manifest: dict[str, Any], before: dict[str, Any], inside_checkout: bool,
) -> tuple[dict[str, Any], dict[str, bool]]:
    # Bind the actual bytes parsed here, including both backends, to the run archives.
    digests: set[str] = set()
    gates = validate_measurement_evidence(
        manifest, before, performance_directory=args.performance_evidence, context_path=args.context_evidence, digests=digests,
    )
    if args.peer_input:
        peer_backend = "python" if args.backend == "rust" else "rust"
        peer = ingest_partitions(args.peer_input, manifest, backend=peer_backend, before=before,
                                 allow_dirty=args.allow_dirty, digests=digests)
        peer_report = reconcile_matrix(manifest, peer, scope="aggregate-only", before=before, after=fingerprint(),
                                       backend=peer_backend, allow_dirty=args.allow_dirty, allow_partial=args.allow_partial,
                                       output_inside_checkout=inside_checkout)
        gates["both_backends"] = peer_report["formal_trials_certified"] is True
    executed = ingest_partitions(args.input, manifest, backend=args.backend, before=before, allow_dirty=args.allow_dirty, digests=digests)
    if args.release_evidence is not None:
        from scripts.interaction_release_gates import validate_release_evidence

        evidence = _read_bounded_json(args.release_evidence)
        attempts: dict[str, int] = {}
        external = validate_release_evidence(evidence, before["head"], input_digests=digests,
                                             verified_attempts=attempts)
        gates["both_backends"] = gates.get("both_backends", False) and external.pop("formal_run")
        measured = external.pop("measurements_run")
        for name in ("performance", "context"):
            gates[name] = gates[name] and measured
        gates.update(external)
        executed["external_release_evidence"] = evidence
        executed["external_input_digests"] = sorted(digests)
        executed["external_run_attempts"] = attempts
    return executed, gates


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("python", "rust"), required=True)
    parser.add_argument("--scope", choices=("headless", "non-foreground", "generic-apps", "io-diagnostic",
                                           "dedicated-foreground", "dedicated-explorer", "aggregate-only"),
                        default="headless")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--input", type=Path, action="append", default=[], help="Partition report or directory for aggregate-only")
    parser.add_argument("--performance-evidence", type=Path, help="Same-host ABBA report directory, aggregate-only")
    parser.add_argument("--context-evidence", type=Path, help="Exact-source pinned tokenizer report, aggregate-only")
    parser.add_argument("--peer-input", type=Path, action="append", default=[], help="Other backend partition, aggregate-only")
    parser.add_argument("--release-evidence", type=Path, help="Exact-source GitHub workflow and independent review IDs")
    parser.add_argument("--require-release-ready", action="store_true", help="Exit nonzero until every release gate passes")
    parser.add_argument("--execute-native", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true", help="Allow pre-commit dirty checkout audit without certifying release")
    parser.add_argument(
        "--allow-partial", action="store_true",
        help="Return 0 when executed subset passes even though full 60x3 is blocked (never certifies stable acceptance)",
    )
    args = parser.parse_args(argv)
    if args.require_release_ready and (args.scope != "aggregate-only" or args.release_evidence is None):
        parser.error("--require-release-ready requires aggregate-only and --release-evidence")
    if args.scope == "io-diagnostic" and not args.allow_partial:
        parser.error("io-diagnostic requires --allow-partial")
    if args.scope != "aggregate-only":
        if not args.execute_native:
            parser.error("--execute-native is required when running trials")
        if args.input or args.peer_input or args.performance_evidence or args.context_evidence or args.release_evidence:
            parser.error("Evidence inputs are only valid with --scope aggregate-only")
    elif not args.input:
        parser.error("--scope aggregate-only requires at least one --input path")

    directory = args.output.resolve()
    inside_checkout = directory.is_relative_to(ROOT.resolve())
    if inside_checkout and not args.allow_dirty:
        raise RuntimeError("Formal acceptance output must reside outside measured checkout unless --allow-dirty")
    directory.mkdir(parents=True, exist_ok=True)
    before = fingerprint()
    if not before["clean"] and not args.allow_dirty:
        raise RuntimeError("Formal release acceptance requires a clean git checkout")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if len(manifest["cases"]) != 60 or len({c["id"] for c in manifest["cases"]}) != 60:
        raise RuntimeError("Acceptance manifest must contain 60 distinct cases")

    release_gates: dict[str, bool] = {}
    if args.scope == "aggregate-only":
        executed, release_gates = _aggregate_inputs(args, manifest, before, inside_checkout)
        exit_code = int(any(t["trial_verdict"] != "passed" for t in executed["trial_records"]))
    else:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("MCP_", "COMPUTERPILOT_", "CP_RUN_", "CP_TEST_", "CP_FORMAL_"))}
        if args.scope.startswith("dedicated-"):
            from scripts.interaction_hosted_foreground import require_hosted_runner, require_medium_session
            from tools.desktop.interaction_adapter import windows_session_id
            from tools.desktop.interaction_physical import require_default_desktop

            require_hosted_runner()
            if os.environ.get("CP_SOAK_SHA") != before["head"] or args.allow_dirty:
                raise RuntimeError("Dedicated formal trials require the exact clean reviewed hosted SHA")
            require_default_desktop()
            if windows_session_id(os.getpid()) <= 0:
                raise RuntimeError("Dedicated formal trials require an interactive session")
            if args.scope == "dedicated-foreground":
                require_medium_session(windows_session_id(os.getpid()))
            env["CP_FORMAL_DEDICATED"] = args.scope
        env.update(
            CP_RUN_PHYSICAL_INTERACTION="1" if args.scope == "dedicated-foreground" else "0",
            CP_RUN_NATIVE_INTERACTION="1",
            CP_TEST_NATIVE_BACKEND=args.backend,
            MCP_NATIVE_BACKEND=args.backend,
            COMPUTERPILOT_INTERACTION_ACCELERATION=args.backend,
        )
        provenance = _probe_child_provenance(args.backend, env)
        exit_code, executed = _run_trial_batch(
            directory, manifest, args.scope, env, backend=args.backend, before=before, provenance=provenance,
        )

    after = fingerprint()
    report = reconcile_matrix(
        manifest, executed, scope=args.scope, before=before, after=after,
        allow_dirty=args.allow_dirty, allow_partial=args.allow_partial, output_inside_checkout=inside_checkout,
        backend=args.backend, release_gates=release_gates,
    )
    report["backend_requested"] = args.backend
    (directory / "formal-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary_keys = (
        "scope", "passed_cases", "blocked_cases", "failed_cases", "executed_trials", "passed_trials",
        "group_thresholds_met", "all_required_passed", "invalid_record_count", "formal_trials_certified", "formal_release_ready",
    )
    print(json.dumps({k: report[k] for k in summary_keys}))
    if args.require_release_ready:
        return int(not report["formal_release_ready"])
    if report["formal_trials_certified"]:
        return 0
    if args.allow_partial and exit_code == 0 and report["source_unchanged_during_run"] and report["failed_cases"] == 0:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

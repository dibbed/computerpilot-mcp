"""Run independently reset browser/desktop/security development trials; never certify a release.

Use an isolated development worktree and a new evidence directory. Native
fixtures are synthetic, local and owned. No production service is launched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs/development/interaction-v012-acceptance.json"
TRIAL_TESTS = (
    "tests/test_interaction_acceptance_trials.py",
    "tests/test_interaction_desktop_acceptance_trials.py",
    "tests/test_interaction_extended_trials.py",
    "tests/test_interaction_recovery_trials.py",
)


def fingerprint() -> dict[str, Any]:
    raw = subprocess.check_output(["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"], cwd=ROOT)
    names = sorted(set(raw.decode("utf-8").split("\0")))
    paths = [name for name in names if name and name.startswith(("core/", "tools/", "tests/", "scripts/", "native/", ".github/"))
             and (ROOT / name).is_file()]
    files = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in paths}
    return {
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "clean": not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT).strip(),
        "source_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
        "source_count": len(files),
        "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
    }


def collect(directory: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    raw = sorted(directory.glob("fixtures/**/trial.json"))
    trials: list[dict[str, Any]] = []
    cases = {item["id"]: item for item in manifest["cases"]}
    seen: set[tuple[str, int]] = set()
    for path in raw:
        data = json.loads(path.read_text(encoding="utf-8"))
        case, repeat = data["case"], data["repeat"]
        key = (case, repeat)
        if case not in cases or type(repeat) is not int or not 1 <= repeat <= manifest["repetitions"] or key in seen:
            raise ValueError("Invalid or duplicated trial identity")
        seen.add(key)
        data["evidence_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        trials.append(data)
    junit = directory / "junit.xml"
    suite = ET.parse(junit).getroot().find("testsuite") if junit.is_file() else None
    counts = {key: int(suite.get(key, "0")) for key in ("tests", "failures", "errors", "skipped")} if suite is not None else {}
    passed = sum(trial["verdict"] == "passed" and trial["cleanup"] is True for trial in trials)
    by_case = {
        case: {
            "development_trials": sum(t["case"] == case for t in trials),
            "passed": sum(t["case"] == case and t["verdict"] == "passed" and t["cleanup"] is True for t in trials),
            "formal_status": cases[case]["status"],
        }
        for case in sorted(cases)
    }
    return {
        "scope": "development_trials_only", "formal_acceptance": False,
        "recorded": len(trials), "passed": passed, "junit": counts, "cases": by_case, "trials": trials,
        "formal_required": len(cases) * manifest["repetitions"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("python", "rust"), required=True)
    parser.add_argument("--output", type=Path, required=True, help="New evidence directory")
    parser.add_argument("--execute-native", action="store_true", help="Explicit consent to run owned local synthetic GUI fixtures")
    args = parser.parse_args()
    if not args.execute_native:
        parser.error("--execute-native is required")
    directory = args.output.resolve()
    directory.mkdir(parents=False, exist_ok=False)
    before = fingerprint()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    env = {key: value for key, value in os.environ.items() if not key.startswith(("MCP_", "COMPUTERPILOT_"))}
    env.update(CP_RUN_NATIVE_INTERACTION="1", CP_TEST_NATIVE_BACKEND=args.backend)
    command = [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", "--tb=short", *TRIAL_TESTS,
               f"--basetemp={directory / 'fixtures'}", f"--junitxml={directory / 'junit.xml'}"]
    completed = subprocess.run(command, cwd=ROOT, env=env, check=False, timeout=1200)
    report = collect(directory, manifest)
    after = fingerprint()
    report.update(backend_requested=args.backend, before=before, after=after, source_stable=before == after,
                  pytest_exit_code=completed.returncode)
    (directory / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("scope", "recorded", "passed", "formal_required", "junit", "source_stable")}))
    complete = report["passed"] == report["recorded"] == report["junit"].get("tests")
    return 0 if completed.returncode == 0 and before == after and complete else 1


if __name__ == "__main__":
    raise SystemExit(main())

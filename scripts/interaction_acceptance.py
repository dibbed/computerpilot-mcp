"""Run independently reset browser/desktop/security development trials; never certify a release.

Use an isolated development worktree and a new evidence directory. Native
fixtures are synthetic, local and owned. No production service is launched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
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
    "tests/test_interaction_generic_trials.py",
)

# Seven cases still require dedicated foreground or Explorer evidence.
# The generic real-app/client fixtures add three independently executed cases.
DEVELOPMENT_EXCLUDED = frozenset({
    "desktop-switch", "desktop-keyboard", "desktop-hotkey", "desktop-mouse", "desktop-drag",
    "desktop-explorer", "security-focus-steal",
})


def expected_development_trials(manifest: dict[str, Any]) -> set[tuple[str, int]]:
    return {(case["id"], repeat) for case in manifest["cases"] if case["id"] not in DEVELOPMENT_EXCLUDED
            for repeat in range(1, manifest["repetitions"] + 1)}


def parse_collection(output: str, manifest: dict[str, Any]) -> list[tuple[str, str, int]]:
    seen: set[tuple[str, int]] = set()
    trials = []
    for line in output.splitlines():
        line = line.strip().replace("\\", "/")
        if not line.startswith("tests/") or "::" not in line:
            continue
        match = re.fullmatch(r"(tests/[^:]+\.py)::test_[A-Za-z_]+\[([A-Za-z0-9_-]+)-(\d+)\]", line)
        if match is None or match[1] not in TRIAL_TESTS:
            raise ValueError("Unexpected acceptance test collection")
        key = (match[2], int(match[3]))
        if key in seen:
            raise ValueError("Duplicate acceptance trial collection")
        seen.add(key)
        trials.append((line, *key))
    if seen != expected_development_trials(manifest):
        raise ValueError("Acceptance collection differs from the exact development subset")
    return trials


def combine_junit(parts: list[Path], destination: Path) -> dict[str, int]:
    counts = dict.fromkeys(("tests", "failures", "errors", "skipped"), 0)
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite")
    seen = set()
    for path in parts:
        child = ET.parse(path).getroot().find("testsuite")
        if child is None or int(child.get("tests", "-1")) != 1:
            raise ValueError("One independent result per collected trial is required")
        cases = child.findall("testcase")
        if len(cases) != 1:
            raise ValueError("Missing or duplicated result")
        key = (cases[0].get("classname"), cases[0].get("name"))
        if key in seen:
            raise ValueError("Duplicated trial result")
        seen.add(key)
        suite.append(cases[0])
        for name in counts:
            counts[name] += int(child.get(name, "0"))
    for name, count in counts.items():
        suite.set(name, str(count))
    ET.ElementTree(root).write(destination, encoding="utf-8", xml_declaration=True)
    return counts


def run_independent(directory: Path, manifest: dict[str, Any], env: dict[str, str]) -> int:
    from core.process_ownership import spawn_owned_process

    base = [sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q"]
    listing = subprocess.run([*base, "--collect-only", *TRIAL_TESTS], cwd=ROOT, env=env,
                             capture_output=True, text=True, timeout=60, check=True)
    trials = parse_collection(listing.stdout, manifest)
    deadlines = {case["id"]: case["deadline_sec"] for case in manifest["cases"]}
    parts_dir = directory / "junit-parts"
    parts_dir.mkdir()
    (directory / "fixtures").mkdir()
    parts = []
    results = []
    for index, (nodeid, case, repeat) in enumerate(trials):
        xml = parts_dir / f"{index:03d}.xml"
        # Independent pytest process => independent disposable default authority.
        # Own all descendants; never proceed if process-tree cleanup is uncertain.
        proc = spawn_owned_process(
            [*base, "--tb=short", nodeid, f"--basetemp={directory / 'fixtures' / f'{index:03d}'}",
             f"--junitxml={xml}"],
            cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, creationflags=0, require_native=True,
        )
        try:
            stdout, _ = proc.process.communicate(timeout=deadlines[case] + 60)
            code = proc.returncode
        finally:
            proc.close_ownership()
            if proc.stdout is not None:
                proc.stdout.close()
        if proc.poll() is None or code is None:
            raise RuntimeError("Independent trial process cleanup was not proved")
        print(f"TRIAL {case}-{repeat}: {code}", flush=True)
        if code:
            print(stdout.decode("utf-8", errors="replace")[-12000:], flush=True)
        results.append({"case": case, "repeat": repeat, "exit_code": code, "owned_process_cleanup": True})
        (directory / "independent-results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        if not xml.is_file():
            raise RuntimeError("Independent trial ended without JUnit evidence")
        parts.append(xml)
    combine_junit(parts, directory / "junit.xml")
    return int(any(row["exit_code"] for row in results))


_FINGERPRINT_PREFIXES = ("core/", "tools/", "tests/", "scripts/", "native/", ".github/")
_FINGERPRINT_ROOT_FILES = frozenset({
    "main.py",
    "pypi_entrypoint.py",
    "local_pc_mcp.py",
    "pyproject.toml",
    "uv.lock",
    "pyrightconfig.json",
    "requirements.txt",
    "requirements-runtime.txt",
    "requirements-browser.txt",
    "requirements-dev.txt",
    "requirements-quality.txt",
    "START_MCP.bat",
    "start_mcp.sh",
    "docs/development/interaction-v012-acceptance.json",
})


def fingerprint() -> dict[str, Any]:
    raw = subprocess.check_output(["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"], cwd=ROOT)
    names = sorted(set(raw.decode("utf-8").split("\0")))
    paths = [
        name for name in names
        if name and (name.startswith(_FINGERPRINT_PREFIXES) or name in _FINGERPRINT_ROOT_FILES) and (ROOT / name).is_file()
    ]
    files = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in paths}
    return {
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "tree": subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, text=True).strip(),
        "clean": not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT).strip(),
        "source_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
        "source_count": len(files),
        "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
    }


def backend_provenance(backend: str) -> dict[str, Any]:
    """Inspect active runtime native wheel identity and SHA-256 without mutating env."""
    from importlib import import_module

    from core.native_acceleration import native_backend_status, native_kernels

    native_kernels()
    status = dict(native_backend_status())
    mod_file: str | None = None
    binary_file: str | None = None
    binary_sha256: str | None = None
    try:
        mod = import_module("computerpilot_native")
        mod_file = getattr(mod, "__file__", None)
        if mod_file:
            pkg_dir = Path(mod_file).resolve().parent
            bins = [*pkg_dir.glob("*.pyd"), *pkg_dir.glob("*.so")]
            if bins:
                binary_path = sorted(bins)[0]
                binary_file = str(binary_path)
                binary_sha256 = hashlib.sha256(binary_path.read_bytes()).hexdigest()
    except ImportError:
        pass
    return {
        "requested": backend,
        "selected": status.get("selected"),
        "state": status.get("state"),
        "mode": status.get("mode"),
        "module_file": mod_file,
        "binary_file": binary_file,
        "binary_sha256": binary_sha256,
    }


def start_trial(root: Path, case: str, repeat: int) -> dict[str, Any]:
    """Capture reset and backend evidence inside the pytest process, before fixture setup."""
    if any(root.iterdir()):
        raise ValueError("Trial fixture directory was not empty")
    requested = os.getenv("CP_TEST_NATIVE_BACKEND", "default")
    observed = backend_provenance(requested)
    if requested in {"python", "rust"} and observed["selected"] != requested:
        raise ValueError("Trial selected the wrong backend")
    prefix = "synthetic" if case in DEVELOPMENT_EXCLUDED else "fixture"
    return {
        "case": case, "repeat": repeat, "seed": f"{prefix}-{case}-{repeat}",
        "backend_requested": requested, "backend_selected": observed["selected"],
        "binary_sha256": observed["binary_sha256"], "reset_verified": True,
        "verdict": "failed", "cleanup": False,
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
    if not before["clean"]:
        raise RuntimeError("Acceptance requires a clean immutable checkout")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    env = {key: value for key, value in os.environ.items() if not key.startswith(("MCP_", "COMPUTERPILOT_"))}
    env.update(CP_RUN_NATIVE_INTERACTION="1", CP_TEST_NATIVE_BACKEND=args.backend)
    exit_code = run_independent(directory, manifest, env)
    report = collect(directory, manifest)
    after = fingerprint()
    report.update(backend_requested=args.backend, before=before, after=after, source_stable=before == after,
                  pytest_exit_code=exit_code, independent_processes=True)
    (directory / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("scope", "recorded", "passed", "formal_required", "junit", "source_stable")}))
    complete = report["passed"] == report["recorded"] == report["junit"].get("tests")
    expected = expected_development_trials(manifest)
    recorded = {(trial["case"], trial["repeat"]) for trial in report["trials"]}
    return 0 if exit_code == 0 and before == after and complete and recorded == expected else 1


if __name__ == "__main__":
    raise SystemExit(main())

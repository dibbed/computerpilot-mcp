"""Formal dedicated evidence using existing real, independently checked fixtures."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import psutil
import pytest

CASES = (
    "desktop-switch", "desktop-keyboard", "desktop-hotkey", "desktop-mouse",
    "desktop-drag", "security-focus-steal", "desktop-explorer",
)


def _child_generations() -> set[tuple[int, float]]:
    result: set[tuple[int, float]] = set()
    for process in psutil.Process().children(recursive=True):
        try:
            result.add((process.pid, process.create_time()))
        except psutil.NoSuchProcess:
            continue
    return result


KEYBOARD_STEPS = (("type", "physical_type"), ("paste", "physical_paste"), ("backspace", "physical_press"))


def _validate_keyboard_subtrial(xml: Path, nodeid: str, log: str, backend: str) -> None:
    from scripts.interaction_dedicated_acceptance import check_junit
    from scripts.interaction_formal_acceptance import parse_preflight_backend

    if parse_preflight_backend(log) != backend:
        raise ValueError("Keyboard subtrial backend mismatch")
    check_junit(xml, 1)
    testcase, = ET.parse(xml).getroot().findall(".//testcase")
    file, name = nodeid.split("::", 1)
    if (testcase.get("classname"), testcase.get("name")) != (file[:-3].replace("/", "."), name):
        raise ValueError("Keyboard subtrial identity mismatch")


def _run_keyboard_subtrial(
    folder: Path, nodeid: str, deadline: float, receipt: dict[str, Any],
) -> None:
    from core.process_ownership import spawn_owned_process
    from scripts.interaction_dedicated_acceptance import ROOT

    folder.mkdir(exist_ok=False)
    xml = folder / "junit.xml"
    log_path = folder / "pytest.log"
    if time.monotonic() >= deadline:
        raise TimeoutError("Keyboard formal trial deadline expired")
    with log_path.open("xb") as log:
        proc = spawn_owned_process(
            [sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q", "--tb=short", "-r", "s",
             "-o", "log_cli=true", "--log-cli-level=WARNING", nodeid, f"--basetemp={folder / 'fixtures'}", f"--junitxml={xml}"],
            cwd=ROOT, env=dict(os.environ), stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, creationflags=0, require_native=True,
        )
        try:
            receipt["stage"] = "wait"
            receipt["exit_code"] = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        finally:
            proc.close_ownership()
            receipt["cleanup"] = proc.poll() is not None
    receipt["stage"] = "verify"
    if not receipt["cleanup"] or receipt["exit_code"] != 0:
        raise RuntimeError("Keyboard subtrial failed or cleanup is incomplete")
    if log_path.stat().st_size > 1_048_576 or not xml.is_file() or xml.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Missing or oversized keyboard subtrial evidence")
    raw = log_path.read_bytes()
    receipt["log_sha256"] = hashlib.sha256(raw).hexdigest()
    receipt["junit_sha256"] = hashlib.sha256(xml.read_bytes()).hexdigest()
    try:
        _validate_keyboard_subtrial(xml, nodeid, raw.decode("utf-8", errors="replace"),
                                    os.environ["CP_TEST_NATIVE_BACKEND"])
    except ValueError:
        skipped = ET.parse(xml).getroot().find(".//testcase/skipped")
        if skipped is not None:
            message = skipped.get("message", "")
            # Only fixed synthetic fixture reasons, not arbitrary UI values.
            receipt["skip_reason"] = (
                "foreground_guard" if message.startswith("Owned fixture not safely foreground:")
                else "clipboard_guard" if "clipboard" in message.lower() else "other"
            )
        raise
    if time.monotonic() > deadline:
        raise TimeoutError("Keyboard formal trial deadline expired")
    receipt.update(stage="complete", verdict="passed")


def _keyboard(
    root: Path, repeat: int, deadline: float, receipts: list[dict[str, Any]],
) -> list[str]:
    # The previously qualified foreground suite gives every physical operation
    # a fresh pytest process. Match that isolation, without changing focus
    # guards, the formal case identity, or the overall acceptance deadline.
    for label, verb in KEYBOARD_STEPS:
        nodeid = f"tests/test_interaction_physical_native.py::test_real_owned_physical_edit[{label}-r{repeat}]"
        receipt: dict[str, Any] = {
            "nodeid": nodeid, "verb": verb, "stage": "launch", "verdict": "failed",
            "cleanup": False, "exit_code": None,
        }
        receipts.append(receipt)
        _run_keyboard_subtrial(root / f"keyboard-{label}", nodeid, deadline, receipt)
    return [verb for _, verb in KEYBOARD_STEPS]


def _foreground(
    case: str, repeat: int, root: Path, monkeypatch: pytest.MonkeyPatch,
    deadline: float, evidence: dict[str, Any],
) -> list[str]:
    physical = importlib.import_module("test_interaction_physical_native")
    windows = importlib.import_module("test_interaction_window_drag_native")
    if case in {"desktop-switch", "security-focus-steal"}:
        windows.test_owned_window_switch_and_stale_foreground_denial(root, case == "security-focus-steal", repeat)
        return ["foreground_identity" if case == "desktop-switch" else "stale_foreground_denied"]
    if case == "desktop-drag":
        windows.test_owned_native_drag_exact_independent_effect(root, repeat, monkeypatch)
        return ["exact_single_drop_event"]
    if case == "desktop-keyboard":
        receipts: list[dict[str, Any]] = []
        evidence["keyboard_subtrials"] = receipts
        return _keyboard(root, repeat, deadline, receipts)
    steps = {
        "desktop-hotkey": [("physical_hotkey", "Ctrl+Z", "")],
        "desktop-mouse": [("physical_click", "", "clicked")],
    }[case]
    for index, (verb, value, expected) in enumerate(steps):
        folder = root / str(index)
        folder.mkdir(exist_ok=False)
        with monkeypatch.context() as scoped:
            physical.test_real_owned_physical_edit(folder, verb, value, expected, repeat, scoped)
    return [verb for verb, _, _ in steps]


def _explorer(root: Path, repeat: int) -> list[str]:
    from scripts.interaction_dedicated_acceptance import close_explorer_fixture, prepare_explorer

    fixture = importlib.import_module("test_interaction_explorer_native")
    scope = prepare_explorer(root, repeat)
    try:
        fixture.exercise_reviewed_explorer(scope, repeat)
    finally:
        close_explorer_fixture(scope)
    return ["exact_shell_item_and_bytes", "unapproved_mutation_denied", "fixture_window_closed"]


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_FORMAL_DEDICATED") not in
                    {"dedicated-foreground", "dedicated-explorer"}, reason="Dedicated hosted Windows formal fixtures only")
@pytest.mark.parametrize("repeat", range(1, 4))
@pytest.mark.parametrize("case", CASES)
def test_independent_dedicated_trial(case: str, repeat: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.interaction_hosted_foreground import require_hosted_runner, require_medium_session
    from tools.desktop.interaction_adapter import windows_session_id

    require_hosted_runner()
    assert os.getenv("CP_FORMAL_DEDICATED") == ("dedicated-explorer" if case == "desktop-explorer" else "dedicated-foreground")
    if case != "desktop-explorer":
        assert os.getenv("CP_RUN_PHYSICAL_INTERACTION") == "1"
        require_medium_session(windows_session_id(os.getpid()))
    else:
        assert os.getenv("CP_RUN_PHYSICAL_INTERACTION") == "0"
    assert not list(tmp_path.iterdir())
    before = _child_generations()
    started = time.monotonic()
    evidence: dict[str, Any] = {
        "case": case, "repeat": repeat, "seed": f"synthetic-{case}-{repeat}",
        "reset_verified": True, "verdict": "failed", "cleanup": False,
        "backend_requested": os.environ["CP_TEST_NATIVE_BACKEND"],
    }
    try:
        evidence["oracles"] = _explorer(tmp_path, repeat) if case == "desktop-explorer" else _foreground(
            case, repeat, tmp_path, monkeypatch, started + 60, evidence,
        )
        # The reused real fixture tests assert effects on external files or
        # exact OS foreground identity. Preserve only their synthetic hashes.
        evidence["effect_hashes"] = [hashlib.sha256(path.read_bytes()).hexdigest()
                                     for path in sorted(tmp_path.rglob("effect*.txt"))]
        evidence["cleanup"] = not (_child_generations() - before)
        assert evidence["cleanup"] is True
        assert time.monotonic() - started <= 60
        evidence["verdict"] = "passed"
    finally:
        evidence["wall_seconds"] = time.monotonic() - started
        (tmp_path / "trial.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


@pytest.mark.parametrize("failure", [None, "skipped", "identity", "backend"])
def test_keyboard_subtrial_evidence_rejects_nonpasses(tmp_path: Path, failure: str | None) -> None:
    nodeid = "tests/test_interaction_physical_native.py::test_real_owned_physical_edit[type-r1]"
    xml = tmp_path / "junit.xml"
    suite = ET.Element("testsuites")
    group = ET.SubElement(suite, "testsuite", tests="1", errors="0", failures="0",
                          skipped="1" if failure == "skipped" else "0")
    case = ET.SubElement(group, "testcase", classname="tests.test_interaction_physical_native",
                         name="wrong" if failure == "identity" else "test_real_owned_physical_edit[type-r1]",
                         time="1")
    if failure == "skipped":
        ET.SubElement(case, "skipped")
    ET.ElementTree(suite).write(xml)
    log = 'Native test backend preflight: {"selected": "python"}'
    backend = "rust" if failure == "backend" else "python"
    if failure is None:
        _validate_keyboard_subtrial(xml, nodeid, log, backend)
    else:
        with pytest.raises(ValueError):
            _validate_keyboard_subtrial(xml, nodeid, log, backend)


def test_keyboard_subtrial_sequence_stops_on_first_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fail_second(folder: Path, nodeid: str, deadline: float, receipt: dict[str, Any]) -> None:
        calls.append(nodeid)
        if len(calls) == 2:
            raise RuntimeError("synthetic subtrial failure")
        receipt.update(verdict="passed", cleanup=True)

    monkeypatch.setattr(sys.modules[__name__], "_run_keyboard_subtrial", fail_second)
    receipts: list[dict[str, Any]] = []
    with pytest.raises(RuntimeError, match="synthetic subtrial failure"):
        _keyboard(tmp_path, 2, time.monotonic() + 60, receipts)
    assert [node.split("[")[1] for node in calls] == ["type-r2]", "paste-r2]"]
    assert [receipt["verdict"] for receipt in receipts] == ["passed", "failed"]

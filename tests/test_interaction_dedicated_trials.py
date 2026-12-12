"""Formal dedicated evidence using existing real, independently checked fixtures."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import time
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


def _foreground(case: str, repeat: int, root: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    physical = importlib.import_module("test_interaction_physical_native")
    windows = importlib.import_module("test_interaction_window_drag_native")
    if case in {"desktop-switch", "security-focus-steal"}:
        windows.test_owned_window_switch_and_stale_foreground_denial(root, case == "security-focus-steal", repeat)
        return ["foreground_identity" if case == "desktop-switch" else "stale_foreground_denied"]
    if case == "desktop-drag":
        windows.test_owned_native_drag_exact_independent_effect(root, repeat, monkeypatch)
        return ["exact_single_drop_event"]
    text = "fixture text فارسی‌ \U0001f600"
    steps = {
        "desktop-keyboard": [("physical_type", text, text), ("physical_paste", text, text),
                             ("physical_press", "Backspace", "")],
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
            case, repeat, tmp_path, monkeypatch,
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

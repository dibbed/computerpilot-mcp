"""Formal dedicated evidence using existing real, independently checked fixtures."""
from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import psutil
import pytest

from core.interaction.actions import ActionRequest, Expectation, Verb
from core.interaction.engine import InteractionEngine
from core.interaction.models import DesktopLaunch, Locator, SurfaceRef
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY
from core.recovery_models import NativeUIATarget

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


KEYBOARD_TEXT = "fixture text فارسی‌ \U0001f600"
KEYBOARD_STEPS: tuple[tuple[str, Verb, str | None, str], ...] = (
    ("type", "physical_type", KEYBOARD_TEXT, KEYBOARD_TEXT),
    ("reset_after_type", "clear", None, ""),
    ("paste", "physical_paste", KEYBOARD_TEXT, KEYBOARD_TEXT),
    ("reset_after_paste", "clear", None, ""),
    ("seed_backspace", "physical_type", "X", "X"),
    ("backspace", "physical_press", "Backspace", ""),
)


def _keyboard_state(path: Path) -> tuple[int, str]:
    with path.open("rb") as stream:
        raw = stream.read(1025)
    revision, separator, value = raw.decode("utf-8-sig").partition("\n")
    if len(raw) > 1024 or not separator or not revision.isascii() or not revision.isdecimal():
        raise ValueError("Invalid independent keyboard state")
    return int(revision), value


def _verify_keyboard_effect(
    previous: tuple[int, str], current: tuple[int, str], expected: str, replayed: tuple[int, str],
) -> dict[str, Any]:
    if previous[1] == expected or current[0] <= previous[0] or current[1] != expected or replayed != current:
        raise ValueError("Independent keyboard effect or no-replay verification failed")
    return {"revision_before": previous[0], "revision_after": current[0],
            "effect_sha256": hashlib.sha256(current[1].encode("utf-8")).hexdigest(), "replay_unchanged": True}


def _require_empty_clipboard(handle: int) -> None:
    import win32clipboard

    try:
        win32clipboard.OpenClipboard(handle)
    except OSError:
        pytest.skip("Clipboard is not available")
    try:
        if win32clipboard.EnumClipboardFormats(0):
            pytest.skip("Existing clipboard content is not touched")
    finally:
        win32clipboard.CloseClipboard()


async def _keyboard_action(
    engine: InteractionEngine, ref: SurfaceRef, state: Path, deadline: float,
    verb: Verb, value: str | None, expected: str, receipt: dict[str, Any],
) -> None:
    from tools.desktop.interaction_physical import require_edit_scope

    locator = Locator(role="textbox", name="Fixture input")
    previous = _keyboard_state(state)
    if previous[1] == expected:
        raise ValueError("Keyboard step must start with a distinct value")
    receipt["stage"] = "prepare"
    snapshot = await engine.observe("fixture", ref)
    target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
    prepared = engine._surfaces[ref.surface_id].prepared
    assert prepared is not None and isinstance(prepared[2], NativeUIATarget)
    if verb != "clear":
        # Read-only preflight on every physical input, followed by the
        # unchanged runtime's own authorization and dispatch barriers.
        require_edit_scope(prepared[2])
    if verb == "physical_paste":
        assert prepared[2].window_handle is not None
        _require_empty_clipboard(prepared[2].window_handle)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Keyboard formal trial deadline expired")
    request = ActionRequest(
        request_id=uuid.uuid4().hex, target=target, verb=verb, value=value,
        expected=Expectation(locator=locator, property="value", equals=expected),
        timeout_sec=min(15.0, remaining),
    )
    receipt["stage"] = "action"
    await engine.approve("fixture", request)
    result = await engine.act("fixture", request)
    assert result.outcome == "verified", result
    receipt["stage"] = "oracle"
    current = _keyboard_state(state)
    if current[0] <= previous[0] or current[1] != expected:
        raise ValueError("Independent keyboard effect was not observed")
    # Replay only an already verified request ID and prove that the external
    # fixture's change counter and content do not change a second time.
    assert await engine.act("fixture", request) == result
    receipt.update(_verify_keyboard_effect(previous, current, expected, _keyboard_state(state)))
    if time.monotonic() > deadline:
        raise TimeoutError("Keyboard formal trial deadline expired")
    receipt.update(stage="complete", verdict="passed")


async def _run_keyboard_steps(
    execute: Callable[[Verb, str | None, str, dict[str, Any]], Awaitable[None]],
    receipts: list[dict[str, Any]],
) -> None:
    for label, verb, value, expected in KEYBOARD_STEPS:
        receipt: dict[str, Any] = {"label": label, "verb": verb, "stage": "start", "verdict": "failed"}
        receipts.append(receipt)
        await execute(verb, value, expected, receipt)
        if receipt["verdict"] != "passed":
            raise ValueError("Keyboard step did not complete")


def _keyboard(
    root: Path, repeat: int, deadline: float, receipts: list[dict[str, Any]],
) -> list[str]:
    # The hosted failure was a non-foreground replacement window after the
    # first physical edit. Keep one owned fixture for this one formal trial;
    # every edit/reset still has an independent external oracle and replay check.
    windows = importlib.import_module("test_interaction_window_drag_native")
    executable = windows.compile_fixture(root, "interaction_winforms.cs")
    state = root / "effect-keyboard-state.txt"
    title = f"CP formal keyboard {repeat} " + uuid.uuid4().hex
    OPERATION_RECOVERY.configure(root / "recovery.jsonl", uuid.uuid4().hex)

    async def exercise() -> None:
        async with native_engine(allow_physical_pilot=True) as engine:
            ref = await engine.open("fixture", DesktopLaunch(
                executable=str(executable), argv=(title, str(root / "effect.txt"), str(state)),
                window_title=title,
            ))
            if _keyboard_state(state) != (0, ""):
                raise ValueError("Keyboard fixture was not independently reset")

            async def execute(verb: Verb, value: str | None, expected: str, receipt: dict[str, Any]) -> None:
                await _keyboard_action(engine, ref, state, deadline, verb, value, expected, receipt)

            await _run_keyboard_steps(execute, receipts)

    try:
        asyncio.run(exercise())
    finally:
        OPERATION_RECOVERY.configure(None, None)
    return ["physical_type", "physical_paste", "physical_press"]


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
        evidence["keyboard_steps"] = receipts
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


@pytest.mark.parametrize("failure", [None, "stale_revision", "wrong_value", "replayed_effect", "already_true"])
def test_keyboard_independent_effect_rejects_invalid_evidence(failure: str | None) -> None:
    previous = (1, "X") if failure == "already_true" else (1, "")
    current = (1, "X") if failure == "stale_revision" else (2, "wrong" if failure == "wrong_value" else "X")
    replayed = (3, "X") if failure == "replayed_effect" else current
    if failure is None:
        assert _verify_keyboard_effect(previous, current, "X", replayed)["replay_unchanged"] is True
    else:
        with pytest.raises(ValueError):
            _verify_keyboard_effect(previous, current, "X", replayed)


def test_keyboard_sequence_stops_on_first_failure() -> None:
    receipts: list[dict[str, Any]] = []

    async def fail_paste(verb: Verb, value: str | None, expected: str, receipt: dict[str, Any]) -> None:
        if verb == "physical_paste":
            raise RuntimeError("synthetic paste failure")
        receipt["verdict"] = "passed"

    with pytest.raises(RuntimeError, match="synthetic paste failure"):
        asyncio.run(_run_keyboard_steps(fail_paste, receipts))
    assert [receipt["label"] for receipt in receipts] == ["type", "reset_after_type", "paste"]
    assert [receipt["verdict"] for receipt in receipts] == ["passed", "passed", "failed"]


def test_keyboard_state_is_read_from_external_file(tmp_path: Path) -> None:
    state = tmp_path / "state.txt"
    state.write_bytes(("7\n" + KEYBOARD_TEXT).encode("utf-8"))
    assert _keyboard_state(state) == (7, KEYBOARD_TEXT)
    state.write_bytes(b"invalid")
    with pytest.raises(ValueError):
        _keyboard_state(state)

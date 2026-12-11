"""Bounded physical key pilot; mocked input is not foreground acceptance."""
from __future__ import annotations

import os
import time
from typing import Any

import pytest
from pydantic import ValidationError

from core.interaction.actions import ActionRequest, Expectation, Verb
from core.interaction.models import Locator, SurfaceRef, TargetRef
from core.interaction.plan import ActionStep, LiteralText, PlanExpectation
from core.interaction.recipe import Recipe, RecipeAction, RecipeExpectation, Slot
from core.recovery_models import NativeUIATarget
from tools.desktop import interaction_physical as physical


def request(verb: str, key: str, *, kind: str = "desktop", property_name: str = "value") -> ActionRequest:
    return ActionRequest.model_validate({
        "request_id": "1" * 32,
        "target": TargetRef(target_id="2" * 32, surface=SurfaceRef.model_validate({
            "surface_id": "3" * 32, "epoch": "4" * 32, "owner": "fixture", "kind": kind,
        }), snapshot_id="5" * 32, revision=1, node_ref="n1"),
        "verb": verb, "value": key,
        "expected": Expectation.model_validate({"locator": Locator(identifier="edit"), "property": property_name, "equals": "a"}),
    })


@pytest.mark.parametrize(("verb", "key"), [("physical_press", "Backspace"), ("physical_press", "Delete"), ("physical_hotkey", "Ctrl+Z")])
def test_local_edit_key_contract(verb: str, key: str) -> None:
    assert request(verb, key).value == key
    with pytest.raises(ValidationError):
        request(verb, key, kind="browser")
    with pytest.raises(ValidationError):
        request(verb, key, property_name="text")


@pytest.mark.parametrize(("verb", "key"), [
    ("physical_press", "Enter"), ("physical_press", "Tab"), ("physical_press", "Escape"),
    ("physical_hotkey", "Alt+F4"), ("physical_hotkey", "Win+R"), ("physical_hotkey", "Ctrl+Enter"),
    ("physical_hotkey", "Ctrl+C"), ("physical_hotkey", "Ctrl+V"), ("physical_hotkey", "Ctrl+Shift+Z"),
])
def test_reject_other_key_commands(verb: str, key: str) -> None:
    with pytest.raises(ValidationError):
        request(verb, key)


@pytest.mark.parametrize("verb", ["physical_press", "physical_hotkey"])
def test_keys_are_not_replayable_plan_or_recipe(verb: Verb) -> None:
    loc = Locator(role="textbox", identifier="edit")
    with pytest.raises(ValidationError, match="Input pilot"):
        ActionStep(surface="edit", locator=loc, verb=verb, value=LiteralText(text="Backspace"),
                   expected=PlanExpectation(locator=loc, property="value", equals=LiteralText(text="a")))
    step = RecipeAction(surface="edit", locator=loc, verb=verb, value=Slot(name="key"),
                        expected=RecipeExpectation(locator=loc, property="value", equals=Slot(name="expected")))
    with pytest.raises(ValidationError, match="Input pilot"):
        Recipe(recipe_id="edit", version=1, slots=("key", "expected"), steps=(step,))


@pytest.mark.skipif(os.name != "nt", reason="Windows native input structure")
@pytest.mark.parametrize(("verb", "key", "events", "releases"), [
    ("physical_press", "Backspace", [(8, 0), (8, 2)], [(8, 2)]),
    ("physical_press", "Delete", [(46, 1), (46, 3)], [(46, 3)]),
    ("physical_hotkey", "Ctrl+Z", [(17, 0), (90, 0), (90, 2), (17, 2)], [(90, 2), (17, 2)]),
])
def test_guarded_key_batches(verb: str, key: str, events: list[tuple[int, int]], releases: list[tuple[int, int]],
                             monkeypatch: pytest.MonkeyPatch) -> None:
    target = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))
    seen: list[str] = []

    def focus(value: NativeUIATarget) -> None:
        assert value == target
        seen.append("focus")

    def send(batch: list[Any], cleanup: list[Any]) -> None:
        assert seen == ["focus", "idle"]
        assert [(entry.ki.wVk, entry.ki.dwFlags) for entry in batch] == events
        assert [(entry.ki.wVk, entry.ki.dwFlags) for entry in cleanup] == releases
        seen.append("send")

    monkeypatch.setattr(physical, "require_focus", focus)
    monkeypatch.setattr(physical, "require_idle_keys", lambda: seen.append("idle"))
    monkeypatch.setattr(physical, "_send_batch", send)
    physical.key_guarded(target, verb, key, time.monotonic() + 2)
    assert seen == ["focus", "idle", "send"]


@pytest.mark.skipif(os.name != "nt", reason="Windows native input structure")
def test_guarded_key_never_sends_after_focus_loss_or_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    target = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))

    def lost(_: NativeUIATarget) -> None:
        raise physical.NotDispatched("interaction_foreground_changed", "Focus changed")

    monkeypatch.setattr(physical, "_send_batch", lambda *args: pytest.fail("No input may be sent"))
    monkeypatch.setattr(physical, "require_focus", lost)
    with pytest.raises(physical.NotDispatched, match="Focus changed"):
        physical.key_guarded(target, "physical_hotkey", "Ctrl+Z", time.monotonic() + 2)
    monkeypatch.setattr(physical, "require_focus", lambda value: None)
    monkeypatch.setattr(physical, "require_idle_keys", lambda: None)
    with pytest.raises(TimeoutError):
        physical.key_guarded(target, "physical_press", "Backspace", time.monotonic() - 1)
    with pytest.raises(ValueError):
        physical.key_guarded(target, "physical_hotkey", "Alt+F4", time.monotonic() + 2)


@pytest.mark.skipif(os.name != "nt", reason="Windows native input structure")
def test_unicode_scalar_is_one_batch_and_invalid_text_never_dispatches(monkeypatch: pytest.MonkeyPatch) -> None:
    target = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))
    batches: list[list[int]] = []
    guards: list[str] = []
    monkeypatch.setattr(physical, "require_focus", lambda _: guards.append("focus"))
    monkeypatch.setattr(physical, "require_idle_keys", lambda: guards.append("idle"))

    def send(entries: list[Any], releases: list[Any]) -> None:
        assert len(entries) == 2 * len(releases)
        batches.append([int(entry.ki.wScan) for entry in entries])

    monkeypatch.setattr(physical, "_send_batch", send)
    physical.type_guarded(target, "A\U0001f600", time.monotonic() + 2)
    assert batches == [[65, 65], [0xD83D, 0xD83D, 0xDE00, 0xDE00]]
    assert guards == ["focus", "idle", "focus", "idle"]
    batches.clear()
    guards.clear()
    with pytest.raises(UnicodeEncodeError):
        physical.type_guarded(target, "A\ud800", time.monotonic() + 2)
    assert not batches and not guards


@pytest.mark.skipif(os.name != "nt", reason="Windows native input structure")
@pytest.mark.parametrize(("inserted", "cleanup", "calls", "error"), [
    (0, 0, [2], RuntimeError),
    (1, 1, [2, 1], RuntimeError),
    (1, 0, [2, 1], physical.ToolError),
])
def test_partial_input_never_replays_and_zero_insertion_does_not_release(
    monkeypatch: pytest.MonkeyPatch, inserted: int, cleanup: int, calls: list[int], error: type[Exception],
) -> None:
    from types import SimpleNamespace

    counts: list[int] = []

    def send(count: int, batch: Any, size: int) -> int:
        counts.append(count)
        return inserted if len(counts) == 1 else cleanup

    monkeypatch.setattr(physical, "_user32", lambda: SimpleNamespace(SendInput=send))
    up = physical._key(8, physical.KEYEVENTF_KEYUP)
    with pytest.raises(error):
        physical._send_batch([physical._key(8), up], [up])
    assert counts == calls

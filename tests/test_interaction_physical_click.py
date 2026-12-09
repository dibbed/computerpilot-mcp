"""Mocked physical click guards, not real foreground acceptance."""
from __future__ import annotations

import os
import sys
import time
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import Locator, SurfaceRef, TargetRef
from core.interaction.plan import ActionStep, LiteralText, PlanExpectation
from core.recovery_models import NativeUIATarget
from tools.desktop import interaction_physical as physical


def test_click_is_local_value_free_and_requires_stable_effect_locator() -> None:
    loc = Locator(role="text", identifier="status")
    ref = SurfaceRef(surface_id="1" * 32, owner="fixture", epoch="2" * 32, kind="desktop")
    target = TargetRef(target_id="3" * 32, surface=ref, snapshot_id="4" * 32, revision=1, node_ref="n1")
    req = ActionRequest.model_validate({"request_id": "5" * 32, "target": target, "verb": "physical_click",
                                       "expected": Expectation(locator=loc, property="text", equals="Applied")})
    assert req.value is None
    for changes in ({"value": "100,100"}, {"expected": Expectation(locator=Locator(name="Applied"), property="text", equals="Applied")},
                    {"target": target.model_copy(update={"surface": ref.model_copy(update={"kind": "browser"})})}):
        with pytest.raises(ValidationError):
            ActionRequest.model_validate({**req.model_dump(), **changes})
    with pytest.raises(ValidationError, match="Input pilot"):
        ActionStep(surface="app", locator=Locator(name="Apply"), verb=req.verb,
                   expected=PlanExpectation(locator=loc, property="text", equals=LiteralText(text="Applied")))


@pytest.mark.skipif(os.name != "nt", reason="Windows native input structure")
def test_pointer_click_rechecks_after_move_and_does_not_send_on_overlay(monkeypatch: pytest.MonkeyPatch) -> None:
    target = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))
    points = iter(((100, 110), (100, 110)))
    sent: list[int] = []
    moved: list[tuple[int, int]] = []
    monkeypatch.setattr(physical, "require_pointer_target", lambda _: next(points))
    monkeypatch.setattr(physical, "last_input_tick", lambda: 5)
    def move(x: int, y: int) -> int:
        moved.append((x, y))
        return 1

    monkeypatch.setattr(physical, "_user32", lambda: SimpleNamespace(SetCursorPos=move))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(GetCursorPos=lambda: (100, 110)))

    def send(batch: list[Any], release: list[Any]) -> None:
        assert len(release) == 1 and release[0].mi.dwFlags == 4
        sent.extend(entry.mi.dwFlags for entry in batch)

    monkeypatch.setattr(physical, "_send_batch", send)
    physical.click_guarded(target, (100, 110), 5, time.monotonic() + 2)
    assert sent == [2, 4] and moved == [(100, 110)]
    sent.clear()
    points = iter(((100, 110), (101, 110)))
    with pytest.raises(RuntimeError, match="changed"):
        physical.click_guarded(target, (100, 110), 5, time.monotonic() + 2)
    assert not sent


@pytest.mark.skipif(os.name != "nt", reason="Windows native input structure")
def test_pointer_click_blocks_before_moving_if_input_activity_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    target = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))
    monkeypatch.setattr(physical, "require_pointer_target", lambda _: (100, 110))
    monkeypatch.setattr(physical, "last_input_tick", lambda: 6)
    monkeypatch.setattr(physical, "_user32", lambda: pytest.fail("No cursor movement may occur"))
    with pytest.raises(RuntimeError, match="changed"):
        physical.click_guarded(target, (100, 110), 5, time.monotonic() + 2)

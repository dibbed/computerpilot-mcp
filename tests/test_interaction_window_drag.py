from __future__ import annotations

import asyncio
import ctypes
import os
import sys
import time
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.models import DesktopLaunch, DriverObservation, Locator, SurfaceRef, TargetRef, UINode
from core.recovery_models import NativeUIATarget
from tools.desktop import interaction_physical as physical


def test_virtual_pointer_conversion_and_outside_denial() -> None:
    assert physical.absolute_pointer((-1920, -100), (-1920, -100, 3840, 1200)) == (8, 27)
    assert physical.absolute_pointer((0, 0), (0, 0, 1, 1)) == (32768, 32768)
    for point in ((-1921, 0), (1920, 0), (0, 1100)):
        with pytest.raises(ValueError):
            physical.absolute_pointer(point, (-1920, -100, 3840, 1200))


@pytest.mark.skipif(os.name != "nt", reason="Native ctypes input structure")
def test_drag_does_not_send_when_destination_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    source = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))
    destination = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=22, element_runtime_id=(42, 22))
    points = ((100, 110), (200, 210))
    checks = iter((points, ((100, 110), (201, 210))))
    monkeypatch.setattr(physical, "require_drag_targets", lambda *args: next(checks))
    monkeypatch.setattr(physical, "last_input_tick", lambda: 5)
    monkeypatch.setattr(physical, "_virtual_bounds", lambda: (0, 0, 1000, 1000))
    monkeypatch.setattr(physical, "_user32", lambda: SimpleNamespace(SetCursorPos=lambda *args: 1))
    monkeypatch.setattr(physical, "_send_batch", lambda *args: pytest.fail("No input may be dispatched"))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(GetCursorPos=lambda: points[0]))
    with pytest.raises(RuntimeError, match="changed"):
        physical.drag_guarded(source, destination, points, 5, time.monotonic() + 2)


@pytest.mark.skipif(os.name != "nt", reason="Native ctypes input structure")
@pytest.mark.parametrize(("capture", "capture_root", "capture_thread", "capture_pid", "allowed"), [
    (0, 20, 5, 10, True),
    (21, 20, 5, 10, True),
    (22, 20, 5, 10, True),
    (20, 20, 5, 10, True),
    (99, 98, 5, 10, False),
    (99, 20, 6, 10, False),
    (99, 20, 5, 11, False),
    (99, -1, 5, 10, False),
])
def test_drag_settlement_only_waits_for_owned_root_capture(
    monkeypatch: pytest.MonkeyPatch, capture: int, capture_root: int,
    capture_thread: int, capture_pid: int, allowed: bool,
) -> None:
    from tools.desktop import interaction_adapter

    source = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))
    monkeypatch.setattr(physical, "require_default_desktop", lambda: None)
    monkeypatch.setattr(physical.psutil, "Process", lambda _: SimpleNamespace(create_time=lambda: 1.0))
    monkeypatch.setattr(physical, "foreground_identity", lambda: (20, 10))
    monkeypatch.setattr(interaction_adapter, "windows_session_id", lambda _: 1)
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        IsWindow=lambda handle: not (handle == capture and capture_root == -1),
        IsWindowEnabled=lambda _: True, IsWindowVisible=lambda _: True,
        GetAncestor=lambda handle, _: capture_root if handle == capture else 20,
    ))
    monkeypatch.setitem(sys.modules, "win32process", SimpleNamespace(
        GetWindowThreadProcessId=lambda handle: [capture_thread, capture_pid] if handle == capture else [5, 10],
    ))

    def thread_info(_: int, pointer: Any) -> int:
        info = ctypes.cast(pointer, ctypes.POINTER(physical._GUIThreadInfo)).contents
        info.active = 20
        info.capture = capture
        return 1

    monkeypatch.setattr(physical, "_user32", lambda: SimpleNamespace(GetGUIThreadInfo=thread_info))
    monkeypatch.setattr(physical, "_send_batch", lambda *args: pytest.fail("Settlement must never dispatch input"))
    # Before dispatch, even our source's capture is forbidden.
    if capture:
        with pytest.raises(ToolError, match="interaction state changed"):
            physical._require_foreground_target(source, keyboard=False)
    if not allowed:
        with pytest.raises(ToolError, match="interaction state changed"):
            physical.drag_capture_released(source)
    else:
        assert physical.drag_capture_released(source) is (capture == 0)


@pytest.mark.skipif(os.name != "nt", reason="Native ctypes input structure")
def test_drag_settlement_rechecks_both_endpoints_without_redispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    source = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=21, element_runtime_id=(42, 21))
    destination = NativeUIATarget(pid=10, process_created=1.0, window_handle=20, element_handle=22, element_runtime_id=(42, 22))
    calls: list[tuple[int | None, bool]] = []
    states = iter((True, False))

    def foreground(target: NativeUIATarget, *, keyboard: bool, settling_drag: bool = False) -> bool:
        assert not keyboard
        calls.append((target.element_handle, settling_drag))
        return next(states)

    monkeypatch.setattr(physical, "_require_foreground_target", foreground)
    monkeypatch.setattr(physical, "integrity", lambda _: 8192)
    monkeypatch.setattr(physical, "require_idle_keys", lambda: None)
    monkeypatch.setattr(physical, "_user32", lambda: SimpleNamespace(GetDpiForWindow=lambda _: 96))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        GetClientRect=lambda _: (0, 0, 20, 20),
        ClientToScreen=lambda handle, point: (point[0] + handle * 100, point[1]),
        WindowFromPoint=lambda _: 21,
    ))
    monkeypatch.setattr(physical, "_send_batch", lambda *args: pytest.fail("Settlement must not dispatch input"))
    # Capture becomes busy after the source check but before the destination
    # check. This must defer observation, not turn an already-completed effect
    # into uncertainty via a strict pre-dispatch check.
    with pytest.raises(RuntimeError, match="Owned drag capture is still active"):
        physical.require_drag_targets(source, destination, settling_drag=True)
    assert calls == [(21, True), (22, True)]


class Driver:
    async def open(self, request: object) -> object:
        return object()

    async def observe(self, binding: object, max_nodes: int) -> DriverObservation:
        return DriverObservation(nodes=(UINode(ref="root", role="window", identifier="__cp_owned_window__", provenance="uia"),))

    async def prepare(self, binding: object, node: UINode) -> object:
        return object()

    async def discard(self, prepared: object) -> None:
        pass

    async def close(self, binding: object) -> None:
        pass

    async def dispatch(self, *args: Any) -> None:
        pytest.fail("No native dispatch is authorized")

    async def bind_switch(self, binding: object, prepared: object, node: UINode, source: object) -> object:
        pytest.fail("Foreign source must be rejected before staging")

    def switch_source_matches(self, prepared: object, source: object) -> bool:
        return False


def test_window_switch_rejects_foreign_source_even_with_valid_opaque_id() -> None:
    async def exercise() -> None:
        engine = InteractionEngine({"desktop": Driver()})
        try:
            launch = DesktopLaunch(executable=r"C:\\Fixture\\fixture.exe", window_title="fixture")
            source = await engine.open("bob", launch)
            target = await engine.open("alice", launch)
            loc = Locator(role="window", identifier="__cp_owned_window__")
            snap = await engine.observe("alice", target)
            prepared = await engine.find("alice", target, snap.snapshot_id, loc)
            req = ActionRequest(request_id="1" * 32, target=prepared, verb="physical_switch", value=source.surface_id,
                                expected=Expectation(locator=loc, property="foreground", equals="true"))
            with pytest.raises(ToolError, match="distinct live owned source"):
                await engine.approve("alice", req)
        finally:
            await engine.shutdown()

    asyncio.run(exercise())


def test_window_switch_requires_exact_target_root_and_distinct_source() -> None:
    ref = SurfaceRef(surface_id="1" * 32, owner="fixture", epoch="2" * 32, kind="desktop")
    target = TargetRef(target_id="3" * 32, surface=ref, snapshot_id="4" * 32, revision=1, node_ref="root")
    raw = {"request_id": "5" * 32, "target": target, "verb": "physical_switch", "value": ref.surface_id,
           "expected": Expectation(locator=Locator(role="window", identifier="__cp_owned_window__"), property="foreground", equals="true")}
    with pytest.raises(ValidationError):
        ActionRequest.model_validate(raw)
    raw.update(value="6" * 32)
    assert ActionRequest.model_validate(raw).value == "6" * 32

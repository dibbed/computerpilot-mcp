"""Written for dedicated Windows foreground qualification, never default CI."""
from __future__ import annotations

import asyncio
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.models import DesktopLaunch, Locator, SurfaceRef
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY
from tools.desktop.interaction_adapter import DesktopBinding
from tools.desktop.interaction_window import require_switch_scope
from tools.desktop.native import foreground_identity

DEDICATED = pytest.mark.skipif(
    os.name != "nt" or os.getenv("CP_RUN_PHYSICAL_INTERACTION") != "1",
    reason="Requires separately authorized dedicated Windows foreground session",
)
ROOT = Locator(role="window", identifier="__cp_owned_window__")


def compile_fixture(tmp_path: Path, source: str) -> Path:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    executable = tmp_path / "fixture.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                    f"/out:{executable}", str(Path(__file__).parent / "fixtures" / source)],
                   check=True, capture_output=True, timeout=30)
    return executable


async def open_fixture(engine: InteractionEngine, executable: Path, output: Path) -> SurfaceRef:
    title = "CP dedicated foreground " + uuid.uuid4().hex
    return await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)),
                                                       window_title=title, timeout_sec=20))


def binding(engine: InteractionEngine, ref: SurfaceRef) -> DesktopBinding:
    result = engine._surfaces[ref.surface_id].binding
    assert isinstance(result, DesktopBinding) and result.owned is not None
    return result


async def switch_request(engine: InteractionEngine, source: SurfaceRef, target: SurfaceRef) -> ActionRequest:
    snapshot = await engine.observe("fixture", target)
    prepared = await engine.find("fixture", target, snapshot.snapshot_id, ROOT)
    return ActionRequest(request_id=uuid.uuid4().hex, target=prepared, verb="physical_switch", value=source.surface_id,
                         expected=Expectation(locator=ROOT, property="foreground", equals="true"), timeout_sec=15)


@DEDICATED
@pytest.mark.parametrize("repeat", range(1, 4), ids=("r1", "r2", "r3"))
@pytest.mark.parametrize("focus_interference", [False, True], ids=("switch", "focus-steal"))
def test_owned_window_switch_and_stale_foreground_denial(tmp_path: Path, focus_interference: bool, repeat: int) -> None:
    executable = compile_fixture(tmp_path, "interaction_winforms.cs")
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def exercise() -> None:
        async with native_engine(allow_physical_pilot=True) as engine:
            refs = [await open_fixture(engine, executable, tmp_path / f"effect-{repeat}-{i}.txt") for i in range(3)]
            current = foreground_identity()
            source = next((ref for ref in refs if (binding(engine, ref).window.handle, binding(engine, ref).window.pid) == current), None)
            if source is None:
                pytest.skip("No owned fixture in foreground")
            targets = [ref for ref in refs if ref != source]
            try:
                require_switch_scope(binding(engine, source).window, binding(engine, targets[0]).window)
            except ToolError as exc:
                pytest.skip("Dedicated host foreground scope unavailable: " + exc.code)
            request = await switch_request(engine, source, targets[0])
            await engine.approve("fixture", request)
            if focus_interference:
                other = await switch_request(engine, source, targets[1])
                await engine.approve("fixture", other)
                assert (await engine.act("fixture", other)).outcome == "verified"
                before = foreground_identity()
                result = await engine.act("fixture", request)
                assert result.outcome == "not_dispatched"
                assert foreground_identity() == before
            else:
                result = await engine.act("fixture", request)
                assert result.outcome == "verified", result
                target = binding(engine, targets[0]).window
                assert foreground_identity() == (target.handle, target.pid)
                assert await engine.act("fixture", request) == result
            assert not list(tmp_path.glob("effect-*.txt"))

    try:
        asyncio.run(exercise())
    finally:
        OPERATION_RECOVERY.configure(None, None)


@DEDICATED
@pytest.mark.parametrize("repeat", range(1, 4), ids=("r1", "r2", "r3"))
def test_owned_native_drag_exact_independent_effect(
    tmp_path: Path, repeat: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core.recovery_models import NativeUIATarget
    from tools.desktop.interaction_physical import pointer_coordinates, require_drag_targets

    executable = compile_fixture(tmp_path, "interaction_drag.cs")
    output = tmp_path / f"effect-{repeat}.txt"
    # Preserve the actual owned worker's bounded drag-stage log only for
    # this synthetic fixture. Do not change its command, inputs or authority.
    from tools.desktop import interaction_worker

    original_spawn = interaction_worker.spawn_owned_process
    worker_log = tmp_path / "drag-worker.log"

    def observed_spawn(command: list[str], **kwargs: Any) -> Any:
        with worker_log.open("ab") as log:
            return original_spawn(command, **{**kwargs, "stderr": log})

    monkeypatch.setattr(interaction_worker, "spawn_owned_process", observed_spawn)
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def exercise() -> None:
        async with native_engine(allow_physical_pilot=True) as engine:
            ref = await open_fixture(engine, executable, output)
            observation = await engine.observe("fixture", ref)
            source = next(node for node in observation.nodes if node.name == "Drag source" and node.identifier)
            destination = next(node for node in observation.nodes if node.name == "Drop destination" and node.identifier)
            status = next(node for node in observation.nodes if node.name == "Waiting" and node.identifier)
            target = await engine.find("fixture", ref, observation.snapshot_id, Locator(role=source.role, identifier=source.identifier))
            record = engine._surfaces[ref.surface_id]
            assert record.prepared is not None and isinstance(record.prepared[2], NativeUIATarget)
            from tools.desktop.interaction_adapter import DesktopInteractionDriver
            assert isinstance(record.driver, DesktopInteractionDriver)
            dest_identity = await record.driver.prepare(record.binding, destination)
            assert isinstance(dest_identity, NativeUIATarget)
            try:
                with pointer_coordinates():
                    require_drag_targets(record.prepared[2], dest_identity)
            except ToolError as exc:
                pytest.skip("Dedicated host pointer scope unavailable: " + exc.code)
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="physical_drag", value=destination.identifier,
                expected=Expectation(locator=Locator(role=status.role, identifier=status.identifier),
                                     property="name", equals="Drag verified"),
                timeout_sec=15,
            )
            assert not output.exists()
            await engine.approve("fixture", request)
            result = await engine.act("fixture", request)
            if result.outcome != "verified":
                print("Independent drag effect present:", output.is_file(), flush=True)
                if worker_log.is_file() and worker_log.stat().st_size <= 65536:
                    for line in worker_log.read_text(encoding="utf-8", errors="replace").splitlines():
                        if any(marker in line for marker in (
                            "Physical drag stopped:", "Native foreground predicate rejected:",
                            "Physical drag waiting for capture state to settle", "Native drag settlement:",
                        )):
                            print(line, flush=True)
            assert result.outcome == "verified", result
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["drag-verified"]
            assert await engine.act("fixture", request) == result
            assert output.read_text(encoding="utf-8-sig").splitlines() == ["drag-verified"]

    try:
        asyncio.run(exercise())
    finally:
        OPERATION_RECOVERY.configure(None, None)

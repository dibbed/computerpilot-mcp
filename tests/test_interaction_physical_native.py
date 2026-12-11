"""Opt-in real focused fixture; never steals focus or overwrites a clipboard."""
from __future__ import annotations

import asyncio
import os
import subprocess
import uuid
from pathlib import Path

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation, Verb
from core.interaction.models import DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY
from core.recovery_models import NativeUIATarget
from tools.desktop.interaction_physical import pointer_coordinates, require_edit_scope, require_pointer_target


@pytest.mark.skipif(
    os.name != "nt" or os.getenv("CP_RUN_PHYSICAL_INTERACTION") != "1",
    reason="Requires separately opted-in foreground owned fixture and empty clipboard for paste",
)
@pytest.mark.parametrize("repeat", range(1, 4), ids=("r1", "r2", "r3"))
@pytest.mark.parametrize(("verb", "value", "expected"), [
    ("physical_type", "fixture text فارسی‌ \U0001f600", "fixture text فارسی‌ \U0001f600"),
    ("physical_paste", "fixture text فارسی‌ \U0001f600", "fixture text فارسی‌ \U0001f600"),
    ("physical_press", "Backspace", ""),
    ("physical_hotkey", "Ctrl+Z", ""),
    ("physical_click", "", "clicked"),
], ids=("type", "paste", "backspace", "undo", "click"))
def test_real_owned_physical_edit(
    tmp_path: Path, verb: Verb, value: str, expected: str, repeat: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import win32clipboard

    if verb == "physical_paste":
        from typing import Any

        from tools.desktop import interaction_worker

        original_call = interaction_worker.call_worker

        def observed(call: interaction_worker.WorkerCall, **kwargs: Any) -> Any:
            try:
                return original_call(call, **kwargs)
            except ToolError as exc:
                if isinstance(call, interaction_worker.DispatchCall):
                    # Only the worker's existing sanitized code, never values.
                    print("Physical paste worker error code: " + exc.code, flush=True)
                raise

        monkeypatch.setattr(interaction_worker, "call_worker", observed)

    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures/interaction_winforms.cs"
    exe = tmp_path / "fixture.exe"
    effect = tmp_path / "effect.txt"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                    f"/out:{exe}", str(source)], check=True, capture_output=True, timeout=30)
    OPERATION_RECOVERY.configure(tmp_path/"recovery.jsonl",uuid.uuid4().hex)
    title=f"CP physical fixture {repeat} "+uuid.uuid4().hex

    async def run() -> None:
        async with native_engine(allow_physical_pilot=True) as engine:
            ref=await engine.open("fixture",DesktopLaunch(executable=str(exe),argv=(title,str(effect)),window_title=title))
            if verb == "physical_click":
                snap = await engine.observe("fixture", ref)
                status = next(n for n in snap.nodes if n.name == "Waiting" and n.identifier)
                loc = Locator(role=status.role, identifier=status.identifier)
                target = await engine.find("fixture", ref, snap.snapshot_id, Locator(name="Apply fixture", role="button"))
                prepared = engine._surfaces[ref.surface_id].prepared
                assert prepared is not None and isinstance(prepared[2], NativeUIATarget)
                try:
                    with pointer_coordinates():
                        require_pointer_target(prepared[2])
                except ToolError as exc:
                    pytest.skip("Owned button not safely foreground: " + exc.code)
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="physical_click",
                    expected=Expectation(locator=loc, property="name", equals="Applied: "), timeout_sec=15,
                )
                assert not effect.exists()
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == "verified", result
                assert effect.read_text(encoding="utf-8-sig") == ""
                timestamp = effect.stat().st_mtime_ns
                assert await engine.act("fixture", request) == result
                assert effect.stat().st_mtime_ns == timestamp
                return
            loc=Locator(role="textbox",name="Fixture input")
            snap=await engine.observe("fixture",ref)
            target=await engine.find("fixture",ref,snap.snapshot_id,loc)
            prepared=engine._surfaces[ref.surface_id].prepared
            assert prepared is not None and isinstance(prepared[2],NativeUIATarget)
            try:
                require_edit_scope(prepared[2])
            except ToolError as exc:
                pytest.skip("Owned fixture not safely foreground: "+exc.code)
            if verb == "physical_paste":
                try:
                    win32clipboard.OpenClipboard(prepared[2].window_handle)
                except OSError:
                    pytest.skip("Clipboard is not available")
                try:
                    if win32clipboard.EnumClipboardFormats(0):
                        pytest.skip("Existing clipboard content is not touched")
                finally:
                    win32clipboard.CloseClipboard()
            if verb in {"physical_press", "physical_hotkey"}:
                seed = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="physical_type", value="X",
                    expected=Expectation(locator=loc, property="value", equals="X"), timeout_sec=15,
                )
                await engine.approve("fixture", seed)
                assert (await engine.act("fixture", seed)).outcome == "verified"
                snap = await engine.observe("fixture", ref)
                target = await engine.find("fixture", ref, snap.snapshot_id, loc)
            request=ActionRequest(
                request_id=uuid.uuid4().hex,target=target,verb=verb,value=value,
                expected=Expectation(locator=loc,property="value",equals=expected),timeout_sec=15,
            )
            await engine.approve("fixture",request)
            result=await engine.act("fixture",request)
            assert result.outcome=="verified",result
            assert await engine.act("fixture",request)==result
            snap=await engine.observe("fixture",ref)
            target=await engine.find("fixture",ref,snap.snapshot_id,Locator(name="Apply fixture",role="button"))
            request=ActionRequest(
                request_id=uuid.uuid4().hex,target=target,verb="click",
                expected=Expectation(locator=Locator(name="Applied: "+expected),property="name",equals="Applied: "+expected),
                timeout_sec=10,
            )
            await engine.approve("fixture",request)
            assert (await engine.act("fixture",request)).outcome=="verified"
            assert effect.read_text(encoding="utf-8-sig")==expected

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None,None)

"""Native owned-window scoped visual effect with an independent file oracle."""
from __future__ import annotations

import asyncio
import os
import subprocess
import uuid
from pathlib import Path

import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.interaction.vision import PixelBox, WindowsOCR
from core.recovery import OPERATION_RECOVERY
from tools.desktop.interaction_adapter import DesktopBinding
from tools.desktop.interaction_window import OWNED_WINDOW_ID, set_window_state


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires native Windows OCR")
@pytest.mark.parametrize("minimized", [False, True])
def test_owned_desktop_visual_effect(tmp_path: Path, minimized: bool) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures/interaction_visual_root.cs"
    exe = tmp_path / "fixture.exe"
    effect = tmp_path / "effect.txt"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                    f"/out:{exe}", str(source)], check=True, capture_output=True, timeout=30)
    OPERATION_RECOVERY.configure(tmp_path/"recovery.jsonl", uuid.uuid4().hex)
    title = "CP visual root " + uuid.uuid4().hex

    async def run() -> None:
        async with native_engine(allow_visual_pilot=True) as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(exe), argv=(title,str(effect)),
                                                               window_title=title,timeout_sec=20))
            snapshot = await engine.observe("fixture", ref)
            with pytest.raises(ToolError, match="No target"):
                await engine.find("fixture", ref, snapshot.snapshot_id, Locator(name="APPLY FIXTURE"))
            target = await engine.find("fixture", ref, snapshot.snapshot_id, Locator(role="window", identifier=OWNED_WINDOW_ID))
            ticket, candidate = await engine.stage_visual(
                "fixture", target, PixelBox(x=0,y=0,width=600,height=180), "APPLY FIXTURE", WindowsOCR(), timeout_sec=15,
            )
            assert candidate.confidence is None
            request = ActionRequest(
                request_id=uuid.uuid4().hex,target=target,verb="visual_click",value=ticket,timeout_sec=25,
                expected=Expectation(locator=Locator(role="text",identifier="FixtureResult"),property="text",equals="Applied"),
            )
            await engine.approve("fixture",request)
            if minimized:
                binding = engine._surfaces[ref.surface_id].binding
                assert isinstance(binding,DesktopBinding)
                set_window_state(binding.window,"minimized")
                await asyncio.sleep(.2)
            result=await engine.act("fixture",request)
            assert result.outcome == ("not_dispatched" if minimized else "verified"),result
            assert await engine.act("fixture",request) == result
            if minimized:
                assert not effect.exists()
            else:
                assert effect.read_text(encoding="utf-8-sig").splitlines() == ["hit"]
            assert await engine.close("fixture",ref)

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None,None)

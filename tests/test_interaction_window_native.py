"""Verify window state on a disposable owned WinForms application."""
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
from core.recovery import OPERATION_RECOVERY
from tools.desktop.interaction_adapter import DesktopBinding
from tools.desktop.interaction_window import OWNED_WINDOW_ID, window_state


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires native Windows")
def test_owned_window_minimize_restore(tmp_path: Path) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures/interaction_winforms.cs"
    exe = tmp_path / "fixture.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                    f"/out:{exe}", str(source)], check=True, capture_output=True, timeout=30)
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    title = "CP window " + uuid.uuid4().hex

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(exe), argv=(title, str(tmp_path/"effect.txt")),
                                                               window_title=title, timeout_sec=20))
            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, DesktopBinding)
            assert window_state(binding.window) == "normal"
            loc = Locator(role="window", identifier=OWNED_WINDOW_ID)
            for verb, desired in (("minimize", "minimized"), ("restore", "normal")):
                snap = await engine.observe("fixture", ref)
                assert snap.truncated == (verb == "restore")
                if snap.truncated:
                    with pytest.raises(ToolError, match="truncated"):
                        await engine.find("fixture", ref, snap.snapshot_id, Locator(role="button"))
                    with pytest.raises(ToolError, match="truncated"):
                        await engine.find("fixture", ref, snap.snapshot_id, Locator(role="window"))
                target = await engine.find("fixture", ref, snap.snapshot_id, loc)
                request = ActionRequest.model_validate({
                    "request_id": uuid.uuid4().hex, "target": target, "verb": verb,
                    "expected": Expectation(locator=loc, property="window_state", equals=desired), "timeout_sec": 12,
                })
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == "verified", result
                assert window_state(binding.window) == desired
                assert await engine.act("fixture", request) == result
            assert await engine.close("fixture", ref)
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

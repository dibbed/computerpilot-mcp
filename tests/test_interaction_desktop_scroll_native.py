"""Owned WPF focus/scroll oracle. Never send global mouse or keyboard input."""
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
from tools.desktop.native import foreground_identity


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Windows UIA")
@pytest.mark.parametrize("mode", ["scroll", "foreground-focus", "background-focus"])
def test_real_owned_wpf_view_actions(tmp_path: Path, mode: str) -> None:
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    executable = tmp_path / "scroll.exe"
    source = Path(__file__).parent / "fixtures/interaction_wpf_scroll.cs"
    subprocess.run(
        [str(framework / "csc.exe"), "/nologo", "/target:winexe", f"/r:{framework / 'System.Xaml.dll'}",
         *[f"/r:{framework / 'WPF' / dll}" for dll in ("WindowsBase.dll", "PresentationCore.dll", "PresentationFramework.dll")],
         f"/out:{executable}", str(source)], check=True, capture_output=True, timeout=30,
    )
    title = "CP scroll fixture " + uuid.uuid4().hex
    output = tmp_path / "effects.txt"
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)),
                                                              window_title=title, timeout_sec=20))
            if mode == "scroll":
                scroll = Locator(role="listitem", identifier="row-29")
                snap = await engine.observe("fixture", ref)
                item = next(n for n in snap.nodes if scroll.matches(n))
                assert not snap.truncated and not item.visible
                target = await engine.find("fixture", ref, snap.snapshot_id, scroll)
                bad = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="select", value=item.name,
                    expected=Expectation(locator=scroll, property="selected", equals="true"),
                )
                with pytest.raises(ToolError, match=r"scroll|not prepared"):
                    await engine.approve("fixture", bad)
                request = ActionRequest(
                    request_id=uuid.uuid4().hex, target=target, verb="scroll",
                    expected=Expectation(locator=scroll, property="in_viewport", equals="true"), timeout_sec=10,
                )
                await engine.approve("fixture", request)
                result = await engine.act("fixture", request)
                assert result.outcome == "verified", result
                assert await engine.act("fixture", request) == result
                snap = await engine.observe("fixture", ref)
                assert next(n for n in snap.nodes if scroll.matches(n)).visible
                assert output.read_text(encoding="utf-8-sig").splitlines().count("scroll:forward") >= 1

                return

            binding = engine._surfaces[ref.surface_id].binding
            assert isinstance(binding, DesktopBinding)
            snap = await engine.observe("fixture", ref)
            focus = Locator(role="button", identifier="second-focus")
            target = await engine.find("fixture", ref, snap.snapshot_id, focus)
            foreground = foreground_identity() == (binding.window.handle, binding.window.pid)
            if mode == "foreground-focus" and not foreground:
                pytest.skip("Owned fixture is not the foreground window; no focus stealing permitted")
            if mode == "background-focus" and foreground:
                pytest.skip("Owned fixture is already foreground; background rejection needs a different foreground")
            request = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="focus",
                expected=Expectation(locator=focus, property="focused", equals="true"), timeout_sec=10,
            )
            await engine.approve("fixture", request)
            result = await engine.act("fixture", request)
            if mode == "foreground-focus":
                assert result.outcome == "verified", result
                assert output.read_text(encoding="utf-8-sig").splitlines().count("focus:second") == 1
            else:
                assert result.outcome == "not_dispatched" and result.evidence == "interaction_foreground_changed", result
                assert not output.exists() or "focus:second" not in output.read_text(encoding="utf-8-sig")
            assert await engine.act("fixture", request) == result

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

"""Dedicated hosted VM only: independent clipboard lease oracle, no SendInput."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest

from core.interaction.models import DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.recovery_models import NativeUIATarget
from tools.desktop.interaction_physical import empty_clipboard_lease, require_edit_scope


@pytest.mark.skipif(
    os.name != "nt" or os.getenv("CP_RUN_PHYSICAL_INTERACTION") != "1"
    or os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted",
    reason="Explicit disposable hosted Windows clipboard lease probe only",
)
def test_owned_empty_clipboard_lease_cross_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import win32clipboard as clip

    from scripts.interaction_hosted_foreground import require_hosted_runner, require_medium_session
    from tools.desktop.interaction_adapter import windows_session_id

    require_hosted_runner()
    require_medium_session(windows_session_id(os.getpid()))
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures/interaction_winforms.cs"
    executable = tmp_path / "fixture.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                    f"/out:{executable}", str(source)], check=True, capture_output=True, timeout=30)
    events: list[dict[str, Any]] = []
    sequence = clip.GetClipboardSequenceNumber

    def observe(name: str) -> None:
        original = getattr(clip, name)

        def wrapped(*args: Any, **kwargs: Any) -> Any:
            try:
                result = original(*args, **kwargs)
            except Exception as exc:
                events.append({"operation": name, "error_type": type(exc).__name__})
                raise
            events.append({"operation": name, "sequence": sequence()})
            return result
        monkeypatch.setattr(clip, name, wrapped)

    async def exercise() -> None:
        title = "CP clipboard lease " + uuid.uuid4().hex
        async with native_engine(allow_physical_pilot=True) as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(executable),
                                    argv=(title, str(tmp_path / "unused.txt")), window_title=title))
            snapshot = await engine.observe("fixture", ref)
            await engine.find("fixture", ref, snapshot.snapshot_id, Locator(role="textbox", name="Fixture input"))
            prepared = engine._surfaces[ref.surface_id].prepared
            assert prepared is not None and isinstance(prepared[2], NativeUIATarget)
            target = prepared[2]
            require_edit_scope(target)
            assert target.window_handle is not None
            # Only inspect format existence; never read existing clipboard data.
            for operation in ("OpenClipboard", "EnumClipboardFormats", "EmptyClipboard", "SetClipboardText", "CloseClipboard"):
                observe(operation)
            try:
                with empty_clipboard_lease(target.window_handle, "CP synthetic lease probe") as verify:
                    verify()
                    events.append({"operation": "verified_live_lease", "sequence": sequence()})
                clip.OpenClipboard(target.window_handle)
                try:
                    assert clip.EnumClipboardFormats(0) == 0
                finally:
                    clip.CloseClipboard()
                events.append({"operation": "cleanup_verified"})
            finally:
                print(json.dumps(events), flush=True)

    asyncio.run(exercise())

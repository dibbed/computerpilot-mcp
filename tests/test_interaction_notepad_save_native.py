"""Actual classic Notepad edits and saves a disposable file under native ownership."""
from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from pathlib import Path

import pytest

from core.interaction.actions import ActionRequest, Expectation
from core.interaction.models import DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real classic Notepad")
def test_owned_classic_notepad_save_exact_bytes(tmp_path: Path) -> None:
    exe = Path(os.environ["WINDIR"]) / "System32/notepad.exe"
    file = tmp_path / ("cp-fixture-" + uuid.uuid4().hex + ".txt")
    original, edited = b"fixture original", b"fixture edited"
    file.write_bytes(original)
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)

    async def run() -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", DesktopLaunch(executable=str(exe), argv=(str(file),), window_title=file.name+" - Notepad"))
            loc = Locator(role="textbox", identifier="15")
            snap = await engine.observe("fixture", ref)
            target = await engine.find("fixture", ref, snap.snapshot_id, loc)
            fill = ActionRequest(
                request_id=uuid.uuid4().hex, target=target, verb="fill", value=edited.decode(),
                expected=Expectation(locator=loc, property="value", equals=edited.decode()), timeout_sec=10,
            )
            await engine.approve("fixture", fill)
            result = await engine.act("fixture", fill)
            assert result.outcome == "verified", result
            assert file.read_bytes() == original
            for digest in ("0"*64, hashlib.sha256(edited).hexdigest()):
                snap = await engine.observe("fixture", ref)
                target = await engine.find("fixture", ref, snap.snapshot_id, loc)
                save = ActionRequest(request_id=uuid.uuid4().hex, target=target, verb="save", value=digest,
                                     expected=Expectation(locator=loc, property="file_sha256", equals=digest), timeout_sec=15)
                await engine.approve("fixture", save)
                result = await engine.act("fixture", save)
                assert result.outcome == ("not_dispatched" if digest == "0"*64 else "verified"), result
                assert file.read_bytes() == (original if digest == "0"*64 else edited)
                assert await engine.act("fixture", save) == result
            assert await engine.close("fixture", ref)
            assert file.read_bytes() == edited

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)

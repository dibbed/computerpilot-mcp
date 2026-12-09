"""Real opt-in native observation and mutation on independent owned fixtures."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import psutil
import pytest

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation
from core.interaction.engine import InteractionEngine
from core.interaction.models import BrowserOpen, DesktopAttach, Locator, SurfaceRef
from core.interaction.native import native_engine
from core.recovery import OPERATION_RECOVERY
from tools.browser.interaction_adapter import BrowserInteractionDriver
from tools.browser.manager import MANAGER

PAGE = b"""<!doctype html><title>Interaction fixture</title><h1>Fixture heading</h1>
<label for="name">Name</label><input id="name" value="private-edit-fixture">
<label for="password">Password</label><input id="password" type="password" value="private-password-fixture">
<textarea aria-label="Draft">private-draft-fixture</textarea>
<div role="group">Safe group <div contenteditable="true" role="textbox" aria-label="Editor">private-nested-fixture</div></div>
<label>Wrapped label <textarea>private-wrapped-fixture</textarea></label>
<button onclick="fetch('/apply',{method:'POST',body:document.getElementById('name').value}).then(()=>{
 document.querySelector('[data-testid=result]').textContent='Applied: '+document.getElementById('name').value;})">Apply</button>
<p data-testid="transfer">Cross app fixture seed</p><p data-testid="result"></p>"""


class Handler(BaseHTTPRequestHandler):
    events: ClassVar[list[bytes]] = []

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if self.path != "/apply" or not 0 <= length <= 1000:
            self.send_error(400)
            return
        self.events.append(self.rfile.read(length))
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, format: str, *args: Any) -> None:
        pass


async def verified_action(
    engine: InteractionEngine, ref: SurfaceRef, locator: Locator, verb: str, expected: Expectation, value: str | None = None
) -> None:
    snapshot = await engine.observe("fixture", ref)
    target = await engine.find("fixture", ref, snapshot.snapshot_id, locator)
    request = ActionRequest.model_validate(
        {"request_id": uuid.uuid4().hex, "target": target, "verb": verb, "value": value, "expected": expected}
    )
    await engine.approve("fixture", request)
    result = await engine.act("fixture", request)
    assert result.outcome == "verified", result
    assert await engine.act("fixture", request) == result
    assert OPERATION_RECOVERY.interaction_status("fixture", request.request_id)["state"] == "succeeded"


@pytest.mark.skipif(os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Chromium runtime")
def test_real_browser_observation_and_scope(tmp_path: Path) -> None:
    async def run(url: str) -> None:
        async with native_engine() as engine:
            ref = await engine.open("fixture", BrowserOpen(url=url))
            snapshot = await engine.observe("fixture", ref)
            assert not snapshot.truncated
            target = await engine.find("fixture", ref, snapshot.snapshot_id, Locator(role="button", name="Apply"))
            assert target.surface == ref
            serialized = snapshot.model_dump_json()
            assert "private-edit-fixture" not in serialized
            assert "private-password-fixture" not in serialized
            assert "private-draft-fixture" not in serialized
            assert "private-nested-fixture" not in serialized
            assert "private-wrapped-fixture" not in serialized
            await verified_action(
                engine,
                ref,
                Locator(role="textbox", name="Name"),
                "fill",
                Expectation(locator=Locator(label="Name"), property="value", equals="native-browser"),
                "native-browser",
            )
            await verified_action(
                engine,
                ref,
                Locator(role="button", name="Apply"),
                "click",
                Expectation(locator=Locator(identifier="result"), property="text", equals="Applied: native-browser"),
            )
            assert Handler.events == [b"native-browser"]
            assert await engine.close("fixture", ref)
            assert (await MANAGER.stats())["active_sessions"] == 0
            driver = BrowserInteractionDriver()
            binding = await driver.open(BrowserOpen(url=url))
            try:
                with pytest.raises(ToolError, match="reserved"):
                    await MANAGER.close(binding.session_id)
                with pytest.raises(ToolError, match="reserved"):
                    await MANAGER.open(binding.session_id, url, browser_name="chromium", headless=True, timeout_ms=1000, wait_until="load")
            finally:
                await driver.close(binding)

    Handler.events.clear()
    OPERATION_RECOVERY.configure(tmp_path / "operation-recovery.jsonl", uuid.uuid4().hex)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        asyncio.run(run(f"http://127.0.0.1:{server.server_port}/"))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        OPERATION_RECOVERY.configure(None, None)
    assert "native-browser" not in (tmp_path / "operation-recovery.jsonl").read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires interactive Windows")
def test_real_desktop_observation_and_identity(tmp_path: Path) -> None:
    from tools.desktop.interaction_adapter import windows_session_id
    from tools.desktop.uia import UI_AUTOMATION, WindowLocator

    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures" / "interaction_winforms.cs"
    executable = tmp_path / "fixture.exe"
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:winexe",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            f"/out:{executable}",
            str(source),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    title = "CP interaction " + uuid.uuid4().hex
    process = subprocess.Popen([str(executable), title, str(tmp_path / "effect.txt")])
    OPERATION_RECOVERY.configure(tmp_path / "operation-recovery.jsonl", uuid.uuid4().hex)
    try:
        for _ in range(40):
            windows = UI_AUTOMATION.list_windows(WindowLocator(pid=process.pid, title=title), limit=1)
            if windows["count"] == 1:
                break
            time.sleep(0.25)
        else:
            pytest.fail("Owned window could not be located")
        request = DesktopAttach(
            pid=process.pid,
            process_created=psutil.Process(process.pid).create_time(),
            handle=windows["items"][0]["handle"],
            session_id=windows_session_id(process.pid),
        )

        async def run() -> None:
            async with native_engine() as engine:
                with pytest.raises(ToolError, match="identity"):
                    await engine.open("fixture", request.model_copy(update={"process_created": request.process_created - 1}))
                ref = await engine.open("fixture", request)
                snapshot = await engine.observe("fixture", ref)
                assert not snapshot.truncated
                target = await engine.find("fixture", ref, snapshot.snapshot_id, Locator(role="button", name="Apply fixture"))
                assert target.surface == ref
                await verified_action(
                    engine,
                    ref,
                    Locator(role="textbox", name="Fixture input"),
                    "fill",
                    Expectation(locator=Locator(name="Fixture input"), property="value", equals="native-desktop"),
                    "native-desktop",
                )
                await verified_action(
                    engine,
                    ref,
                    Locator(role="button", name="Apply fixture"),
                    "click",
                    Expectation(locator=Locator(name="Applied: native-desktop"), property="name", equals="Applied: native-desktop"),
                )
                assert (tmp_path / "effect.txt").read_text(encoding="utf-8-sig") == "native-desktop"
                await verified_action(
                    engine,
                    ref,
                    Locator(role="textbox", name="Fixture input"),
                    "clear",
                    Expectation(locator=Locator(name="Fixture input"), property="value", equals=""),
                )
                await verified_action(
                    engine,
                    ref,
                    Locator(role="button", name="Apply fixture"),
                    "click",
                    Expectation(locator=Locator(name="Applied: "), property="name", equals="Applied: "),
                )
                assert (tmp_path / "effect.txt").read_text(encoding="utf-8-sig") == ""
                assert await engine.close("fixture", ref)
                assert process.poll() is None, "Closing an attached surface must not terminate the app"

        asyncio.run(run())
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        OPERATION_RECOVERY.configure(None, None)
    assert "native-desktop" not in (tmp_path / "operation-recovery.jsonl").read_text(encoding="utf-8")


def test_native_import_does_not_load_mcp() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """import asyncio, sys
from core.interaction.native import native_engine
async def run():
    async with native_engine():
        assert not any(name == 'mcp' or name.startswith('mcp.') for name in sys.modules)
asyncio.run(run())
""",
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Windows and Chromium")
def test_real_cross_app_plan_owned_launch(tmp_path: Path) -> None:
    from core.interaction.models import DesktopLaunch
    from core.interaction.plan import ActionStep, LiteralText, OutputText, PlanExpectation, PlanSpec, ReadStep, run_plan
    from tools.desktop.uia import UI_AUTOMATION, WindowLocator

    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures" / "interaction_winforms.cs"
    executable = tmp_path / "fixture.exe"
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:winexe",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            f"/out:{executable}",
            str(source),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    title = "CP cross app " + uuid.uuid4().hex
    output = tmp_path / "effect.txt"
    Handler.events.clear()
    OPERATION_RECOVERY.configure(tmp_path / "operation-recovery.jsonl", uuid.uuid4().hex)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    async def run() -> None:
        async with native_engine() as engine:
            browser = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            desktop = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)), window_title=title))
            windows = UI_AUTOMATION.list_windows(WindowLocator(title=title), limit=2)
            assert windows["total_count"] == 1
            owned = psutil.Process(windows["items"][0]["pid"])
            seed = "Cross app fixture seed"
            transferred = "Applied: " + seed
            spec = PlanSpec(
                steps=(
                    ReadStep(surface="browser", locator=Locator(identifier="transfer"), output="browser_text"),
                    ActionStep(
                        surface="desktop",
                        locator=Locator(name="Fixture input"),
                        verb="fill",
                        value=OutputText(output="browser_text"),
                        expected=PlanExpectation(
                            locator=Locator(name="Fixture input"), property="value", equals=OutputText(output="browser_text")
                        ),
                    ),
                    ActionStep(
                        surface="desktop",
                        locator=Locator(name="Apply fixture"),
                        verb="click",
                        expected=PlanExpectation(locator=Locator(name=transferred), property="name", equals=LiteralText(text=transferred)),
                    ),
                    ReadStep(surface="desktop", locator=Locator(role="text", name=transferred), output="desktop_text"),
                    ActionStep(
                        surface="browser",
                        locator=Locator(role="textbox", name="Name"),
                        verb="fill",
                        value=OutputText(output="desktop_text"),
                        expected=PlanExpectation(locator=Locator(label="Name"), property="value", equals=OutputText(output="desktop_text")),
                    ),
                    ActionStep(
                        surface="browser",
                        locator=Locator(role="button", name="Apply"),
                        verb="click",
                        expected=PlanExpectation(
                            locator=Locator(identifier="result"), property="text", equals=LiteralText(text="Applied: " + transferred)
                        ),
                    ),
                )
            )
            allowed = {browser, desktop}

            async def approve(request: ActionRequest) -> bool:
                return request.target.surface in allowed and request.verb in {"fill", "click"}

            result = await run_plan(engine, "fixture", spec, {"browser": browser, "desktop": desktop}, approve=approve)
            assert result.outcome == "verified", result
            assert result.completed_steps == 6 and len(result.receipts) == 4
            assert output.read_text(encoding="utf-8-sig") == seed
            assert Handler.events == [transferred.encode()]
            assert await engine.close("fixture", desktop)
            assert not owned.is_running()
            assert await engine.close("fixture", browser)

    try:
        asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        OPERATION_RECOVERY.configure(None, None)
    journal = (tmp_path / "operation-recovery.jsonl").read_text(encoding="utf-8")
    assert "Cross app fixture seed" not in journal

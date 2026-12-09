"""Independent cross-app artifact and checkpointed read restoration."""
from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from test_interaction_native import Handler

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator
from core.interaction.native import native_engine
from core.interaction.plan import ActionStep, LiteralText, OutputText, PlanExpectation, PlanSpec, ReadStep
from core.interaction.task import create_plan_task, plan_task_status, run_plan_task
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore
from tools.browser.interaction_adapter import BrowserBinding


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires real Windows and Chromium")
def test_cross_app_task_checkpointed_read_and_resume(tmp_path: Path) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures" / "interaction_winforms.cs"
    executable = tmp_path / "fixture.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                    f"/out:{executable}", str(source)], check=True, capture_output=True, timeout=30)
    title = "CP task cross app " + uuid.uuid4().hex
    output = tmp_path / "effect.txt"
    Handler.events.clear()
    OPERATION_RECOVERY.configure(tmp_path / "recovery.jsonl", uuid.uuid4().hex)
    store = WorkflowStore(tmp_path / "workflow.sqlite3")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    seed = "Cross app fixture seed"
    transferred = "Applied: " + seed
    approvals: list[str] = []
    task_id = uuid.uuid4().hex

    async def run() -> None:
        async with native_engine() as engine:
            browser = await engine.open("fixture", BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            desktop = await engine.open("fixture", DesktopLaunch(executable=str(executable), argv=(title, str(output)),
                                                                  window_title=title, timeout_sec=20))
            refs = {"browser": browser, "desktop": desktop}
            spec = PlanSpec(steps=(
                ReadStep(surface="browser", locator=Locator(identifier="transfer"), output="browser_text"),
                ActionStep(
                    surface="desktop", locator=Locator(name="Fixture input"), verb="fill",
                    value=OutputText(output="browser_text"), timeout_sec=10,
                    expected=PlanExpectation(
                        locator=Locator(name="Fixture input"), property="value", equals=OutputText(output="browser_text"),
                    ),
                ),
                ActionStep(
                    surface="desktop", locator=Locator(name="Apply fixture"), verb="click", timeout_sec=10,
                    expected=PlanExpectation(locator=Locator(name=transferred), property="name", equals=LiteralText(text=transferred)),
                ),
                ReadStep(surface="desktop", locator=Locator(role="text", name=transferred), output="desktop_text"),
                ActionStep(
                    surface="browser", locator=Locator(role="textbox", name="Name"), verb="fill", value=OutputText(output="desktop_text"),
                    expected=PlanExpectation(locator=Locator(label="Name"), property="value", equals=OutputText(output="desktop_text")),
                ),
                ActionStep(
                    surface="browser", locator=Locator(role="button", name="Apply"), verb="click",
                    expected=PlanExpectation(
                        locator=Locator(identifier="result"), property="text", equals=LiteralText(text="Applied: "+transferred),
                    ),
                ),
            ), deadline_sec=150)

            async def approve(request: ActionRequest) -> bool:
                approvals.append(request.verb)
                return request.target.surface in refs.values() and request.verb in {"fill", "click"}

            wid = create_plan_task(store, "fixture", task_id, spec, refs)["workflow_id"]
            first = await run_plan_task(store, engine, "fixture", task_id, wid, spec, refs, approve=approve, pause_after=1)
            assert first["state"] == "paused", first
            assert not approvals and not output.exists() and not Handler.events
            binding = engine._surfaces[browser.surface_id].binding
            assert isinstance(binding, BrowserBinding)
            await binding.page.evaluate("() => document.querySelector('[data-testid=transfer]').textContent='changed source'")
            reopened = WorkflowStore(store.path)
            with pytest.raises(ToolError, match="output changed"):
                await run_plan_task(reopened, engine, "fixture", task_id, wid, spec, refs, approve=approve)
            assert plan_task_status(reopened, "fixture", wid)["state"] == "paused"
            assert not approvals and not output.exists()
            await binding.page.evaluate("(v) => document.querySelector('[data-testid=transfer]').textContent=v", seed)
            second = await run_plan_task(reopened, engine, "fixture", task_id, wid, spec, refs, approve=approve, pause_after=3)
            assert second["state"] == "paused", second
            assert approvals == ["fill", "click"]
            assert output.read_text(encoding="utf-8-sig") == seed
            assert not Handler.events
            final = await run_plan_task(reopened, engine, "fixture", task_id, wid, spec, refs, approve=approve)
            assert final["state"] == "completed", final
            assert approvals == ["fill", "click", "fill", "click"]
            assert Handler.events == [transferred.encode()]
            assert not reopened.active_admissions(wid)
            ops = reopened.list_operations(wid)["items"]
            assert len(ops) == 6 and all(op["state"] == "succeeded" for op in ops)
            for op in ops:
                exact = reopened.get_operation(op["operation_id"])
                assert seed not in repr(exact)
                if op["step_index"] in {0, 3}:
                    assert len(exact["result"]["output_digest"]) == 64
            assert seed not in repr(reopened.execution_definition(wid))
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None, None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert seed.encode() not in (tmp_path / "recovery.jsonl").read_bytes()
    for db_file in tmp_path.glob("workflow.sqlite3*"):
        assert seed.encode() not in db_file.read_bytes()

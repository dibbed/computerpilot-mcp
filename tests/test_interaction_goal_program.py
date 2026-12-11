"""Host-composed goals can select, but never expand, authorized actions."""
from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import cast

import pytest
from test_interaction_native import Handler

from core.errors import ToolError
from core.interaction.actions import ActionRequest
from core.interaction.goal import GoalSpec
from core.interaction.goal_program import GoalOperation, GoalProgram, HostProgramPlanner, OperationChoice, compile_program, run_program
from core.interaction.models import BrowserOpen, DesktopLaunch, Locator, SurfaceKind, SurfaceRef
from core.interaction.native import native_engine
from core.interaction.plan import ActionStep, LiteralText, OutputText, PlanExpectation, ReadStep
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore


def catalog() -> GoalProgram:
    draft = Locator(role="textbox", name="Fixture input")
    browser_draft = Locator(role="textbox", name="Name")
    seed = "Cross app fixture seed"
    transferred = "Applied: " + seed
    return GoalProgram(operations=(
        GoalOperation(operation="read-source", step=ReadStep(surface="browser", locator=Locator(identifier="transfer"), output="source")),
        GoalOperation(operation="fill-editor", requires=("read-source",), step=ActionStep(
            surface="desktop", locator=draft, verb="fill", value=OutputText(output="source"),
            expected=PlanExpectation(locator=draft, property="value", equals=OutputText(output="source")), timeout_sec=10,
        )),
        GoalOperation(operation="save-editor", requires=("fill-editor",), step=ActionStep(
            surface="desktop", locator=Locator(name="Apply fixture"), verb="click",
            expected=PlanExpectation(locator=Locator(name=transferred), property="name", equals=LiteralText(text=transferred)),
            timeout_sec=10,
        )),
        GoalOperation(operation="read-editor", requires=("save-editor",), step=ReadStep(
            surface="desktop", locator=Locator(role="text", name=transferred), output="edited",
        )),
        GoalOperation(operation="fill-browser", requires=("read-editor",), step=ActionStep(
            surface="browser", locator=browser_draft, verb="fill", value=OutputText(output="edited"),
            expected=PlanExpectation(locator=Locator(label="Name"), property="value", equals=OutputText(output="edited")),
        )),
        GoalOperation(operation="apply-browser", requires=("fill-browser",), step=ActionStep(
            surface="browser", locator=Locator(role="button", name="Apply"), verb="click",
            expected=PlanExpectation(
                locator=Locator(identifier="result"), property="text", equals=LiteralText(text="Applied: "+transferred),
            ),
        )),
    ))


GOAL = GoalSpec(
    goal="do read-source then fill-editor then save-editor then read-editor then fill-browser then apply-browser", deadline_sec=150,
)


@pytest.mark.parametrize("response", [
    b'{"operations":["read-source"]}',
    b'{"operations":["fill-editor","read-source"]}',
    b'{"operations":["read-source","read-source"]}',
    b'{"operations":["unknown"]}',
    b'{"operations":["read-source"],"shell":"bad"}',
    b'x'*8193,
])
def test_bad_proposal_rejected(response: bytes) -> None:
    class Provider:
        async def propose(self, goal: str, choices: tuple[OperationChoice, ...]) -> bytes:
            assert "Cross app fixture seed" not in repr(choices)
            assert "Fixture input" not in repr(choices)
            return response

    refs = {kind:SurfaceRef(surface_id=uuid.uuid4().hex,epoch="e"*32,owner="fixture",kind=cast(SurfaceKind,kind))
            for kind in ("browser","desktop")}
    with pytest.raises(ToolError):
        asyncio.run(compile_program(GOAL,Provider(),catalog(),"fixture",refs))


@pytest.mark.skipif(os.name != "nt" or os.getenv("CP_RUN_NATIVE_INTERACTION") != "1", reason="Requires native Chromium and WinForms")
def test_real_host_composed_durable_cross_app(tmp_path: Path) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).parent / "fixtures/interaction_winforms.cs"
    exe = tmp_path / "fixture.exe"
    effect = tmp_path / "effect.txt"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
                    f"/out:{exe}", str(source)], check=True, capture_output=True, timeout=30)
    OPERATION_RECOVERY.configure(tmp_path/"recovery.jsonl",uuid.uuid4().hex)
    store = WorkflowStore(tmp_path/"workflows.sqlite3")
    Handler.events.clear()
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    title = "CP composed goal "+uuid.uuid4().hex

    async def run() -> None:
        async with native_engine() as engine:
            desktop = await engine.open("fixture",DesktopLaunch(executable=str(exe),argv=(title,str(effect)),window_title=title))
            browser = await engine.open("fixture",BrowserOpen(url=f"http://127.0.0.1:{server.server_port}/"))
            refs = {"desktop":desktop,"browser":browser}
            approvals = []
            async def approve(request: ActionRequest) -> bool:
                approvals.append(request.request_id)
                return request.target.surface in refs.values() and request.verb in {"fill","click"}

            program=catalog()
            planner=HostProgramPlanner()
            first=await compile_program(GOAL,planner,program,"fixture",refs)
            second=await compile_program(GOAL,planner,program,"fixture",refs)
            assert first == second
            task_id=uuid.uuid4().hex
            result=await run_program(store,engine,"fixture",task_id,GOAL,planner,program,refs,approve=approve)
            assert result["state"]=="completed",result
            assert len(approvals)==4
            assert effect.read_text(encoding="utf-8-sig")=="Cross app fixture seed"
            assert Handler.events==[b"Applied: Cross app fixture seed"]
            replay=await run_program(store,engine,"fixture",task_id,GOAL,planner,program,refs,approve=approve)
            assert replay["workflow_id"]==result["workflow_id"] and replay["state"]=="completed"
            assert len(approvals)==4 and Handler.events==[b"Applied: Cross app fixture seed"]

    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None,None)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

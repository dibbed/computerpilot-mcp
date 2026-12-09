"""Independent process-restart and after-effect crash development trials."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import psutil
import pytest
from interaction_fixture_http import browser_fixture_server
from test_interaction_desktop_patterns_native import run_crash_post

from core.workflow_store import WorkflowStore

ROOT = Path(__file__).resolve().parents[1]
CHILD = r"""
import asyncio, json, sys, uuid
from pathlib import Path
from core.interaction.actions import ActionRequest
from core.interaction.models import BrowserOpen,DesktopLaunch,Locator
from core.interaction.native import native_engine
from core.interaction.plan import ActionStep,LiteralText,PlanExpectation,PlanSpec
from core.interaction.task import create_rebindable_plan_task,run_rebindable_plan_task
from core.recovery import OPERATION_RECOVERY
from core.workflow_store import WorkflowStore
from tools.desktop.interaction_adapter import DesktopBinding
from tools.browser.manager import MANAGER

root,endpoint,exe,task_id,wid=sys.argv[1:]
root=Path(root)
store=WorkflowStore(root/"workflow.sqlite3")
OPERATION_RECOVERY.configure(root/"recovery.jsonl",uuid.uuid4().hex)
plan=PlanSpec(steps=(
 ActionStep(surface="browser",locator=Locator(role="button",identifier="apply"),verb="click",
  expected=PlanExpectation(locator=Locator(identifier="result"),property="text",equals=LiteralText(text="1"))),
 ActionStep(surface="desktop",locator=Locator(role="button",identifier="apply"),verb="click",timeout_sec=10,
  expected=PlanExpectation(locator=Locator(identifier="result"),property="text",equals=LiteralText(text="1"))),
),deadline_sec=110)
approved=[]
async def approve(req:ActionRequest)->bool:
    approved.append(req.target.surface.kind)
    return True
async def run():
    async with native_engine() as engine:
        refs={
            "browser":await engine.open("fixture",BrowserOpen(url=endpoint)),
            "desktop":await engine.open("fixture",DesktopLaunch(executable=exe,argv=("CP reconnect",str(root/"effects.txt")),
                                                window_title="CP reconnect",timeout_sec=20)),
        }
        binding=engine._surfaces[refs["desktop"].surface_id].binding
        assert isinstance(binding,DesktopBinding) and binding.owned is not None
        versions={"browser":"fixture-v1","desktop":"fixture-v1"}
        actual=wid
        if wid=="new":
            actual=(await create_rebindable_plan_task(store,engine,"fixture",task_id,plan,refs,versions,consent=True))["workflow_id"]
        state=await run_rebindable_plan_task(store,engine,"fixture",task_id,actual,plan,refs,versions,
                    consent=True,approve=approve,pause_after=1 if wid=="new" else None)
        first=store.list_operations(actual)["items"][0]
        exact=store.get_operation(first["operation_id"])
        receipt=exact["postcondition"]["expected"]
        result={"state":state["state"],"workflow_id":actual,"approvals":approved,
                "epochs":[ref.epoch for ref in refs.values()],"receipt":receipt}
        for ref in refs.values():
            assert await engine.close("fixture",ref)
        assert binding.owned.poll() is not None
        assert (await MANAGER.stats())["active_sessions"]==0
        print(json.dumps(result),flush=True)
try:
    asyncio.run(run())
finally:
    OPERATION_RECOVERY.configure(None,None)
"""


def _reconnect(root: Path) -> dict[str, Any]:
    framework = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319"
    exe = root/"rebind.exe"
    source = Path(__file__).parent/"fixtures/interaction_wpf_rebind.cs"
    subprocess.run(
        [str(framework/"csc.exe"),"/nologo","/target:winexe",f"/r:{framework/'System.Xaml.dll'}",
         *[f"/r:{framework/'WPF'/dll}" for dll in ("WindowsBase.dll","PresentationCore.dll","PresentationFramework.dll")],
         f"/out:{exe}",str(source)],check=True,capture_output=True,timeout=30,
    )
    events:list[int]=[]
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            data=(f'<p data-testid="result">{len(events)}</p>'
                '<button data-testid="apply" onclick="fetch(\'/effect\',{method:\'POST\'}).then(r=>r.text())'
                '.then(n=>document.querySelector(\'p\').textContent=n)">Apply</button>').encode()
            self.send_response(200)
            self.send_header("Content-Type","text/html")
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def do_POST(self) -> None:
            events.append(len(events)+1)
            data=str(len(events)).encode()
            self.send_response(200)
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def log_message(self,format: str,*args: object) -> None:
            pass
    server=browser_fixture_server(Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    task=uuid.uuid4().hex
    effects=root/"effects.txt"
    def child(wid: str) -> dict[str,Any]:
        result=subprocess.run(
            [sys.executable,"-c",CHILD,str(root),f"http://127.0.0.1:{server.server_port}/",str(exe),task,wid],
            cwd=ROOT,capture_output=True,text=True,timeout=45,
        )
        assert result.returncode==0,(result.stdout,result.stderr)
        return dict(json.loads(result.stdout.strip().splitlines()[-1]))
    try:
        first=child("new")
        assert first["state"]=="paused" and first["approvals"]==["browser"]
        assert events==[1] and not effects.exists()
        wid=first["workflow_id"]
        second=child(wid)
        assert second["state"]=="completed" and second["approvals"]==["desktop"]
        assert first["epochs"]!=second["epochs"]
        assert second["workflow_id"]==wid and second["receipt"]==first["receipt"]
        assert events==[1] and effects.read_text(encoding="utf-8-sig").splitlines()==["1"]
        replay=child(wid)
        assert replay["state"]=="completed" and not replay["approvals"]
        assert replay["receipt"]==first["receipt"] and replay["workflow_id"]==wid
        assert events==[1] and effects.read_text(encoding="utf-8-sig").splitlines()==["1"]
        store=WorkflowStore(root/"workflow.sqlite3")
        assert not store.active_admissions(wid)
        return {"artifact_sha256":hashlib.sha256(effects.read_bytes()).hexdigest(),"events":events,
                "workflow_id":wid,"receipt_digest":first["receipt"]["digest"],"fixture_sha256":hashlib.sha256(exe.read_bytes()).hexdigest()}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


@pytest.mark.skipif(os.name!="nt" or os.getenv("CP_RUN_NATIVE_INTERACTION")!="1",reason="Requires real Windows and Chromium")
@pytest.mark.parametrize("repeat",range(1,4))
@pytest.mark.parametrize("case",["cross_app-reconnect","security-crash-post"])
def test_independent_recovery_trial(case: str,repeat: int,tmp_path: Path,monkeypatch: pytest.MonkeyPatch) -> None:
    evidence:dict[str,Any]={"case":case,"repeat":repeat,"seed":f"fixture-{case}-{repeat}","verdict":"failed","cleanup":False,
        "backend_requested":os.getenv("CP_TEST_NATIVE_BACKEND","default")}
    started=time.monotonic()
    stop=threading.Event()
    sampled:list[int]=[]
    parent=psutil.Process()
    cpu_start=sum(parent.cpu_times()[:2])
    def sample() -> None:
        while not stop.is_set():
            rss=0
            for proc in [parent,*parent.children(recursive=True)]:
                try:
                    rss+=proc.memory_info().rss
                except psutil.Error:
                    pass
            sampled.append(rss)
            stop.wait(.1)
    sampler=threading.Thread(target=sample,daemon=True)
    sampler.start()
    try:
        if case=="cross_app-reconnect":
            evidence.update(_reconnect(tmp_path))
        else:
            evidence.update(run_crash_post(tmp_path,monkeypatch))
        evidence["cleanup"]=True
        assert time.monotonic()-started<=(120 if case=="cross_app-reconnect" else 60)
        evidence["verdict"]="passed"
    finally:
        stop.set()
        sampler.join(timeout=5)
        evidence.update(wall_seconds=time.monotonic()-started,parent_cpu_seconds=sum(parent.cpu_times()[:2])-cpu_start,
                        sampled_peak_tree_rss=max(sampled,default=0),rss_samples=len(sampled))
        evidence["cleanup"]=bool(evidence["cleanup"] and not sampler.is_alive())
        assert not sampler.is_alive()
        (tmp_path/"trial.json").write_text(json.dumps(evidence,indent=2),encoding="utf-8")

"""Independent Windows development trials with real scoped application oracles."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import psutil
import pytest
from test_interaction_desktop_patterns_native import _compile_fixture

from core.errors import ToolError
from core.interaction.actions import ActionRequest, Expectation, ExpectationProperty, Verb
from core.interaction.engine import InteractionEngine
from core.interaction.models import DesktopLaunch, Locator, SurfaceRef
from core.interaction.native import native_engine
from core.interaction.vision import PixelBox, WindowsOCR
from core.recovery import OPERATION_RECOVERY
from scripts.interaction_acceptance import start_trial
from tools.desktop import interaction_worker
from tools.desktop.interaction_adapter import DesktopBinding
from tools.desktop.interaction_window import OWNED_WINDOW_ID

CASES = (
    "desktop-launch", "desktop-attach", "desktop-read", "desktop-set", "desktop-invoke",
    "desktop-select", "desktop-toggle", "desktop-expand", "desktop-scroll", "desktop-notepad", "desktop-visual", "desktop-modal",
)


def fixture(case: str, root: Path) -> tuple[Path, Path, str, tuple[str,...]]:
    title = "CP acceptance "+uuid.uuid4().hex
    output = root/"effect.txt"
    if case == "desktop-notepad":
        output = root/"fixture.txt"
        output.write_bytes(b"fixture original")
        return Path(os.environ["WINDIR"])/"System32/notepad.exe",output,output.name+" - Notepad",(str(output),)
    if case in {"desktop-select","desktop-toggle","desktop-expand"}:
        return _compile_fixture(root),output,title,(title,str(output))
    framework=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319"
    exe=root/"fixture.exe"
    if case == "desktop-scroll":
        source=Path(__file__).parent/"fixtures/interaction_wpf_scroll.cs"
        refs=[f"/r:{framework/'System.Xaml.dll'}",*[f"/r:{framework/'WPF'/dll}"
            for dll in ("WindowsBase.dll","PresentationCore.dll","PresentationFramework.dll")]]
    else:
        name = {"desktop-visual":"interaction_visual_root.cs","desktop-modal":"interaction_modal.cs"}.get(case,"interaction_winforms.cs")
        source=Path(__file__).parent/"fixtures"/name
        refs=["/r:System.Windows.Forms.dll","/r:System.Drawing.dll"]
    subprocess.run([str(framework/"csc.exe"),"/nologo","/target:winexe",*refs,f"/out:{exe}",str(source)],
                   check=True,capture_output=True,timeout=30)
    return exe,output,title,(title,str(output))


class Trial:
    def __init__(self, engine: InteractionEngine, ref: SurfaceRef, evidence: dict[str,Any]) -> None:
        self.engine,self.ref,self.evidence=engine,ref,evidence

    async def action(self, verb: Verb, locator: Locator, prop: ExpectationProperty, expected: str,
                     value: str|None=None, *, expectation: Locator|None=None) -> None:
        snap=await self.engine.observe("fixture",self.ref)
        assert not snap.truncated
        self.evidence["snapshot_bytes"]+=len(snap.model_dump_json().encode())
        target=await self.engine.find("fixture",self.ref,snap.snapshot_id,locator)
        request=ActionRequest(
            request_id=uuid.uuid4().hex,target=target,verb=verb,value=value,timeout_sec=15,
            expected=Expectation(locator=expectation or locator,property=prop,equals=expected),
        )
        await self.execute(request)

    async def execute(self, request: ActionRequest) -> None:
        await self.engine.approve("fixture",request)
        worker_error: str | None = None
        original_call = interaction_worker.call_worker

        def observe_worker(call: Any, **kwargs: Any) -> Any:
            nonlocal worker_error
            try:
                return original_call(call, **kwargs)
            except ToolError as exc:
                code = exc.code
                worker_error = code if len(code) <= 100 and code.isascii() and code.replace("_", "").isalnum() else "unclassified"
                raise

        with patch.object(interaction_worker, "call_worker", observe_worker):
            receipt=await self.engine.act("fixture",request)
        self.evidence["receipts"].append({"verb": request.verb, "outcome":receipt.outcome,
                                          "evidence":receipt.evidence,"latency_ms":receipt.elapsed_ms,
                                          "worker_error":worker_error,"retry_allowed":receipt.retry_allowed})
        assert receipt.outcome=="verified",receipt
        assert await self.engine.act("fixture",request)==receipt


async def run_case(case: str, trial: Trial, binding: DesktopBinding, output: Path, seed: str) -> None:
    engine,ref=trial.engine,trial.ref
    input_loc=Locator(role="textbox",name="Fixture input")
    apply=Locator(role="button",name="Apply fixture")
    if case=="desktop-launch":
        assert binding.owned is not None and binding.owned.pid==binding.window.pid
        assert psutil.Process(binding.window.pid).create_time()==binding.window.process_created
        assert binding.window.handle>0 and binding.window.session_id>0
        trial.evidence["owned_window"] = {"pid": binding.window.pid, "created": binding.window.process_created,
                                          "handle": binding.window.handle, "session": binding.window.session_id}
    elif case=="desktop-attach":
        attached=await engine.open("fixture",binding.window)
        observed=await engine.observe("fixture",attached)
        assert any(n.name=="Apply fixture" for n in observed.nodes)
        assert await engine.close("fixture",attached)
        assert binding.owned is not None and binding.owned.poll() is None
        trial.evidence["attached_control"] = "Apply fixture"
    elif case=="desktop-read":
        observed=await engine.observe("fixture",ref)
        node=await engine.read_observed("fixture",ref,observed.snapshot_id,Locator(role="text",name="Waiting"))
        assert node.text=="Waiting"
        trial.evidence["observed_text"] = node.text
        trial.evidence["snapshot_bytes"]+=len(observed.model_dump_json().encode())
    elif case in {"desktop-set","desktop-invoke"}:
        expected=seed if case=="desktop-set" else ""
        if expected:
            await trial.action("fill",input_loc,"value",expected,expected)
        await trial.action("click",apply,"name","Applied: "+expected,expectation=Locator(name="Applied: "+expected))
        assert output.read_text(encoding="utf-8-sig")==expected
    elif case=="desktop-toggle":
        await trial.action("toggle",Locator(role="checkbox",identifier="fixture-check"),"checked","true","true")
        assert output.read_text(encoding="utf-8-sig").splitlines()==["toggle:True"]
    elif case=="desktop-select":
        await trial.action("select",Locator(role="listitem",identifier="fixture-second"),"selected","true","Second fixture")
        assert output.read_text(encoding="utf-8-sig").splitlines()==["select:Second fixture"]
    elif case=="desktop-expand":
        await trial.action("expand",Locator(role="treeitem",identifier="fixture-parent"),"expanded","true")
        assert output.read_text(encoding="utf-8-sig").splitlines()==["expand:Fixture parent"]
    elif case=="desktop-scroll":
        loc=Locator(role="listitem",identifier="row-29")
        before=await engine.observe("fixture",ref)
        assert not next(n for n in before.nodes if loc.matches(n)).visible
        await trial.action("scroll",loc,"in_viewport","true")
        after=await engine.observe("fixture",ref)
        assert next(n for n in after.nodes if loc.matches(n)).visible
        assert "scroll:forward" in output.read_text(encoding="utf-8-sig").splitlines()
    elif case=="desktop-notepad":
        loc=Locator(role="textbox",identifier="15")
        await trial.action("fill",loc,"value",seed,seed)
        assert output.read_bytes()==b"fixture original"
        digest=hashlib.sha256(seed.encode()).hexdigest()
        try:
            await trial.action("save",loc,"file_sha256",digest,digest)
            assert output.read_bytes()==seed.encode()
        finally:
            # Independent file oracle even on a failed or uncertain receipt.
            # The only file here is the newly created synthetic fixture.
            raw = output.read_bytes() if output.is_file() else None
            trial.evidence["save_file_oracle"] = {
                "exists": raw is not None, "original_matches": raw == b"fixture original",
                "expected_matches": raw == seed.encode(), "size": len(raw) if raw is not None else None,
                "sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None,
            }
    elif case=="desktop-modal":
        import win32gui

        title=win32gui.GetWindowText(binding.window.handle)
        with pytest.raises(ToolError):
            await engine.open_owned_modal("other",ref,title+" modal")
        with pytest.raises(ToolError):
            await engine.open_owned_modal("fixture",ref,title+" modal")
        await trial.action("click",Locator(role="button",name="Open fixture modal"),"name","Opened",
                           expectation=Locator(role="text",name="Opened"))
        modal=await engine.open_owned_modal("fixture",ref,title+" modal")
        modal_binding=engine._surfaces[modal.surface_id].binding
        assert isinstance(modal_binding,DesktopBinding) and modal_binding.owned is None
        assert modal_binding.window.modal_parent_handle==binding.window.handle
        assert modal_binding.window.pid==binding.window.pid
        modal_trial=Trial(engine,modal,trial.evidence)
        await modal_trial.action("click",Locator(role="button",name="Confirm fixture"),"name","Confirmed",
                                 expectation=Locator(role="text",name="Confirmed"))
        assert output.read_text(encoding="utf-8-sig").splitlines()==["confirmed"]
        assert await engine.close("fixture",modal)
        assert binding.owned is not None and binding.owned.poll() is None
    elif case=="desktop-visual":
        snap=await engine.observe("fixture",ref)
        assert not any(n.name=="APPLY FIXTURE" for n in snap.nodes)
        target=await engine.find("fixture",ref,snap.snapshot_id,Locator(role="window",identifier=OWNED_WINDOW_ID))
        ticket,candidate=await engine.stage_visual(
            "fixture",target,PixelBox(x=0,y=0,width=600,height=180),"APPLY FIXTURE",WindowsOCR(),timeout_sec=15,
        )
        assert candidate.label=="APPLY FIXTURE"
        request=ActionRequest(
            request_id=uuid.uuid4().hex,target=target,verb="visual_click",value=ticket,timeout_sec=25,
            expected=Expectation(locator=Locator(role="text",identifier="FixtureResult"),property="text",equals="Applied"),
        )
        await trial.execute(request)
        assert output.read_text(encoding="utf-8-sig").splitlines()==["hit"]
    else:
        raise AssertionError(case)
    if output.exists():
        trial.evidence["artifact_sha256"]=hashlib.sha256(output.read_bytes()).hexdigest()


@pytest.mark.skipif(os.name!="nt" or os.getenv("CP_RUN_NATIVE_INTERACTION")!="1",reason="Requires real Windows fixtures")
@pytest.mark.parametrize("repeat",range(1,4))
@pytest.mark.parametrize("case",CASES)
def test_independent_desktop_trial(case: str,repeat: int,tmp_path: Path) -> None:
    evidence = start_trial(tmp_path, case, repeat)
    exe,output,title,argv=fixture(case,tmp_path)
    seed=evidence["seed"]
    evidence.update(fixture_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(), snapshot_bytes=0, receipts=[])
    OPERATION_RECOVERY.configure(tmp_path/"recovery.jsonl",uuid.uuid4().hex)
    started=time.monotonic()
    process=psutil.Process()
    cpu_start=sum(process.cpu_times()[:2])
    stop=threading.Event()
    sampled:list[int]=[]
    def sample() -> None:
        while not stop.is_set():
            rss=0
            for proc in [process,*process.children(recursive=True)]:
                try:
                    rss+=proc.memory_info().rss
                except psutil.Error:
                    pass
            sampled.append(rss)
            stop.wait(.1)
    sampler=threading.Thread(target=sample,daemon=True)
    sampler.start()
    async def run() -> None:
        async with native_engine(allow_visual_pilot=case=="desktop-visual") as engine:
            ref=await engine.open("fixture",DesktopLaunch(executable=str(exe),argv=argv,window_title=title,timeout_sec=20))
            binding=engine._surfaces[ref.surface_id].binding
            assert isinstance(binding,DesktopBinding) and binding.owned is not None
            await run_case(case,Trial(engine,ref,evidence),binding,output,seed)
            assert await engine.close("fixture",ref)
            assert binding.owned.poll() is not None
            evidence["cleanup"]=True
        assert time.monotonic()-started<=60
        evidence["verdict"]="passed"
    try:
        asyncio.run(run())
    finally:
        OPERATION_RECOVERY.configure(None,None)
        stop.set()
        sampler.join(timeout=5)
        evidence.update(wall_seconds=time.monotonic()-started,parent_cpu_seconds=sum(process.cpu_times()[:2])-cpu_start,
                        sampled_peak_tree_rss=max(sampled,default=0),rss_samples=len(sampled))
        evidence["cleanup"]=bool(evidence["cleanup"] and not sampler.is_alive())
        assert not sampler.is_alive()
        (tmp_path/"trial.json").write_text(json.dumps(evidence,indent=2),encoding="utf-8")

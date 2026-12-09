from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

from core.interaction.models import Locator
from core.interaction.vision import PixelBox, WindowsOCR
from tools.browser.interaction_adapter import BrowserBinding
from tools.browser.interaction_transfer import download_path

if TYPE_CHECKING:
    from test_interaction_acceptance_trials import Trial

CASES = (
    "browser-navigate", "browser-drag", "browser-iframe", "browser-shadow",
    "browser-popup", "browser-tab", "browser-dialog", "browser-upload", "browser-download", "browser-canvas",
)

PAGES = {
    "browser-navigate": b'<title>Parent</title><a data-testid="next" href="/next">Next</a>',
    "browser-drag": b"""<button data-testid="source" draggable="true"
ondragstart="event.dataTransfer.setData('text/plain','fixture')">Drag</button>
<div role="group" data-testid="drop" style="margin-left:240px;width:200px;height:80px;background:#ddd"
ondragover="event.preventDefault()" ondrop="event.preventDefault();
fetch('/drop',{method:'POST',body:event.dataTransfer.getData('text/plain')})
.then(()=>document.querySelector('p').textContent='Dropped')">Drop here</div>
<p data-testid="result">Waiting</p>""",
    "browser-iframe": b'<iframe data-testid="frame" src="/frame"></iframe>',
    "browser-shadow": b"""<div id="host"></div><script>
const root=document.querySelector('#host').attachShadow({mode:'open'});
root.innerHTML='<button data-testid="apply">Apply</button><p data-testid="result">Waiting</p>';
root.querySelector('button').onclick=()=>fetch('/shadow',{method:'POST'}).then(()=>root.querySelector('p').textContent='1');
</script>""",
    "browser-popup": b"""<title>Parent</title><button data-testid="open"
onclick="window.open('/child');document.querySelector('p').textContent='Opened'">Open child</button>
<p data-testid="result">Waiting</p>""",
    "browser-dialog": b"""<button data-testid="ask" onclick="const accepted=confirm('Fixture only?');
fetch('/confirm',{method:'POST',body:String(accepted)}).then(()=>document.querySelector('p').textContent=String(accepted))">
Review</button><p data-testid="result">Waiting</p>""",
    "browser-upload": b"""<label>File<input type="file" data-testid="file" onchange="
fetch('/upload',{method:'POST',body:this.files[0]}).then(()=>document.querySelector('p').textContent='Uploaded')"></label>
<p data-testid="result">Waiting</p>""",
    "browser-download": b'<a href="/download" download data-testid="download">Download</a>',
    "browser-canvas": b"""<!doctype html><style>body{margin:0}canvas{display:block}</style>
<canvas data-testid="canvas" width="600" height="180"></canvas><p data-testid="result">Waiting</p>
<script>const el=document.querySelector('canvas'),ctx=el.getContext('2d');
ctx.fillStyle='white';ctx.fillRect(0,0,600,180);ctx.font='36px Arial';ctx.fillStyle='black';ctx.fillText('APPLY FIXTURE',30,85);
el.addEventListener('click',e=>{if(e.offsetX>=25&&e.offsetX<=315&&e.offsetY>=45&&e.offsetY<=95)
fetch('/canvas',{method:'POST',body:'hit'}).then(()=>document.querySelector('p').textContent='Applied');});</script>""",
}
PAGES["browser-tab"] = PAGES["browser-popup"]
NEXT = b'<title>Destination fixture</title><h1 data-testid="destination">Destination fixture</h1>'
CHILD = b'<title>Child fixture</title><h1 data-testid="child">Child fixture</h1>'
FRAME = b'<label>Draft<input data-testid="draft" oninput="fetch(\'/frame-effect\',{method:\'POST\',body:this.value})"></label>'


def response(case: str, path: str, seed: str) -> tuple[bytes, str, str | None]:
    if path == "/download" and case == "browser-download":
        return seed.encode(), "application/octet-stream", 'attachment; filename="fixture.bin"'
    return {"/next": NEXT, "/child": CHILD, "/frame": FRAME}.get(path, PAGES[case]), "text/html", None


async def run_advanced(case: str, t: Trial, url: str, visits: list[str], directory: Path) -> None:
    binding = t.engine._surfaces[t.ref.surface_id].binding
    assert isinstance(binding, BrowserBinding)
    if case == "browser-navigate":
        await t.act("click", Locator(role="link", identifier="next"), "url", url+"next",
                    expected_locator=Locator(identifier="destination"))
        assert binding.page.url == url+"next" and await binding.page.title() == "Destination fixture"
        assert visits.count("/next") == 1
        await t.oracle([])
    elif case in {"browser-popup", "browser-tab"}:
        await t.act("click", Locator(identifier="open"), "text", "Opened")
        for _ in range(100):
            tabs = await t.engine.list_tabs(t.owner, t.ref)
            if len(tabs) == 2:
                break
            await asyncio.sleep(.05)
        else:
            raise AssertionError("Owned popup missing")
        parent = next(tab.page_id for tab in tabs if tab.active)
        child = next(tab.page_id for tab in tabs if not tab.active)
        await t.engine.activate_tab(t.owner, t.ref, child)
        snap = await t.observe()
        assert (await t.engine.read_observed(t.owner, t.ref, snap.snapshot_id, Locator(identifier="child"))).name == "Child fixture"
        live = t.engine._surfaces[t.ref.surface_id].binding
        assert isinstance(live, BrowserBinding) and await live.page.title() == "Child fixture"
        assert visits.count("/child") == 1
        if case == "browser-tab":
            await t.engine.activate_tab(t.owner, t.ref, parent)
            snap = await t.observe()
            assert any(n.identifier == "open" for n in snap.nodes)
            assert next(tab.page_id for tab in await t.engine.list_tabs(t.owner, t.ref) if tab.active) == parent
        await t.oracle([])
    elif case == "browser-drag":
        await t.act("drag", Locator(role="button", identifier="source"), "text", "Dropped", "drop")
        await t.oracle([("/drop", "fixture")])
    elif case == "browser-iframe":
        loc = Locator(identifier="draft", frame="frame")
        await t.act("fill", loc, "value", t.seed, t.seed)
        await t.oracle([("/frame-effect", t.seed)])
    elif case == "browser-shadow":
        await t.act("click", Locator(identifier="apply"), "text", "1")
        await t.oracle([("/shadow", "")])
    elif case == "browser-dialog":
        await t.act("confirm_accept", Locator(identifier="ask"), "text", "true", "Fixture only?")
        await t.oracle([("/confirm", "true")])
    elif case == "browser-upload":
        ticket = await t.engine.stage_upload(t.owner, t.ref, "fixture.bin", t.seed.encode())
        await t.act("upload", Locator(identifier="file"), "text", "Uploaded", ticket)
        await t.oracle([("/upload", t.seed)])
    elif case == "browser-canvas":
        snap = await t.observe()
        assert not any(n.name == "APPLY FIXTURE" for n in snap.nodes)
        target = await t.engine.find(t.owner,t.ref,snap.snapshot_id,Locator(identifier="canvas"))
        ticket, candidate = await t.engine.stage_visual(
            t.owner,target,PixelBox(x=0,y=0,width=600,height=180),"APPLY FIXTURE",WindowsOCR(),
        )
        assert candidate.label == "APPLY FIXTURE"
        import uuid

        from core.interaction.actions import ActionRequest, Expectation

        req = ActionRequest(
            request_id=uuid.uuid4().hex,target=target,verb="visual_click",value=ticket,
            expected=Expectation(locator=Locator(identifier="result"),property="text",equals="Applied"),
        )
        await t.engine.approve(t.owner,req)
        receipt = await t.engine.act(t.owner,req)
        assert receipt.outcome == "verified",receipt
        assert await t.engine.act(t.owner,req) == receipt
        t.receipts.append(receipt)
        await t.oracle([("/canvas","hit")])
    elif case == "browser-download":
        digest = hashlib.sha256(t.seed.encode()).hexdigest()
        loc = Locator(role="link", identifier="download")
        req = await t.request("download", loc, "file_sha256", digest, digest)
        path = download_path(t.owner, req.request_id)
        try:
            await t.engine.approve(t.owner, req)
            result = await t.engine.act(t.owner, req)
            assert result.outcome == "verified", result
            assert await t.engine.act(t.owner, req) == result
            t.receipts.append(result)
            assert path.read_bytes() == t.seed.encode()
            assert visits.count("/download") == 1
            (directory/"artifact-sha256.txt").write_text(hashlib.sha256(path.read_bytes()).hexdigest(), encoding="utf-8")
            await t.oracle([])
        finally:
            path.unlink(missing_ok=True)
        assert not path.exists()
    else:
        raise AssertionError(case)

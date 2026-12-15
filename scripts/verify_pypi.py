"""Install the exact candidate wheel in a fresh venv and exercise its stdio CLI."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from scripts.release_version import python_version

CLIENT = """
import asyncio,json,sys,time,uuid
from pathlib import Path
from importlib.metadata import version
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import AudioContent
from packaging.version import Version

async def call(client,name,args):
    result=await client.call_tool(name,args)
    data=result.structured_content
    if result.is_error or not isinstance(data,dict) or not data.get('ok'):
        raise RuntimeError(f'{name} failed: {data}')
    return data

async def run():
    cli, directory = sys.argv[1:]
    root=Path(directory)
    fixture=root/'fixture.txt'
    fixture.write_text('installed package fixture',encoding='utf-8')
    counts={}
    runtime_versions=set()
    for profile in ('observer','full','full-preview'):
        preview=profile=='full-preview'
        params=StdioServerParameters(command=cli,
            args=['--state-dir',str(root/profile),'--profile','full' if preview else profile]
                 +(['--interaction-preview'] if preview else []),cwd=root)
        async with Client(stdio_client(params),read_timeout_seconds=45) as client:
            listing=await client.list_tools()
            names={t.name for t in listing.tools}
            assert len(names)==len(listing.tools)
            interaction={n for n in names if n.startswith('interaction_')}
            assert interaction == ({'interaction_open','interaction_observe','interaction_query','interaction_find',
                                    'interaction_act','interaction_verify','interaction_run','interaction_close'} if preview else set())
            counts[profile]=len(names)
            health=await call(client,'server_health',{})
            runtime_versions.add(health['version'])
            if Version(health['version']) >= Version('0.12.1'):
                if profile=='observer':
                    assert 'test_audio_delivery' not in names
                else:
                    import base64, hashlib
                    audio=await client.call_tool('test_audio_delivery',{})
                    assert not audio.is_error and audio.structured_content is None and len(audio.content)==1
                    item=audio.content[0]
                    assert isinstance(item,AudioContent) and item.mime_type=='audio/wav'
                    raw=base64.b64decode(item.data,validate=True)
                    assert hashlib.sha256(raw).hexdigest()=='80089cef82ae6e18f88a70b6e8594d61dd07ef93cf019f1e4dc6871b62f82c9f'
            data=await call(client,'read_file',{'path':str(fixture),'max_chars':100})
            assert data['content']=='installed package fixture'
            if profile=='observer':
                assert 'run_process' not in names and 'create_file' not in names
                continue
            assert 'submit_job' in names and 'job_output' in names
            if preview:
                assert counts[profile]==counts['full']+8
                assert health['active_browser_sessions']==0
                denial=await client.call_tool('interaction_open',{'request':{'url':'http://127.0.0.1:9/'}})
                assert denial.structured_content and denial.structured_content['ok'] is False
                assert denial.structured_content['error']=='interaction_owner_required'
                assert (await call(client,'server_health',{}))['active_browser_sessions']==0
                continue
            effect=root/'job-effect.txt'
            args={'executable':sys.executable,'cwd':str(root),'timeout_sec':20,
                  'idempotency_key':'wheel-'+uuid.uuid4().hex,
                  'args':['-c',"from pathlib import Path;import sys;Path(sys.argv[1]).open('x').write('ok');print('WHEEL_JOB_OK')",
                          str(effect)]}
            first=await call(client,'submit_job',args)
            second=await call(client,'submit_job',args)
            assert first['job_id']==second['job_id']
            deadline=time.monotonic()+45
            while time.monotonic()<deadline:
                status=await call(client,'job_status',{'job_id':first['job_id']})
                if status['status'] in {'succeeded','failed','cancelled','timed_out','interrupted'}:break
                await asyncio.sleep(.2)
            else:raise RuntimeError('Installed durable job did not settle.')
            assert status['status']=='succeeded' and effect.read_text()=='ok'
            output=await call(client,'job_output',{'job_id':first['job_id'],'delivery':'inline'})
            assert 'WHEEL_JOB_OK' in output['stdout']['text']
    assert len(runtime_versions)==1
    print(json.dumps({'ok':True,'counts':counts,'durable_job':True,'idempotency':True,'runtime_version':runtime_versions.pop(),
        'unauthenticated_stdio_interaction_denied':True,
        'python':sys.version.split()[0],'version':version('computerpilot-mcp'),'pillow':version('Pillow'),'mcp':version('mcp')}))
asyncio.run(run())
"""


def wheel_source(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or not all(
            name.startswith("computerpilot_mcp/") or
            (name.startswith("computerpilot_mcp-") and ".dist-info/" in name)
            for name in names
        ):
            raise ValueError("Unexpected wheel inventory.")
        return archive.read("computerpilot_mcp/source_commit.txt").decode("utf-8").strip()


def verify(wheel: Path, uv: str, python: str) -> dict[str, Any]:
    source = wheel_source(wheel)
    with tempfile.TemporaryDirectory(prefix="computerpilot-wheel-", ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        env = {
            k: v for k, v in os.environ.items()
            if not k.upper().startswith(("MCP_", "COMPUTERPILOT_", "UV_", "PIP_"))
            and k not in {"VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONPATH", "PYTHONHOME"}
        }
        env.update(UV_CACHE_DIR=str(root / "cache"), UV_NO_CONFIG="1", UV_PYTHON_DOWNLOADS="never", UV_NO_PROGRESS="1")
        venv = root / "venv"
        subprocess.run([uv, "venv", "--python", python, str(venv)], env=env, check=True, timeout=120)
        installed = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        cli = venv / ("Scripts/computerpilot-mcp.exe" if os.name == "nt" else "bin/computerpilot-mcp")
        subprocess.run([uv, "pip", "install", "--python", str(installed), str(wheel)], env=env, check=True, timeout=300)
        subprocess.run([uv, "pip", "check", "--python", str(installed)], env=env, check=True, timeout=30)
        response = subprocess.run(
            [str(installed), "-I", "-c", CLIENT, str(cli), str(root)],
            cwd=root, env=env, capture_output=True, text=True, timeout=120, check=False,
        )
        if response.returncode != 0:
            # Fixture-only diagnostics: preserve the first failing child traceback
            # instead of hiding it behind a generic CalledProcessError.
            raise RuntimeError(f"Installed MCP probe exited {response.returncode}:\n{response.stderr[-12000:]}")
        result: dict[str, Any] = json.loads(response.stdout.strip().splitlines()[-1])
        if result.get("ok") is not True:
            raise RuntimeError("Installed runtime probe did not pass.")
        result.update(source_commit=source, wheel_sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),
                      platform=sys.platform, transport="stdio", clean_environment=True)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--uv", default=shutil.which("uv"))
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--expected-version", help="Expected canonical runtime release version")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.uv:
        parser.error("UV is required.")
    report = verify(args.wheel.resolve(strict=True), str(Path(args.uv).resolve()), args.python)
    if args.expected_version is not None and (
        report.get("version") != python_version(args.expected_version)
        or report.get("runtime_version") != args.expected_version
    ):
        raise RuntimeError("Installed package or runtime version differs from the requested release.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
        out.write("\n")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

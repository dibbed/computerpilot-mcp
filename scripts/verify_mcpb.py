"""Verify a locally built MCPB in a fresh extracted UV environment."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from scripts.build_mcpb import REQUIRED, included

CLIENT = """
import asyncio, json, os, sys
from pathlib import Path
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import AudioContent
from packaging.version import Version

async def run():
    uv, source, state, fixture, cache = sys.argv[1:]
    counts={}
    versions=set()
    for profile in ('observer','full','full-preview'):
        preview=profile=='full-preview'
        params = StdioServerParameters(
            command=uv,
            args=['run','--directory',source,'--locked','--no-dev','scripts/bundle_entrypoint.py'],
            cwd=Path(source),
            env={'COMPUTERPILOT_BUNDLE_STATE_DIR':str(Path(state)/profile),
                 'COMPUTERPILOT_BUNDLE_PROFILE':'full' if preview else profile,
                 'COMPUTERPILOT_BUNDLE_INTERACTION_PREVIEW':'true' if preview else 'false',
                 'UV_CACHE_DIR':cache, 'UV_NO_CONFIG':'1', 'UV_PYTHON_DOWNLOADS':'never', 'UV_NO_PROGRESS':'1'},
        )
        async with Client(stdio_client(params), read_timeout_seconds=45) as client:
            listing = await client.list_tools()
            names = {tool.name for tool in listing.tools}
            assert len(names) == len(listing.tools)
            interaction={n for n in names if n.startswith('interaction_')}
            assert interaction == ({'interaction_open','interaction_observe','interaction_query','interaction_find',
                                    'interaction_act','interaction_verify','interaction_run','interaction_close'} if preview else set())
            counts[profile]=len(names)
            assert 'read_file' in names
            if profile=='observer':
                assert 'run_process' not in names and 'write_file' not in names
            else:
                assert 'submit_job' in names
            result = await client.call_tool('read_file', {'path':fixture,'max_chars':100})
            assert not result.is_error and result.structured_content['content'] == 'bundle verification'
            health = await client.call_tool('server_health', {})
            assert not health.is_error and health.structured_content['ok']
            versions.add(health.structured_content['version'])
            if Version(health.structured_content['version']) >= Version('0.12.1'):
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
            if preview:
                assert health.structured_content['active_browser_sessions']==0
                denial=await client.call_tool('interaction_open',{'request':{'url':'http://127.0.0.1:9/'}})
                assert denial.structured_content and denial.structured_content['ok'] is False
                assert denial.structured_content['error']=='interaction_owner_required'
                after=await client.call_tool('server_health', {})
                assert not after.is_error and after.structured_content['active_browser_sessions']==0
    assert len(versions)==1 and counts['full-preview']==counts['full']+8
    print(json.dumps({'ok':True,'tool_count':counts['observer'],'counts':counts,'python':sys.version.split()[0],
                      'version':versions.pop(),'unauthenticated_stdio_interaction_denied':True}))
asyncio.run(run())
"""


def extract_bundle(bundle: Path, destination: Path) -> None:
    with zipfile.ZipFile(bundle) as archive:
        entries = archive.infolist()
        names = {item.filename for item in entries}
        if len(entries) > 1000 or sum(item.file_size for item in entries) > 32 * 1024 * 1024:
            raise ValueError("Bundle inventory exceeds source distribution limits")
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError("Bundle contains case-colliding paths")
        if len(entries) != len(names) or not REQUIRED | {"manifest.json", "SOURCE-COMMIT.txt"} <= names:
            raise ValueError("Bundle inventory is incomplete or ambiguous")
        for entry in entries:
            if (
                not (included(entry.filename) or entry.filename in {"manifest.json", "SOURCE-COMMIT.txt"})
                or not re.fullmatch(r"[A-Za-z0-9._/-]+", entry.filename) or entry.is_dir()
                or any(not part or part in {".", ".."} or part.endswith(".") for part in entry.filename.split("/"))
                or entry.file_size > 8 * 1024 * 1024
                or stat.S_ISLNK(entry.external_attr >> 16)
            ):
                raise ValueError(f"Unexpected bundle entry: {entry.filename}")
        archive.extractall(destination)


def verify(bundle: Path, uv: str, python: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="computerpilot-mcpb-") as directory:
        root = Path(directory)
        source = root / "source"
        extract_bundle(bundle, source)
        cache = root / "uv-cache"
        environment = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("MCP_", "COMPUTERPILOT_", "UV_"))
            and key not in {"VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONHOME", "PYTHONPATH"}
        }
        environment.update(UV_CACHE_DIR=str(cache), UV_NO_CONFIG="1", UV_PYTHON_DOWNLOADS="never", UV_NO_PROGRESS="1")
        subprocess.run(
            [uv, "sync", "--directory", str(source), "--locked", "--no-dev", "--python", python],
            env=environment, check=True, timeout=300,
        )
        executable = source / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
        fixture = root / "fixture.txt"
        fixture.write_text("bundle verification", encoding="utf-8")
        process = subprocess.run(
            [str(executable), "-c", CLIENT, uv, str(source), str(root / "state"), str(fixture), str(cache)],
            env=environment, check=True, timeout=90, capture_output=True, text=True,
        )
        report: dict[str, Any] = json.loads(process.stdout.strip().splitlines()[-1])
        if report.get("ok") is not True:
            raise RuntimeError("Bundle probe did not pass")
        manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
        if report.get("version") != manifest.get("version"):
            raise RuntimeError("Installed bundle version differs from its manifest")
        report.update(
            source_commit=(source / "SOURCE-COMMIT.txt").read_text(encoding="utf-8").strip(),
            sha256=hashlib.sha256(bundle.read_bytes()).hexdigest(), platform=sys.platform,
            transport="stdio", profile="observer", clean_uv_cache=True,
        )
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--uv", default=shutil.which("uv"))
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.uv:
        parser.error("UV executable is required")
    report = verify(args.bundle.resolve(), str(Path(args.uv).resolve()), args.python)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

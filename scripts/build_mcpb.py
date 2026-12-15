"""Build a deterministic source MCPB from a committed Git tree, without local state."""
from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from scripts.release_version import python_version

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/dibbed/computerpilot-mcp"
REQUIRED = {"main.py", "pyproject.toml", "uv.lock", "README.md", "LICENSE", "scripts/bundle_entrypoint.py"}
ROOT_FILES = REQUIRED | {"NOTICE", "THIRD_PARTY_NOTICES.md", "BINARY_PROVENANCE.md", "local_pc_mcp.py",
                         "requirements-runtime.txt", "requirements-browser.txt", "tools/panel/index.html"}


def manifest(version: str) -> dict[str, Any]:
    python_version(version)
    return {
        "manifest_version": "0.4", "name": "computerpilot-mcp", "display_name": "ComputerPilot MCP",
        "version": version, "description": "Local development and computer-use MCP runtime with durable jobs.",
        "author": {"name": "dibbed", "url": "https://github.com/dibbed"},
        "repository": {"type": "git", "url": REPO}, "license": "Apache-2.0",
        "server": {
            "type": "uv", "entry_point": "scripts/bundle_entrypoint.py",
            "mcp_config": {
                "command": "uv",
                "args": ["run", "--directory", "${__dirname}", "--locked", "--no-dev", "scripts/bundle_entrypoint.py"],
                "env": {
                    "COMPUTERPILOT_BUNDLE_STATE_DIR": "${user_config.state_dir}",
                    "COMPUTERPILOT_BUNDLE_PROFILE": "${user_config.profile}",
                    "COMPUTERPILOT_BUNDLE_INTERACTION_PREVIEW": "${user_config.interaction_preview}",
                },
            },
        },
        "compatibility": {"platforms": ["win32", "linux"], "runtimes": {"python": ">=3.11"}},
        "user_config": {
            "state_dir": {"type": "directory", "title": "Dedicated state directory",
                          "description": "Choose a new absolute directory outside the bundle. Do not share production state.",
                          "required": True},
            "profile": {"type": "string", "title": "Tool profile",
                        "description": "observer (read-only metadata/files) or full (trusted OS-account access).",
                        "default": "observer", "required": True},
            "interaction_preview": {"type": "boolean", "title": "Experimental interaction catalog",
                                    "description": "Catalog only in stdio; authenticated HTTP owner required for calls. Full profile only.",
                                    "default": False, "required": False},
        },
    }


def included(name: str) -> bool:
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", "..", ".secrets", ".agent_state", "__pycache__", ".venv"} for part in path.parts):
        return False
    if name in ROOT_FILES or name == "core/audio_probe.wav":
        return True
    if len(path.parts) > 1 and path.parts[0] in {"core", "tools", "scripts"}:
        return path.suffix == ".py"
    return False


def build(root: Path, ref: str, version: str, output: Path) -> None:
    desc = manifest(version)
    commit = subprocess.check_output(
        ["git", "--no-replace-objects", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"],
        cwd=root, text=True, timeout=15,
    ).strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("Invalid source commit.")
    data = subprocess.check_output(["git", "archive", "--format=tar", commit], cwd=root, timeout=60)
    entries: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as source:
        for member in source:
            if not included(member.name):
                continue
            if not member.isfile() or member.name in entries:
                raise ValueError(f"Unexpected bundle entry: {member.name}")
            stream = source.extractfile(member)
            if stream is None:
                raise ValueError("Missing bundle bytes")
            entries[member.name] = stream.read()
    if not REQUIRED <= entries.keys():
        raise ValueError("Bundle source is incomplete.")
    if not re.search(rb'^version\s*=\s*"' + re.escape(python_version(version).encode()) + rb'"\s*$', entries["pyproject.toml"], re.M):
        raise ValueError("Project version differs from requested bundle version.")
    entries["manifest.json"] = (json.dumps(desc, indent=2, sort_keys=True) + "\n").encode()
    entries["SOURCE-COMMIT.txt"] = (commit + "\n").encode()
    # Do not overwrite an existing artifact.
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(entries.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    build(ROOT, args.ref, args.version, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

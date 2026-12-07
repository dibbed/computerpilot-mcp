"""Stage a standalone PyPI distribution from an explicit committed source tree.

Keep the checkout/UV virtual-project contract unchanged. The installed distribution
has its own Python floor, isolated module namespace, and explicit state directory.
"""
from __future__ import annotations

import argparse
import io
import re
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = {"main.py", "pypi_entrypoint.py", "LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"}
RUNTIME_SCRIPTS = {"__init__.py", "job_worker.py", "workflow_worker.py", "verification_worker.py", "validation_watch.py"}


def runtime_file(name: str) -> bool:
    parts = PurePosixPath(name).parts
    if not parts or any(part in {"..", ".agent_state", ".secrets", "__pycache__", ".venv"} for part in parts):
        return False
    if name in ROOT_FILES or name == "tools/panel/index.html":
        return True
    if len(parts) > 1 and parts[0] in {"core", "tools"}:
        return name.endswith(".py")
    return len(parts) == 2 and parts[0] == "scripts" and parts[1] in RUNTIME_SCRIPTS


def metadata(raw: str, version: str) -> str:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected stable release version.")
    project = raw.split("[tool.", 1)[0].rstrip()
    if not re.search(r'^name = "computerpilot-mcp"$', project, re.M):
        raise ValueError("Unexpected project name.")
    if not re.search(r'^version = "' + re.escape(version) + r'"$', project, re.M):
        raise ValueError("Release version does not match project metadata.")
    project = re.sub(r'^requires-python = ".*"$', 'requires-python = ">=3.11"', project, flags=re.M)
    project = re.sub(r'^    "Programming Language :: Python :: 3\.10",\n', "", project, flags=re.M)
    project = re.sub(r'^    "Pillow.*python_version < .*",\n', "", project, flags=re.M)
    project = re.sub(r'^    "Pillow>=13,<14; python_version >= .*",$', '    "Pillow>=13,<14",', project, flags=re.M)
    if 'requires-python = ">=3.11"' not in project or '    "Pillow>=13,<14",' not in project:
        raise ValueError("Review staged package dependency policy.")
    project = project.replace(
        '[project.optional-dependencies]',
        '[project.scripts]\ncomputerpilot-mcp = "computerpilot_mcp.pypi_entrypoint:main"\n\n[project.optional-dependencies]'
    )
    project = project.replace(
        'windows = ["uiautomation>=2.0.29,<3"]',
        'windows = ["uiautomation>=2.0.29,<3; sys_platform == \'win32\'"]\nbrowser = ["playwright>=1.55,<2"]'
    )
    return project + """

[build-system]
requires = ["hatchling==1.27.0"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/computerpilot_mcp"]

[tool.hatch.build.targets.sdist]
include = ["src/computerpilot_mcp", "README.md", "LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md", "pyproject.toml"]
"""


def stage(ref: str, version: str, output: Path) -> str:
    commit = subprocess.check_output(
        ["git", "--no-replace-objects", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"],
        cwd=ROOT, text=True, timeout=15,
    ).strip()
    if not re.fullmatch(r"[a-f0-9]{40,64}", commit):
        raise ValueError("Invalid source commit.")
    if output.exists():
        raise ValueError("Choose a new staging directory.")
    archive = subprocess.check_output(["git", "archive", "--format=tar", commit], cwd=ROOT, timeout=60)
    entries: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as source:
        for member in source:
            name = member.name
            if not (runtime_file(name) or name in {"pyproject.toml", "README.md"}):
                continue
            if not member.isfile() or name in entries:
                raise ValueError("Invalid source inventory.")
            stream = source.extractfile(member)
            if stream is None:
                raise ValueError("Missing source content.")
            entries[name] = stream.read()
    required = ROOT_FILES | {"pyproject.toml", "README.md", "core/config.py", "scripts/job_worker.py"}
    if not required <= entries.keys():
        raise ValueError("Source archive lacks required files.")
    staged_metadata = metadata(entries["pyproject.toml"].decode("utf-8"), version)
    output.mkdir(parents=True, exist_ok=False)
    package = output / "src" / "computerpilot_mcp"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('"""ComputerPilot installed runtime."""\n', encoding="utf-8")
    (package / "source_commit.txt").write_text(commit + "\n", encoding="utf-8")
    (output / "pyproject.toml").write_text(staged_metadata, encoding="utf-8")
    for name in sorted(entries):
        if name == "pyproject.toml":
            continue
        if name in {"README.md", "LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"}:
            (output / name).write_bytes(entries[name])
        if runtime_file(name):
            target = package / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(entries[name])
    return commit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(stage(args.ref, args.version, args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

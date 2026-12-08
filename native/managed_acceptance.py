"""Exercise the actual built wheel in a fresh managed venv on its native host."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from core.config import SETTINGS
from scripts.native_wheel_artifact import WORKFLOW_PATH, WheelPayload, verify_wheel_licenses

ROOT = Path(__file__).resolve().parents[1]


def verify(wheel: Path) -> None:
    machine = platform.machine().casefold()
    architecture = "amd64" if machine in {"amd64", "x86_64"} else "arm64" if machine in {"arm64", "aarch64"} else ""
    system = {"win32": "windows", "linux": "linux", "darwin": "macos"}.get(sys.platform, "")
    target = f"{system}-{architecture}"
    payload = WheelPayload(wheel.name, hashlib.sha256(wheel.read_bytes()).hexdigest(), wheel.read_bytes())
    version = payload.filename.split("-")[1]
    files = ("LICENSE", "NOTICE.txt", "Cargo.lock", "license-inventory.json")
    verify_wheel_licenses(payload, version=version, source_license=(ROOT / "native/LICENSE").read_bytes(),
                          notice=(ROOT / "native/NOTICE.txt").read_bytes(), cargo_lock=(ROOT / "native/Cargo.lock").read_bytes(),
                          policy_bytes=(ROOT / "native/license-inventory.json").read_bytes())
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=15).strip()
    with tempfile.TemporaryDirectory(prefix="native-managed-acceptance-") as directory:
        root = Path(directory)
        for relative in (
            "core/__init__.py", "core/config.py", "core/authority_schema.py", "core/native_acceleration.py",
            "scripts/__init__.py", "scripts/native_wheel_artifact.py", "scripts/native_wheel_bootstrap.py",
            "native/pyproject.toml", "native/Cargo.toml", *(f"native/{name}" for name in files),
        ):
            source, dest = ROOT / relative, root / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        path = root / "native/wheels" / payload.filename
        path.parent.mkdir(parents=True)
        path.write_bytes(payload.data)
        # This is an isolated acceptance fixture, not release provenance.
        manifest = {
            "schema_version": 2, "project": "computerpilot-mcp", "version": SETTINGS.version,
            "source_commit": sha, "target": target,
            "native_wheel": {
                "distribution": "computerpilot-native", "version": version, "path": path.relative_to(root).as_posix(),
                "sha256": payload.sha256, "size_bytes": len(payload.data), "target": target, "source_commit": sha,
                "provenance": {"workflow": WORKFLOW_PATH, "repository_id": 1, "run_id": 1, "run_attempt": 1,
                               "artifact_id": 1, "artifact_sha256": "a" * 64},
            },
        }
        (root / "RELEASE-MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
        venv = root / ".venv"
        env = {key: value for key, value in os.environ.items() if not key.startswith("MCP_") and key != "PYTHONPATH"}
        subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(venv)], check=True, env=env, timeout=90)
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        subprocess.run([str(python), "-B", "-c", (
            "import os, sys, subprocess\n"
            "from pathlib import Path\n"
            "from core.config import SETTINGS\n"
            "from core.native_acceleration import native_kernels\n"
            "from scripts.native_wheel_bootstrap import stage_bundled_wheel\n"
            "root = Path.cwd()\n"
            "os.environ['MCP_NATIVE_BACKEND'] = 'auto'\n"
            "os.environ['MCP_NATIVE_MANAGED_SHA'] = 'disabled'\n"
            "assert native_kernels() is None and 'computerpilot_native' not in sys.modules\n"
            "target = stage_bundled_wheel(root, project_version=SETTINGS.version, "
            "run=lambda command: subprocess.run(command, timeout=60).returncode)\n"
            "assert target is not None and 'computerpilot_native' not in sys.modules\n"
            "os.environ['MCP_NATIVE_MANAGED_SHA'] = target.name\n"
            "os.environ['MCP_NATIVE_BACKEND'] = 'rust'\n"
            "before = list(sys.path)\n"
            "kernel = native_kernels()\n"
            "assert kernel is not None and kernel.changed_bytes(b'abc', b'abXc') == 1\n"
            "assert kernel.scan_json_depth_utf8(b'{\"a\":[1]}', 10) == 2\n"
            "assert Path(sys.modules['computerpilot_native'].__file__).parent == target / 'computerpilot_native'\n"
            "assert sys.path == before and not list(target.rglob('__pycache__'))\n"
            "print('PASS real managed wheel stage, lazy load, stale-wheel exclusion and kernel parity')\n"
        )], cwd=root, env=env, check=True, timeout=90)
        # Fresh process: do not reuse the cached auto fallback from staging.
        default_env = dict(env, MCP_NATIVE_MANAGED_SHA=payload.sha256)
        subprocess.run([str(python), "-B", "-c", (
            "import os, sys\n"
            "from pathlib import Path\n"
            "from core.native_acceleration import native_backend_status, native_kernels\n"
            "assert native_backend_status() == {'mode': 'auto', 'state': 'not_initialized', 'selected': None}\n"
            "assert 'computerpilot_native' not in sys.modules\n"
            "before = list(sys.path)\n"
            "kernel = native_kernels()\n"
            "assert kernel is not None and kernel.changed_bytes(b'abc', b'abXc') == 1\n"
            "assert native_backend_status() == {'mode': 'auto', 'state': 'active', 'selected': 'rust'}\n"
            "target = Path.cwd().resolve(strict=True) / '.venv' / 'managed-native' / os.environ['MCP_NATIVE_MANAGED_SHA']\n"
            "loaded = Path(sys.modules['computerpilot_native'].__file__).resolve(strict=True)\n"
            "expected = target / 'computerpilot_native' / '__init__.py'\n"
            "assert loaded == expected, (str(loaded), str(expected))\n"
            "assert sys.path == before and not list(target.rglob('__pycache__'))\n"
            "print('PASS fresh managed runtime default selection')\n"
        )], cwd=root, env=default_env, check=True, timeout=60)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m native.managed_acceptance WHEEL")
    verify(Path(sys.argv[1]).resolve(strict=True))

"""Test-suite isolation from a live ComputerPilot runtime.

Pytest is sometimes launched from inside a durable ComputerPilot job so that the
live server can observe the run. That job exports an internal resource capability
which authorizes nested claims against the live workflow store. Tests must never
inherit that authority: a fixture that intentionally creates an unresolved child
capacity would otherwise write it into the live database and permanently fence
the runtime.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

# Only an explicit test-run selector survives isolation, never the live MCP
# backend, storage paths, credentials or resource capabilities.
_TEST_BACKEND = os.getenv("CP_TEST_NATIVE_BACKEND", "")
if _TEST_BACKEND not in {"", "auto", "python", "rust"}:
    raise pytest.UsageError("CP_TEST_NATIVE_BACKEND must be auto, python, rust or unset")

# Remove ambient runtime configuration before any test module imports core.config.
for _name in list(os.environ):
    if _name.startswith(("MCP_", "COMPUTERPILOT_")):
        os.environ.pop(_name, None)

# Set before importing config, including modules that cache SETTINGS.
# Subprocesses running application code inherit this isolated authority.
# Keep the directory for post-failure diagnosis; never clean up live state.
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="computerpilot-pytest-")).resolve()
os.environ["MCP_RUNTIME_STATE_DIR"] = str(_TEST_ROOT / "state")
os.environ["MCP_RUNTIME_MEMORY_DIR"] = str(_TEST_ROOT / "memory")
# Tunnel resolution has its own existing state override.
os.environ["MCP_STATE_DIR"] = str(_TEST_ROOT / "tunnel-state")
if _TEST_BACKEND:
    os.environ["MCP_NATIVE_BACKEND"] = _TEST_BACKEND


def pytest_sessionstart(session: pytest.Session) -> None:
    if not _TEST_BACKEND:
        return
    # Probe in a fresh child so the probe cannot contaminate the suite's lazy
    # loader cache or the tests that intentionally substitute a fake backend.
    code = """
import json
from core.native_acceleration import native_kernels, native_backend_status
kernels = native_kernels()
print(json.dumps(native_backend_status()))
if kernels is not None:
    assert kernels.changed_bytes(b"abc", b"axc") == 1
    assert kernels.scan_json_depth_utf8(b"[[0]]", 2) == 2
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise pytest.UsageError(f"Native test backend preflight failed ({_TEST_BACKEND})")
    import json

    status = json.loads(result.stdout)
    if status["mode"] != _TEST_BACKEND or (
        _TEST_BACKEND in {"python", "rust"} and status["selected"] != _TEST_BACKEND
    ):
        raise pytest.UsageError("Native test backend did not match the explicit request")
    reporter = session.config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        reporter.write_line("Native test backend preflight: " + json.dumps(status))



@pytest.fixture(autouse=True)
def _isolate_resource_capability(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from core import resource_claims

    monkeypatch.delenv(resource_claims.RESOURCE_CAPABILITY_ENV, raising=False)
    token = resource_claims._RESOURCE_CAPABILITY.set(None)
    try:
        yield
    finally:
        resource_claims._RESOURCE_CAPABILITY.reset(token)

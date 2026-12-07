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
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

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


@pytest.fixture(autouse=True)
def _isolate_resource_capability(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from core import resource_claims

    monkeypatch.delenv(resource_claims.RESOURCE_CAPABILITY_ENV, raising=False)
    token = resource_claims._RESOURCE_CAPABILITY.set(None)
    try:
        yield
    finally:
        resource_claims._RESOURCE_CAPABILITY.reset(token)

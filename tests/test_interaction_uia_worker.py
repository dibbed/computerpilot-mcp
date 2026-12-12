"""UIA worker must be owned and bounded, not a blocking COM call in the server."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import psutil
import pytest

from core.errors import ToolError
from core.interaction.models import DesktopAttach
from core.process_ownership import spawn_owned_process
from tools.desktop import interaction_worker as worker
from tools.desktop.interaction_adapter import DesktopInteractionDriver


def test_native_adapter_default_uses_owned_worker() -> None:
    assert DesktopInteractionDriver().service is None


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object test")
@pytest.mark.parametrize("crash", [False, True])
def test_watchdog_reaps_real_worker_on_timeout_or_crash(monkeypatch: pytest.MonkeyPatch, crash: bool) -> None:
    spawned: list[int] = []

    def spawn(command: Any, **kwargs: Any) -> Any:
        script = "import os; os._exit(37)" if crash else "import time; time.sleep(120)"
        proc = spawn_owned_process([sys.executable, "-c", script], **kwargs)
        spawned.append(proc.pid)
        return proc

    monkeypatch.setattr(worker, "spawn_owned_process", spawn)
    start = time.monotonic()
    call = worker.VerifyCall(window=DesktopAttach(pid=1, process_created=1.0, handle=1, session_id=1))
    with pytest.raises(ToolError) as error:
        worker.call_worker(call, timeout_sec=1.5)
    assert error.value.code == ("interaction_uia_worker_failed" if crash else "interaction_uia_worker_timeout")
    assert time.monotonic() - start < 15
    assert spawned and all(not psutil.pid_exists(pid) for pid in spawned)


def test_worker_rejects_untyped_input(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "tools.desktop.interaction_worker"],
        input=b'{"kind":"shell","command":"invalid"}', capture_output=True, timeout=15,
    )
    assert result.returncode != 0
    assert b"invalid" not in result.stdout


@pytest.mark.parametrize("mode", ["python", "rust", "auto"])
@pytest.mark.parametrize("managed", ["a" * 64, "disabled", None])
def test_worker_inherits_only_validated_backend_selection(
    monkeypatch: pytest.MonkeyPatch, mode: str, managed: str | None,
) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", mode)
    if managed is None:
        monkeypatch.delenv("MCP_NATIVE_MANAGED_SHA", raising=False)
    else:
        monkeypatch.setenv("MCP_NATIVE_MANAGED_SHA", managed)
    monkeypatch.setenv("MCP_EXTRA_HEADERS", "synthetic-private")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-private")
    env = worker._environment(mutation=False)
    assert env["MCP_NATIVE_BACKEND"] == mode
    assert env.get("MCP_NATIVE_MANAGED_SHA") == managed
    assert "MCP_EXTRA_HEADERS" not in env and "OPENAI_API_KEY" not in env


@pytest.mark.parametrize(("name", "value"), [
    ("MCP_NATIVE_BACKEND", "unknown"),
    ("MCP_NATIVE_MANAGED_SHA", "../untrusted-path"),
])
def test_worker_refuses_invalid_native_selector(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv("MCP_NATIVE_BACKEND", "python")
    monkeypatch.delenv("MCP_NATIVE_MANAGED_SHA", raising=False)
    monkeypatch.setenv(name, value)
    with pytest.raises(ToolError) as exc:
        worker._environment(mutation=False)
    assert exc.value.code == "interaction_uia_backend_invalid"

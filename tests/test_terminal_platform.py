from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from core.registry import create_server


def _tool_names() -> set[str]:
    return {tool.name for tool in asyncio.run(create_server().list_tools())}


def test_terminal_access_schema_matches_conservative_runtime() -> None:
    """Expose workspace concurrency without silently trusting legacy read hints."""

    async def scenario() -> None:
        tools = {tool.name: tool for tool in await create_server().list_tools()}
        terminal = {"run_process", "run_powershell", "run_cmd" if os.name == "nt" else "run_shell"}
        for name in terminal:
            schema = tools[name].model_dump(mode="json", by_alias=True)["inputSchema"]
            description = schema["properties"]["access"]["description"]
            assert "compatibility hint" in description.casefold()
            assert "exclusive" in description.casefold()
            assert "effective_access" in description
            assert schema["properties"]["access"]["default"] == "auto"
            assert "resources" in schema["properties"]
            assert "cooperative" in description.casefold()

    asyncio.run(scenario())


@pytest.mark.parametrize("tool", ["run_process", "run_powershell", "run_cmd" if os.name == "nt" else "run_shell"])
def test_direct_terminal_can_run_alongside_independent_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str,
) -> None:
    from core import config
    from core.resource_claims import coordination_claim, managed_resource_claims, path_claim
    from core.workflow_store import WorkflowStore

    if tool == "run_powershell" and not (shutil.which("pwsh") or shutil.which("powershell")):
        pytest.skip("PowerShell unavailable")
    monkeypatch.setattr(config, "SETTINGS", replace(config.SETTINGS, state_dir=tmp_path))
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    authority = WorkflowStore(config.SETTINGS.workflow_db, recover=False)

    async def scenario() -> None:
        async with Client(create_server()) as client:
            args: dict[str, Any] = {"cwd": str(b), "timeout_sec": 3}
            if tool == "run_process":
                args.update(executable=sys.executable, args=["-c", "print('independent')"])
            else:
                args["script" if tool == "run_powershell" else "command_text"] = "echo independent"
            result = await client.call_tool(tool, args)
            payload = result.structured_content
            fields = ("ok", "capture_complete", "timed_out", "exit_code", "duration_ms", "error", "process_ownership")
            diagnostic = {key: payload.get(key) for key in fields} if payload else None
            assert payload and payload["ok"], diagnostic
            assert "independent" in payload["stdout"]["text"]
            args.update(cwd=str(a), timeout_sec=0.2)
            result = await client.call_tool(tool, args)
            assert result.structured_content and result.structured_content["error"] == "resource_admission_timeout"
            # A subtree writer owns the entire cwd, including its identity.
            # Explicit resources cannot bypass that claim.
            args.update(cwd=str(a), timeout_sec=0.2, access="declared", resources=[{"path": str(b), "scope": "subtree"}])
            result = await client.call_tool(tool, args)
            assert result.structured_content and result.structured_content["error"] == "resource_admission_timeout"
            args.update(cwd=str(b), timeout_sec=3)
            result = await client.call_tool(tool, args)
            assert result.structured_content and result.structured_content["ok"]
            assert result.structured_content["effective_access"] == "declared"
            args.update(resources=[{"path": str(a), "scope": "subtree"}], timeout_sec=0.2)
            result = await client.call_tool(tool, args)
            assert result.structured_content and result.structured_content["error"] == "resource_admission_timeout"
            args.pop("resources")
            args.update(cwd=str(b), access="exclusive")
            result = await client.call_tool(tool, args)
            assert result.structured_content and result.structured_content["error"] == "resource_admission_timeout"
            args.update(access="read")
            result = await client.call_tool(tool, args)
            assert result.structured_content and result.structured_content["error"] == "resource_admission_timeout"
            args.update(access="declared", timeout_sec=3)
            result = await client.call_tool(tool, args)
            assert result.structured_content and result.structured_content["error"] == "command_resource_mode_invalid"

    with managed_resource_claims(
        (coordination_claim(), path_claim(a, "write", scope="subtree")),
        category="native.job", store=authority, timeout_sec=10,
    ):
        # The independent MCP call must not inherit the holder capability.
        from core.resource_claims import _RESOURCE_CAPABILITY

        token = _RESOURCE_CAPABILITY.set(None)
        try:
            asyncio.run(scenario())
        finally:
            _RESOURCE_CAPABILITY.reset(token)


def test_declared_terminal_cwd_is_protected_like_declared_job(tmp_path: Path) -> None:
    from core.jobs import job_resource_claims
    from core.resource_claims import claim_sets_conflict, path_claim
    from tools.jobs.registry import JobResourceSpec
    from tools.terminal.registry import _command_claims

    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    claims, effective = _command_claims(root, "declared", [JobResourceSpec(path=str(outside))])
    job_claims = job_resource_claims({
        "cwd": str(root), "parallel_resources": [path_claim(outside, "write").public()],
    })
    assert effective == "declared"
    assert claim_sets_conflict(job_claims, (path_claim(root, "write"),))
    assert claim_sets_conflict(claims, (path_claim(root, "write"),))
    assert not claim_sets_conflict(claims, (path_claim(root / "unrelated.txt", "write"),))


def test_platform_shell_registration_matches_host() -> None:
    names = _tool_names()
    if os.name == "nt":
        assert "run_cmd" in names
        assert "run_shell" not in names
    else:
        assert "run_shell" in names
        assert "run_cmd" not in names


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell test requires POSIX")
def test_run_shell_executes_with_explicit_shell(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with Client(create_server()) as client:
            result = await client.call_tool(
                "run_shell",
                {"command_text": "printf 'portable-shell'", "cwd": str(tmp_path)},
            )
            assert result.structured_content
            payload = result.structured_content
            assert payload["ok"] is True
            assert payload["stdout"]["text"] == "portable-shell"
            assert payload["process_ownership"] == "posix_process_group"

    asyncio.run(scenario())


def test_run_process_remains_shell_free(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with Client(create_server()) as client:
            result = await client.call_tool(
                "run_process",
                {
                    "executable": sys.executable,
                    "args": ["-c", "print('direct')"],
                    "cwd": str(tmp_path),
                },
            )
            assert result.structured_content
            assert result.structured_content["stdout"]["text"].strip() == "direct"

    asyncio.run(scenario())


def test_public_command_cleanup_denial_keeps_durable_fence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core import config
    from core.errors import ToolError
    from core.resource_claims import coordination_claim, path_claim
    from core.workflow_store import WorkflowStore
    from tools.terminal import registry

    monkeypatch.setattr(config, "SETTINGS", replace(config.SETTINGS, state_dir=tmp_path))

    def failed(*args: object, **kwargs: object) -> None:
        raise ToolError("process_cleanup_incomplete", "owned tree cleanup denied")

    monkeypatch.setattr(registry, "run_bounded", failed)

    async def scenario() -> None:
        async with Client(create_server()) as client:
            result = await client.call_tool("run_process", {"executable": sys.executable, "cwd": str(tmp_path), "access": "exclusive"})
            assert result.structured_content
            assert result.structured_content["error"] == "process_cleanup_incomplete"

    asyncio.run(scenario())
    resources = WorkflowStore(config.SETTINGS.workflow_db, recover=False)
    conflict = resources.reserve_resource_claims(
        request_id="conflict", owner_token="other", category="test",
        claims=(coordination_claim(), path_claim(tmp_path / "target", "write")),
    )
    assert conflict["admitted"] is False
    assert conflict["reason"] == "resource_quarantined"


@pytest.mark.parametrize("tool", ["run_process", "run_powershell", "run_cmd" if os.name == "nt" else "run_shell"])
def test_command_timeout_bounds_resource_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str,
) -> None:
    from core import config
    from core.resource_claims import coordination_claim, managed_resource_claims
    from core.workflow_store import WorkflowStore
    from tools.terminal import registry

    if tool == "run_powershell" and shutil.which("pwsh") is None and shutil.which("powershell") is None:
        pytest.skip("PowerShell is not installed on this host.")

    monkeypatch.setattr(config, "SETTINGS", replace(config.SETTINGS, state_dir=tmp_path))
    store = WorkflowStore(config.SETTINGS.workflow_db, recover=False)
    store.reserve_resource_claims(
        request_id="busy", owner_token="owner", category="test", claims=(coordination_claim(),),
    )

    @contextmanager
    def bounded_claims(*args: Any, **kwargs: Any) -> Iterator[str]:
        assert kwargs["timeout_sec"] <= 0.1
        with managed_resource_claims(*args, **kwargs) as capability:
            yield capability

    monkeypatch.setattr(registry, "managed_resource_claims", bounded_claims)
    monkeypatch.setattr(registry, "run_bounded", lambda *a, **k: pytest.fail("spawned while admission blocked"))

    async def scenario() -> None:
        async with Client(create_server()) as client:
            operation_id = f"admission-test-{tool}"
            arguments = {"cwd": str(tmp_path), "timeout_sec": 0.1, "operation_id": operation_id, "access": "exclusive"}
            if tool == "run_process":
                arguments["executable"] = sys.executable
            else:
                arguments["script" if tool == "run_powershell" else "command_text"] = "echo probe"
            result = await client.call_tool(tool, arguments)
            assert result.structured_content
            assert result.structured_content["error"] == "resource_admission_timeout"
            assert "not started" in result.structured_content["message"]
            assert "older conflicting request" in result.structured_content["hint"] or "already holds" in result.structured_content["hint"]
            status = await client.call_tool("command_status", {"operation_id": operation_id})
            assert status.structured_content
            assert status.structured_content["state"] == "failed"
            assert status.structured_content["error"] == "resource_admission_timeout"
            assert status.structured_content["exit_code"] is None

    started = time.monotonic()
    asyncio.run(scenario())
    assert time.monotonic() - started < 5
    assert store.health_summary()["pending_resource_request_count"] == 0


def test_command_execution_uses_remaining_admission_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from tools.terminal import registry

    clock = [0.0]

    @contextmanager
    def delayed_claims(*args: Any, **kwargs: Any) -> Iterator[str]:
        assert kwargs["timeout_sec"] == 10
        clock[0] += 4
        yield "admitted"

    monkeypatch.setattr(registry, "managed_resource_claims", delayed_claims)
    monkeypatch.setattr(registry, "time", SimpleNamespace(monotonic=lambda: clock[0]), raising=False)
    with registry._managed_command_claims(tmp_path, 10) as remaining:
        assert remaining == 6

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from starlette.types import Message, Scope

from core.client_auth import ClientAuthMiddleware, ClientAuthPolicy
from core.extensions.bridge import ExtensionMCPServer


def _entry(client_id: str, token: str, role: str, tools: list[str] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"client_id": client_id, "token_sha256": hashlib.sha256(token.encode()).hexdigest(), "role": role}
    if tools is not None:
        result["tools"] = tools
    return result


def _policy(tmp_path: Path) -> ClientAuthPolicy:
    path = tmp_path / "clients.json"
    path.write_text(json.dumps({"clients": [
        _entry("owner", "A" * 43, "owner"),
        _entry("health", "B" * 43, "observer", ["server_health"]),
        _entry("discovery", "C" * 43, "observer", ["discover_tool_domains"]),
    ]}), encoding="utf-8")
    return ClientAuthPolicy.load(path)


@pytest.mark.parametrize("entries", [
    [_entry("bad", "A" * 43, "observer", ["write_file"])],
    [_entry("bad", "A" * 43, "observer", ["workflow_start"])],
    [_entry("bad", "A" * 43, "owner", ["server_health"])],
    [_entry("same", "A" * 43, "owner"), _entry("same", "B" * 43, "owner")],
    [_entry("first", "A" * 43, "owner"), _entry("second", "A" * 43, "owner")],
])
def test_invalid_client_configuration_fails_closed(tmp_path: Path, entries: list[dict[str, Any]]) -> None:
    path = tmp_path / "clients.json"
    path.write_text(json.dumps({"clients": entries}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid client authorization configuration"):
        ClientAuthPolicy.load(path)


def test_duplicate_bearer_headers_are_rejected(tmp_path: Path) -> None:
    policy = _policy(tmp_path)
    identity = policy.authenticate([(b"authorization", b"Bearer " + b"A" * 43)])
    assert identity is not None and identity.client_id == "owner"
    assert policy.authenticate([(b"authorization", b"Bearer " + b"A" * 43)] * 2) is None
    assert policy.authenticate([(b"authorization", b"Bearer " + b"X" * 43)]) is None


def test_http_clients_have_distinct_catalogs_and_dispatch_permissions(tmp_path: Path) -> None:
    policy = _policy(tmp_path)
    server = ExtensionMCPServer(name="auth-test")
    server.client_auth_required = True
    writes: list[str] = []

    @server.tool()
    def server_health() -> str:
        return "healthy"

    @server.tool()
    def discover_tool_domains() -> str:
        return "domains"

    @server.tool()
    def write_file(value: str) -> str:
        writes.append(value)
        return value

    async def exercise() -> None:
        app = server.streamable_http_app(json_response=True, stateless_http=True)
        async with app.router.lifespan_context(app):
            authenticated = ClientAuthMiddleware(app, policy)

            async def rpc(
                token: str | None, method: str, params: dict[str, Any] | None = None,
            ) -> tuple[int, dict[str, Any]]:
                headers = [
                    (b"host", b"127.0.0.1:8765"), (b"content-type", b"application/json"),
                    (b"accept", b"application/json, text/event-stream"),
                    (b"mcp-protocol-version", b"2025-11-25"),
                ]
                if token is not None:
                    headers.append((b"authorization", b"Bearer " + token.encode()))
                body = json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": method, "params": params or {},
                }).encode()
                scope: Scope = {
                    "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                    "method": "POST", "scheme": "http", "path": "/mcp",
                    "raw_path": b"/mcp", "query_string": b"", "root_path": "",
                    "headers": headers, "client": ("127.0.0.1", 12345),
                    "server": ("127.0.0.1", 8765),
                }
                sent: list[Message] = []
                first = True

                async def receive() -> Message:
                    nonlocal first
                    if first:
                        first = False
                        return {"type": "http.request", "body": body, "more_body": False}
                    await asyncio.Event().wait()
                    raise AssertionError("unreachable")

                async def send(message: Message) -> None:
                    sent.append(message)

                await asyncio.wait_for(authenticated(scope, receive, send), timeout=10)
                status = next(message["status"] for message in sent if message["type"] == "http.response.start")
                data = b"".join(message.get("body", b"") for message in sent if message["type"] == "http.response.body")
                return status, json.loads(data)

            assert (await rpc(None, "tools/list"))[0] == 401
            assert (await rpc("X" * 43, "tools/list"))[0] == 401
            catalogs = await asyncio.gather(*(rpc(char * 43, "tools/list") for char in "ABC"))
            assert all(status == 200 for status, _ in catalogs)
            names = [{tool["name"] for tool in payload["result"]["tools"]} for _, payload in catalogs]
            assert names == [
                {"server_health", "discover_tool_domains", "write_file"},
                {"server_health"}, {"discover_tool_domains"},
            ]
            status, payload = await rpc("B" * 43, "tools/call", {"name": "write_file", "arguments": {"value": "denied"}})
            assert status == 200
            assert "error" in payload or payload["result"]["isError"]
            assert writes == []
            status, _ = await rpc("A" * 43, "tools/call", {"name": "write_file", "arguments": {"value": "allowed"}})
            assert status == 200 and writes == ["allowed"]
            status, health = await rpc("B" * 43, "tools/call", {"name": "server_health", "arguments": {}})
            assert status == 200 and not health["result"].get("isError", False)
        assert await server.list_tools() == []

    asyncio.run(exercise())


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.0.2.1", "localhost.example"])
def test_direct_http_rejects_non_loopback_before_launch(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import main

    def unexpected(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Non-loopback HTTP must be rejected before creating runtime state or binding.")

    monkeypatch.setattr(main, "ensure_runtime_dirs", unexpected)
    monkeypatch.setattr(main.mcp, "run", unexpected)
    with pytest.raises(SystemExit) as exc:
        main.main(["--transport", "streamable-http", "--host", host])
    assert exc.value.code == 2

def test_deeply_nested_policy_is_a_controlled_configuration_error(tmp_path: Path) -> None:
    path = tmp_path / "clients.json"
    path.write_text("[" * 4000 + "]" * 4000, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid client authorization configuration"):
        ClientAuthPolicy.load(path)


def test_policy_rejects_non_regular_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Invalid client authorization configuration"):
        ClientAuthPolicy.load(tmp_path)


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")
def test_policy_rejects_group_or_world_writable_credentials(tmp_path: Path) -> None:
    path = tmp_path / "clients.json"
    path.write_text(json.dumps({"clients": [_entry("owner", "A" * 43, "owner")]}), encoding="utf-8")
    path.chmod(0o666)
    with pytest.raises(ValueError, match="Invalid client authorization configuration"):
        ClientAuthPolicy.load(path)
    path.chmod(0o600)
    assert ClientAuthPolicy.load(path).credentials


def test_policy_rejects_linked_credentials(tmp_path: Path) -> None:
    target = tmp_path / "target.json"
    target.write_text(json.dumps({"clients": [_entry("owner", "A" * 43, "owner")]}), encoding="utf-8")
    link = tmp_path / "clients.json"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(ValueError, match="Invalid client authorization configuration"):
        ClientAuthPolicy.load(link)

@pytest.mark.parametrize("generation", [None, "", "   "])
def test_reviewed_host_rejects_missing_recovery_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generation: str | None,
) -> None:
    from dataclasses import replace

    import main

    policy = tmp_path / "clients.json"
    policy.write_text(json.dumps({"clients": [_entry("owner", "A" * 43, "owner")]}), encoding="utf-8")
    monkeypatch.setattr(main, "SETTINGS", replace(main.SETTINGS, interaction_preview_enabled=True, extensions_enabled=False))
    if generation is None:
        monkeypatch.delenv("MCP_RUNTIME_GENERATION_ID", raising=False)
    else:
        monkeypatch.setenv("MCP_RUNTIME_GENERATION_ID", generation)

    def unexpected(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Missing durable recovery must be rejected before reviewed host startup.")

    monkeypatch.setattr(main, "ensure_runtime_dirs", unexpected)
    from tools.interaction.reviewed_host import ReviewedHostCatalog
    monkeypatch.setattr(ReviewedHostCatalog, "load", unexpected)
    with pytest.raises(SystemExit) as exc:
        main.main(["--transport", "streamable-http", "--client-auth-file", str(policy),
                   "--reviewed-interaction-host-file", str(tmp_path / "reviewed.json"), "--check"])
    assert exc.value.code == 2

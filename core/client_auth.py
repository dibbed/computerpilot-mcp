"""Opt-in local HTTP bearer identity for explicitly provisioned clients."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from core.state_paths import unlinked_regular_file

# Deliberately exclude file reads, process control, jobs, workflows, browser
# sessions and external dispatch from limited clients. Those require a
# separate resource-ownership model, not just a tool-level allowlist.
OBSERVER_CLIENT_TOOLS = frozenset({
    "server_health", "discover_tool_domains", "recommend_tools",
    "execution_candidates", "execution_recommend",
})
_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_TOKEN = re.compile(rb"[A-Za-z0-9_-]{43}")
_SCOPE_KEY = "computerpilot.authenticated_client"


@dataclass(frozen=True, slots=True)
class ClientIdentity:
    client_id: str
    tools: frozenset[str] | None

    def allows(self, tool: str) -> bool:
        return self.tools is None or tool in self.tools


@dataclass(frozen=True, slots=True)
class _Credential:
    identity: ClientIdentity
    digest: str


@dataclass(frozen=True, slots=True)
class ClientAuthPolicy:
    credentials: tuple[_Credential, ...]

    @classmethod
    def load(cls, path: Path) -> ClientAuthPolicy:
        try:
            raw = _read_policy_file(path)
            if len(raw) > 65536:
                raise ValueError
            data = json.loads(raw, object_pairs_hook=_unique_keys)
            if not isinstance(data, dict) or set(data) != {"clients"}:
                raise ValueError
            entries = data["clients"]
            if not isinstance(entries, list) or not 1 <= len(entries) <= 128:
                raise ValueError
            credentials = tuple(_parse_entry(entry) for entry in entries)
            if len({item.identity.client_id for item in credentials}) != len(credentials):
                raise ValueError
            if len({item.digest for item in credentials}) != len(credentials):
                raise ValueError
            return cls(credentials)
        except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
            # Do not expose malformed file contents or credentials.
            raise ValueError("Invalid client authorization configuration.") from None

    def authenticate(self, headers: list[tuple[bytes, bytes]]) -> ClientIdentity | None:
        values = [value for key, value in headers if key.lower() == b"authorization"]
        if len(values) != 1:
            return None
        scheme, separator, token = values[0].partition(b" ")
        if scheme.lower() != b"bearer" or separator != b" " or not _TOKEN.fullmatch(token):
            return None
        digest = hashlib.sha256(token).hexdigest()
        match = None
        for item in self.credentials:
            if hmac.compare_digest(digest, item.digest):
                match = item.identity
        return match


def _read_policy_file(path: Path) -> bytes:
    """Bound reads to a regular, nonlinked file; POSIX writers must be trusted.

    The containing directory must also be protected by the operator. Windows
    ACLs are not inferred from POSIX mode bits.
    """
    if not unlinked_regular_file(path):
        raise ValueError
    before = path.lstat()
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as source:
        opened = os.fstat(source.fileno())
        if not stat.S_ISREG(opened.st_mode) or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise ValueError
        if os.name == "posix" and opened.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise ValueError
        return source.read(65537)


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _parse_entry(entry: Any) -> _Credential:
    if not isinstance(entry, dict) or not {"client_id", "token_sha256", "role"} <= entry.keys():
        raise ValueError
    if not entry.keys() <= {"client_id", "token_sha256", "role", "tools"}:
        raise ValueError
    client_id, digest, role = entry["client_id"], entry["token_sha256"], entry["role"]
    if not isinstance(client_id, str) or not _CLIENT_ID.fullmatch(client_id):
        raise ValueError
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise ValueError
    if role == "owner" and "tools" not in entry:
        return _Credential(ClientIdentity(client_id, None), digest)
    if role != "observer":
        raise ValueError
    tools = entry.get("tools", sorted(OBSERVER_CLIENT_TOOLS))
    if not isinstance(tools, list) or not tools or not all(isinstance(tool, str) for tool in tools):
        raise ValueError
    allowed = frozenset(tools)
    if len(allowed) != len(tools) or not allowed <= OBSERVER_CLIENT_TOOLS:
        raise ValueError
    return _Credential(ClientIdentity(client_id, allowed), digest)


CURRENT_CLIENT: ContextVar[ClientIdentity | None] = ContextVar("computerpilot_client", default=None)


def request_identity(request: object) -> ClientIdentity | None:
    if isinstance(request, Request):
        identity = request.scope.get(_SCOPE_KEY)
        if isinstance(identity, ClientIdentity):
            return identity
    return None


class ClientAuthMiddleware:
    """Authenticate HTTP before parsing the MCP body; carry verified identity in ASGI scope."""

    def __init__(self, app: ASGIApp, policy: ClientAuthPolicy) -> None:
        self.app = app
        self.policy = policy

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        identity = self.policy.authenticate(list(scope.get("headers", [])))
        if identity is None:
            response = JSONResponse(
                {"error": "authentication_required"}, status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        verified_scope = dict(scope)
        verified_scope[_SCOPE_KEY] = identity
        await self.app(verified_scope, receive, send)

from __future__ import annotations

import errno
from http.server import BaseHTTPRequestHandler
from typing import Any

import interaction_fixture_http as fixture
import pytest


def test_browser_fixture_reserves_high_loopback_port() -> None:
    with fixture.browser_fixture_server(BaseHTTPRequestHandler) as server:
        assert server.server_address[0] == "127.0.0.1"
        assert 49152 <= server.server_port <= 65534


def test_fixture_retries_only_bind_collisions(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int]] = []
    sentinel = object()

    def bind(address: tuple[str, int], handler: Any) -> Any:
        calls.append(address)
        if len(calls) == 1:
            raise OSError(errno.EADDRINUSE, "occupied")
        return sentinel

    monkeypatch.setattr(fixture, "ThreadingHTTPServer", bind)
    assert fixture.browser_fixture_server(BaseHTTPRequestHandler) is sentinel
    assert len(calls) == 2
    assert all(host == "127.0.0.1" and 49152 <= port <= 65534 for host, port in calls)


def test_fixture_propagates_unexpected_socket_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def bind(address: Any, handler: Any) -> Any:
        raise OSError(errno.EINVAL, "invalid socket")

    monkeypatch.setattr(fixture, "ThreadingHTTPServer", bind)
    with pytest.raises(OSError, match="invalid socket"):
        fixture.browser_fixture_server(BaseHTTPRequestHandler)

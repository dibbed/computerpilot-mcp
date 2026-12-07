from __future__ import annotations

from typing import Any

import pytest

from scripts import tunnel_auth_acceptance as acceptance


@pytest.mark.parametrize("url", ["http://example.test:80/mcp", "https://127.0.0.1:1234/mcp", "http://127.0.0.1/mcp"])
def test_acceptance_rejects_non_fixture_endpoints(url: str) -> None:
    with pytest.raises(ValueError, match="loopback"):
        acceptance.rpc(url)


def test_matrix_fails_when_proxy_inherits_probe_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = {name: name for name in ("owner", "observer", "invalid")}

    def rpc(url: str, tokens: tuple[str, ...] = ()) -> dict[str, Any]:
        names = ["server_health", "create_file"] if tokens == ("owner",) else ["server_health"]
        return {"status": 200, "names": names, "denied": False}

    monkeypatch.setattr(acceptance, "rpc", rpc)
    with pytest.raises(RuntimeError, match="missing"):
        acceptance.identity_matrix("http://127.0.0.1:1234/mcp", tokens, 2)


def test_matrix_fails_when_duplicate_headers_select_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = {name: name for name in ("owner", "observer", "invalid")}

    def rpc(url: str, tokens: tuple[str, ...] = ()) -> dict[str, Any]:
        if not tokens or tokens == ("invalid",):
            return {"status": 401, "names": [], "denied": True}
        names = ["server_health"] if tokens == ("observer",) else ["server_health", "create_file"]
        return {"status": 200, "names": names, "denied": False}

    monkeypatch.setattr(acceptance, "rpc", rpc)
    with pytest.raises(RuntimeError, match="duplicate"):
        acceptance.identity_matrix("http://127.0.0.1:1234/mcp", tokens, 2)

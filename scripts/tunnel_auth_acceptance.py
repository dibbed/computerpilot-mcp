"""Opt-in local tunnel bearer acceptance; no production credentials or state."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psutil

ROOT = Path(__file__).resolve().parents[1]


def fixture_environment() -> dict[str, str]:
    blocked = ("MCP_", "COMPUTERPILOT_", "TUNNEL_", "CONTROL_PLANE_", "OPENAI_", "HARPOON_",
               "CLOUDFLARED_", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(blocked)}
    env["NO_PROXY"] = "127.0.0.1,localhost"
    return env


def rpc(url: str, tokens: tuple[str, ...] = (), *, method: str = "tools/list",
        params: dict[str, Any] | None = None) -> dict[str, Any]:
    address = urlsplit(url)
    if address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port or address.username:
        raise ValueError("Acceptance permits only explicit IPv4 loopback endpoints.")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    client = http.client.HTTPConnection(address.hostname, address.port, timeout=10)
    try:
        client.putrequest("POST", address.path or "/")
        for key, value in {
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-11-25", "Content-Length": str(len(body)),
        }.items():
            client.putheader(key, value)
        for token in tokens:
            client.putheader("Authorization", "Bearer " + token)
        client.endheaders(body)
        response = client.getresponse()
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise RuntimeError("Acceptance response exceeded fixture budget.")
        if response.status != 200:
            return {"status": response.status, "names": [], "denied": True, "ok": False}
        payload = json.loads(raw)
        result = payload.get("result") or {}
        denied = bool(payload.get("error") or result.get("isError"))
        return {"status": 200, "names": [t["name"] for t in result.get("tools", [])],
                "denied": denied, "ok": not denied and bool(result.get("structuredContent", {}).get("ok", False))}
    finally:
        client.close()


@contextmanager
def process(args: list[str], env: dict[str, str], cwd: Path) -> Iterator[subprocess.Popen[bytes]]:
    child = subprocess.Popen(args, env=env, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield child
    finally:
        if child.poll() is None:
            try:
                owned = psutil.Process(child.pid)
                descendants = owned.children(recursive=True)
                for proc in reversed(descendants):
                    try:
                        proc.terminate()
                    except psutil.NoSuchProcess:
                        pass
                _, alive = psutil.wait_procs(descendants, timeout=5)
                for proc in alive:
                    try:
                        proc.kill()
                    except psutil.NoSuchProcess:
                        pass
                _, alive = psutil.wait_procs(alive, timeout=5)
                if alive:
                    raise RuntimeError("Fixture child cleanup was incomplete.")
            except psutil.NoSuchProcess:
                pass
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=5)


def wait_direct(server: subprocess.Popen[bytes], url: str) -> None:
    for _ in range(60):
        if server.poll() is not None:
            break
        try:
            if rpc(url)["status"] == 401:
                return
        except OSError:
            pass
        time.sleep(0.2)
    raise RuntimeError("Authenticated loopback fixture did not become ready.")


def wait_proxy(proxy: subprocess.Popen[bytes], connection_file: Path) -> str:
    for _ in range(120):
        if connection_file.is_file():
            return str(json.loads(connection_file.read_text(encoding="utf-8"))["mcp_url"])
        if proxy.poll() is not None:
            break
        time.sleep(0.2)
    raise RuntimeError("Local tunnel proxy did not become ready.")


def identity_matrix(url: str, tokens: dict[str, str], owner_count: int) -> list[dict[str, Any]]:
    requests = {
        "missing": (), "invalid": (tokens["invalid"],), "owner": (tokens["owner"],),
        "observer": (tokens["observer"],), "duplicate": (tokens["owner"], tokens["observer"]),
    }

    def check(role: str) -> dict[str, Any]:
        result = rpc(url, requests[role])
        return {"role": role, "status": result["status"], "tool_count": len(result["names"]),
                "observer_exact": result["names"] == ["server_health"], "denied": result["denied"]}

    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = list(pool.map(check, requests))
    by_role = {row["role"]: row for row in rows}
    for role in ("missing", "invalid", "duplicate"):
        if not by_role[role]["denied"] or by_role[role]["tool_count"] != 0:
            raise RuntimeError(f"Tunnel failed to reject {role} credentials.")
    if by_role["owner"]["tool_count"] != owner_count or by_role["owner"]["status"] != 200:
        raise RuntimeError("Owner catalogue differed through the tunnel.")
    if not by_role["observer"]["observer_exact"] or by_role["observer"]["status"] != 200:
        raise RuntimeError("Observer catalogue differed through the tunnel.")
    return rows


def verify_calls(url: str, tokens: dict[str, str], root: Path) -> dict[str, bool]:
    marker = root / "synthetic.txt"
    args = {"name": "create_file", "arguments": {"path": str(marker), "content": "synthetic fixture"}}
    denied = rpc(url, (tokens["observer"],), method="tools/call", params=args)
    if not denied["denied"] or marker.exists():
        raise RuntimeError("Observer mutation was not denied before the effect.")
    allowed = rpc(url, (tokens["owner"],), method="tools/call", params=args)
    if not allowed["ok"] or not marker.is_file() or marker.read_text(encoding="utf-8") != "synthetic fixture":
        raise RuntimeError("Owner synthetic mutation failed.")
    health = rpc(url, (tokens["observer"],), method="tools/call", params={"name": "server_health", "arguments": {}})
    if not health["ok"]:
        raise RuntimeError("Observer allowed health call failed.")
    return {"observer_mutation_denied": True, "owner_effect_verified": True, "observer_health_verified": True}


def run(binary: Path) -> dict[str, Any]:
    binary = binary.resolve(strict=True)
    source = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise ValueError("Acceptance requires a clean source checkout.")
    env = fixture_environment()
    with tempfile.TemporaryDirectory(prefix="computerpilot-tunnel-acceptance-") as name:
        root = Path(name)
        tokens = {role: secrets.token_urlsafe(32) for role in ("owner", "observer", "probe", "invalid")}
        policy = root / "clients.json"
        entries = [
            {"client_id": role, "role": "owner" if role == "owner" else "observer",
             **({} if role == "owner" else {"tools": ["server_health"]}),
             "token_sha256": hashlib.sha256(tokens[role].encode()).hexdigest()}
            for role in ("owner", "observer", "probe")
        ]
        policy.write_text(json.dumps({"clients": entries}), encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}/mcp"
        server_env = {
            **env, "MCP_RUNTIME_STATE_DIR": str(root / "state"), "MCP_RUNTIME_MEMORY_DIR": str(root / "memory"),
            "MCP_STATE_DIR": str(root / "tunnel"), "MCP_TOOL_PROFILE": "full", "MCP_EXTENSIONS_ENABLED": "0",
            "MCP_AUTHORITY_MODE": "split", "MCP_NATIVE_READ_BATCH_ENABLED": "0", "MCP_LSP_PERSISTENT_ENABLED": "0",
        }
        args = [sys.executable, "main.py", "--transport", "streamable-http", "--host", "127.0.0.1",
                "--port", str(port), "--client-auth-file", str(policy)]
        with process(args, server_env, ROOT) as server:
            wait_direct(server, url)
            owner_count = len(rpc(url, (tokens["owner"],))["names"])
            if owner_count <= 1 or rpc(url, (tokens["observer"],))["names"] != ["server_health"]:
                raise RuntimeError("Direct fixture authorization failed.")
            proxy_env = {
                **env, "MCP_DISCOVERY_EXTRA_HEADERS": "Authorization: env:CP_PROBE_AUTH",
                "CP_PROBE_AUTH": "Bearer " + tokens["probe"], "MCP_OAUTH_DISCOVERY": "disabled",
            }
            info = root / "connection.json"
            proxy_args = [str(binary), "dev", "proxy", "--backend", "go", "--mcp-server-url", url,
                          "--listen", "127.0.0.1:0", "--url-file", str(info), "--duration", "90s",
                          "--readiness-timeout", "20s"]
            with process(proxy_args, proxy_env, root) as proxy:
                target = wait_proxy(proxy, info)
                rows = identity_matrix(target, tokens, owner_count)
                calls = verify_calls(target, tokens, root)
                repeated = identity_matrix(target, tokens, owner_count)
    return {
        "ok": True, "scope": "local in-memory tunnel proxy; not hosted acceptance",
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "source_commit": source, "source_dirty": False,
        "owner_tool_count": owner_count, "concurrent_identity_matrix": rows,
        "reconnect_matrix": repeated, **calls,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path, help="Trusted, locally verified tunnel-client executable")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = run(args.binary)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
        out.write("\n")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

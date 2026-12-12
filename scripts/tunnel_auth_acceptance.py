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
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psutil

ROOT = Path(__file__).resolve().parents[1]
PREVIEW_TOOLS = frozenset({
    "interaction_open", "interaction_observe", "interaction_query", "interaction_find",
    "interaction_act", "interaction_verify", "interaction_run", "interaction_close",
})


def verify_preview_catalog(names: list[str]) -> None:
    interaction = [name for name in names if name.startswith("interaction_")]
    if set(interaction) != PREVIEW_TOOLS or len(interaction) != len(PREVIEW_TOOLS):
        raise RuntimeError("Preview catalogue must contain exactly the eight public interaction tools.")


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
        content = result.get("structuredContent") or {}
        return {"status": 200, "names": [t["name"] for t in result.get("tools", [])],
                "denied": denied, "ok": not denied and bool(content.get("ok", False)),
                "content": content}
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


def identity_matrix(
    url: str, tokens: dict[str, str], owner_count: int, *, owner_names: set[str] | None = None,
) -> list[dict[str, Any]]:
    requests = {
        "missing": (), "invalid": (tokens["invalid"],), "owner": (tokens["owner"],),
        "observer": (tokens["observer"],), "duplicate": (tokens["owner"], tokens["observer"]),
    }

    def check(role: str) -> dict[str, Any]:
        result = rpc(url, requests[role])
        if role == "owner" and owner_names is not None and set(result["names"]) != owner_names:
            raise RuntimeError("Owner catalogue differed through the tunnel.")
        return {"role": role, "status": result["status"], "tool_count": len(result["names"]),
                "observer_exact": result["names"] == ["server_health"], "denied": result["denied"]}

    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = list(pool.map(check, requests))
    by_role = {row["role"]: row for row in rows}
    for role in ("missing", "invalid", "duplicate"):
        if by_role[role]["status"] != 401 or not by_role[role]["denied"] or by_role[role]["tool_count"] != 0:
            raise RuntimeError(f"Tunnel failed to reject {role} credentials.")
    if (by_role["owner"]["tool_count"] != owner_count or by_role["owner"]["status"] != 200
            or by_role["owner"]["denied"]):
        raise RuntimeError("Owner catalogue differed through the tunnel.")
    if (not by_role["observer"]["observer_exact"] or by_role["observer"]["status"] != 200
            or by_role["observer"]["denied"]):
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
    recovery = health.get("content", {}).get("operation_recovery") or {}
    if recovery.get("enabled") is not True or recovery.get("pending_count") != 0 or recovery.get("uncertain_count") != 0:
        raise RuntimeError("Fixture recovery journal is unavailable or has unresolved operations.")
    return {"observer_mutation_denied": True, "owner_effect_verified": True, "observer_health_verified": True,
            "recovery_enabled_and_settled": True}


def verify_preview(url: str, tokens: dict[str, str]) -> dict[str, Any]:
    """Exercise all eight public routes using a synthetic page, never self-approve."""
    from scripts.interaction_backend_benchmark import loopback_server
    from scripts.interaction_benchmark import Handler

    Handler.events = []
    fixture = loopback_server()
    worker = threading.Thread(target=fixture.serve_forever, daemon=True)
    worker.start()
    surface: dict[str, Any] | None = None

    def call(name: str, args: dict[str, Any], role: str = "owner") -> dict[str, Any]:
        return rpc(url, (tokens[role],), method="tools/call", params={"name": name, "arguments": args})

    def success(name: str, args: dict[str, Any]) -> dict[str, Any]:
        result = call(name, args)
        if result["status"] != 200 or not result["ok"]:
            raise RuntimeError(f"Preview {name} did not succeed: {result.get('content', {}).get('error', 'unknown')}")
        return dict(result["content"])

    def denied(name: str, args: dict[str, Any], error: str, role: str = "owner") -> None:
        result = call(name, args, role)
        if result["status"] != 200 or result["ok"] or result.get("content", {}).get("error") != error:
            raise RuntimeError(f"Preview {name} did not return expected denial: {error}")

    try:
        verify_preview_catalog(rpc(url, (tokens["owner"],))["names"])
        opened = success("interaction_open", {"request": {"url": f"http://127.0.0.1:{fixture.server_port}/"}})
        surface = opened["surface"]
        observe_args = {"surface": surface}
        denied("interaction_observe", observe_args, "interaction_wrong_owner", "other")
        observer = call("interaction_observe", observe_args, "observer")
        if observer["ok"] or not observer["denied"]:
            raise RuntimeError("Observer unexpectedly accessed interaction preview.")
        locator = {"role": "button", "name": "Submit"}
        plan = {"steps": [{"kind": "read", "surface": "page", "locator": locator, "output": "button"}]}
        read = success("interaction_run", {"plan": plan, "surfaces": {"page": surface}})
        if read["result"]["reads"] != [{"output": "button", "text": "Submit"}]:
            raise RuntimeError("Preview read plan returned unexpected fixture data.")
        observation = success("interaction_observe", observe_args)["observation"]
        target_args = {"surface": surface, "snapshot_id": observation["snapshot_id"], "locator": locator}
        page = success("interaction_query", target_args)["page"]
        if page["total_matches"] != 1 or page["nodes"][0]["name"] != "Submit":
            raise RuntimeError("Preview query did not locate the exact synthetic button.")
        target = success("interaction_find", target_args)["target"]
        request = {"request_id": uuid.uuid4().hex, "target": target, "verb": "click",
                   "expected": {"locator": {"identifier": "result"}, "property": "text", "equals": "Verified: "}}
        args = {"request": request}
        denied("interaction_verify", args, "interaction_receipt_not_found")
        denied("interaction_act", args, "interaction_approval_required")
        mutation = {"steps": [{"kind": "act", "surface": "page", "locator": locator,
                               "verb": "click", "expected": {"locator": {"identifier": "result"},
                               "property": "text", "equals": {"kind": "literal", "text": "Verified: "}}}]}
        denied("interaction_run", {"plan": mutation, "surfaces": {"page": surface}}, "interaction_approval_required")
        if Handler.events:
            raise RuntimeError("Unapproved action produced a synthetic effect.")
        closed = success("interaction_close", observe_args)
        if closed.get("closed") is not True:
            raise RuntimeError("Preview surface did not close.")
        surface = None
        return {"tools_exercised": sorted(PREVIEW_TOOLS), "read_plan_verified": True,
                "cross_owner_denied": True, "observer_denied": True, "unapproved_action_denied": True,
                "missing_receipt_denied": True, "mutation_plan_denied": True, "effects": len(Handler.events),
                "surface_closed": True}
    finally:
        try:
            if surface is not None:
                success("interaction_close", {"surface": surface})
        finally:
            fixture.shutdown()
            fixture.server_close()
            worker.join(timeout=5)
            if worker.is_alive():
                raise RuntimeError("Preview fixture worker did not stop.")


def run(binary: Path, *, preview: bool = False) -> dict[str, Any]:
    binary = binary.resolve(strict=True)
    source = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise ValueError("Acceptance requires a clean source checkout.")
    env = fixture_environment()
    with tempfile.TemporaryDirectory(prefix="computerpilot-tunnel-acceptance-") as name:
        root = Path(name)
        tokens = {role: secrets.token_urlsafe(32) for role in ("owner", "other", "observer", "probe", "invalid")}
        policy = root / "clients.json"
        entries = [
            {"client_id": role, "role": "owner" if role in {"owner", "other"} else "observer",
             **({} if role in {"owner", "other"} else {"tools": ["server_health"]}),
             "token_sha256": hashlib.sha256(tokens[role].encode()).hexdigest()}
            for role in ("owner", "other", "observer", "probe")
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
            "MCP_RUNTIME_GENERATION_ID": uuid.uuid4().hex,
        }
        if preview:
            server_env["MCP_INTERACTION_PREVIEW"] = "1"
        args = [sys.executable, "main.py", "--transport", "streamable-http", "--host", "127.0.0.1",
                "--port", str(port), "--client-auth-file", str(policy)]
        with process(args, server_env, ROOT) as server:
            wait_direct(server, url)
            names = rpc(url, (tokens["owner"],))["names"]
            owner_count = len(names)
            if owner_count != len(set(names)):
                raise RuntimeError("Duplicate owner tools in direct fixture.")
            if preview:
                verify_preview_catalog(names)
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
                rows = identity_matrix(target, tokens, owner_count, owner_names=set(names))
                calls = verify_calls(target, tokens, root)
                preview_report = verify_preview(target, tokens) if preview else None
                repeated = identity_matrix(target, tokens, owner_count, owner_names=set(names))
    return {
        "ok": True, "scope": "local in-memory tunnel proxy; not hosted acceptance",
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "source_commit": source, "source_dirty": False,
        "owner_tool_count": owner_count, "concurrent_identity_matrix": rows,
        "reconnect_matrix": repeated, "preview": preview_report, **calls,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path, help="Trusted, locally verified tunnel-client executable")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--preview", action="store_true", help="Exercise the isolated browser preview routes.")
    args = parser.parse_args()
    report = run(args.binary, preview=args.preview)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
        out.write("\n")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

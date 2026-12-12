"""ComputerPilot MCP cross-platform computer-use and developer-automation entrypoint."""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from starlette.requests import Request
from starlette.responses import Response

from core.client_auth import ClientAuthMiddleware, ClientAuthPolicy
from core.config import SETTINGS, ensure_runtime_dirs
from core.extensions.bridge import ExtensionMCPServer
from core.registry import create_server

if sys.version_info < (3, 11):  # noqa: UP036 - direct launch must reject unsupported interpreters
    raise SystemExit("ComputerPilot MCP requires Python 3.11 or newer.")

mcp = create_server()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ComputerPilot MCP Server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="stdio for Secure MCP Tunnel; streamable-http for direct local use.",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--path", default="/mcp")
    parser.add_argument(
        "--client-auth-file", type=Path, help="Require locally provisioned bearer identities for direct loopback HTTP.",
    )
    parser.add_argument("--reviewed-interaction-host-file", type=Path,
                        help="Explicit local reviewed catalog and console approval for authenticated interaction preview.")
    parser.add_argument("--check", action="store_true", help="Run startup checks and exit.")
    return parser


async def _check(server: ExtensionMCPServer | None = None) -> dict[str, object]:
    tools = await (server if server is not None else mcp).list_tools()
    return {
        "ok": True,
        "server": SETTINGS.server_name,
        "version": SETTINGS.version,
        "tool_count": len(tools),
        "unique_tool_names": len({tool.name for tool in tools}) == len(tools),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if SETTINGS.authority_mode != "split" and (
        SETTINGS.authority_mode != "unified-preview" or args.transport != "stdio" or SETTINGS.extensions_enabled
    ):
        parser.error("Unified authority preview supports isolated stdio only, without external extensions.")
    if args.transport == "streamable-http":
        try:
            loopback = ipaddress.ip_address(args.host).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            parser.error("Direct HTTP requires a numeric loopback address; use Secure Tunnel for remote access.")
    policy = None
    if args.client_auth_file is not None:
        if args.transport != "streamable-http" or args.host != "127.0.0.1":
            parser.error("Client authorization requires direct IPv4 loopback streamable HTTP.")
        if SETTINGS.extensions_enabled:
            parser.error("Client authorization mode does not support external extensions.")
        try:
            policy = ClientAuthPolicy.load(args.client_auth_file)
        except ValueError as exc:
            parser.error(str(exc))
    server = mcp
    if args.reviewed_interaction_host_file is not None:
        if policy is None or args.transport != "streamable-http" or not SETTINGS.interaction_preview_enabled:
            parser.error("Reviewed interaction host requires authenticated loopback HTTP and explicit interaction preview.")
        if not os.environ.get("MCP_RUNTIME_GENERATION_ID", "").strip():
            parser.error("Reviewed interaction host requires durable recovery in a dedicated state directory.")
        if not args.check and (not sys.stdin.isatty() or not sys.stderr.isatty()):
            parser.error("Reviewed interaction host requires a separate local operator console.")
        from tools.interaction.reviewed_host import ConsoleReview, ReviewedHost, ReviewedHostCatalog

        try:
            catalog = ReviewedHostCatalog.load(args.reviewed_interaction_host_file)
        except ValueError as exc:
            parser.error(str(exc))
        # Callbacks resolve only the server that is actually run below.
        host = ReviewedHost(catalog, ConsoleReview(), lambda: getattr(server, "interaction_engine", None))
        server = create_server(interaction_host_approve=host.approve, interaction_host_desktop=host.desktop,
                               interaction_host_goal=host.goal)
    ensure_runtime_dirs()
    if args.check:
        print(json.dumps(asyncio.run(_check(server if isinstance(server, ExtensionMCPServer) else None)), separators=(",", ":")))
        return 0
    if args.transport == "stdio":
        server.run(transport="stdio")
    else:
        readiness_path = os.environ.get("MCP_LOCAL_HTTP_READY_PATH")
        generation = os.environ.get("MCP_RUNTIME_GENERATION_ID")
        if args.host == "127.0.0.1" and readiness_path and generation:
            @server.custom_route(readiness_path, methods=["HEAD"], include_in_schema=False)
            async def local_readiness(_request: Request) -> Response:
                return Response(status_code=204, headers={"X-ComputerPilot-Generation": generation})

        if policy is not None:
            import uvicorn

            if not isinstance(server, ExtensionMCPServer):
                raise RuntimeError("Client authorization requires the ComputerPilot MCP server.")
            server.client_auth_required = True
            app = server.streamable_http_app(
                host=args.host, streamable_http_path=args.path,
                json_response=True, stateless_http=True, max_request_body_size=2 * 1024 * 1024,
            )
            uvicorn.run(ClientAuthMiddleware(app, policy), host=args.host, port=args.port, log_level="warning")
            return 0
        server.run(
            transport="streamable-http",
            host=args.host,
            port=args.port,
            streamable_http_path=args.path,
            json_response=True,
            stateless_http=True,
            max_request_body_size=2 * 1024 * 1024,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

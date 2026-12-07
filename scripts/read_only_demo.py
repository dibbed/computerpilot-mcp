"""Verify the synthetic fixture through a running local MCP endpoint."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from mcp import Client


async def run(port: int) -> dict[str, object]:
    fixture = Path(__file__).resolve().parents[1] / "docs" / "examples" / "demo.txt"
    async with Client(f"http://127.0.0.1:{port}/mcp", read_timeout_seconds=10) as client:
        listing = await client.list_tools()
        if "read_file" not in {tool.name for tool in listing.tools}:
            raise RuntimeError("The active catalog does not expose read_file.")
        response = await client.call_tool(
            "read_file", {"path": str(fixture), "max_chars": 12}
        )
        payload = response.structured_content
        if not isinstance(payload, dict) or not payload.get("ok"):
            raise RuntimeError("The fixture read failed.")
        if payload.get("content") != "ComputerPilo" or payload.get("next_offset") != 12:
            raise RuntimeError("Unexpected fixture contents or continuation offset.")
        if payload.get("truncated") is not True:
            raise RuntimeError("Expected a bounded response.")
        return {"ok": True, "content": payload["content"], "truncated": True, "next_offset": 12}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Local loopback MCP port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    print(json.dumps(asyncio.run(run(args.port))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

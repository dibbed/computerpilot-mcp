"""Windows native desktop automation tools."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mcp.server import MCPServer


def register(mcp: MCPServer) -> None:
    from tools.desktop.registry import register as register_desktop

    register_desktop(mcp)

__all__ = ["register"]

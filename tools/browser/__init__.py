"""Lazy Playwright browser automation tools."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mcp.server import MCPServer


def register(mcp: MCPServer) -> None:
    from tools.browser.registry import register as register_browser

    register_browser(mcp)

__all__ = ["register"]

"""MCP server adapters exposing Magallan tools over standard stdio transport."""

from magallan.adapters.mcp.server import (
    MAGALLAN_MCP_INSTRUCTIONS,
    configure_stdio_streams,
    create_mcp_server,
    serve_mcp_stdio,
)

__all__ = [
    "MAGALLAN_MCP_INSTRUCTIONS",
    "configure_stdio_streams",
    "create_mcp_server",
    "serve_mcp_stdio",
]

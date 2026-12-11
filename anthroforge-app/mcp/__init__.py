"""AnthroForge MCP server package.

Per APP_BLUEPRINT §4, the MCP server contains no business logic of its own:
it is a thin client of the Core Service API (``core.build``) exposed over
line-delimited JSON-RPC 2.0 stdio transport (:mod:`mcp.server`).
"""

from .server import call_tool, describe_tools, handle_jsonrpc_message, list_tools, serve_stdio

__all__ = [
    "call_tool",
    "describe_tools",
    "handle_jsonrpc_message",
    "list_tools",
    "serve_stdio",
]

"""CLI entrypoint for ``python -m mcp`` (JSON-RPC 2.0 stdio transport)."""

from .server import serve_stdio

if __name__ == "__main__":
    raise SystemExit(serve_stdio())

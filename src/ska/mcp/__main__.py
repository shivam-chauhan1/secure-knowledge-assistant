"""Entry point: ``python -m ska.mcp`` serves the MCP_Server over HTTP."""
from __future__ import annotations

import asyncio
import os
import sys

import uvicorn

from ska.errors import ConfigurationError
from ska.mcp.server import create_app
from ska.service.bootstrap import bootstrap, start_readiness

DEFAULT_PORT = 8001


async def _serve() -> None:
    state = bootstrap()  # raises ConfigurationError: the service stops (Requirement 21.4)
    app = create_app(state)
    port = int(os.environ.get("MCP_PORT", DEFAULT_PORT))
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="info"))
    readiness = await start_readiness(state)  # keep a reference so it is not collected
    try:
        await server.serve()
    finally:
        state.stop()
        await asyncio.shield(readiness)


def main() -> int:
    try:
        asyncio.run(_serve())
    except ConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

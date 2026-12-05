"""
Windows-safe Uvicorn launcher for psycopg 3 AsyncConnectionPool + LangGraph,
with clean SIGTERM/SIGINT signal handling for graceful lifespan draining.
"""

from __future__ import annotations

import asyncio
import signal
import sys
import uvicorn


async def serve() -> None:
    config = uvicorn.Config(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        log_level="info",
    )
    server = uvicorn.Server(config)

    def _request_exit(*_args) -> None:
        server.should_exit = True

    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _request_exit)
            except (ValueError, OSError):
                pass

    await server.serve()


if __name__ == "__main__":
    if sys.platform == "win32":
        loop = asyncio.SelectorEventLoop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(serve())
        finally:
            loop.close()
    else:
        asyncio.run(serve())

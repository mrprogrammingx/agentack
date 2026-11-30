"""Run the API container: the public API, plus the internal app when it is configured.

    python -m app.api.serve --host 0.0.0.0 --port 8000

The public API (app.api.main) listens on --port, as `uvicorn --factory` did. When
AGENTACK_INTERNAL_SECRET is set, the internal app (app.api.internal) listens on
AGENTACK_INTERNAL_PORT (8002) in the same process. Compose publishes neither port in
production and only the public one locally, and the tunnel routes only the public one.

Both run in one event loop. Only the public server handles SIGTERM/SIGINT; when it stops,
the internal one stops too, and if the internal one fails (its port is taken), the public
one stops, so the container restarts instead of running half-configured.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
from collections.abc import Generator

import uvicorn

from app.api.internal import create_internal_app
from app.api.main import create_app
from app.applog import hide_query_strings, show_app_logs
from app.config import get_settings

logger = logging.getLogger("agentack.api")


class _InnerServer(uvicorn.Server):
    """Leaves signals to the public server (two servers can't both own the handlers)."""

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        yield


async def serve(public: uvicorn.Server, internal: uvicorn.Server | None) -> None:
    if internal is None:
        await public.serve()
        return
    inner = asyncio.create_task(internal.serve())

    def stop_public(_: asyncio.Task[None]) -> None:
        public.should_exit = True

    inner.add_done_callback(stop_public)
    try:
        await public.serve()
    finally:
        internal.should_exit = True
        with contextlib.suppress(Exception, SystemExit):
            await inner


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.api.serve", description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    settings = get_settings()
    show_app_logs()
    public = uvicorn.Server(uvicorn.Config(create_app(settings), host=args.host, port=args.port))
    internal = None
    if settings.internal_secret:
        internal_app = create_internal_app(settings)  # ValueError if the secret is too short
        internal = _InnerServer(uvicorn.Config(internal_app, host=args.host, port=settings.internal_port))
        logger.info("internal key endpoint on port %d", settings.internal_port)
    else:
        logger.info("internal key endpoint off (AGENTACK_INTERNAL_SECRET is not set)")
    hide_query_strings()  # again, after uvicorn.Config configured logging; both servers share the logger
    asyncio.run(serve(public, internal))


if __name__ == "__main__":
    main()

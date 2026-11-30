"""Make the app's own INFO log lines visible, and keep query strings out of access logs.

uvicorn configures only its own loggers, and the CLI configures none, so INFO lines from
"agentack.*" (startup recovery, trial keys, the purge) would be dropped. This prints them
to stderr, once per process. They still propagate, so a host's own logging config (or
pytest's caplog) sees them too.

uvicorn's access log writes each request's path with its query string, and the email
sign-in link (/auth/verify?token=...) carries its token there. hide_query_strings() puts a
filter on "uvicorn.access" that logs the path alone ("/auth/verify?…"). show_app_logs()
installs it, so every server that builds an app (python -m app.api.serve, and
uvicorn --factory, whose factory runs after uvicorn has configured logging) gets it.
"""

from __future__ import annotations

import logging

ACCESS_LOGGER = "uvicorn.access"


class HideQueryStrings(logging.Filter):
    """Cuts the query string from uvicorn access-log records, keeping the line.

    uvicorn logs '%s - "%s %s HTTP/%s" %d' with (client, method, path?query, version, status).
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "?" in args[2]:
            path = args[2].split("?", 1)[0] + "?…"
            record.args = (*args[:2], path, *args[3:])
        return True


def hide_query_strings() -> None:
    log = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, HideQueryStrings) for f in log.filters):
        log.addFilter(HideQueryStrings())


def show_app_logs() -> None:
    hide_query_strings()
    log = logging.getLogger("agentack")
    if not any(getattr(handler, "agentack", False) for handler in log.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        handler.agentack = True  # type: ignore[attr-defined]
        log.addHandler(handler)
    if log.level == logging.NOTSET:
        log.setLevel(logging.INFO)

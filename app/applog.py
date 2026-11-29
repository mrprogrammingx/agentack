"""Make the app's own INFO log lines visible.

uvicorn configures only its own loggers, and the CLI configures none, so INFO lines from
"agentack.*" (startup recovery, trial keys, the purge) would be dropped. This prints them
to stderr, once per process. They still propagate, so a host's own logging config (or
pytest's caplog) sees them too.
"""

from __future__ import annotations

import logging


def show_app_logs() -> None:
    log = logging.getLogger("agentack")
    if not any(getattr(handler, "agentack", False) for handler in log.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        handler.agentack = True  # type: ignore[attr-defined]
        log.addHandler(handler)
    if log.level == logging.NOTSET:
        log.setLevel(logging.INFO)

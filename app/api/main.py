"""API app factory. Run with: uvicorn --factory app.api.main:create_app"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.api import pages, trial
from app.api.errors import install_error_handlers
from app.api.routes import MAX_BODY_BYTES, router
from app.api.service import MAX_FILE_BYTES, MAX_FILES, MAX_SITES_PER_KEY, Clock, SiteService, system_clock
from app.api.trial import TrialKeys
from app.api.turnstile import TurnstileVerifier, Verifier
from app.config import Settings, get_settings
from app.storage import mime
from app.storage.layout import Layout
from app.ui.pages import api_landing


def _show_app_logs() -> None:
    """uvicorn configures only its own loggers, so INFO lines from "agentpages.*" (startup
    recovery, trial keys created and used) would be dropped. Print them to stderr, once.
    They still propagate, so a host's own logging config (or pytest's caplog) sees them."""
    log = logging.getLogger("agentpages")
    if not any(getattr(handler, "agentpages", False) for handler in log.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        handler.agentpages = True  # type: ignore[attr-defined]
        log.addHandler(handler)
    if log.level == logging.NOTSET:
        log.setLevel(logging.INFO)


def create_app(
    settings: Settings | None = None,
    *,
    clock: Clock = system_clock,
    turnstile: Verifier | None = None,
) -> FastAPI:
    """clock and turnstile are for tests: a fake clock, and a verifier that never calls
    Cloudflare. Trial keys are on only when TURNSTILE_SECRET_KEY is set."""
    settings = settings or get_settings()
    _show_app_logs()
    service = SiteService(Layout(settings.data_dir), settings.sites_base_url, clock)
    trial_keys = None
    if settings.turnstile_secret_key:
        verifier = turnstile or TurnstileVerifier(settings.turnstile_secret_key)
        trial_keys = TrialKeys(service, settings, verifier)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Creates sites/ and slugs/, then runs crash recovery before serving anything.
        await run_in_threadpool(service.recover)
        yield

    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
        lifespan=lifespan,
    )
    app.state.service = service
    app.state.trial_keys = trial_keys
    # HTML pages are built once here, from settings and the real limits.
    app.state.home_page = api_landing(
        settings.api_base_url,
        settings.sites_base_url,
        max_body_bytes=MAX_BODY_BYTES,
        max_file_bytes=MAX_FILE_BYTES,
        max_files=MAX_FILES,
        max_sites_per_key=MAX_SITES_PER_KEY,
        extensions=mime.CONTENT_TYPES,
        trial_key_minutes=settings.trial_key_ttl_minutes if trial_keys else None,
    )
    install_error_handlers(app)
    app.include_router(router)
    app.include_router(trial.router)
    app.include_router(pages.router)
    return app

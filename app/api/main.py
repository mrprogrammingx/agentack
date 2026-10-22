"""API app factory. Run with: uvicorn --factory app.api.main:create_app"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.api import pages
from app.api.errors import install_error_handlers
from app.api.routes import MAX_BODY_BYTES, router
from app.api.service import MAX_FILE_BYTES, MAX_FILES, MAX_SITES_PER_KEY, SiteService
from app.config import Settings, get_settings
from app.storage import mime
from app.storage.layout import Layout
from app.ui.pages import api_landing


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    service = SiteService(Layout(settings.data_dir), settings.sites_base_url)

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
    # HTML pages are built once here, from settings and the real limits.
    app.state.home_page = api_landing(
        settings.api_base_url,
        settings.sites_base_url,
        max_body_bytes=MAX_BODY_BYTES,
        max_file_bytes=MAX_FILE_BYTES,
        max_files=MAX_FILES,
        max_sites_per_key=MAX_SITES_PER_KEY,
        extensions=mime.CONTENT_TYPES,
    )
    install_error_handlers(app)
    app.include_router(router)
    app.include_router(pages.router)
    return app

"""API app factory. Run with: uvicorn --factory app.api.main:create_app"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.api.errors import install_error_handlers
from app.api.routes import router
from app.api.service import SiteService
from app.config import Settings, get_settings
from app.storage.layout import Layout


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
    install_error_handlers(app)
    app.include_router(router)
    return app

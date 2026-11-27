"""The API server's only HTML: a fixed set of routes served from in-memory bytes.

No static-files mount and no filesystem lookup by request path. GET and HEAD only; any
other method gets the usual JSON 405. These routes carry their own strict headers;
nothing is added to /v1 responses.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.exceptions import HTTPException

from app.ui import (
    ANALYTICS_JS_BYTES,
    ANALYTICS_SCRIPT,
    DASHBOARD_JS_BYTES,
    FAVICON_CACHE,
    FAVICONS,
    UI_CSS_BYTES,
    Analytics,
    analytics_sources,
)

PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
PAGE_HEADERS = {
    "Content-Security-Policy": PAGE_CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
}
HTML = "text/html; charset=utf-8"
CSS = "text/css; charset=utf-8"
JS = "text/javascript; charset=utf-8"

router = APIRouter()


def page_csp(analytics: Analytics, ga_only: bool = False) -> str:
    """PAGE_CSP plus the analytics hosts (GA4 only for the dashboard). Without analytics
    it is PAGE_CSP exactly."""
    extra = analytics_sources(analytics, ga_only)
    return (
        f"default-src 'none'; script-src 'self'{extra['script-src']}; style-src 'self'; "
        f"img-src 'self' data:{extra['img-src']}; connect-src 'self'{extra['connect-src']}; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


def static_response(request: Request, body: bytes, media_type: str, csp: str = PAGE_CSP) -> Response:
    """The page with its headers; HEAD gets the same headers and an empty body."""
    headers = {**PAGE_HEADERS, "Content-Security-Policy": csp, "Content-Length": str(len(body))}
    return Response(b"" if request.method == "HEAD" else body, media_type=media_type, headers=headers)


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def home(request: Request) -> Response:
    return static_response(request, request.app.state.home_page, HTML, request.app.state.home_csp)


@router.api_route("/ui.css", methods=["GET", "HEAD"], include_in_schema=False)
async def stylesheet(request: Request) -> Response:
    return static_response(request, UI_CSS_BYTES, CSS)


@router.api_route("/dashboard", methods=["GET", "HEAD"], include_in_schema=False)
async def dashboard(request: Request) -> Response:
    return static_response(request, request.app.state.dashboard_page, HTML, request.app.state.dashboard_csp)


@router.api_route("/dashboard.js", methods=["GET", "HEAD"], include_in_schema=False)
async def dashboard_script(request: Request) -> Response:
    return static_response(request, DASHBOARD_JS_BYTES, JS)


@router.api_route(ANALYTICS_SCRIPT, methods=["GET", "HEAD"], include_in_schema=False)
async def analytics_script(request: Request) -> Response:
    if not request.app.state.analytics.enabled:
        raise HTTPException(404)
    return static_response(request, ANALYTICS_JS_BYTES, JS)


def _favicon_route(path: str) -> None:
    body, media_type = FAVICONS[path]

    async def favicon(request: Request) -> Response:
        response = static_response(request, body, media_type)
        response.headers["Cache-Control"] = FAVICON_CACHE
        return response

    router.add_api_route(path, favicon, methods=["GET", "HEAD"], include_in_schema=False)


for _path in FAVICONS:
    _favicon_route(_path)

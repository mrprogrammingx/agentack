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
    OG_IMAGE_BYTES,
    OG_IMAGE_PATH,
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
# The public product pages and crawler files carry no per-visitor data, so caches and
# crawlers may keep them for a while; everything else stays no-store.
PUBLIC_PAGE_CACHE = "public, max-age=300"
PUBLIC_TEXT_CACHE = "public, max-age=3600"
HTML = "text/html; charset=utf-8"
TEXT = "text/plain; charset=utf-8"
XML = "application/xml; charset=utf-8"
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


def static_response(
    request: Request, body: bytes, media_type: str, csp: str = PAGE_CSP, cache: str = "no-store"
) -> Response:
    """The page with its headers; HEAD gets the same headers and an empty body."""
    headers = {**PAGE_HEADERS, "Content-Security-Policy": csp, "Content-Length": str(len(body)), "Cache-Control": cache}
    return Response(b"" if request.method == "HEAD" else body, media_type=media_type, headers=headers)


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def home(request: Request) -> Response:
    state = request.app.state
    return static_response(request, state.home_page, HTML, state.home_csp, PUBLIC_PAGE_CACHE)


@router.api_route("/docs", methods=["GET", "HEAD"], include_in_schema=False)
async def docs(request: Request) -> Response:
    state = request.app.state
    return static_response(request, state.docs_page, HTML, state.home_csp, PUBLIC_PAGE_CACHE)


def _text_route(path: str, attr: str, media_type: str) -> None:
    """A crawler file built at startup (app.state.<attr>)."""

    async def text_file(request: Request) -> Response:
        return static_response(request, getattr(request.app.state, attr), media_type, cache=PUBLIC_TEXT_CACHE)

    router.add_api_route(path, text_file, methods=["GET", "HEAD"], include_in_schema=False)


_text_route("/robots.txt", "robots_txt", TEXT)
_text_route("/sitemap.xml", "sitemap_xml", XML)
_text_route("/llms.txt", "llms_txt", TEXT)
_text_route("/llms-full.txt", "llms_full_txt", TEXT)


@router.api_route(OG_IMAGE_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def og_image(request: Request) -> Response:
    return static_response(request, OG_IMAGE_BYTES, "image/png", cache=FAVICON_CACHE)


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

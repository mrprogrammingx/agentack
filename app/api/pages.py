"""The API server's only HTML: a fixed set of routes served from in-memory bytes.

No static-files mount and no filesystem lookup by request path. GET and HEAD only; any
other method gets the usual JSON 405. These routes carry their own strict headers;
nothing is added to /v1 responses.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from app.ui import DASHBOARD_JS_BYTES, UI_CSS_BYTES
from app.ui.pages import dashboard_page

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
DASHBOARD_HTML = dashboard_page()

router = APIRouter()


def static_response(request: Request, body: bytes, media_type: str) -> Response:
    """The page with its headers; HEAD gets the same headers and an empty body."""
    headers = {**PAGE_HEADERS, "Content-Length": str(len(body))}
    return Response(b"" if request.method == "HEAD" else body, media_type=media_type, headers=headers)


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def home(request: Request) -> Response:
    return static_response(request, request.app.state.home_page, HTML)


@router.api_route("/ui.css", methods=["GET", "HEAD"], include_in_schema=False)
async def stylesheet(request: Request) -> Response:
    return static_response(request, UI_CSS_BYTES, CSS)


@router.api_route("/dashboard", methods=["GET", "HEAD"], include_in_schema=False)
async def dashboard(request: Request) -> Response:
    return static_response(request, DASHBOARD_HTML, HTML)


@router.api_route("/dashboard.js", methods=["GET", "HEAD"], include_in_schema=False)
async def dashboard_script(request: Request) -> Response:
    return static_response(request, DASHBOARD_JS_BYTES, JS)

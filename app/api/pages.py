"""The API server's only HTML: a fixed set of routes served from in-memory bytes.

No static-files mount and no filesystem lookup by request path. GET and HEAD only; any
other method gets the usual JSON 405. These routes carry their own strict headers;
nothing is added to /v1 responses.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from starlette.exceptions import HTTPException

from app.ui import (
    ANALYTICS_JS_BYTES,
    ANALYTICS_SCRIPT,
    BUILD_JS_BYTES,
    COMPOSE_JS_BYTES,
    DASHBOARD_JS_BYTES,
    DEMO_POSTER_BYTES,
    DEMO_POSTER_LARGE_BYTES,
    DEMO_POSTER_LARGE_PATH,
    DEMO_POSTER_PATH,
    DEMO_VERTICAL_BYTES,
    DEMO_VERTICAL_PATH,
    DEMO_VERTICAL_POSTER_BYTES,
    DEMO_VERTICAL_POSTER_PATH,
    DEMO_VIDEO_BYTES,
    DEMO_VIDEO_PATH,
    FAVICON_CACHE,
    FAVICONS,
    HEADER_JS_BYTES,
    HEADER_JS_VERSION,
    HEADER_SCRIPT,
    OG_IMAGE_BYTES,
    OG_IMAGE_PATH,
    QR_JS_BYTES,
    UI_CSS_BYTES,
    Analytics,
    analytics_sources,
)
from app.api.email_login import session_cookie
from app.founder import PHOTO_PATH_PREFIX
from app.legal import ABOUT_PATH, PRIVACY_PATH, TERMS_PATH
from app.ui.og import OG_PREFIX, og_bytes
from app.ui.pages import (
    AGENTS_DASHBOARD_PATH,
    AI_BUILDER_PATH,
    AGENTS_LOGIN_PATH,
    BUILD_PATH,
    BUILD_SCRIPT,
    COMPOSE_SCRIPT,
    CONNECT_PATH,
    CV_PATH,
    DASHBOARD_PATH,
    DOCS_PATH,
    LOGIN_PATH,
    MCP_PAGE_PATH,
    PERSONAL_PATH,
    PRICING_PATH,
    QR_SCRIPT,
    SECURITY_PATH,
    SECURITY_TXT_PATH,
    WAYS_PATH,
)

PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; "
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
        f"img-src 'self' data:{extra['img-src']}; media-src 'self'; connect-src 'self'{extra['connect-src']}; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


def build_csp(build_origin: str, sites_source: str) -> str:
    """/build's CSP: PAGE_CSP, plus connect-src for the build service's origin (its fetch()
    calls go there), frame-src for that origin (draft previews) and the sites (the live
    site), and img-src blob: (thumbnails of the photos picked to upload, made in the page).
    Nothing else changes, and no other page gets these sources."""
    return (
        PAGE_CSP.replace("connect-src 'self';", f"connect-src 'self' {build_origin}; frame-src {build_origin} {sites_source};")
        .replace("img-src 'self' data:;", "img-src 'self' data: blob:;")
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


# Pages for agents and developers live under /agents/: the API reference and the API key
# dashboard. The human pages stay at the top (/, /dashboard).
@router.api_route(DOCS_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def docs(request: Request) -> Response:
    state = request.app.state
    return static_response(request, state.docs_page, HTML, state.home_csp, PUBLIC_PAGE_CACHE)


# How people add AgenTack to their chat app. A 404 when no MCP URL is configured.
@router.api_route(CONNECT_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def connect(request: Request) -> Response:
    state = request.app.state
    if state.connect_page is None:
        raise HTTPException(404)
    return static_response(request, state.connect_page, HTML, state.home_csp, PUBLIC_PAGE_CACHE)


# About, Privacy Policy and Terms of Service: public people's pages with no script, served
# like the home page (its CSP and cache).
def _public_page(path: str, attr: str) -> None:
    async def page(request: Request) -> Response:
        state = request.app.state
        body = getattr(state, attr)
        if body is None:
            raise HTTPException(404)
        return static_response(request, body, HTML, state.home_csp, PUBLIC_PAGE_CACHE)

    router.add_api_route(path, page, methods=["GET", "HEAD"], include_in_schema=False)


# The people's guides and the developers' MCP page are public in the same way; the MCP page
# exists only with an MCP URL and the AI website builder page only with a build URL
# (app.state.<attr> is None: 404).
for _path, _attr in (
    (ABOUT_PATH, "about_page"),
    (PRIVACY_PATH, "privacy_page"),
    (TERMS_PATH, "terms_page"),
    (PERSONAL_PATH, "personal_page"),
    (CV_PATH, "cv_page"),
    (WAYS_PATH, "ways_page"),
    (AI_BUILDER_PATH, "ai_builder_page"),
    (PRICING_PATH, "pricing_page"),
    (SECURITY_PATH, "security_page"),
    (MCP_PAGE_PATH, "mcp_page"),
):
    _public_page(_path, _attr)


# The founder's photo on /about, read once at startup and served from memory. Its URL
# carries ?v=<hash of the bytes>, so it can be cached for a year: a new photo gets a new URL.
# A 404 when there is no photo, or for the other two extensions.
PHOTO_CACHE = "public, max-age=31536000, immutable"


def _founder_photo_route(ext: str) -> None:
    async def founder_photo(request: Request) -> Response:
        photo = request.app.state.founder_photo
        if photo is None or photo.ext != ext:
            raise HTTPException(404)
        return static_response(request, photo.body, photo.media_type, cache=PHOTO_CACHE)

    router.add_api_route(f"{PHOTO_PATH_PREFIX}.{ext}", founder_photo, methods=["GET", "HEAD"], include_in_schema=False)


for _ext in ("jpg", "png", "webp"):
    _founder_photo_route(_ext)


# Old addresses, already shared and indexed: a permanent redirect to where they moved. The
# fragment (#mcp, #reference) stays in the browser, which keeps it across the redirect.
OLD_PATHS = {"/docs": DOCS_PATH}


def _moved_route(old: str, new: str) -> None:
    async def moved(request: Request) -> Response:
        return RedirectResponse(new, status_code=301, headers={"Cache-Control": PUBLIC_PAGE_CACHE})

    router.add_api_route(old, moved, methods=["GET", "HEAD"], include_in_schema=False)


for _old, _new in OLD_PATHS.items():
    _moved_route(_old, _new)


def _text_route(path: str, attr: str, media_type: str) -> None:
    """A crawler file built at startup (app.state.<attr>)."""

    async def text_file(request: Request) -> Response:
        return static_response(request, getattr(request.app.state, attr), media_type, cache=PUBLIC_TEXT_CACHE)

    router.add_api_route(path, text_file, methods=["GET", "HEAD"], include_in_schema=False)


_text_route("/robots.txt", "robots_txt", TEXT)
_text_route("/sitemap.xml", "sitemap_xml", XML)
_text_route("/llms.txt", "llms_txt", TEXT)
_text_route("/llms-full.txt", "llms_full_txt", TEXT)


# security.txt (RFC 9116): only with an abuse address (app.state.security_txt is None: 404).
@router.api_route(SECURITY_TXT_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def security_txt(request: Request) -> Response:
    body = request.app.state.security_txt
    if body is None:
        raise HTTPException(404)
    return static_response(request, body.encode(), TEXT, cache=PUBLIC_TEXT_CACHE)


# Each shared page's own card (app/ui/og.py), read once at startup; an unknown or
# not-yet-drawn name is a 404.
OG_CARD_BYTES = og_bytes()


@router.api_route(OG_PREFIX + "{name}.png", methods=["GET", "HEAD"], include_in_schema=False)
async def og_card_image(request: Request, name: str) -> Response:
    body = OG_CARD_BYTES.get(name)
    if body is None:
        raise HTTPException(404)
    return static_response(request, body, "image/png", cache=FAVICON_CACHE)


@router.api_route(OG_IMAGE_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def og_image(request: Request) -> Response:
    return static_response(request, OG_IMAGE_BYTES, "image/png", cache=FAVICON_CACHE)


def _byte_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """One "bytes=" range from a Range header, as (first, last) inclusive. None when there is
    no usable header (send the whole file); False when it cannot be satisfied (416). Only a
    single range: browsers ask for one at a time for video."""
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    first_s, _, last_s = header[len("bytes="):].strip().partition("-")
    try:
        if first_s == "":  # the last N bytes
            n = int(last_s)
            if n <= 0:
                return False
            return max(0, size - n), size - 1
        first = int(first_s)
        last = int(last_s) if last_s else size - 1
    except ValueError:
        return None
    if first < 0 or first >= size or last < first:
        return False
    return first, min(last, size - 1)


def media_response(request: Request, body: bytes, media_type: str) -> Response:
    """A video from memory with Range support (206 Partial Content): Safari and iOS will only
    play a video whose server answers ranges, and every browser uses them to seek."""
    size = len(body)
    headers = {**PAGE_HEADERS, "Accept-Ranges": "bytes", "Cache-Control": FAVICON_CACHE}
    span = _byte_range(request.headers.get("range"), size)
    if span is False:
        headers["Content-Range"] = f"bytes */{size}"
        return Response(b"", status_code=416, headers=headers)
    if span is None:
        headers["Content-Length"] = str(size)
        return Response(b"" if request.method == "HEAD" else body, media_type=media_type, headers=headers)
    first, last = span
    headers["Content-Range"] = f"bytes {first}-{last}/{size}"
    headers["Content-Length"] = str(last - first + 1)
    part = b"" if request.method == "HEAD" else body[first : last + 1]
    return Response(part, status_code=206, media_type=media_type, headers=headers)


# The home page's demo video and its poster frame (app/ui/media/).
@router.api_route(DEMO_VIDEO_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def demo_video(request: Request) -> Response:
    return media_response(request, DEMO_VIDEO_BYTES, "video/mp4")


@router.api_route(DEMO_POSTER_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def demo_poster(request: Request) -> Response:
    return static_response(request, DEMO_POSTER_BYTES, "image/jpeg", cache=FAVICON_CACHE)


@router.api_route(DEMO_POSTER_LARGE_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def demo_poster_large(request: Request) -> Response:
    return static_response(request, DEMO_POSTER_LARGE_BYTES, "image/jpeg", cache=FAVICON_CACHE)


# The vertical cut for phones and its poster.
@router.api_route(DEMO_VERTICAL_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def demo_video_vertical(request: Request) -> Response:
    return media_response(request, DEMO_VERTICAL_BYTES, "video/mp4")


@router.api_route(DEMO_VERTICAL_POSTER_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def demo_poster_vertical(request: Request) -> Response:
    return static_response(request, DEMO_VERTICAL_POSTER_BYTES, "image/jpeg", cache=FAVICON_CACHE)


@router.api_route("/ui.css", methods=["GET", "HEAD"], include_in_schema=False)
async def stylesheet(request: Request) -> Response:
    return static_response(request, UI_CSS_BYTES, CSS)


# The pages for people: one page at two addresses, like the agent ones below.
@router.api_route(LOGIN_PATH, methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route(DASHBOARD_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def dashboard(request: Request) -> Response:
    state = request.app.state
    # With email sign-in, a session cookie (checked by dashboard.js, not here) means the page
    # starts on the sites instead of flashing the sign-in. The cookie is SameSite=Lax, so it
    # comes with a reload and with a link from an email or another site alike.
    session = state.email_login is not None and bool(session_cookie(request)[0])
    page = state.dashboard_page_session if session else state.dashboard_page
    response = static_response(request, page, HTML, state.dashboard_csp)
    response.headers["Vary"] = "Cookie"
    return response


# One page for both agent URLs: signed out it is the sign-in, signed in the dashboard, and
# dashboard.js keeps the address bar on the matching one.
@router.api_route(AGENTS_LOGIN_PATH, methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route(AGENTS_DASHBOARD_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def agents_dashboard(request: Request) -> Response:
    state = request.app.state
    return static_response(request, state.agents_dashboard_page, HTML, state.dashboard_csp)


# Build with AI: only with AGENTACK_BUILD_URL (else both are 404).
@router.api_route(BUILD_PATH, methods=["GET", "HEAD"], include_in_schema=False)
async def build(request: Request) -> Response:
    state = request.app.state
    if state.build_page is None:
        raise HTTPException(404)
    session = state.email_login is not None and bool(session_cookie(request)[0])
    page = state.build_page_session if session else state.build_page
    response = static_response(request, page, HTML, state.build_csp)
    response.headers["Vary"] = "Cookie"
    return response


@router.api_route(BUILD_SCRIPT, methods=["GET", "HEAD"], include_in_schema=False)
async def build_script(request: Request) -> Response:
    if request.app.state.build_page is None:
        raise HTTPException(404)
    return static_response(request, BUILD_JS_BYTES, JS)


@router.api_route(QR_SCRIPT, methods=["GET", "HEAD"], include_in_schema=False)
async def qr_script(request: Request) -> Response:
    """/build's QR code encoder, only with a build URL (like /build.js)."""
    if request.app.state.build_page is None:
        raise HTTPException(404)
    return static_response(request, QR_JS_BYTES, JS)


@router.api_route(COMPOSE_SCRIPT, methods=["GET", "HEAD"], include_in_schema=False)
async def compose_script(request: Request) -> Response:
    """The home page's prompt box, only with a build URL (like /build.js)."""
    if request.app.state.build_page is None:
        raise HTTPException(404)
    return static_response(request, COMPOSE_JS_BYTES, JS)


@router.api_route(HEADER_SCRIPT, methods=["GET", "HEAD"], include_in_schema=False)
async def header_script(request: Request) -> Response:
    """The header's sign-in state (app/ui/header.js), on every page with the AgenTack header.
    Pages ask for it with ?v=<its hash> (HEADER_JS_URL): that answer may be kept for a year,
    since a changed file gets a new URL. Any other address (none, or an old hash) is no-store."""
    current = request.query_params.get("v") == HEADER_JS_VERSION
    return static_response(request, HEADER_JS_BYTES, JS, cache=PHOTO_CACHE if current else "no-store")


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

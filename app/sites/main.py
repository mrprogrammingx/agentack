"""Public, read-only sites server: /s/{slug}/... and /healthz.

Run with: uvicorn --factory app.sites.main:create_app

It reads only data/sites and data/slugs, and never imports the database module or the
SQLite driver: this process must not be able to open the DB that holds the key hashes.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import stat
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import formatdate, parsedate
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.staticfiles import NotModifiedResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.applog import hide_query_strings
from app.config import Settings, get_settings
from app.legal import Legal
from app.sites import banner
from app.storage import mime, paths
from app.storage.layout import KEPT_MARKER, SLUG_RE, Layout
from app.ui import (
    ANALYTICS_JS_BYTES,
    ANALYTICS_SCRIPT,
    FAVICON_CACHE,
    FAVICONS,
    GUEST_JS_BYTES,
    HOME_JS_BYTES,
    NO_ANALYTICS,
    Analytics,
    analytics_sources,
)
from app.ui.pages import TrialInfo
from app.ui.seo import SITES_ROBOTS_TXT
from app.ui.pages import (
    GUEST_PATH,
    GUEST_SCRIPT,
    HOME_SCRIPT,
    SITES_404,
    SITES_405,
    SITES_500,
    SITES_EXPIRED,
    guest_page,
    sites_landing,
)

logger = logging.getLogger("agentack.sites")

SECURITY_HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}
_ENCODED_SEPARATORS = (b"%2f", b"%5c", b"%00")
_HTML = "text/html; charset=utf-8"
_JS = "text/javascript; charset=utf-8"
_TEXT = "text/plain; charset=utf-8"
# Sent on every file of a standard site unless index_user_sites is on: a header only, so
# the uploaded HTML is never changed.
STANDARD_ROBOTS = "noindex"
TURNSTILE_ORIGIN = "https://challenges.cloudflare.com"
TRIAL_CSP = banner.trial_csp()


def home_page_headers(
    page: bytes, api_base_url: str, analytics: Analytics = NO_ANALYTICS, turnstile: bool = True
) -> dict[str, str]:
    """Headers for the home page when it carries the "Try it free" card or analytics.

    Cloudflare Turnstile can't run inside the sandbox every other response gets, so this
    one fixed page (never user content: that lives only under /s/) gets a strict CSP
    instead: its own /home.js and Turnstile's script and frame, fetch to the API origin
    only, its inline <style> by hash, and no framing. Uploaded sites are still sandboxed,
    so they run in an opaque origin and can never reach this page's origin.
    """
    styles = re.findall(rb"<style>(.*?)</style>", page, flags=re.S)
    hashes = " ".join(
        "'sha256-" + base64.b64encode(hashlib.sha256(style).digest()).decode() + "'" for style in styles
    )
    api = urlsplit(api_base_url)
    extra = analytics_sources(analytics)
    turnstile_src = f" {TURNSTILE_ORIGIN}" if turnstile else ""
    csp = (
        "default-src 'none'; "
        f"script-src 'self'{turnstile_src}{extra['script-src']}; "
        + (f"frame-src {TURNSTILE_ORIGIN}; " if turnstile else "")
        + f"connect-src {api.scheme}://{api.netloc}{extra['connect-src']}; "
        f"style-src {hashes or "'none'"}; "
        f"img-src 'self' data:{extra['img-src']}; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    return {**SECURITY_HEADERS, "Content-Security-Policy": csp, "X-Frame-Options": "DENY"}


def _favicon(path: str) -> Response:
    """The default AgenTack icon. Fixed bytes, never user content."""
    body, media_type = FAVICONS[path]
    return Response(body, media_type=media_type, headers={"Cache-Control": FAVICON_CACHE})


def _expired() -> Response:
    # 410 Gone: the demo site existed and was removed on purpose, so search engines drop
    # the URL at once. Deleted standard sites stay the plain 404 (nothing is recorded).
    return Response(SITES_EXPIRED, status_code=410, media_type=_HTML)


def _not_found() -> Response:
    # One static page for every kind of miss: nothing about the request is reflected,
    # so nothing can be learned from it.
    return Response(SITES_404, status_code=404, media_type=_HTML)


class OpenFileResponse(Response):
    """Streams a file that lookup() already opened, so a version deleted after lookup is
    still served in full (POSIX keeps unlinked open files readable). Owns and closes fd."""

    chunk_size = 64 * 1024

    def __init__(self, fd: int, st: os.stat_result, media_type: str) -> None:
        self.fd = fd
        self.size = st.st_size
        self.status_code = 200
        self.background = None
        # Same ETag formula as Starlette's FileResponse.
        etag_base = f"{st.st_mtime}-{st.st_size}"
        etag = hashlib.md5(etag_base.encode(), usedforsecurity=False).hexdigest()
        self.init_headers(
            {
                "content-type": media_type,
                "content-length": str(st.st_size),
                "last-modified": formatdate(st.st_mtime, usegmt=True),
                "etag": f'"{etag}"',
            }
        )

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
            if scope["method"] == "HEAD":
                await send({"type": "http.response.body", "body": b""})
                return
            remaining = self.size
            while remaining > 0:
                chunk = await run_in_threadpool(os.read, self.fd, min(self.chunk_size, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                await send({"type": "http.response.body", "body": chunk, "more_body": remaining > 0})
            if remaining > 0:
                # The file shrank under us; end the body rather than hang.
                await send({"type": "http.response.body", "body": b""})
        finally:
            self.close()


def _read_all(fd: int, size: int) -> bytes:
    chunks = []
    remaining = size
    while remaining > 0:
        chunk = os.read(fd, min(64 * 1024, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _is_not_modified(response_headers: Headers, request_headers: Headers) -> bool:
    if_none_match = request_headers.get("if-none-match")
    if if_none_match:
        if if_none_match.strip() == "*":
            return True
        etag = response_headers["etag"]
        return etag in [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
    if_modified_since = request_headers.get("if-modified-since")
    if if_modified_since:
        since = parsedate(if_modified_since)
        last_modified = parsedate(response_headers["last-modified"])
        return since is not None and last_modified is not None and since >= last_modified
    return False


class SitesApp:
    def __init__(
        self,
        layout: Layout,
        home_page: bytes,
        home_script: bool = False,
        *,
        sites_base_url: str = "",
        api_base_url: str = "",
        abuse_email: str = "",
        keep_enabled: bool = True,
        analytics: bool = False,
        index_user_sites: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        guest: bytes | None = None,
    ) -> None:
        self.layout = layout
        self.home_page = home_page
        # /guest and /guest.js (the people's "Try as a guest") exist only with trial keys on.
        self.guest = guest
        # /home.js exists only when the home page uses it (trial keys on).
        self.home_script = home_script
        # /static/analytics.js exists only when analytics is configured.
        self.analytics = analytics
        self.sites_base_url = sites_base_url.rstrip("/")
        # The trial bar's links go to the people's pages on the API host.
        self.api_base_url = api_base_url.rstrip("/")
        self.abuse_email = abuse_email
        self.keep_enabled = keep_enabled
        # Off: standard sites get X-Robots-Tag: noindex (see STANDARD_ROBOTS).
        self.index_user_sites = index_user_sites
        # Trial expiry is checked against this clock on every request; tests swap it.
        self.clock = clock

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await _lifespan(receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        response = await self.respond(scope)
        await response(scope, receive, send)

    async def respond(self, scope: Scope) -> Response:
        if scope["method"] not in ("GET", "HEAD"):
            return Response(SITES_405, status_code=405, media_type=_HTML, headers={"Allow": "GET, HEAD"})
        path: str = scope["path"]
        if path == "/healthz":
            return JSONResponse({"status": "ok"})
        if path == "/":
            return Response(self.home_page, media_type=_HTML)
        if path == HOME_SCRIPT and self.home_script:
            return Response(HOME_JS_BYTES, media_type=_JS)
        if path == GUEST_PATH and self.guest is not None:
            return Response(self.guest, media_type=_HTML, headers={"Cache-Control": "no-store"})
        if path == GUEST_SCRIPT and self.guest is not None:
            return Response(GUEST_JS_BYTES, media_type=_JS)
        if path == ANALYTICS_SCRIPT and self.analytics:
            return Response(ANALYTICS_JS_BYTES, media_type=_JS)
        if path in FAVICONS:
            return _favicon(path)
        if path == "/robots.txt":
            return Response(SITES_ROBOTS_TXT, media_type=_TEXT)
        if not path.startswith("/s/"):
            return _not_found()
        # Encoded separators are rejected before anything else, the redirect included.
        raw_path: bytes = scope.get("raw_path") or path.encode()
        if any(sep in raw_path.lower() for sep in _ENCODED_SEPARATORS):
            return _not_found()

        slug, slash, rel = path[len("/s/") :].partition("/")
        if not SLUG_RE.fullmatch(slug):
            return _not_found()
        if not slash:
            # No existence check, so the redirect reveals nothing. The query string is dropped.
            return RedirectResponse(f"/s/{slug}/", status_code=308)
        if rel == "" or rel.endswith("/"):
            rel += "index.html"

        found = await run_in_threadpool(self.lookup, slug, rel)
        if found is None and rel == "favicon.ico":
            # A site without its own icon gets the default one instead of a 404. Same
            # answer for every slug, so it reveals nothing about which sites exist.
            return _favicon("/favicon.ico")
        if found is None:
            # A trial site removed by the purge gets its own page; every other miss stays
            # the one identical 404.
            if await run_in_threadpool(self.layout.is_expired, slug):
                return _expired()
            return _not_found()
        expires_at = await run_in_threadpool(self.layout.read_trial, slug)
        if expires_at == KEPT_MARKER:
            return self.kept_response(found, scope)
        if expires_at is not None:
            # Expired by time: the expired page at once, without waiting for the purger.
            if expires_at <= self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"):
                os.close(found[0])
                return _expired()
            return await self.trial_response(found, expires_at, scope, slug)
        response = OpenFileResponse(*found)
        robots = {} if self.index_user_sites else {"X-Robots-Tag": STANDARD_ROBOTS}
        response.headers.update(robots)
        if _is_not_modified(response.headers, Headers(scope=scope)):
            response.close()
            not_modified = NotModifiedResponse(response.headers)
            not_modified.headers.update(robots)
            return not_modified
        return response

    async def trial_response(
        self, found: tuple[int, os.stat_result, str], expires_at: str, scope: Scope, slug: str
    ) -> Response:
        """A trial site: X-Robots-Tag and the locked-down trial CSP on every file (304s
        too). HTML pages get the banner and meta robots, a new Content-Length, no ETag or
        Last-Modified (so no 304 can mix the injected page with the original) and
        Cache-Control: no-store. Range is ignored, as everywhere on this server. Other
        files are served unchanged."""
        fd, st, media_type = found
        trial_headers = {"X-Robots-Tag": banner.ROBOTS, "Content-Security-Policy": TRIAL_CSP}
        if not media_type.startswith("text/html"):
            response = OpenFileResponse(fd, st, media_type)
            response.headers.update(trial_headers)
            if _is_not_modified(response.headers, Headers(scope=scope)):
                response.close()
                not_modified = NotModifiedResponse(response.headers)
                # NotModifiedResponse keeps only a few headers; a 304 gets them too.
                not_modified.headers.update(trial_headers)
                return not_modified
            return response
        try:
            # Bounded: an uploaded file is at most 1 MiB (MAX_FILE_BYTES).
            page = await run_in_threadpool(_read_all, fd, st.st_size)
        finally:
            os.close(fd)
        report = None
        if self.abuse_email:
            report = banner.report_href(self.abuse_email, f"{self.sites_base_url}/s/{slug}/")
        body = banner.inject(page, expires_at, report=report, keep=self.keep_enabled, api_base_url=self.api_base_url)
        return Response(body, media_type=media_type, headers={**trial_headers, "Cache-Control": "no-store"})

    def kept_response(self, found: tuple[int, os.stat_result, str], scope: Scope) -> Response:
        """A kept site: every trial restriction (the trial CSP, noindex), but no banner and
        no expiry. Files are served unchanged, so ETags and 304s work as usual."""
        restricted = {"X-Robots-Tag": banner.ROBOTS, "Content-Security-Policy": TRIAL_CSP}
        response = OpenFileResponse(*found)
        response.headers.update(restricted)
        if _is_not_modified(response.headers, Headers(scope=scope)):
            response.close()
            not_modified = NotModifiedResponse(response.headers)
            not_modified.headers.update(restricted)
            return not_modified
        return response

    def lookup(self, slug: str, rel: str) -> tuple[int, os.stat_result, str] | None:
        """Slug file → current pointer → path rules → resolve → open. Any failure is None (404).

        Returns an open fd; the caller owns it.
        """
        site_id = self.layout.read_slug(slug)
        if site_id is None:
            return None
        version = self.layout.read_current(site_id)
        if version is None:
            return None
        try:
            paths.validate_path(rel)
        except paths.PathError:
            return None
        media_type = mime.content_type(rel)
        if media_type is None:
            return None
        try:
            target = paths.resolve_inside(self.layout.version_dir(site_id, version), rel)
        except paths.PathError:
            return None
        try:
            fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return None
        try:
            st = os.fstat(fd)
        except OSError:
            os.close(fd)
            return None
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return None
        return fd, st, media_type


class SecurityHeadersMiddleware:
    """Outermost wrapper: adds the security headers to every response, strips any
    Set-Cookie, sends HEAD responses without a body (headers unchanged), and turns an
    unhandled error into a 500 page that carries the headers too."""

    def __init__(
        self, app: ASGIApp, home_headers: dict[str, str] | None = None, guest_headers: dict[str, str] | None = None
    ) -> None:
        self.app = app
        # Replace SECURITY_HEADERS on a 200 for "/" and for "/guest" only (see home_page_headers).
        self.page_headers = {path: h for path, h in (("/", home_headers), (GUEST_PATH, guest_headers)) if h}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False
        head = scope.get("method") == "HEAD"

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                del headers["set-cookie"]
                chosen = SECURITY_HEADERS
                if message["status"] == 200 and scope.get("path") in self.page_headers:
                    chosen = self.page_headers[scope["path"]]
                # A trial page's "no-store" is stricter than "no-cache", and its CSP is the
                # sandbox plus more: keep both. (Only this server's code sets headers;
                # uploaded files can't.)
                # The default favicon keeps its long public cache.
                keep_no_store = headers.get("cache-control") in ("no-store", FAVICON_CACHE)
                keep_csp = headers.get("content-security-policy") == TRIAL_CSP
                for name, value in chosen.items():
                    if name == "Cache-Control" and keep_no_store:
                        continue
                    if name == "Content-Security-Policy" and keep_csp:
                        continue
                    headers[name] = value
            elif head and message["type"] == "http.response.body" and message.get("body"):
                message = {**message, "body": b""}
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            logger.exception("unhandled error on %s %s", scope.get("method"), scope.get("path"))
            if started:
                raise
            response = Response(SITES_500, status_code=500, media_type=_HTML)
            await response(scope, receive, send_with_headers)


async def _lifespan(receive: Receive, send: Send) -> None:
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            await send({"type": "lifespan.shutdown.complete"})
            return


def create_app(settings: Settings | None = None, *, clock: Callable[[], datetime] | None = None) -> ASGIApp:
    """clock is for tests: trial expiry is checked against it on every request."""
    settings = settings or get_settings()
    hide_query_strings()
    trial = bool(settings.turnstile_site_key)
    analytics = Analytics.from_settings(settings)
    home_page = sites_landing(
        settings.api_base_url,
        settings.sites_base_url,
        turnstile_site_key=settings.turnstile_site_key,
        trial_key_minutes=settings.trial_key_ttl_minutes,
        abuse_email=settings.abuse_email,
        trial_info=TrialInfo.from_settings(settings) if settings.turnstile_site_key else None,
        analytics=analytics,
        legal=Legal.from_settings(settings),
    )
    # The home page leaves the sandbox only when it needs to run scripts with its own
    # origin: Turnstile, or analytics (whose cookie a sandboxed page can't set).
    home_headers = (
        home_page_headers(home_page, settings.api_base_url, analytics, turnstile=trial)
        if trial or analytics.enabled
        else None
    )
    # The light hop behind the people's "Try as a guest": the same strict CSP as the home
    # page (its own script, Turnstile, the API), without analytics.
    guest = guest_page(settings.api_base_url, settings.turnstile_site_key) if trial else None
    guest_headers = home_page_headers(guest, settings.api_base_url, turnstile=True) if guest else None
    app = SitesApp(
        Layout(settings.data_dir),
        home_page,
        trial,
        sites_base_url=settings.sites_base_url,
        api_base_url=settings.api_base_url,
        abuse_email=settings.abuse_email,
        keep_enabled=settings.keep_enabled,
        analytics=analytics.enabled,
        index_user_sites=settings.index_user_sites,
        **({"clock": clock} if clock else {}),
        guest=guest,
    )
    return SecurityHeadersMiddleware(app, home_headers, guest_headers)

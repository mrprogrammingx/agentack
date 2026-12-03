"""Public, read-only sites server: users' sites, the sites home page and /healthz.

Run with: uvicorn --factory app.sites.main:create_app

Where a site lives depends on AGENTACK_SITES_DOMAIN (app/siteurl.py), and so does routing:
- set: by Host. <slug>.<domain> serves that site at its root; the sites host (the host of
  AGENTACK_SITES_BASE_URL) serves the home page, /guest, static files and robots.txt, and
  answers every /s/<slug>/<path> with a 301 to the site's own address; any other Host
  gets the plain 404 (/healthz excepted, for the container's health check).
- empty (path mode): Host is ignored and sites are served under /s/<slug>/.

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
from urllib.parse import quote, urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.staticfiles import NotModifiedResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.applog import hide_query_strings
from app.config import Settings, get_settings
from app.legal import Legal
from app.sites import banner
from app.siteurl import host_name, site_url, sites_apex_url, slug_for_host
from app.ui.site_domain import SiteDomainContext, SiteDomainPages
from app.ui.site_domain import build as build_site_domain_pages
from app.storage import mime, paths
from app.names import is_site_label
from app.storage.layout import KEPT_MARKER, Layout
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
from app.ui.seo import SITE_ROBOTS_TXT, sites_robots_txt, sites_sitemap_xml
from app.ui.pages import (
    GUEST_PATH,
    GUEST_SCRIPT,
    HOME_SCRIPT,
    SitesErrorPages,
    guest_page,
    sites_error_pages,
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
# Set in the scope by SitesApp when it answers with one of its own fixed pages (the home
# page, /guest): only those may get the page headers that replace the sandbox. Never set for
# a user's file, so a site's index.html at "/" on its own host keeps the sandbox.
FIXED_PAGE = "agentack.fixed_page"
# FIXED_PAGE's value for every people's page at the bare sites domain (app/ui/site_domain.py):
# one strict CSP fits them all. Not a path, so it can never match one.
SITE_DOMAIN_PAGE = "site-domain page"
# Characters kept as they are when an old /s/ link's path and query are copied into the
# 301's Location; everything else (spaces, quotes, backslashes, non-ASCII) is
# percent-encoded, and existing %XX escapes are kept.
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"
_QUERY_SAFE = _PATH_SAFE + "?"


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


def _request_host(scope: Scope) -> str:
    for name, value in scope.get("headers") or ():
        if name == b"host":
            return value.decode("latin-1")
    return ""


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


def _has_encoded_separator(scope: Scope) -> bool:
    raw_path: bytes = scope.get("raw_path") or scope["path"].encode("utf-8")
    return any(sep in raw_path.lower() for sep in _ENCODED_SEPARATORS)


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
        sites_domain: str = "",
        errors: SitesErrorPages | None = None,
        site_domain: SiteDomainPages | None = None,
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
        # AGENTACK_SITES_DOMAIN: route by Host (sites at <slug>.<domain>). Empty: path mode.
        self.sites_domain = sites_domain
        self.sites_host = host_name(urlsplit(self.sites_base_url).netloc)
        self.errors = errors or sites_error_pages()
        # With sites on their own subdomains this host carries only its own pages, so its
        # home page is in search and the host has a sitemap. In path mode it has neither.
        self.robots_txt = sites_robots_txt(self.sites_base_url, indexed=bool(sites_domain))
        self.sitemap = sites_sitemap_xml(self.sites_base_url) if sites_domain else None
        # The people's pages at the bare sites domain, when it is free for them (create_app
        # decides, with siteurl.sites_apex_url); None leaves that host the plain 404.
        self.site_domain = site_domain
        self.site_domain_host = host_name(sites_domain) if site_domain is not None else ""

    def site_url(self, slug: str) -> str:
        return site_url(slug, self.sites_base_url, self.sites_domain)

    def not_found(self) -> Response:
        # One static page for every kind of miss: nothing about the request is reflected,
        # so nothing can be learned from it.
        return Response(self.errors.not_found, status_code=404, media_type=_HTML)

    def expired(self) -> Response:
        # 410 Gone: the demo site existed and was removed on purpose, so search engines drop
        # the URL at once. Deleted standard sites stay the plain 404 (nothing is recorded).
        return Response(self.errors.expired, status_code=410, media_type=_HTML)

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
        path: str = scope["path"]
        if self.sites_domain:
            host = _request_host(scope)
            slug = slug_for_host(host, self.sites_domain)
            if slug is not None:
                if scope["method"] not in ("GET", "HEAD"):
                    return self.method_not_allowed()
                return await self.serve_site(scope, slug, path.removeprefix("/"), own_host=True)
            if path == "/healthz":
                # On every other host too: docker-compose's health check asks 127.0.0.1.
                return JSONResponse({"status": "ok"})
            if self.site_domain is not None and host_name(host) == self.site_domain_host:
                return self.serve_site_domain(scope, path)
            if host_name(host) != self.sites_host:
                return self.not_found()
        if scope["method"] not in ("GET", "HEAD"):
            return self.method_not_allowed()
        if path == "/healthz":
            return JSONResponse({"status": "ok"})
        if path == "/":
            scope[FIXED_PAGE] = path
            return Response(self.home_page, media_type=_HTML)
        if path == HOME_SCRIPT and self.home_script:
            return Response(HOME_JS_BYTES, media_type=_JS)
        if path == GUEST_PATH and self.guest is not None:
            scope[FIXED_PAGE] = path
            return Response(self.guest, media_type=_HTML, headers={"Cache-Control": "no-store"})
        if path == GUEST_SCRIPT and self.guest is not None:
            return Response(GUEST_JS_BYTES, media_type=_JS)
        if path == ANALYTICS_SCRIPT and self.analytics:
            return Response(ANALYTICS_JS_BYTES, media_type=_JS)
        if path in FAVICONS:
            return _favicon(path)
        if path == "/robots.txt":
            return Response(self.robots_txt, media_type=_TEXT)
        if path == "/sitemap.xml" and self.sitemap is not None:
            return Response(self.sitemap, media_type="application/xml")
        if not path.startswith("/s/"):
            return self.not_found()
        # Encoded separators are rejected before anything else, the redirect included.
        if _has_encoded_separator(scope):
            return self.not_found()

        slug, slash, rel = path[len("/s/") :].partition("/")
        if not is_site_label(slug):
            return self.not_found()
        if self.sites_domain:
            return self.moved(scope, slug)
        if not slash:
            # No existence check, so the redirect reveals nothing. The query string is dropped.
            return RedirectResponse(f"/s/{slug}/", status_code=308)
        return await self.serve_site(scope, slug, rel)

    def serve_site_domain(self, scope: Scope, path: str) -> Response:
        """The bare sites domain: its people's pages, their sitemap, robots.txt and llms.txt,
        and the fixed assets they use. Nothing else is there: no site, no /s/, no /guest."""
        if scope["method"] not in ("GET", "HEAD"):
            return self.method_not_allowed()
        pages = self.site_domain
        assert pages is not None
        if path in pages.pages:
            scope[FIXED_PAGE] = SITE_DOMAIN_PAGE
            return Response(pages.pages[path], media_type=_HTML)
        if path == "/robots.txt":
            return Response(pages.robots_txt, media_type=_TEXT)
        if path == "/sitemap.xml":
            return Response(pages.sitemap_xml, media_type="application/xml")
        if path == "/llms.txt":
            return Response(pages.llms_txt, media_type=_TEXT)
        if path == ANALYTICS_SCRIPT and self.analytics:
            return Response(ANALYTICS_JS_BYTES, media_type=_JS)
        if path in FAVICONS:
            return _favicon(path)
        return self.not_found()

    def method_not_allowed(self) -> Response:
        return Response(
            self.errors.method_not_allowed, status_code=405, media_type=_HTML, headers={"Allow": "GET, HEAD"}
        )

    def moved(self, scope: Scope, slug: str) -> Response:
        """An old /s/<slug>/<path>?<query> link: 301 to the site's own address with the same
        path and query. The target is built only from the validated slug and the configured
        domain (site_url), never from the request's Host, so it can't point anywhere else.
        No existence check, like the 308 of path mode: the site's host answers 404 or 410."""
        return self.relocate(scope, f"/s/{slug}", slug)

    def relocate(self, scope: Scope, prefix: str, target: str) -> Response:
        """301 to the site named target, with the request's path after prefix ("/s/<name>",
        or "" on a site's own host) and its query. The Location is built from the validated
        target and the configured addresses (site_url) only, never from the request's Host."""
        raw: bytes = scope.get("raw_path") or scope["path"].encode("utf-8")
        start = prefix.encode()
        if raw.startswith(start):
            rest = raw[len(start) :]
        else:  # e.g. "/%73/<slug>/": take the decoded path instead
            rest = scope["path"][len(prefix) :].encode("utf-8")
        location = self.site_url(target) + quote(rest.removeprefix(b"/"), safe=_PATH_SAFE)
        query: bytes = scope.get("query_string") or b""
        if query:
            location += "?" + quote(query, safe=_QUERY_SAFE)
        return Response(status_code=301, headers={"Location": location})

    def moved_to(self, slug: str) -> str | None:
        """The new name of a renamed site, for a name with no site of its own whose redirect
        (slugs/moved/<name>) hasn't ended by this server's clock. A live site always wins."""
        if self.layout.read_slug(slug) is not None:
            return None
        moved = self.layout.read_moved(slug)
        if moved is None:
            return None
        target, until = moved
        return target if until > self.clock().strftime("%Y-%m-%dT%H:%M:%SZ") else None

    async def serve_site(self, scope: Scope, slug: str, rel: str, *, own_host: bool = False) -> Response:
        """One file of a site: rel is the path inside it ("" or ".../" mean index.html).
        own_host: the site is served at the root of <slug>.<domain>, so its robots.txt is
        the host's (a default one when the site has none)."""
        if own_host and _has_encoded_separator(scope):
            return self.not_found()
        if rel == "" or rel.endswith("/"):
            rel += "index.html"

        found = await run_in_threadpool(self.lookup, slug, rel)
        if found is None:
            # A renamed site's old name: every path goes to the same path at the new name.
            target = await run_in_threadpool(self.moved_to, slug)
            if target is not None:
                return self.relocate(scope, "" if own_host else f"/s/{slug}", target)
        if found is None and rel == "favicon.ico":
            # A site without its own icon gets the default one instead of a 404. Same
            # answer for every slug, so it reveals nothing about which sites exist.
            return _favicon("/favicon.ico")
        if found is None and own_host and rel == "robots.txt":
            # The same for every slug too (seo.SITE_ROBOTS_TXT says why it allows crawling).
            return Response(SITE_ROBOTS_TXT, media_type=_TEXT)
        if found is None:
            # A trial site removed by the purge gets its own page; every other miss stays
            # the one identical 404.
            if await run_in_threadpool(self.layout.is_expired, slug):
                return self.expired()
            return self.not_found()
        expires_at = await run_in_threadpool(self.layout.read_trial, slug)
        if expires_at == KEPT_MARKER:
            return self.kept_response(found, scope)
        if expires_at is not None:
            # Expired by time: the expired page at once, without waiting for the purger.
            if expires_at <= self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"):
                os.close(found[0])
                return self.expired()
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
            report = banner.report_href(self.abuse_email, self.site_url(slug))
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
        self,
        app: ASGIApp,
        home_headers: dict[str, str] | None = None,
        guest_headers: dict[str, str] | None = None,
        server_error: bytes | None = None,
        site_domain_headers: dict[str, str] | None = None,
    ) -> None:
        self.app = app
        # Replace SECURITY_HEADERS on a 200 for the home page, /guest and the people's pages at
        # the bare sites domain only (see home_page_headers): when SitesApp marked the response
        # as that fixed page (FIXED_PAGE), never by path alone, since "/" on a site's own host
        # is the site.
        self.page_headers = {
            key: h
            for key, h in (("/", home_headers), (GUEST_PATH, guest_headers), (SITE_DOMAIN_PAGE, site_domain_headers))
            if h
        }
        self.server_error = server_error or sites_error_pages().server_error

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
                fixed_page = scope.get(FIXED_PAGE)
                if message["status"] == 200 and fixed_page in self.page_headers:
                    chosen = self.page_headers[fixed_page]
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
            response = Response(self.server_error, status_code=500, media_type=_HTML)
            await response(scope, receive, send_with_headers)


async def _lifespan(receive: Receive, send: Send) -> None:
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            await send({"type": "lifespan.shutdown.complete"})
            return


def error_pages(settings: Settings) -> SitesErrorPages:
    """The error pages this server sends. With sites on their own hosts, "/" there is the
    site itself, so the pages link to the sites home by its full address instead."""
    if settings.sites_domain:
        return sites_error_pages(home=f"{settings.sites_base_url.rstrip('/')}/", folder_example="/docs/")
    return sites_error_pages()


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
        sites_domain=settings.sites_domain,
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
    guest = (
        guest_page(settings.api_base_url, settings.turnstile_site_key, settings.trial_key_ttl_minutes)
        if trial
        else None
    )
    guest_headers = home_page_headers(guest, settings.api_base_url, turnstile=True) if guest else None
    errors = error_pages(settings)
    # The bare sites domain gets the people's pages when it is neither the sites host nor the
    # product (siteurl.sites_apex_url); their own strict CSP, without Turnstile (no form).
    apex = sites_apex_url(settings.sites_base_url, settings.api_base_url, settings.sites_domain)
    site_domain = (
        build_site_domain_pages(
            SiteDomainContext(
                apex=apex,
                api=settings.api_base_url.rstrip("/"),
                developers=settings.sites_base_url.rstrip("/"),
                mcp_url=settings.mcp_url,
                build_url=settings.build_url,
                trial=TrialInfo.from_settings(settings) if trial else None,
                index_user_sites=settings.index_user_sites,
                legal=Legal.from_settings(settings),
                analytics=analytics,
            )
        )
        if apex
        else None
    )
    site_domain_headers = (
        home_page_headers(next(iter(site_domain.pages.values())), settings.api_base_url, analytics, turnstile=False)
        if site_domain
        else None
    )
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
        sites_domain=settings.sites_domain,
        errors=errors,
        site_domain=site_domain,
    )
    return SecurityHeadersMiddleware(app, home_headers, guest_headers, errors.server_error, site_domain_headers)

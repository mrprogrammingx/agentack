"""Public, read-only sites server: /s/{slug}/... and /healthz.

Run with: uvicorn --factory app.sites.main:create_app

It reads only data/sites and data/slugs, and never imports the database module or the
SQLite driver: this process must not be able to open the DB that holds the key hashes.
"""

from __future__ import annotations

import hashlib
import logging
import os
import stat
from email.utils import formatdate, parsedate

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.staticfiles import NotModifiedResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings, get_settings
from app.storage import mime, paths
from app.storage.layout import SLUG_RE, Layout
from app.ui.pages import SITES_404, SITES_405, SITES_500, sites_landing

logger = logging.getLogger("agentpages.sites")

SECURITY_HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts allow-forms allow-popups",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}
_ENCODED_SEPARATORS = (b"%2f", b"%5c", b"%00")
_HTML = "text/html; charset=utf-8"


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
    def __init__(self, layout: Layout, home_page: bytes) -> None:
        self.layout = layout
        self.home_page = home_page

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
        if found is None:
            return _not_found()
        response = OpenFileResponse(*found)
        if _is_not_modified(response.headers, Headers(scope=scope)):
            response.close()
            return NotModifiedResponse(response.headers)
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

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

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
                for name, value in SECURITY_HEADERS.items():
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


def create_app(settings: Settings | None = None) -> ASGIApp:
    settings = settings or get_settings()
    home_page = sites_landing(settings.api_base_url, settings.sites_base_url)
    return SecurityHeadersMiddleware(SitesApp(Layout(settings.data_dir), home_page))

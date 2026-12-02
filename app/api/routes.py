"""/v1 routes.

Upload routes declare no body parameter. They read the raw body themselves, so the
DESIGN.md check order holds: auth → site lookup (404) → Content-Type (415) → streamed
body size (413) → JSON parse (400) → schema (422) → per-file → whole-upload → write.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.api.auth import require_key, require_site_access
from app.api.errors import ApiError
from app.api.service import SiteService, parse_create, parse_rename, parse_upload

MAX_BODY_BYTES = 5 * 1024 * 1024
# PATCH /v1/sites/{id} carries one name.
RENAME_BODY_BYTES = 4096
# GET /v1/names/{name}: the dashboard checks as the user types (debounced), so a person stays
# far below this; it only stops a key from scanning which names exist.
NAME_CHECKS_PER_MINUTE = 30

router = APIRouter(prefix="/v1")
KeyId = Annotated[int, Depends(require_key)]
# GET /v1/account and the /v1/sites routes: a key, the session, or a build token.
SiteKeyId = Annotated[int, Depends(require_site_access)]
NO_STORE = {"Cache-Control": "no-store"}


def _service(request: Request) -> SiteService:
    return request.app.state.service


class PerKeyLimit:
    """At most `limit` calls per key in any `window` seconds, counted in this process's
    memory (a restart forgets them, which only ever allows more)."""

    def __init__(self, limit: int, window: float = 60.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.window = window
        self.clock = clock
        self._calls: dict[int, deque[float]] = {}

    def hit(self, key_id: int) -> float | None:
        """Count one call. None if it is allowed, else the seconds until one is."""
        now = self.clock()
        calls = self._calls.setdefault(key_id, deque())
        while calls and calls[0] <= now - self.window:
            calls.popleft()
        if len(calls) >= self.limit:
            return calls[0] + self.window - now
        calls.append(now)
        return None


async def read_json_body(request: Request, limit: int = MAX_BODY_BYTES) -> bytes:
    """Check the media type, then stream the body, aborting as soon as it passes the limit
    (5 MiB for uploads)."""
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise ApiError(415, "unsupported_media_type", "Content-Type must be application/json")
    too_large = ApiError(413, "payload_too_large", f"request body is over {limit} bytes")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise too_large
    body = bytearray()
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                raise too_large
    except ClientDisconnect:
        raise ApiError(400, "bad_request", "client disconnected") from None
    return bytes(body)


@router.get("/healthz")
async def healthz() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@router.get("/account")
async def account(request: Request, key_id: SiteKeyId) -> JSONResponse:
    """The key's kind, limits and usage, and how to get past the limits."""
    response = JSONResponse(await run_in_threadpool(_service(request).account, key_id))
    # A session renewed by this request gets a fresh cookie (the dashboard calls this on
    # every load), so an account in use stays signed in.
    session = getattr(request.state, "session", None)
    if session:
        request.app.state.email_login.set_session_cookie(response, session)
    return response


@router.post("/sites")
async def create_site(request: Request, key_id: SiteKeyId) -> JSONResponse:
    raw = await read_json_body(request)
    files, name = await run_in_threadpool(parse_create, raw)
    result = await run_in_threadpool(_service(request).create_site, key_id, files, name)
    return JSONResponse(result, status_code=201)


@router.get("/names/{name}")
async def check_name(request: Request, name: str, key_id: KeyId) -> JSONResponse:
    """Whether this key could create a site with the name now, with a suggestion if not."""
    wait = request.app.state.name_checks.hit(key_id)
    if wait is not None:
        raise ApiError(
            429,
            "rate_limited",
            f"Too many name checks; at most {NAME_CHECKS_PER_MINUTE} a minute. Try again shortly.",
            headers={"Retry-After": str(max(1, math.ceil(wait)))},
        )
    return JSONResponse(await run_in_threadpool(_service(request).check_name, key_id, name))


@router.get("/sites")
async def list_sites(request: Request, key_id: SiteKeyId) -> JSONResponse:
    return JSONResponse(await run_in_threadpool(_service(request).list_sites, key_id))


@router.get("/sites/{site_id}")
async def get_site(request: Request, site_id: str, key_id: SiteKeyId) -> JSONResponse:
    return JSONResponse(await run_in_threadpool(_service(request).get_site, key_id, site_id))


@router.put("/sites/{site_id}")
async def replace_site(request: Request, site_id: str, key_id: SiteKeyId) -> JSONResponse:
    service = _service(request)
    await run_in_threadpool(service.require_site, key_id, site_id)
    raw = await read_json_body(request)
    files = await run_in_threadpool(parse_upload, raw)
    return JSONResponse(await run_in_threadpool(service.replace_site, key_id, site_id, files))


@router.patch("/sites/{site_id}")
async def rename_site(request: Request, site_id: str, key_id: SiteKeyId) -> JSONResponse:
    """Give the site a new name (README "Renaming"): {"name": "..."}."""
    service = _service(request)
    await run_in_threadpool(service.require_site, key_id, site_id)
    raw = await read_json_body(request, RENAME_BODY_BYTES)
    name = await run_in_threadpool(parse_rename, raw)
    return JSONResponse(await run_in_threadpool(service.rename_site, key_id, site_id, name))


@router.delete("/sites/{site_id}")
async def delete_site(request: Request, site_id: str, key_id: SiteKeyId) -> Response:
    await run_in_threadpool(_service(request).delete_site, key_id, site_id)
    return Response(status_code=204)


def from_this_origin(request: Request) -> bool:
    """POST and DELETE /v1/build-tokens: a browser request must come from this origin's own
    pages. With the session cookie that is the same check as every cookie write
    (email_login.same_origin). A Bearer key sent by a program carries no browser headers and
    passes; any browser sign of another site (Sec-Fetch-Site, Origin) is refused."""
    from app.api.email_login import same_origin  # email_login imports this module

    origin = request.app.state.api_origin
    if request.headers.get("authorization") is None:
        return same_origin(request, origin)
    site = request.headers.get("sec-fetch-site")
    if site is not None and site not in ("same-origin", "none"):
        return False
    sent = request.headers.get("origin")
    return sent is None or (sent == "null" and site == "same-origin") or sent.lower() == origin


def _cross_site() -> ApiError:
    return ApiError(403, "forbidden", "cross-origin request")


async def same_origin_key(request: Request) -> int:
    """require_key (never a build token) for a request from this origin. No key and no
    session cookie is the usual 401, wherever it comes from."""
    from app.api.email_login import session_cookie

    has_credentials = request.headers.get("authorization") is not None or bool(session_cookie(request)[0])
    if has_credentials and not from_this_origin(request):
        raise _cross_site()
    return await require_key(request)


@router.post("/build-tokens")
async def mint_build_token(request: Request, key_id: Annotated[int, Depends(same_origin_key)]) -> JSONResponse:
    """A build token for the AI site builder (README "Build tokens"): 60 minutes, usable as a
    Bearer on GET /v1/account and the /v1/sites routes only, acting as this account."""
    result = await run_in_threadpool(_service(request).mint_build_token, key_id)
    return JSONResponse(result, status_code=201, headers=NO_STORE)


@router.delete("/build-tokens")
async def revoke_build_tokens(request: Request, key_id: Annotated[int, Depends(same_origin_key)]) -> JSONResponse:
    """Stop every live build token of this account now."""
    revoked = await run_in_threadpool(_service(request).revoke_build_tokens, key_id)
    return JSONResponse({"revoked": revoked}, headers=NO_STORE)

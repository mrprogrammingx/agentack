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

from app.api.auth import require_key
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
async def account(request: Request, key_id: KeyId) -> JSONResponse:
    """The key's kind, limits and usage, and how to get past the limits."""
    response = JSONResponse(await run_in_threadpool(_service(request).account, key_id))
    # A session renewed by this request gets a fresh cookie (the dashboard calls this on
    # every load), so an account in use stays signed in.
    session = getattr(request.state, "session", None)
    if session:
        request.app.state.email_login.set_session_cookie(response, session)
    return response


@router.post("/sites")
async def create_site(request: Request, key_id: KeyId) -> JSONResponse:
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
async def list_sites(request: Request, key_id: KeyId) -> JSONResponse:
    return JSONResponse(await run_in_threadpool(_service(request).list_sites, key_id))


@router.get("/sites/{site_id}")
async def get_site(request: Request, site_id: str, key_id: KeyId) -> JSONResponse:
    return JSONResponse(await run_in_threadpool(_service(request).get_site, key_id, site_id))


@router.put("/sites/{site_id}")
async def replace_site(request: Request, site_id: str, key_id: KeyId) -> JSONResponse:
    service = _service(request)
    await run_in_threadpool(service.require_site, key_id, site_id)
    raw = await read_json_body(request)
    files = await run_in_threadpool(parse_upload, raw)
    return JSONResponse(await run_in_threadpool(service.replace_site, key_id, site_id, files))


@router.patch("/sites/{site_id}")
async def rename_site(request: Request, site_id: str, key_id: KeyId) -> JSONResponse:
    """Give the site a new name (README "Renaming"): {"name": "..."}."""
    service = _service(request)
    await run_in_threadpool(service.require_site, key_id, site_id)
    raw = await read_json_body(request, RENAME_BODY_BYTES)
    name = await run_in_threadpool(parse_rename, raw)
    return JSONResponse(await run_in_threadpool(service.rename_site, key_id, site_id, name))


@router.delete("/sites/{site_id}")
async def delete_site(request: Request, site_id: str, key_id: KeyId) -> Response:
    await run_in_threadpool(_service(request).delete_site, key_id, site_id)
    return Response(status_code=204)

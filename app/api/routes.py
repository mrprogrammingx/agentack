"""/v1 routes.

Upload routes declare no body parameter. They read the raw body themselves, so the
DESIGN.md check order holds: auth → site lookup (404) → Content-Type (415) → streamed
body size (413) → JSON parse (400) → schema (422) → per-file → whole-upload → write.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.api.auth import require_key
from app.api.errors import ApiError
from app.api.service import SiteService, parse_upload

MAX_BODY_BYTES = 5 * 1024 * 1024

router = APIRouter(prefix="/v1")
KeyId = Annotated[int, Depends(require_key)]


def _service(request: Request) -> SiteService:
    return request.app.state.service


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
    files = await run_in_threadpool(parse_upload, raw)
    result = await run_in_threadpool(_service(request).create_site, key_id, files)
    return JSONResponse(result, status_code=201)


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


@router.delete("/sites/{site_id}")
async def delete_site(request: Request, site_id: str, key_id: KeyId) -> Response:
    await run_in_threadpool(_service(request).delete_site, key_id, site_id)
    return Response(status_code=204)

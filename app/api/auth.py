"""Bearer-key dependency. Runs before the request body is read."""

from __future__ import annotations

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app.api.errors import unauthorized
from app.storage.db import KEY_RE


async def require_key(request: Request) -> int:
    """Return the caller's key id, or raise 401 for a missing, malformed, unknown, revoked
    or expired key. An expired trial key gets its own code and message (key_expired)."""
    header = request.headers.get("authorization")
    if header is None:
        raise unauthorized("missing API key")
    scheme, _, token = header.partition(" ")
    token = token.strip(" ")
    # The regex check comes first, so junk never reaches the DB.
    if scheme.lower() != "bearer" or not KEY_RE.fullmatch(token):
        raise unauthorized("invalid API key")
    return await run_in_threadpool(request.app.state.service.authenticate, token)

"""The key dependency: a Bearer API key, or the session cookie of email sign-in. Runs
before the request body is read.

A Bearer header always wins. Without one, the session cookie (app/api/email_login.py)
stands in for the email's key. The cookie is SameSite=Lax (other sites' background
requests never carry it), and for anything but GET and HEAD the request must also come
from this origin, so another site can never act with it. A missing or dead session is the same 401 as a missing key.

A build token (ap_bt_..., README "Build tokens") is accepted only by require_site_access,
which guards GET /v1/account and the /v1/sites routes. require_key never accepts one
(its format can't match KEY_RE), so no other route does: not /auth/*, not
POST /v1/build-tokens, not GET /v1/names/{name}."""

from __future__ import annotations

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app.api.errors import unauthorized
from app.storage.db import BUILD_TOKEN_RE, KEY_RE


async def require_key(request: Request) -> int:
    """Return the caller's key id, or raise 401 for a missing, malformed, unknown, revoked
    or expired key. An expired trial key gets its own code and message (key_expired)."""
    header = request.headers.get("authorization")
    if header is None:
        return await _session_key(request)
    scheme, _, token = header.partition(" ")
    token = token.strip(" ")
    # The regex check comes first, so junk never reaches the DB.
    if scheme.lower() != "bearer" or not KEY_RE.fullmatch(token):
        raise unauthorized("invalid API key")
    return await run_in_threadpool(request.app.state.service.authenticate, token)


async def require_site_access(request: Request) -> int:
    """require_key, or a live build token acting as its account's key."""
    header = request.headers.get("authorization")
    if header is not None:
        scheme, _, token = header.partition(" ")
        token = token.strip(" ")
        if scheme.lower() == "bearer" and BUILD_TOKEN_RE.fullmatch(token):
            return await run_in_threadpool(request.app.state.service.authenticate_build_token, token)
    return await require_key(request)


async def _session_key(request: Request) -> int:
    from app.api.email_login import clear_marker_header, same_origin, session_cookie  # email_login imports this module's router chain

    login = getattr(request.app.state, "email_login", None)
    session, old_name = session_cookie(request)
    if login is None or not session:
        raise unauthorized("missing API key")
    if request.method not in ("GET", "HEAD") and not same_origin(request, login.origin):
        raise unauthorized("missing API key")
    found = await run_in_threadpool(login.session_key, session)
    if found is None:
        error = unauthorized("missing API key")
        error.headers = {**(error.headers or {}), "Set-Cookie": clear_marker_header()}
        raise error
    key_id, renewed = found
    # GET /v1/account sends a fresh 30-day cookie when the session was just renewed, and
    # the cookie under its new name when it came under the old one.
    request.state.session = session if renewed or old_name else None
    return key_id

"""The internal key endpoint for agentack-mcp: POST /internal/v1/accounts/key.

agentack-mcp signs people in with an email magic link. Once it has verified an email, it
asks this endpoint for that email's key. AgenTack stores only key hashes, so it can never
hand back an existing key: it rotates it instead.

- No key for the email: a new kept key (restricted, never expires) with the email. 201.
- An unrevoked kept or standard key with the email (from "Keep it", an earlier call, or
  upgrade-key): a new key of the same kind takes over its sites, name, email and counters,
  and the old key is revoked. 200.

This is a separate app on its own port (AGENTACK_INTERNAL_PORT), never the public one:
the tunnel sends the whole API hostname to api:8000, so a route there would be on the
internet. The port is not published and not in the tunnel; only containers on
agentack_net reach it. Every call must also carry Authorization: Bearer
AGENTACK_INTERNAL_SECRET. Without the secret the app is not created at all.

The reply holds a live key: Cache-Control: no-store. Neither the key nor the email is ever
logged.
"""

from __future__ import annotations

import hmac
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from app.api.errors import ApiError, error_response, install_error_handlers
from app.api.routes import read_json_body
from app.api.schemas import describe
from app.api.service import Clock, SiteService, system_clock
from app.api.trial import normalize_email
from app.config import Settings
from app import trial_rules
from app.storage import db
from app.storage.layout import Layout

logger = logging.getLogger("agentack.api")

INTERNAL_SECRET_MIN_LENGTH = 32
MAX_INTERNAL_BODY_BYTES = 4 * 1024
ACCOUNT_KEY_PATH = "/internal/v1/accounts/key"


class AccountKeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    email: str = Field(max_length=1000)


class AccountKeys:
    """Creates or rotates the key of a verified email, under the same write lock as
    publish, delete, keep and the purge (BEGIN IMMEDIATE)."""

    def __init__(self, service: SiteService) -> None:
        self.service = service

    def issue(self, email: str) -> tuple[int, dict[str, object]]:
        now = self.service.now()
        with self.service._connect() as conn:
            db.begin(conn)
            try:
                active = db.active_keys_with_email(conn, email)
                if len(active) > 1:
                    raise ApiError(
                        409, "email_ambiguous", "More than one key has this email; an operator must resolve it."
                    )
                if not active and db.count_keys_with_email(conn, email):
                    # Only an operator revokes a key without rotating it: don't undo that.
                    raise ApiError(403, "key_revoked", "The key for this email was revoked by the operator.")
                if active:
                    kind = active[0]["kind"]
                    key = db.generate_key(kind)
                    new_id, kind, slugs = db.rotate_account_key(conn, int(active[0]["id"]), db.hash_key(key), now)
                    status = 200
                else:
                    kind = db.KIND_KEPT
                    key = db.generate_key(kind)
                    new_id = db.create_account_key(conn, db.hash_key(key), email, now)
                    slugs = []
                    status = 201
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        if status == 200:
            logger.info("account key %d rotated with %d sites", new_id, len(slugs))
        else:
            logger.info("account key %d created", new_id)
        sites = [self.service.site_url(slug) for slug in slugs]
        return status, {"key": key, "kind": kind, "sites": sites}


def check_secret(settings: Settings) -> None:
    if len(settings.internal_secret) < INTERNAL_SECRET_MIN_LENGTH:
        raise ValueError(
            f"AGENTACK_INTERNAL_SECRET must be at least {INTERNAL_SECRET_MIN_LENGTH} characters "
            "(try: openssl rand -hex 32)"
        )


def _authorized(request: Request, secret: bytes) -> bool:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    # Compare in constant time, always, so a wrong scheme takes as long as a wrong secret.
    ok = hmac.compare_digest(token.strip().encode("utf-8"), secret)
    return ok and scheme.lower() == "bearer"


def create_internal_app(settings: Settings, *, clock: Clock = system_clock) -> FastAPI:
    """The internal app. Raises ValueError when AGENTACK_INTERNAL_SECRET is unset or short,
    so it can never run unprotected."""
    check_secret(settings)
    secret = settings.internal_secret.encode("utf-8")
    service = SiteService(
        Layout(settings.data_dir),
        settings.sites_base_url,
        clock,
        trial_rules.limits_from(settings),
        settings.contact_email,
        sites_domain=settings.sites_domain,
    )
    accounts = AccountKeys(service)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    install_error_handlers(app)

    @app.post(ACCOUNT_KEY_PATH)
    async def account_key(request: Request) -> Response:
        no_store = {"Cache-Control": "no-store"}
        try:
            if not _authorized(request, secret):
                raise ApiError(401, "unauthorized", "missing or invalid internal secret", headers={"WWW-Authenticate": "Bearer"})
            raw = await read_json_body(request, MAX_INTERNAL_BODY_BYTES)
            try:
                body = AccountKeyIn.model_validate_json(raw)
            except ValidationError as exc:
                if any(error["type"] == "json_invalid" for error in exc.errors()):
                    raise ApiError(400, "bad_request", "request body is not valid JSON") from None
                raise ApiError(422, "validation_error", describe(exc)) from None
            email = normalize_email(body.email)
            if email is None:
                raise ApiError(422, "invalid_email", "That doesn't look like an email address.")
            status, result = await run_in_threadpool(accounts.issue, email)
        except ApiError as exc:
            return error_response(exc.status_code, exc.code, exc.message, {**(exc.headers or {}), **no_store})
        return JSONResponse(result, status_code=status, headers=no_store)

    return app

"""Free trial keys: POST /v1/trial-keys.

A visitor on the sites home page passes an invisible Cloudflare Turnstile check and gets a
key that works for TRIAL_KEY_TTL_MINUTES (60 by default). No sign-up, no email. Each
visitor IP may make TRIAL_KEYS_PER_IP_PER_DAY keys (3 by default) in any 24 hours; the IP
is stored only as a salted hash (HMAC-SHA256 with IP_HASH_SALT), never in the clear.

The sites home page is another origin, so this one route answers CORS for exactly that
origin. Nothing else under /v1 does.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from app.api.errors import ApiError, error_response
from app.api.routes import read_json_body
from app.api.schemas import describe
from app.api.service import SiteService
from app.api.turnstile import MAX_TOKEN_LENGTH, TurnstileUnavailable, Verifier
from app.config import Settings
from app.storage import db

logger = logging.getLogger("agentack.api")

MAX_TRIAL_BODY_BYTES = 8 * 1024
MIN_SALT_LENGTH = 16
TRIAL_KEY_NAME = "trial"

router = APIRouter(prefix="/v1")


class TrialKeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    turnstile_token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def normalize_ip(raw: str | None) -> str | None:
    """The address to rate-limit by. An IPv6 visitor usually holds a whole /64, so the
    /64 counts as one visitor; an IPv4-mapped IPv6 address counts as its IPv4 address."""
    if not raw:
        return None
    try:
        address = ipaddress.ip_address(raw.strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network((address, 64), strict=False))
    return str(address)


def client_ip(request: Request, ip_header: str) -> str | None:
    """The proxy's header when one is configured (first entry, for X-Forwarded-For style
    lists), else the TCP peer."""
    if ip_header:
        value = request.headers.get(ip_header)
        if value:
            return normalize_ip(value.split(",", 1)[0])
    return normalize_ip(request.client.host if request.client else None)


class TrialKeys:
    """Issues trial keys. Blocking methods run through run_in_threadpool."""

    def __init__(self, service: SiteService, settings: Settings, verifier: Verifier) -> None:
        if len(settings.ip_hash_salt) < MIN_SALT_LENGTH:
            raise ValueError(
                f"IP_HASH_SALT must be at least {MIN_SALT_LENGTH} characters when "
                "TURNSTILE_SECRET_KEY is set (try: openssl rand -hex 32)"
            )
        self.service = service
        self.verifier = verifier
        self.ttl = timedelta(minutes=settings.trial_key_ttl_minutes)
        self.per_day = settings.trial_keys_per_ip_per_day
        self.ip_header = settings.client_ip_header
        self.sites_base_url = settings.sites_base_url.rstrip("/")
        self.allowed_origin = origin_of(settings.sites_base_url)
        self.api_base_url = settings.api_base_url.rstrip("/")
        self._salt = settings.ip_hash_salt.encode("utf-8")

    # The visitor

    def client_ip(self, request: Request) -> str | None:
        return client_ip(request, self.ip_header)

    def ip_hash(self, ip: str | None) -> str:
        return hmac.new(self._salt, (ip or "unknown").encode("utf-8"), hashlib.sha256).hexdigest()

    # Quota and issuing

    def _window_start(self, now: datetime) -> str:
        return db.iso(now - timedelta(days=1))

    def _limit_error(self, oldest: str | None, now: datetime) -> ApiError:
        headers = {}
        if oldest is not None:
            frees_at = datetime.strptime(oldest, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=now.tzinfo) + timedelta(days=1)
            headers["Retry-After"] = str(max(1, int((frees_at - now).total_seconds())))
        keys = "key" if self.per_day == 1 else "keys"
        return ApiError(
            429,
            "rate_limited",
            f"You already got {self.per_day} free {keys} today. Please try again tomorrow.",
            headers=headers,
        )

    def check_quota(self, ip_hash: str) -> None:
        """429 before asking Cloudflare, so a visitor over the limit doesn't spend a token."""
        now = self.service.clock()
        with self.service._connect() as conn:
            count, oldest = db.trial_keys_since(conn, ip_hash, self._window_start(now))
        if count >= self.per_day:
            raise self._limit_error(oldest, now)

    def issue(self, ip_hash: str) -> dict[str, object]:
        """Count and insert under one write lock, so parallel requests can't pass the limit."""
        now = self.service.clock().replace(microsecond=0)
        expires = now + self.ttl
        key = db.generate_key(db.KIND_TRIAL)
        with self.service._connect() as conn:
            db.begin(conn)
            try:
                count, oldest = db.trial_keys_since(conn, ip_hash, self._window_start(now))
                if count >= self.per_day:
                    raise self._limit_error(oldest, now)
                key_id = db.create_key(
                    conn,
                    TRIAL_KEY_NAME,
                    db.hash_key(key),
                    db.iso(now),
                    kind=db.KIND_TRIAL,
                    expires_at=db.iso(expires),
                    created_ip_hash=ip_hash,
                )
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        logger.info("trial key %d created", key_id)
        return {
            "key": key,
            "expires_at": db.iso(expires),
            "ttl_seconds": int(self.ttl.total_seconds()),
            "example_curl": self.example_curl(key),
        }

    def example_curl(self, key: str) -> str:
        return (
            f"curl -X POST {self.api_base_url}/v1/sites \\\n"
            f'  -H "Authorization: Bearer {key}" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            "  -d '{\"files\":[{\"path\":\"index.html\",\"content\":\"<h1>Hello from my agent</h1>\"}]}'"
        )

    # CORS, for the sites home page only

    def cors_headers(self, request: Request) -> dict[str, str]:
        if request.headers.get("origin", "").lower() != self.allowed_origin:
            return {"Vary": "Origin"}
        return {"Access-Control-Allow-Origin": self.allowed_origin, "Vary": "Origin"}


EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s.]+")
MAX_EMAIL_LENGTH = 254


def normalize_email(raw: str) -> str | None:
    email = raw.strip().lower()
    if len(email) > MAX_EMAIL_LENGTH or not EMAIL_RE.fullmatch(email):
        return None
    return email


DISABLED = ApiError(503, "trial_keys_disabled", "Free trial keys are not enabled on this server.")


def _trial_keys(request: Request) -> TrialKeys | None:
    return request.app.state.trial_keys


@router.options("/trial-keys", include_in_schema=False)
async def trial_keys_preflight(request: Request) -> Response:
    trial = _trial_keys(request)
    headers = trial.cors_headers(request) if trial else {"Vary": "Origin"}
    if "Access-Control-Allow-Origin" in headers:
        headers |= {
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "600",
        }
    return Response(status_code=204, headers=headers)


@router.post("/trial-keys")
async def create_trial_key(request: Request) -> Response:
    trial = _trial_keys(request)
    cors = trial.cors_headers(request) if trial else {}
    try:
        if trial is None:
            raise DISABLED
        raw = await read_json_body(request, MAX_TRIAL_BODY_BYTES)
        token = _parse(raw)
        ip = trial.client_ip(request)
        ip_hash = trial.ip_hash(ip)
        await run_in_threadpool(trial.check_quota, ip_hash)
        try:
            passed = await run_in_threadpool(trial.verifier.verify, token, ip)
        except TurnstileUnavailable:
            raise ApiError(503, "bot_check_unavailable", "The bot check is unavailable right now. Please try again in a minute.") from None
        if not passed:
            raise ApiError(403, "bot_check_failed", "The bot check did not pass. Reload the page and try again.")
        result = await run_in_threadpool(trial.issue, ip_hash)
    except ApiError as exc:
        return error_response(exc.status_code, exc.code, exc.message, {**(exc.headers or {}), **cors})
    # The key is shown once: never cached anywhere on the way back.
    return JSONResponse(result, status_code=201, headers={**cors, "Cache-Control": "no-store"})


KEEP_MOVED = (
    "Keeping sites now happens in the dashboard: open it with your free key and click "
    "Keep my sites. We email you a link to confirm your address."
)


@router.api_route("/trial-keys/keep", methods=["POST", "OPTIONS"], include_in_schema=False)
async def keep_moved(request: Request) -> Response:
    """The old "Keep it" took an email without checking it. Keeping now goes through a
    confirmed email (POST /auth/keep from the dashboard, app/api/email_login.py)."""
    trial = _trial_keys(request)
    cors = trial.cors_headers(request) if trial else {}
    return error_response(410, "keep_moved", KEEP_MOVED, cors)


def _parse(raw: bytes) -> str:
    try:
        return TrialKeyIn.model_validate_json(raw).turnstile_token
    except ValidationError as exc:
        if any(error["type"] == "json_invalid" for error in exc.errors()):
            raise ApiError(400, "bad_request", "request body is not valid JSON") from None
        raise ApiError(422, "validation_error", describe(exc)) from None

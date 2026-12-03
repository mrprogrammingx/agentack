"""Email sign-in for people: the light /login and /dashboard.

1. POST /auth/email {"email", "accepted_terms"} (from /login): always 202 "sent", whether or
   not the address has an account. Without the agreement to the Terms of Service and Privacy
   Policy (accepted_terms: true, or the current LEGAL_VERSION) it is 400 terms_not_accepted;
   POST /auth/keep asks the same. The agreed version and its time ride on the link, and go
   onto the account when the link is confirmed (step 3). It stores a link token (32 random bytes, kept only as a SHA-256 hash,
   single use, LINK_TTL) and emails API_BASE_URL/auth/verify?token=... At most
   LINKS_PER_EMAIL_PER_HOUR links per address and LINKS_PER_IP_PER_HOUR per visitor IP,
   both counted by salted hash (IP_HASH_SALT).
2. The link works only in the browser that asked for it: POST /auth/email sets an HttpOnly
   cookie (BROWSER_COOKIE) whose hash the link row holds. Without that, anyone could ask
   for a link with someone else's address and catch the owner's click.
3. GET /auth/verify only shows a "Sign in" button, because mail scanners open links.
   POST /auth/verify uses the link up, finds the email's account and starts a session,
   then sends the browser to /dashboard.
4. The account: the email's one unrevoked key (kept, or standard after upgrade-key). An
   email with no key gets a new kept key; its plaintext is thrown away, because a browser
   never needs it. Nothing here ever rotates a key, so the key agentack-mcp stores for
   the same email keeps working.
5. The session: SESSION_COOKIE, an HttpOnly, SameSite=Lax cookie holding 32 random
   bytes, stored only as a hash. It belongs to the email, not to a key, so it follows the
   account when agentack-mcp rotates its key. It lasts SESSION_TTL and is renewed (at most
   once a RENEW_EVERY) whenever it is used. The /v1 routes accept it in place of an API key
   (auth.py); for anything but GET and HEAD the request must come from this origin. Lax,
   not Strict: a link from an email or another site then arrives signed in (the dashboard
   doesn't flash the sign-in), while other sites' background requests still never carry it.
6. POST /auth/logout ends the session on the server and clears the cookie.

Both cookies are __Host- cookies: Secure, Path=/ and no Domain, so only this exact host can
set or read them, never a sibling such as a user's site at <slug>.<domain> (README "Site
addresses"). Browsers count http://localhost as secure, so they work in local development
too; any other plain-http API address can't keep a session. The session cookie's old name
(OLD_SESSION_COOKIE) is still read, never written, for one release: see session_cookie().

No email address or link is ever logged.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import logging
import secrets
import sqlite3
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from app.api.errors import ApiError, error_response
from app.api.mail import ConsoleMailer, MailError, Mailer, ResendMailer
from app.api.routes import read_json_body
from app.api.schemas import describe
from app.api.service import SiteService
from app.api.trial import MIN_SALT_LENGTH, client_ip, normalize_email, origin_of
from app import trial_rules
from app.config import Settings
from app.legal import LEGAL_VERSION, accepted
from app.storage import db
from app.storage.layout import KEPT_MARKER
from app.ui import render_page

logger = logging.getLogger("agentack.api")

LINK_TTL = timedelta(minutes=trial_rules.EMAIL_LINK_MINUTES)
# Link records (with their salted email and IP hashes) are deleted once this old.
LINK_RECORDS_KEPT = timedelta(days=1)
SESSION_TTL = timedelta(days=30)
RENEW_EVERY = timedelta(days=1)
LINKS_PER_EMAIL_PER_HOUR = 3
LINKS_PER_IP_PER_HOUR = 10
HOUR = timedelta(hours=1)
BROWSER_COOKIE = "__Host-agentack_signin"
SESSION_COOKIE = "__Host-agentack_session"
# A marker that says only "this browser has a session": "1", not HttpOnly, nothing worth
# stealing. The session cookie is HttpOnly, so page scripts cannot see it, and the public
# pages are cached, so the server cannot put the state into their HTML; app/ui/header.js
# reads this marker to show Dashboard instead of Sign in and Start free. Set, renewed and
# cleared only together with SESSION_COOKIE (set_session_cookie, clear_session_cookie), with
# the same lifetime and attributes. It never signs anyone in: every request still needs
# the session itself.
SIGNED_IN_COOKIE = "__Host-agentack_signed_in"
# The session cookie's name before sites moved to subdomains. Read for one release, so a
# browser signed in before that deploy stays signed in; never written. Its first use on GET
# /v1/account (the dashboard's first call) writes the new cookie. Remove it in the release
# after (SESSION_TTL later every old cookie has expired anyway).
OLD_SESSION_COOKIE = "agentack_session"
MAX_EMAIL_BODY_BYTES = 2 * 1024
MAX_FORM_BYTES = 1024
TOKEN_BYTES = 32
TOKEN_CHARS = 43  # token_urlsafe(32)

# The confirm page posts to itself. Its Referrer-Policy is same-origin, not no-referrer:
# with no-referrer, browsers send "Origin: null" on the form, which the same-origin check
# below would refuse. same-origin still sends nothing to other sites.
VERIFY_CSP = (
    "default-src 'none'; script-src 'none'; style-src 'self'; img-src 'self' data:; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
VERIFY_HEADERS = {
    "Content-Security-Policy": VERIFY_CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
}

router = APIRouter()


class EmailIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    email: str = Field(max_length=1000)
    # The "I agree to the Terms of Service and Privacy Policy" box: true, or LEGAL_VERSION.
    accepted_terms: bool | str | None = Field(default=None, union_mode="left_to_right")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_token(value: str) -> bool:
    return len(value) == TOKEN_CHARS and all(c.isalnum() or c in "-_" for c in value)


def same_origin(request: Request, origin: str) -> bool:
    """A request this origin's own pages sent. Browsers send Sec-Fetch-Site on every
    request; a fetch with no-referrer sends "Origin: null", so either signal is enough, but
    a request from another site is refused whatever else it carries."""
    site = request.headers.get("sec-fetch-site")
    if site is not None and site != "same-origin":
        return False
    sent = request.headers.get("origin")
    if site == "same-origin":
        return sent is None or sent == "null" or sent.lower() == origin
    return sent is not None and sent.lower() == origin


def clear_marker_header() -> str:
    """A Set-Cookie value that clears SIGNED_IN_COOKIE: sent with the 401 for a session
    cookie whose session has ended (signed out elsewhere, or revoked), so the header stops
    saying Dashboard. The dead session cookie itself does no harm and runs out."""
    response = Response()
    response.delete_cookie(SIGNED_IN_COOKIE, path="/", httponly=False, samesite="lax", secure=True)
    return response.headers["set-cookie"]


def session_cookie(request: Request) -> tuple[str, bool]:
    """The session cookie's value ("" for none), and whether it came under
    OLD_SESSION_COOKIE. The new name wins when a browser sends both."""
    value = request.cookies.get(SESSION_COOKIE, "")
    if value:
        return value, False
    old = request.cookies.get(OLD_SESSION_COOKIE, "")
    return old, bool(old)


def make_mailer(settings: Settings) -> Mailer | None:
    """Resend when both settings are there; the log on a localhost API URL; else None."""
    if settings.resend_api_key and settings.mail_from:
        return ResendMailer(settings.resend_api_key, settings.mail_from)
    host = settings.api_base_url.lower().split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    if host in ("localhost", "127.0.0.1", "[::1]"):
        return ConsoleMailer()
    return None


class EmailLogin:
    """The link, the session and the account lookups, under the service's write lock."""

    def __init__(self, service: SiteService, settings: Settings, mailer: Mailer) -> None:
        if len(settings.ip_hash_salt) < MIN_SALT_LENGTH:
            raise ValueError(f"email sign-in needs IP_HASH_SALT of at least {MIN_SALT_LENGTH} characters")
        self.service = service
        self.mailer = mailer
        self.api_base_url = settings.api_base_url.rstrip("/")
        self.origin = origin_of(self.api_base_url)
        self.ip_header = settings.client_ip_header
        self.keep_enabled = settings.keep_enabled
        # Named in the people's notices ("contact us at ..."); empty: just "contact us".
        self.contact_email = settings.contact_email
        self._salt = settings.ip_hash_salt.encode("utf-8")

    # Hashes and cookies

    def _mac(self, purpose: str, value: str) -> str:
        return hmac.new(self._salt, f"{purpose}:{value}".encode("utf-8"), hashlib.sha256).hexdigest()

    def ip_hash(self, request: Request) -> str:
        return self._mac("ip", client_ip(request, self.ip_header) or "unknown")

    # __Host- cookies: always Secure and Path=/, never a Domain (a browser refuses them otherwise).

    def set_browser_cookie(self, response: Response, value: str) -> None:
        response.set_cookie(
            BROWSER_COOKIE, value, max_age=int(HOUR.total_seconds()), path="/",
            httponly=True, samesite="lax", secure=True,
        )

    def set_session_cookie(self, response: Response, value: str) -> None:
        response.set_cookie(
            SESSION_COOKIE, value, max_age=int(SESSION_TTL.total_seconds()), path="/",
            httponly=True, samesite="lax", secure=True,
        )
        response.set_cookie(
            SIGNED_IN_COOKIE, "1", max_age=int(SESSION_TTL.total_seconds()), path="/",
            httponly=False, samesite="lax", secure=True,
        )

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=True)
        response.delete_cookie(SIGNED_IN_COOKIE, path="/", httponly=False, samesite="lax", secure=True)

    # 1. The link

    def request_link(
        self, email: str, ip_hash: str, browser: str, trial_key_id: int | None = None, terms_version: str = LEGAL_VERSION
    ) -> str | None:
        """Store a new link and return its token, or None when a limit is reached (the
        caller answers 429). The email is already normalized. A trial_key_id makes it a
        "Keep my sites" link: confirming it also moves that trial key's sites. Sign-in and
        keep links share the limits. terms_version is the Terms and Privacy version the
        person agreed to with this request; it is stored with the link, timed now."""
        now_dt = self.service.clock()
        now, hour_ago = db.iso(now_dt), db.iso(now_dt - HOUR)
        email_hash = self._mac("email", email)
        token = secrets.token_urlsafe(TOKEN_BYTES)
        with self.service._connect() as conn:
            db.begin(conn)
            try:
                # Old rows go first: nothing is kept longer than the limits need.
                conn.execute("DELETE FROM login_links WHERE created_at < ?", (db.iso(now_dt - LINK_RECORDS_KEPT),))
                by_ip = conn.execute(
                    "SELECT COUNT(*) AS n FROM login_links WHERE ip_hash = ? AND created_at > ?", (ip_hash, hour_ago)
                ).fetchone()["n"]
                by_email = conn.execute(
                    "SELECT COUNT(*) AS n FROM login_links WHERE email_hash = ? AND created_at > ?", (email_hash, hour_ago)
                ).fetchone()["n"]
                if by_ip >= LINKS_PER_IP_PER_HOUR or by_email >= LINKS_PER_EMAIL_PER_HOUR:
                    db.rollback(conn)
                    return None
                conn.execute(
                    "INSERT INTO login_links"
                    " (token_hash, email, email_hash, ip_hash, browser_hash, created_at, expires_at, trial_key_id,"
                    " terms_version, terms_accepted_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        token_hash(token), email, email_hash, ip_hash, token_hash(browser), now,
                        db.iso(now_dt + LINK_TTL), trial_key_id, terms_version, now,
                    ),
                )
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        return token

    def link_url(self, token: str) -> str:
        return f"{self.api_base_url}/auth/verify?{urlencode({'token': token})}"

    # 2-3. Checking and using the link

    def check_link(self, token: str, browser: str) -> str:
        """"sign_in" or "keep" (a good link of that kind), "bad" (unknown, used or expired)
        or "other_browser"."""
        if not is_token(token):
            return "bad"
        with self.service._connect() as conn:
            row = conn.execute(
                "SELECT browser_hash, trial_key_id FROM login_links WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                (token_hash(token), self.service.now()),
            ).fetchone()
        if row is None:
            return "bad"
        if not browser or not hmac.compare_digest(token_hash(browser), row["browser_hash"]):
            return "other_browser"
        return "sign_in" if row["trial_key_id"] is None else "keep"

    def use_link(self, token: str, browser: str) -> str:
        """Use the link up and start a session. A "Keep my sites" link first moves its trial
        key's sites into the email's account. Returns the session token. Raises ApiError:
        link_invalid, other_browser, keep_expired, account_disabled or email_ambiguous."""
        if not is_token(token):
            raise ApiError(400, "link_invalid", "This link doesn't work any more.")
        now_dt = self.service.clock()
        now = db.iso(now_dt)
        session = secrets.token_urlsafe(TOKEN_BYTES)
        moved: list[str] = []
        account_kind = db.KIND_KEPT
        with self.service._connect() as conn:
            db.begin(conn)
            try:
                row = conn.execute(
                    "SELECT email, browser_hash, trial_key_id, terms_version, terms_accepted_at FROM login_links"
                    " WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                    (token_hash(token), now),
                ).fetchone()
                if row is None:
                    raise ApiError(400, "link_invalid", "This link doesn't work any more.")
                if not browser or not hmac.compare_digest(token_hash(browser), row["browser_hash"]):
                    raise ApiError(400, "other_browser", "Open the link in the browser where you asked for it.")
                email = row["email"]
                # Used up, and the address is gone from the row; its salted hash stays for the limits.
                conn.execute(
                    "UPDATE login_links SET used_at = ?, email = '' WHERE token_hash = ?", (now, token_hash(token))
                )
                account_id = self._account_key(conn, email, now)
                # The agreement given when the link was asked for (links made before the
                # agreement existed carry none).
                if row["terms_version"]:
                    db.record_terms(conn, account_id, row["terms_version"], row["terms_accepted_at"] or now)
                if row["trial_key_id"] is not None:
                    account_kind, moved = self._keep(conn, int(row["trial_key_id"]), account_id, now)
                conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
                conn.execute(
                    "INSERT INTO sessions (token_hash, email, created_at, expires_at, last_used_at) VALUES (?, ?, ?, ?, ?)",
                    (token_hash(session), email, now, db.iso(now_dt + SESSION_TTL), now),
                )
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        # After the commit, as the old keep did: the banner and the expiry go at once; a kept
        # account's restrictions stay ("kept" marker), a full key's go.
        for slug in moved:
            try:
                if account_kind == db.KIND_KEPT:
                    self.service.layout.write_trial(slug, KEPT_MARKER)
                else:
                    self.service.layout.remove_trial(slug)
            except OSError:
                logger.exception("could not update the marker of a kept site")
        if moved or row["trial_key_id"] is not None:
            logger.info("guest sites kept by email confirmation: %d", len(moved))
        logger.info("email sign-in completed")
        return session

    def _keep(self, conn: sqlite3.Connection, trial_id: int, account_id: int, now: str) -> tuple[str, list[str]]:
        """Inside the caller's write lock: move a still-live trial key's sites to the account.
        Returns (the account's kind, the moved slugs). Raises keep_expired when the guest
        time ran out (or the key is gone), so nothing is half done."""
        trial = db.get_key_state(conn, trial_id)
        if (
            trial is None
            or trial["kind"] != db.KIND_TRIAL
            or trial["purged_at"] is not None
            or db.is_expired(trial, now)
            or db.get_unrevoked_key(conn, trial_id) is None
        ):
            raise ApiError(400, "keep_expired", "Your guest time ran out before the email was confirmed.")
        account = db.get_key_state(conn, account_id)
        kind = account["kind"] if account is not None else db.KIND_KEPT
        return kind, db.move_trial_sites(conn, trial_id, account_id, kind, now)

    def _account_key(self, conn: sqlite3.Connection, email: str, now: str) -> int:
        """Inside the caller's write lock: the email's key id, made if the email is new.
        Never rotates a key."""
        active = db.active_keys_with_email(conn, email)
        if len(active) > 1:
            raise ApiError(409, "email_ambiguous", "More than one key has this email; the operator must resolve it.")
        if active:
            return int(active[0]["id"])
        if db.count_keys_with_email(conn, email):
            # Only an operator revokes a key without rotating it: don't undo that.
            raise ApiError(403, "account_disabled", "This account is disabled.")
        # The plaintext key is never shown or stored: a browser signs in with its session.
        key_id = db.create_account_key(conn, db.hash_key(db.generate_key(db.KIND_KEPT)), email, now)
        logger.info("account key %d created by email sign-in", key_id)
        return key_id

    # 5. Sessions

    def session_key(self, session: str) -> tuple[int, bool] | None:
        """(key id, renewed) for a live session, or None. Renews it at most once a
        RENEW_EVERY, so most requests only read."""
        if not is_token(session):
            return None
        now_dt = self.service.clock()
        now = db.iso(now_dt)
        digest = token_hash(session)
        with self.service._connect() as conn:
            row = conn.execute(
                "SELECT email, last_used_at FROM sessions WHERE token_hash = ? AND expires_at > ?", (digest, now)
            ).fetchone()
            if row is None:
                return None
            active = db.active_keys_with_email(conn, row["email"])
            if len(active) != 1:
                return None
            renewed = row["last_used_at"] <= db.iso(now_dt - RENEW_EVERY)
            if renewed:
                db.begin(conn)
                try:
                    conn.execute(
                        "UPDATE sessions SET expires_at = ?, last_used_at = ? WHERE token_hash = ?",
                        (db.iso(now_dt + SESSION_TTL), now, digest),
                    )
                    db.commit(conn)
                except BaseException:
                    db.rollback(conn)
                    raise
        return int(active[0]["id"]), renewed

    def end_session(self, session: str) -> None:
        if not is_token(session):
            return
        with self.service._connect() as conn:
            db.begin(conn)
            try:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(session),))
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise


def _login(request: Request) -> EmailLogin | None:
    return request.app.state.email_login


DISABLED = ApiError(503, "email_sign_in_disabled", "Email sign-in is not enabled on this server.")
CROSS_SITE = ApiError(403, "forbidden", "cross-origin request")
TERMS_NOT_ACCEPTED = ApiError(
    400, "terms_not_accepted",
    "Please agree to the Terms of Service and Privacy Policy to continue (accepted_terms: true).",
)


async def _email(request: Request) -> str:
    """The normalized email of a sign-in or keep request that agrees to the current Terms
    and Privacy Policy. Making an account (or signing in to one) needs that agreement."""
    raw = await read_json_body(request, MAX_EMAIL_BODY_BYTES)
    try:
        body = EmailIn.model_validate_json(raw)
    except ValidationError as exc:
        raise ApiError(422, "invalid_request", describe(exc)) from None
    email = normalize_email(body.email)
    if email is None:
        raise ApiError(422, "invalid_email", "That doesn't look like an email address.")
    if not accepted(body.accepted_terms):
        raise TERMS_NOT_ACCEPTED
    return email


async def _send_link(request: Request, login: EmailLogin, email: str, trial_key_id: int | None) -> Response:
    """Store the link, email it and answer 202 (the same for every address)."""
    browser = request.cookies.get(BROWSER_COOKIE, "")
    if not is_token(browser):
        browser = secrets.token_urlsafe(TOKEN_BYTES)
    token = await run_in_threadpool(login.request_link, email, login.ip_hash(request), browser, trial_key_id)
    if token is None:
        response = error_response(429, "rate_limited", "Too many emails. Please wait an hour and try again.")
        response.headers["Retry-After"] = str(int(HOUR.total_seconds()))
        return response
    send = login.mailer.send_sign_in if trial_key_id is None else login.mailer.send_keep
    try:
        await run_in_threadpool(send, email, login.link_url(token), int(LINK_TTL.total_seconds() // 60))
    except MailError as exc:
        logger.error("sign-in email not sent: %s", exc)
        raise ApiError(503, "mail_failed", "We couldn't send the email. Please try again in a few minutes.") from None
    # The same answer for every address: it never says whether an account exists.
    response = JSONResponse({"status": "sent"}, status_code=202, headers={"Cache-Control": "no-store"})
    login.set_browser_cookie(response, browser)
    return response


@router.post("/auth/email")
async def request_email_link(request: Request) -> Response:
    login = _login(request)
    if login is None:
        raise DISABLED
    if not same_origin(request, login.origin):
        raise CROSS_SITE
    return await _send_link(request, login, await _email(request), None)


KEEP_DISABLED = ApiError(503, "keep_disabled", "Keeping sites is not available on this server.")
NOT_A_GUEST = ApiError(422, "not_a_trial_key", "Only a guest's free key can be kept; this key is already permanent.")


@router.post("/auth/keep")
async def request_keep_link(request: Request) -> Response:
    """"Keep my sites" from the dashboard: the guest's free key (Bearer) and an email. The
    email gets a link; confirming it (in this browser, before the guest time runs out)
    moves the guest's sites into that email's account and signs the browser in to it."""
    login = _login(request)
    if login is None:
        raise DISABLED
    if not login.keep_enabled:
        raise KEEP_DISABLED
    if not same_origin(request, login.origin):
        raise CROSS_SITE
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    key = key.strip()
    if scheme.lower() != "bearer" or not db.KEY_RE.fullmatch(key):
        raise ApiError(401, "unauthorized", "missing API key", headers={"WWW-Authenticate": "Bearer"})
    trial_id = await run_in_threadpool(login.service.authenticate, key)
    with login.service._connect() as conn:
        row = db.get_key_state(conn, trial_id)
    if row is None or row["kind"] != db.KIND_TRIAL:
        raise NOT_A_GUEST
    return await _send_link(request, login, await _email(request), trial_id)


# The confirm page

def _page(request: Request, title: str, body: str, status: int = 200) -> Response:
    state = request.app.state
    document = render_page(
        title, f'<section class="card signin-card verify-card">\n{body}</section>', "link",
        noindex=True, header_html=state.ag_header_html, favicon_links=state.agentack_favicon_links,
        body_class="ag-home ag-app", footer=state.people_footer,
    ).encode("utf-8")
    return Response(
        b"" if request.method == "HEAD" else document, status_code=status, media_type="text/html; charset=utf-8",
        headers={**VERIFY_HEADERS, "Content-Length": str(len(document))},
    )


def _notice(request: Request, title: str, message: str, status: int) -> Response:
    body = (
        f"<h1>{html.escape(title, quote=False)}</h1>\n<p>{message}</p>\n"
        '<p><a class="button guest-button" href="/login">Back to sign-in</a></p>\n'
    )
    return _page(request, title, body, status)


def _contact_us(login: "EmailLogin", before: str = "", after: str = ".") -> str:
    """'[<before> c|C]ontact us at <a href="mailto:x">x</a><after>' (escaped), or without an
    address '... contact us<after>'. People read these notices: no key, no operator."""
    words = f"{before} contact us" if before else "Contact us"
    if not login.contact_email:
        return f"{words}{after}"
    mail = html.escape(login.contact_email, quote=True)
    return f'{words} at <a href="mailto:{mail}">{mail}</a>{after}'


def bad_link(request: Request) -> Response:
    return _notice(
        request, "This link doesn't work any more",
        "Sign-in links work once, for 15 minutes. Ask for a new one on the sign-in page.", 400,
    )


def other_browser(request: Request) -> Response:
    return _notice(
        request, "Open the link in the same browser",
        "For your safety, a sign-in link works only in the browser where you typed your email. "
        "Open it there, or ask for a new link in this browser.", 400,
    )


@router.api_route("/auth/verify", methods=["GET", "HEAD"], include_in_schema=False)
async def verify_page(request: Request) -> Response:
    login = _login(request)
    if login is None:
        return _notice(request, "Email sign-in is off", "Email sign-in isn't available here yet.", 404)
    token = request.query_params.get("token", "")
    kind = await run_in_threadpool(login.check_link, token, request.cookies.get(BROWSER_COOKIE, ""))
    if kind == "bad":
        return bad_link(request)
    if kind == "other_browser":
        return other_browser(request)
    # Mail scanners open links: only this button uses the link up.
    if kind == "keep":
        title, heading, text, button = (
            "Keep your sites",
            "Keep your sites?",
            "Your guest sites move to this email's account, and you're signed in to it. "
            "If you didn't ask for this, close this page.",
            "Keep my sites",
        )
    else:
        title, heading, text, button = (
            "Sign in",
            "Sign in to AgenTack?",
            "You'll go to your dashboard. If you didn't ask to sign in, close this page.",
            "Sign in",
        )
    body = (
        f"<h1>{heading}</h1>\n<p>{text}</p>\n"
        '<form method="post" action="/auth/verify">\n'
        f'<input type="hidden" name="token" value="{html.escape(token, quote=True)}">\n'
        f'<button type="submit">{button}</button>\n'
        "</form>\n"
    )
    return _page(request, title, body)


@router.post("/auth/verify", include_in_schema=False)
async def verify_submit(request: Request) -> Response:
    login = _login(request)
    if login is None:
        return _notice(request, "Email sign-in is off", "Email sign-in isn't available here yet.", 404)
    if not same_origin(request, login.origin):
        return error_response(403, "forbidden", "cross-origin request")
    declared = request.headers.get("content-length", "")
    if not declared.isdigit() or int(declared) > MAX_FORM_BYTES:
        return bad_link(request)
    form = parse_qs((await request.body())[:MAX_FORM_BYTES].decode("utf-8", "replace"))
    token = form.get("token", [""])[0]
    try:
        session = await run_in_threadpool(login.use_link, token, request.cookies.get(BROWSER_COOKIE, ""))
    except ApiError as exc:
        if exc.code == "other_browser":
            return other_browser(request)
        if exc.code == "account_disabled":
            message = _contact_us(login, after=" if you think this is a mistake.")
            return _notice(request, "This account is disabled", message, 403)
        if exc.code == "email_ambiguous":
            return _notice(request, "Sign-in couldn't be finished", _contact_us(login, "Please try again, or"), 409)
        if exc.code == "keep_expired":
            return _notice(
                request, "Your guest time ran out",
                "Your guest time ended before the email was confirmed, so the guest sites are gone. "
                "Sign in with your email, or try again as a guest.", 400,
            )
        return bad_link(request)
    response = RedirectResponse("/dashboard", status_code=303, headers={"Cache-Control": "no-store"})
    login.set_session_cookie(response, session)
    return response


@router.post("/auth/logout", include_in_schema=False)
async def logout(request: Request) -> Response:
    login = _login(request)
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    if login is None:
        return response
    if not same_origin(request, login.origin):
        return error_response(403, "forbidden", "cross-origin request")
    # Both names: a browser may still send the old one (OLD_SESSION_COOKIE), whose session
    # then ends too, so that cookie is left dead and expires by itself.
    for name in (SESSION_COOKIE, OLD_SESSION_COOKIE):
        await run_in_threadpool(login.end_session, request.cookies.get(name, ""))
    login.clear_session_cookie(response)
    return response

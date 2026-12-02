"""/admin: the operator's pages, behind one password (ADMIN_PASSWORD).

- No password set: every /admin route is a plain 404, as if it didn't exist.
- The password is compared in constant time. Wrong passwords are limited per visitor IP
  (MAX_FAILURES per FAILURE_WINDOW); after that, even the right one gets 429 until the
  window passes, so guessing is slow.
- A correct password sets an HttpOnly, SameSite=Strict cookie holding an expiry and an
  HMAC of it. The HMAC key is random per process: a restart signs everyone out, and no
  session is stored anywhere.
- The overview shows counts only. The lists (app/api/admin_views.py: sites, temporary
  sites, keys, names) show records, never a key, key hash, IP hash or session token; emails
  only on the key pages.
- POSTs must come from this origin (Origin header), and every page sets noindex, no-store
  and a CSP with no scripts at all.
- Actions (app/api/admin_actions.py: delete a site, revoke, upgrade or delete a key, release
  a name, revoke every trial key) run only from a confirmation form that carries a one-time
  token (an HMAC of the session cookie, the action, the item and a random nonce) and the
  password again; a wrong password counts toward the same lockout as the sign-in. One action
  runs at a time, and a form whose token already completed an action does nothing again.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import secrets
import shutil
import threading
from collections import deque
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.api import admin_actions, admin_views
from app.api.errors import error_response
from app.api.service import Clock
from app.api.trial import client_ip, origin_of
from app.storage import db
from app.ui import render_page

ADMIN_PASSWORD_MIN_LENGTH = 16
SESSION_HOURS = 12
MAX_FAILURES = 5
FAILURE_WINDOW = timedelta(minutes=15)
MAX_FORM_BYTES = 1024
MAX_TRACKED_IPS = 10_000
COOKIE = "ap_admin"

ADMIN_CSP = (
    "default-src 'none'; script-src 'none'; style-src 'self'; img-src 'self' data:; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
ADMIN_HEADERS = {
    "Content-Security-Policy": ADMIN_CSP,
    "X-Content-Type-Options": "nosniff",
    # Not no-referrer: with it, browsers send "Origin: null" on the sign-in form, and the
    # same-origin check below would refuse it. same-origin still sends nothing elsewhere.
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
}

router = APIRouter(prefix="/admin", include_in_schema=False)


@dataclass
class AdminAuth:
    password: str
    api_base_url: str
    ip_header: str
    clock: Clock
    data_dir: Path
    # Where the pages show times (AGENTACK_ADMIN_TIMEZONE); UTC by default. Display only.
    zone: tzinfo = UTC
    _key: bytes = field(default_factory=lambda: secrets.token_bytes(32))
    _failures: dict[str, deque[datetime]] = field(default_factory=dict)
    # Held while an action checks its token, runs and logs, so a form sent twice at once
    # still acts once (the token key is per process, like the session key).
    action_lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        if len(self.password) < ADMIN_PASSWORD_MIN_LENGTH:
            raise ValueError(
                f"ADMIN_PASSWORD must be at least {ADMIN_PASSWORD_MIN_LENGTH} characters "
                "(try: openssl rand -base64 24), or empty to turn /admin off"
            )
        self.secure = self.api_base_url.lower().startswith("https://")
        self.origin = origin_of(self.api_base_url)

    # Password and rate limit

    def check_password(self, given: str) -> bool:
        a = hashlib.sha256(given.encode("utf-8")).digest()
        b = hashlib.sha256(self.password.encode("utf-8")).digest()
        return hmac.compare_digest(a, b)

    def _recent(self, ip: str) -> deque[datetime]:
        cutoff = self.clock() - FAILURE_WINDOW
        attempts = self._failures.get(ip, deque())
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        return attempts

    def blocked(self, ip: str) -> bool:
        return len(self._recent(ip)) >= MAX_FAILURES

    def record_failure(self, ip: str) -> None:
        if ip not in self._failures and len(self._failures) >= MAX_TRACKED_IPS:
            # Drop IPs whose failures have all aged out; if none, the oldest entry.
            for old in [k for k in self._failures if not self._recent(k)] or [next(iter(self._failures))]:
                del self._failures[old]
        attempts = self._recent(ip)
        attempts.append(self.clock())
        self._failures[ip] = attempts

    def clear_failures(self, ip: str) -> None:
        self._failures.pop(ip, None)

    # Session cookie

    def _sign(self, expires: int) -> str:
        return hmac.new(self._key, str(expires).encode(), hashlib.sha256).hexdigest()

    def new_session(self) -> str:
        expires = int((self.clock() + timedelta(hours=SESSION_HOURS)).timestamp())
        return f"{expires}.{self._sign(expires)}"

    def valid_session(self, cookie: str | None) -> bool:
        if not cookie or "." not in cookie:
            return False
        raw, _, sig = cookie.partition(".")
        if not raw.isdigit() or not hmac.compare_digest(sig, self._sign(int(raw))):
            return False
        return int(raw) > self.clock().timestamp()

    # One-time action tokens: "{nonce}.{hmac}", bound to this session, the action and the item.

    def _action_sig(self, cookie: str, action: str, item: str, nonce: str) -> str:
        message = f"action|{cookie}|{action}|{item}|{nonce}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def action_token(self, cookie: str, action: str, item: str) -> str:
        nonce = secrets.token_urlsafe(16)
        return f"{nonce}.{self._action_sig(cookie, action, item, nonce)}"

    def action_nonce(self, cookie: str, action: str, item: str, token: str) -> str | None:
        """The token's nonce if it was made for this session, action and item; else None."""
        nonce, _, sig = token.partition(".")
        if not nonce or len(nonce) > 64 or not sig:
            return None
        if not hmac.compare_digest(sig, self._action_sig(cookie, action, item, nonce)):
            return None
        return nonce

    def cookie_header(self, value: str, max_age: int) -> str:
        parts = [f"{COOKIE}={value}", "Path=/admin", f"Max-Age={max_age}", "HttpOnly", "SameSite=Strict"]
        if self.secure:
            parts.append("Secure")
        return "; ".join(parts)


def _admin(request: Request) -> AdminAuth | None:
    return getattr(request.app.state, "admin", None)


def _not_found() -> Response:
    return error_response(404, "not_found", "Not Found")


def _page(request: Request, body: str, status: int = 200, extra: dict[str, str] | None = None) -> Response:
    data = render_page("Admin", body, "link", noindex=True).encode("utf-8")
    headers = {**ADMIN_HEADERS, **(extra or {})}
    return Response(
        b"" if request.method == "HEAD" else data,
        status_code=status,
        media_type="text/html; charset=utf-8",
        headers=headers,
    )


def _login_body(message: str = "") -> str:
    note = f'<p class="error" role="alert">{html.escape(message)}</p>\n' if message else ""
    return (
        '<section class="admin-login">\n'
        '<form class="card signin-card" method="post" action="/admin/login">\n'
        "<h1>Admin</h1>\n"
        "<p>The operator pages of this AgenTack server.</p>\n"
        '<label for="password">Password</label>\n'
        '<input id="password" name="password" type="password" autocomplete="current-password" required autofocus>\n'
        f"{note}"
        '<button type="submit">Sign in</button>\n'
        "</form>\n"
        "</section>"
    )


def _same_origin(request: Request, auth: AdminAuth) -> bool:
    origin = request.headers.get("origin")
    return origin is None or origin.lower() == auth.origin


def _redirect(location: str, cookie: str) -> Response:
    return Response(status_code=303, headers={**ADMIN_HEADERS, "Location": location, "Set-Cookie": cookie})


@router.api_route("", methods=["GET", "HEAD"])
async def admin_home(request: Request) -> Response:
    auth = _admin(request)
    if auth is None:
        return _not_found()
    if not auth.valid_session(request.cookies.get(COOKIE)):
        return _page(request, _login_body())
    snapshot = await run_in_threadpool(_snapshot, request, auth)
    return _page(request, stats_body(snapshot))


async def _show(request: Request, build, arg: object, missing: str = "") -> Response:
    """A signed-in admin page: build(service, now, arg) returns its body, or None for 404."""
    auth = _admin(request)
    if auth is None:
        return _not_found()
    if not auth.valid_session(request.cookies.get(COOKIE)):
        return _page(request, _login_body())
    service = request.app.state.service
    # The pages get "now" in the display zone; every query still converts it to UTC.
    body = await run_in_threadpool(build, service, service.clock().astimezone(auth.zone), arg)
    if body is None:
        return _page(request, admin_views.missing(missing), 404)
    return _page(request, body)


@router.api_route("/sites", methods=["GET", "HEAD"])
async def admin_sites(request: Request) -> Response:
    return await _show(request, admin_views.sites_body, request.query_params)


@router.api_route("/sites/{site_id}", methods=["GET", "HEAD"])
async def admin_site(request: Request, site_id: str) -> Response:
    return await _show(request, admin_views.site_body, site_id, "site")


@router.api_route("/temporary", methods=["GET", "HEAD"])
async def admin_temporary(request: Request) -> Response:
    return await _show(request, admin_views.temporary_body, request.query_params)


@router.api_route("/keys", methods=["GET", "HEAD"])
async def admin_keys(request: Request) -> Response:
    return await _show(request, admin_views.keys_body, request.query_params)


@router.api_route("/keys/{key_id}", methods=["GET", "HEAD"])
async def admin_key(request: Request, key_id: str) -> Response:
    return await _show(request, admin_views.key_body, key_id, "key")


@router.api_route("/names", methods=["GET", "HEAD"])
async def admin_names(request: Request) -> Response:
    return await _show(request, admin_views.names_body, request.query_params)


@router.api_route("/names/{name}", methods=["GET", "HEAD"])
async def admin_name(request: Request, name: str) -> Response:
    return await _show(request, admin_views.name_body, name, "released name")


@router.api_route("/log", methods=["GET", "HEAD"])
async def admin_log(request: Request) -> Response:
    return await _show(request, admin_views.log_body, request.query_params)


@router.api_route("/log/{log_id}", methods=["GET", "HEAD"])
async def admin_log_entry(request: Request, log_id: str) -> Response:
    again = request.query_params.get("again") == "1"
    return await _show(request, admin_views.log_entry_body, (log_id, again), "log line")


# Actions


async def _read_form(request: Request) -> dict[str, str] | None:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM_BYTES:
            return None
    return {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}


def _action_gate(request: Request, action: str, item: str) -> Response | AdminAuth:
    """The checks every action POST passes first: admin on, same origin, signed in, a known
    action and a well-formed item. A Response means stop there; nothing has changed."""
    auth = _admin(request)
    if auth is None:
        return _not_found()
    if not _same_origin(request, auth):
        return error_response(403, "forbidden", "cross-origin request")
    if not auth.valid_session(request.cookies.get(COOKIE)):
        return _page(request, _login_body())
    if action not in admin_actions.ACTIONS or not admin_actions.valid_item(action, item):
        return _page(request, admin_views.missing("item"), 404)
    return auth


async def _confirm_page(request: Request, auth: AdminAuth, action: str, item: str, error: str = "",
                        status: int = 200) -> Response:
    service = request.app.state.service
    token = auth.action_token(request.cookies.get(COOKIE, ""), action, item)
    body = await run_in_threadpool(
        admin_actions.confirm_body, service, service.clock().astimezone(auth.zone), action, item, token, error
    )
    if body is None:
        return _page(request, admin_views.missing(admin_actions.ACTIONS[action][0]), 404)
    return _page(request, body, status)


@router.post("/act/{action}/{item}")
async def admin_act(request: Request, action: str, item: str) -> Response:
    """A Danger zone button: show what the action would do. Changes nothing."""
    gate = _action_gate(request, action, item)
    if isinstance(gate, Response):
        return gate
    return await _confirm_page(request, gate, action, item)


def _run_once(service, auth: AdminAuth, action: str, item: str, nonce: str) -> tuple[int, bool]:
    """Run the action unless this nonce already completed it: (log line id, was it a replay)."""
    nonce_hash = hashlib.sha256(nonce.encode()).hexdigest()
    with auth.action_lock:
        with closing(db.connect(service.layout.db_path)) as conn:
            earlier = db.log_done_with_nonce(conn, nonce_hash)
        if earlier is not None:
            return int(earlier["id"]), True
        return admin_actions.run(service, action, item, nonce_hash).log_id, False


@router.post("/act/{action}/{item}/confirm")
async def admin_act_confirm(request: Request, action: str, item: str) -> Response:
    gate = _action_gate(request, action, item)
    if isinstance(gate, Response):
        return gate
    auth = gate
    service = request.app.state.service
    form = await _read_form(request)
    if form is None:
        return error_response(413, "payload_too_large", f"request body is over {MAX_FORM_BYTES} bytes")
    who = admin_actions.log_item(action, item)

    def refuse(why: str) -> None:
        service.log_refused(admin_actions.SOURCE, action, "form", why, **who)

    nonce = auth.action_nonce(request.cookies.get(COOKIE, ""), action, item, form.get("token", ""))
    if nonce is None:
        await run_in_threadpool(refuse, "missing or invalid form token")
        return await _confirm_page(request, auth, action, item,
                                   "This form has expired or was not made for this. Nothing changed; try again.", 403)
    ip = client_ip(request, auth.ip_header) or "unknown"
    if auth.blocked(ip):
        await run_in_threadpool(refuse, "too many wrong passwords")
        minutes = int(FAILURE_WINDOW.total_seconds() // 60)
        return await _confirm_page(request, auth, action, item,
                                   f"Too many wrong passwords. Nothing changed. Try again in {minutes} minutes.", 429)
    if not auth.check_password(form.get("password", "")):
        auth.record_failure(ip)
        await run_in_threadpool(refuse, "wrong password")
        return await _confirm_page(request, auth, action, item, "Wrong password. Nothing changed.", 401)
    auth.clear_failures(ip)
    log_id, again = await run_in_threadpool(_run_once, service, auth, action, item, nonce)
    location = f"/admin/log/{log_id}" + ("?again=1" if again else "")
    return Response(status_code=303, headers={**ADMIN_HEADERS, "Location": location})


@router.post("/login")
async def admin_login(request: Request) -> Response:
    auth = _admin(request)
    if auth is None:
        return _not_found()
    if not _same_origin(request, auth):
        return error_response(403, "forbidden", "cross-origin request")
    ip = client_ip(request, auth.ip_header) or "unknown"
    if auth.blocked(ip):
        minutes = int(FAILURE_WINDOW.total_seconds() // 60)
        return _page(request, _login_body(f"Too many wrong passwords. Try again in {minutes} minutes."), 429)
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM_BYTES:
            return error_response(413, "payload_too_large", f"request body is over {MAX_FORM_BYTES} bytes")
    password = parse_qs(body.decode("utf-8", "replace")).get("password", [""])[0]
    if not auth.check_password(password):
        auth.record_failure(ip)
        return _page(request, _login_body("Wrong password."), 401)
    auth.clear_failures(ip)
    return _redirect("/admin", auth.cookie_header(auth.new_session(), SESSION_HOURS * 3600))


@router.post("/logout")
async def admin_logout(request: Request) -> Response:
    auth = _admin(request)
    if auth is None:
        return _not_found()
    if not _same_origin(request, auth):
        return error_response(403, "forbidden", "cross-origin request")
    return _redirect("/admin", auth.cookie_header("", 0))


# The numbers


def _dir_bytes(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _snapshot(request: Request, auth: AdminAuth) -> dict[str, object]:
    service = request.app.state.service
    now = auth.clock()
    with closing(db.connect(service.layout.db_path)) as conn:
        stats = db.trial_stats(conn, now)
        overview = db.admin_overview(conn, now, hold_start=service.hold_start())
    disk = shutil.disk_usage(auth.data_dir)
    return {
        "now": db.iso(now),
        "local_now": now.astimezone(auth.zone),
        "expired_markers": len(service.layout.expired_entries()),
        "stats": stats,
        "overview": overview,
        "disk": {"total": disk.total, "used": disk.used, "free": disk.free},
        "data_bytes": _dir_bytes(auth.data_dir),
    }


_size = admin_views.size


def _tiles(items: list[tuple[object, str]]) -> str:
    return '<ul class="stats">\n' + "\n".join(
        f'<li class="stat"><span class="stat-value">{html.escape(str(v))}</span> '
        f'<span class="stat-label">{html.escape(label)}</span></li>'
        for v, label in items
    ) + "\n</ul>\n"


def _bars(rows: list[tuple[str, int]], empty: str) -> str:
    """A horizontal bar chart as inline SVG (sizes are attributes, so the CSP needs no
    inline styles). Each row has its count printed next to it."""
    if not rows or not any(n for _, n in rows):
        return f'<p class="hint">{html.escape(empty)}</p>\n'
    top = max(n for _, n in rows) or 1
    row_h, label_w, bar_w = 28, 150, 260
    height = row_h * len(rows)
    parts = [
        f'<svg class="admin-chart" viewBox="0 0 {label_w + bar_w + 50} {height}" role="img" '
        f'aria-label="{html.escape(empty.split(".")[0])}">'
    ]
    for i, (label, n) in enumerate(rows):
        y = i * row_h
        w = max(2, round(bar_w * n / top)) if n else 0
        parts.append(
            f'<text class="chart-label" x="{label_w - 8}" y="{y + 18}" text-anchor="end">{html.escape(label)}</text>'
            f'<rect class="chart-bar" x="{label_w}" y="{y + 6}" width="{w}" height="16" rx="4"/>'
            f'<text class="chart-value" x="{label_w + w + 6}" y="{y + 18}">{n}</text>'
        )
    parts.append("</svg>")
    return "".join(parts) + "\n"


def _days_chart(per_day: dict[str, dict[str, int]]) -> str:
    """Trial keys (and keeps) per day, last 14 days, as columns."""
    days = list(per_day.items())
    top = max([v["trials"] for _, v in days] + [1])
    # A fixed 640-unit-wide drawing, so text keeps one size however many days there are.
    width, pad_top, chart_h = 640, 18, 120
    step = width / len(days)
    col = step * 0.6
    parts = [
        f'<svg class="admin-chart" viewBox="0 0 {width} {pad_top + chart_h + 22}" role="img" '
        'aria-label="Trial keys and keeps per day, last 14 days">'
    ]
    base = pad_top + chart_h
    for i, (day, v) in enumerate(days):
        x = round(i * step + (step - col) / 2, 1)
        mid = round(x + col / 2, 1)
        h = round(chart_h * v["trials"] / top)
        k = round(chart_h * v["keeps"] / top)
        parts.append(
            f'<rect class="chart-bar" x="{x}" y="{base - h}" width="{col:.1f}" height="{h}" rx="3">'
            f'<title>{day}: {v["trials"]} trial keys, {v["keeps"]} kept</title></rect>'
            f'<rect class="chart-bar-alt" x="{x}" y="{base - k}" width="{col:.1f}" height="{k}" rx="3"/>'
        )
        if v["trials"]:
            parts.append(f'<text class="chart-value" x="{mid}" y="{base - h - 5}" text-anchor="middle">{v["trials"]}</text>')
        parts.append(f'<text class="chart-label" x="{mid}" y="{base + 16}" text-anchor="middle">{day[8:]}</text>')
    parts.append("</svg>")
    return "".join(parts) + "\n"


def stats_body(snap: dict[str, object]) -> str:
    stats: dict = snap["stats"]  # type: ignore[assignment]
    ov: dict = snap["overview"]  # type: ignore[assignment]
    disk: dict = snap["disk"]  # type: ignore[assignment]
    keys: dict = ov["keys"]
    sites: dict = ov["sites"]

    def kind(name: str) -> dict[str, int]:
        return keys.get(name, {"all": 0, "active": 0})

    rejections = sorted(
        ((k.removeprefix("rejected_"), int(v)) for k, v in stats.items() if k.startswith("rejected_") and k != "rejected_total"),
        key=lambda r: -r[1],
    )
    keep_rejections = sorted(
        ((k.removeprefix("keep_rejected_"), int(v)) for k, v in stats.items()
         if k.startswith("keep_rejected_") and k != "keep_rejected_total"),
        key=lambda r: -r[1],
    )
    used_pct = round(100 * disk["used"] / disk["total"]) if disk["total"] else 0
    last_purge = str(ov["last_purge"])[:16].replace("T", " ") if ov["last_purge"] else "never"
    return (
        '<section class="admin">\n'
        + admin_views.head(
            "Admin", f'Counts only. {admin_views.times_hint(snap["local_now"])}. Reload the page to refresh.', "/admin"
        )
        + "<h2>Free trial, today and this week</h2>\n"
        + _tiles([
            (stats["created_24h"], "trial keys, last 24 h"),
            (stats["created_7d"], "trial keys, last 7 days"),
            (stats["active_now"], "trial keys valid now"),
            (stats["live_trial_sites"], "trial sites live now"),
        ])
        + '<div class="card">\n<h3>Trial keys per day (UTC days)</h3>\n'
        '<p class="hint"><span class="legend legend-main"></span> trial keys '
        '<span class="legend legend-alt"></span> of them kept</p>\n'
        + _days_chart(ov["per_day"])
        + "</div>\n"
        "<h2>Conversion</h2>\n"
        + _tiles([
            (stats["published_any"], "trial keys that published"),
            (stats["publishes_per_publishing_key"], "publishes per publishing key"),
            (stats["keeps"], "trials kept (Keep it)"),
            (f'{round(100 * float(stats["keep_rate"]))}%', "keep rate (of keys that published)"),
        ])
        + '<div class="duo">\n'
        '<div class="card">\n<h3>Publishes per trial key</h3>\n'
        + _bars(
            [("0", stats["bucket_0"]), ("1", stats["bucket_1"]), ("2–3", stats["bucket_2_3"]), ("4+", stats["bucket_4_plus"])],
            "No trial keys yet.",
        )
        + "</div>\n"
        '<div class="card">\n<h3>Rejected uploads by reason</h3>\n'
        + _bars(rejections, "No rejected uploads. Many of one reason means someone is probing.")
        + (f'<h3>Rejected keeps</h3>\n{_bars(keep_rejections, "None.")}' if keep_rejections else "")
        + "</div>\n</div>\n"
        "<h2>Keys and sites</h2>\n"
        + _tiles([
            (f'{kind("standard")["active"]} / {kind("standard")["all"]}', "standard keys (active / all)"),
            (f'{kind("kept")["active"]} / {kind("kept")["all"]}', "kept keys (active / all)"),
            (f'{kind("trial")["all"]}', "trial keys ever"),
            (sum(sites.values()), f'sites: {sites.get("standard", 0)} standard, {sites.get("kept", 0)} kept, {sites.get("trial", 0)} trial'),
        ])
        + "<h2>Server</h2>\n"
        + _tiles([
            (f"{used_pct}%", f'disk used ({_size(disk["free"])} free of {_size(disk["total"])})'),
            (_size(int(snap["data_bytes"])), "AgenTack data (database and sites)"),
            (stats["purged"], "expired trial keys purged"),
            (last_purge, "last purge that removed a key"),
        ])
        + (f'<p class="error" role="alert">Disk is {used_pct}% full.</p>\n' if used_pct >= 85 else "")
        + "<h2>Activity</h2>\n"
        + _tiles([
            (ov["publishes"], "publishes, all keys (new sites)"),
            (ov["updates"], "updates, all keys (new versions)"),
            (ov["names_held"], "names held now"),
            (ov["redirects"], "old names redirecting (renames)"),
        ])
        + '<div class="card">\n<h3>Per day, last 14 days (UTC days)</h3>\n'
        + _per_day_table(ov["per_day"])
        + '<p class="hint">Counted from what the database still holds: sites deleted since are not in '
        "“sites created”, an updated site counts once, on the day of its last update, and a rename counts "
        "while its old name is on record. Publishes and updates are only kept as totals per key.</p>\n"
        "</div>\n"
        + f'<p class="hint">{snap["expired_markers"]} purged trial sites still show “expired” '
        '(see <a href="/admin/temporary">Temporary sites</a>).</p>\n'
        "<h2>Abuse reports</h2>\n"
        '<p class="hint">Not recorded by the server: reports arrive by email (AGENTACK_ABUSE_EMAIL). '
        "Look a reported site up under <a href=\"/admin/sites\">Sites</a>; deleting it is "
        "<code>agentack delete-site</code> (deploy/RUNBOOK.md, “Abuse reports”).</p>\n"
        + "</section>"
    )


_PER_DAY_COLUMNS = (
    ("trials", "Trial keys"),
    ("keeps", "Kept"),
    ("sites_created", "Sites created"),
    ("sites_updated", "Sites updated"),
    ("purges", "Trial keys purged"),
    ("renames", "Renames"),
)


def _per_day_table(per_day: dict[str, dict[str, int]]) -> str:
    rows = [
        [html.escape(day)] + [str(int(counts.get(name, 0))) for name, _ in _PER_DAY_COLUMNS]
        for day, counts in reversed(per_day.items())
    ]
    return admin_views.table(["Day"] + [label for _, label in _PER_DAY_COLUMNS], rows, "No days.")

"""Email sign-in for people: the link, the confirm page, sessions and sign-out
(app/api/email_login.py), and the session cookie standing in for a key on /v1."""

from __future__ import annotations

import logging
import re
from contextlib import closing
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import pytest
from helpers import BROWSER_BASE_URL, auth, create_site, error_code, site_payload
from starlette.testclient import TestClient
from test_trial_keys import SALT, clock, db_rows  # noqa: F401 (fixtures)

from app.api.main import create_app as create_api
from app.storage import db

API = "http://localhost:8000"
SAME = {"Origin": API}
ME = "me@example.org"


class FakeMailer:
    """Records what would be sent; never sends."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, int]] = []
        self.kinds: list[str] = []
        self.fail = False

    def send_sign_in(self, to: str, link: str, minutes: int) -> None:
        self._send("sign_in", to, link, minutes)

    def send_keep(self, to: str, link: str, minutes: int) -> None:
        self._send("keep", to, link, minutes)

    def _send(self, kind: str, to: str, link: str, minutes: int) -> None:
        if self.fail:
            from app.api.mail import MailError

            raise MailError("Resend answered 500")
        self.sent.append((to, link, minutes))
        self.kinds.append(kind)

    def token(self) -> str:
        return parse_qs(urlsplit(self.sent[-1][1]).query)["token"][0]


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


@pytest.fixture
def login_settings(settings):
    return replace(settings, ip_hash_salt=SALT, client_ip_header="CF-Connecting-IP")


@pytest.fixture
def web(login_settings, clock, mailer):
    """A browser on the API origin: it keeps cookies between requests."""
    app = create_api(login_settings, clock=clock, mailer=mailer)
    with TestClient(app, base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as client:
        yield client


def ask(client, email=ME, ip="203.0.113.7", headers=SAME, terms=True):
    """POST /auth/email as /login sends it: with the "I agree" box ticked (accepted_terms)."""
    body = {"email": email} if terms is None else {"email": email, "accepted_terms": terms}
    return client.post("/auth/email", json=body, headers={**headers, "CF-Connecting-IP": ip})


def sign_in(client, mailer, email=ME):
    assert ask(client, email).status_code == 202
    r = client.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r


def keys_with(data_dir, email):
    return db_rows(data_dir, "SELECT id, kind, revoked_at FROM keys WHERE email = ? ORDER BY id", email)


# 1. Asking for a link


def test_a_link_is_emailed_and_only_its_hash_is_stored(web, mailer, data_dir):
    r = ask(web, " Me@Example.ORG ")
    assert (r.status_code, r.json()) == (202, {"status": "sent"})
    assert r.headers["cache-control"] == "no-store"
    ((to, link, minutes),) = mailer.sent
    assert (to, minutes) == (ME, 15)
    assert re.fullmatch(r"http://localhost:8000/auth/verify\?token=[A-Za-z0-9_-]{43}", link)
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-agentack_signin=") and "HttpOnly" in cookie
    assert "Path=/;" in cookie and "Secure" in cookie and "domain" not in cookie.lower()
    (row,) = db_rows(data_dir, "SELECT * FROM login_links")
    assert row["email"] == ME and row["used_at"] is None
    assert mailer.token() not in str(dict(row)) and SALT not in str(dict(row))


def test_every_address_gets_the_same_answer(web):
    answers = {(ask(web, e).status_code, ask(web, e).text) for e in ("a@example.org", "b@example.org")}
    assert answers == {(202, '{"status":"sent"}')}


@pytest.mark.parametrize("email", ["", "nope", "a@b", "x" * 250 + "@example.org"])
def test_a_bad_address_is_refused(web, mailer, email):
    r = ask(web, email)
    assert (r.status_code, error_code(r)) == (422, "invalid_email")
    assert mailer.sent == []


@pytest.mark.parametrize(
    "headers",
    [{}, {"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site", "Origin": API}, {"Origin": "null"}],
)
def test_only_this_origin_may_ask(web, mailer, headers):
    r = ask(web, headers=headers)
    assert (r.status_code, error_code(r)) == (403, "forbidden")
    assert mailer.sent == []


def test_a_same_origin_fetch_without_a_referrer_may_ask(web, mailer):
    # fetch() with referrerPolicy no-referrer sends "Origin: null"; Sec-Fetch-Site still says same-origin.
    r = ask(web, headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 202


def test_three_links_per_address_and_ten_per_ip_per_hour(web, mailer, clock):
    for _ in range(3):
        assert ask(web).status_code == 202
    r = ask(web)
    assert (r.status_code, error_code(r)) == (429, "rate_limited") and r.headers["retry-after"] == "3600"
    for n in range(7):
        assert ask(web, f"u{n}@example.org").status_code == 202
    assert ask(web, "other@example.org").status_code == 429  # 10 from this IP
    assert ask(web, "other@example.org", ip="198.51.100.9").status_code == 202
    clock.advance(hours=1, seconds=1)
    assert ask(web).status_code == 202


def test_a_mail_failure_says_so(web, mailer):
    mailer.fail = True
    r = ask(web)
    assert (r.status_code, error_code(r)) == (503, "mail_failed")


def test_email_sign_in_is_off_without_a_salt(settings, clock, mailer):
    with TestClient(create_api(settings, clock=clock, mailer=mailer), base_url=BROWSER_BASE_URL) as client:
        r = ask(client)
        assert (r.status_code, error_code(r)) == (503, "email_sign_in_disabled")
        page = client.get("/login").text
    assert 'data-session-login' not in page and '<span class="soon-pill">Coming soon</span>' in page


# 2-3. The confirm page and using the link


def test_opening_the_link_only_shows_a_button(web, mailer):
    ask(web)
    url = f"/auth/verify?token={mailer.token()}"
    for _ in range(2):  # mail scanners open links: opening uses nothing up
        r = web.get(url)
        assert r.status_code == 200
        assert '<form method="post" action="/auth/verify">' in r.text and ">Sign in</button>" in r.text
    assert r.headers["referrer-policy"] == "same-origin"
    assert "form-action 'self'" in r.headers["content-security-policy"]
    assert "script-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store" and r.headers["x-robots-tag"] == "noindex, nofollow"
    assert '<body class="ag-home ag-app">' in r.text


def test_the_link_works_only_in_the_browser_that_asked(web, mailer, login_settings, clock):
    ask(web)
    token = mailer.token()
    app = create_api(login_settings, clock=clock, mailer=mailer)
    with TestClient(app, base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as other:
        assert "Open the link in the same browser" in other.get(f"/auth/verify?token={token}").text
        r = other.post("/auth/verify", data={"token": token}, headers=SAME, follow_redirects=False)
        assert r.status_code == 400 and "Open the link in the same browser" in r.text
    # Still unused: the right browser can sign in with it.
    assert web.post("/auth/verify", data={"token": token}, headers=SAME, follow_redirects=False).status_code == 303


def test_signing_in_starts_a_30_day_session_and_uses_the_link_up(web, mailer, data_dir):
    r = sign_in(web, mailer)
    assert r.headers["location"] == "/dashboard"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-agentack_session=")
    for part in ("HttpOnly", "Path=/;", "SameSite=lax", "Max-Age=2592000", "Secure"):
        assert part.lower() in cookie.lower(), part
    (link,) = db_rows(data_dir, "SELECT email, used_at FROM login_links")
    assert link["email"] == "" and link["used_at"] is not None
    (session,) = db_rows(data_dir, "SELECT * FROM sessions")
    assert session["email"] == ME
    again = web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    assert again.status_code == 400 and "This link doesn't work any more" in again.text


def test_an_old_link_or_a_bad_token_does_nothing(web, mailer, clock):
    ask(web)
    clock.advance(minutes=15, seconds=1)
    r = web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    assert r.status_code == 400 and "This link doesn't work any more" in r.text
    for token in ("", "x", "a" * 43, "<script>"):
        assert web.get(f"/auth/verify?token={token}").status_code == 400


def test_the_confirm_post_must_come_from_this_origin(web, mailer):
    ask(web)
    for headers in ({}, {"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
        r = web.post("/auth/verify", data={"token": mailer.token()}, headers=headers, follow_redirects=False)
        assert r.status_code == 403
    assert web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False).status_code == 303


# 4. The account: made once, never rotated


def test_a_new_email_gets_a_kept_key_once(web, mailer, data_dir):
    sign_in(web, mailer)
    (key,) = keys_with(data_dir, ME)
    assert key["kind"] == "kept" and key["revoked_at"] is None
    web.post("/auth/logout", headers=SAME)
    sign_in(web, mailer)  # the second time: the same key, no new one
    assert [dict(k) for k in keys_with(data_dir, ME)] == [dict(key)]


def test_an_existing_key_is_never_rotated(web, mailer, data_dir, login_settings):
    # The key agentack-mcp holds for this email keeps working after a website sign-in.
    plaintext = db.generate_key(db.KIND_KEPT)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        key_id = db.create_account_key(conn, db.hash_key(plaintext), ME, "2026-11-01T00:00:00Z")
        db.commit(conn)
    site = create_site(web, plaintext, **{"index.html": "<p>hi</p>"})
    sign_in(web, mailer)
    assert [k["id"] for k in keys_with(data_dir, ME)] == [key_id]
    assert web.get("/v1/sites", headers=auth(plaintext)).status_code == 200
    assert [s["id"] for s in web.get("/v1/sites").json()["sites"]] == [site["id"]]


def test_a_revoked_account_stays_revoked(web, mailer, data_dir):
    plaintext = db.generate_key(db.KIND_KEPT)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        key_id = db.create_account_key(conn, db.hash_key(plaintext), ME, "2026-11-01T00:00:00Z")
        conn.execute("UPDATE keys SET revoked_at = '2026-11-02T00:00:00Z' WHERE id = ?", (key_id,))
        db.commit(conn)
    ask(web)
    r = web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    assert r.status_code == 403 and "This account is disabled" in r.text
    assert db_rows(data_dir, "SELECT * FROM sessions") == []


# 5. The session on /v1


def test_the_session_works_like_the_account_key(web, mailer):
    sign_in(web, mailer)
    account = web.get("/v1/account")
    assert account.status_code == 200 and account.json()["kind"] == "kept"
    created = web.post("/v1/sites", json=site_payload(**{"index.html": "<p>hi</p>"}), headers=SAME)
    assert created.status_code == 201, created.text
    assert [s["id"] for s in web.get("/v1/sites").json()["sites"]] == [created.json()["id"]]
    assert web.delete(f"/v1/sites/{created.json()['id']}", headers=SAME).status_code == 204


def test_writes_with_the_session_must_come_from_this_origin(web, mailer):
    sign_in(web, mailer)
    for headers in ({}, {"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site", "Origin": API}):
        r = web.post("/v1/sites", json=site_payload(), headers=headers)
        assert (r.status_code, error_code(r)) == (401, "unauthorized")
    assert web.get("/v1/sites").status_code == 200  # reads don't need it


def test_a_bearer_key_wins_over_the_session(web, mailer, make_key):
    sign_in(web, mailer)
    other = make_key("other")
    site = create_site(web, other)
    listed = web.get("/v1/sites", headers=auth(other)).json()["sites"]
    assert [s["id"] for s in listed] == [site["id"]]
    assert web.get("/v1/sites").json()["sites"] == []
    assert web.get("/v1/sites", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_the_session_follows_the_email_when_its_key_is_rotated(web, mailer, data_dir):
    sign_in(web, mailer)
    (old,) = keys_with(data_dir, ME)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        new_id, _, _ = db.rotate_account_key(conn, int(old["id"]), db.hash_key(db.generate_key(db.KIND_KEPT)), "2026-11-28T00:00:00Z")
        db.commit(conn)
    assert new_id != old["id"]
    assert web.get("/v1/account").status_code == 200


def test_a_session_is_renewed_when_used_and_ends_after_30_idle_days(web, mailer, clock, data_dir):
    sign_in(web, mailer)
    (first,) = db_rows(data_dir, "SELECT expires_at FROM sessions")
    clock.advance(hours=1)
    quiet = web.get("/v1/account")
    assert "set-cookie" not in quiet.headers  # renewed at most once a day
    clock.advance(days=2)
    renewed = web.get("/v1/account")
    assert renewed.headers["set-cookie"].startswith("__Host-agentack_session=")
    (second,) = db_rows(data_dir, "SELECT expires_at FROM sessions")
    assert second["expires_at"] > first["expires_at"]
    clock.advance(days=30, seconds=1)
    assert web.get("/v1/account").status_code == 401


def test_signing_out_ends_the_session(web, mailer, data_dir):
    sign_in(web, mailer)
    assert web.post("/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    r = web.post("/auth/logout", headers=SAME)
    assert r.status_code == 204
    cleared = r.headers["set-cookie"]
    assert cleared.startswith('__Host-agentack_session=""') and "Max-Age=0" in cleared and "Secure" in cleared
    assert db_rows(data_dir, "SELECT * FROM sessions") == []
    assert web.get("/v1/sites").status_code == 401


def test_no_address_or_link_is_logged(web, mailer, caplog):
    with caplog.at_level(logging.DEBUG):
        sign_in(web, mailer)
        web.get("/v1/account")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert ME not in text and mailer.token() not in text and "verify?token" not in text


# The pages


def test_the_people_login_page_has_the_live_email_form(web):
    page = web.get("/login").text
    assert 'data-session-login="on"' in page
    # The button carries the same mail icon as /build's (then its words).
    start = page.split('<button type="button" class="secondary email-button" id="email-start">', 1)[1].split("</button>", 1)[0]
    assert start.startswith('<svg class="icon"') and start.endswith("Continue with email")
    assert '<form id="email-form" class="email-form" data-clarity-mask="True" hidden novalidate>' in page
    assert "Coming soon" not in page
    agents = web.get("/agents/login").text
    assert "email-form" not in agents and "data-session-login" not in agents


def test_a_reload_with_a_session_cookie_starts_on_the_sites(web, mailer):
    signed_out = web.get("/dashboard")
    assert '<section id="signin" aria-labelledby="signin-title"' in signed_out.text
    assert signed_out.headers["vary"] == "Cookie"
    sign_in(web, mailer)
    for path in ("/dashboard", "/login"):
        r = web.get(path)
        assert '<section id="signin" hidden aria-labelledby="signin-title"' in r.text, path
        assert '<section id="sites" data-clarity-mask="True" aria-labelledby="sites-title">' in r.text
        assert 'aria-live="polite">Loading your sites…</p>' in r.text
        assert r.headers["cache-control"] == "no-store" and r.headers["vary"] == "Cookie"
    # Only the cookie's presence picks the page; the script still checks the session.
    web.cookies.set("__Host-agentack_session", "not-a-session")
    assert '<section id="signin" hidden' in web.get("/dashboard").text


def test_without_email_sign_in_a_cookie_changes_nothing(api):
    api.cookies.set("__Host-agentack_session", "x" * 43)
    assert '<section id="signin" hidden' not in api.get("/dashboard").text


# The notices people read after a sign-in link: no key, no operator, and "contact us" with
# the contact address when one is set.

CONTACT = "help@example.org"


@pytest.fixture(params=["", CONTACT], ids=["no-contact", "contact"])
def contact_web(request, login_settings, clock, mailer):
    app = create_api(replace(login_settings, contact_email=request.param), clock=clock, mailer=mailer)
    with TestClient(app, base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as client:
        client.contact = request.param
        yield client


def _accounts(data_dir, *revoked: bool) -> None:
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        for gone in revoked:
            key_id = db.create_account_key(conn, db.hash_key(db.generate_key(db.KIND_KEPT)), ME, "2026-11-01T00:00:00Z")
            if gone:
                conn.execute("UPDATE keys SET revoked_at = '2026-11-02T00:00:00Z' WHERE id = ?", (key_id,))
        db.commit(conn)


def _notice_text(r) -> str:
    return re.search(r"<h1>.*?</p>\n", r.text, re.S).group(0)


def test_disabled_account_notice_says_contact_us(contact_web, mailer, data_dir):
    _accounts(data_dir, True)
    ask(contact_web)
    r = contact_web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    notice = _notice_text(r)
    assert r.status_code == 403 and "<h1>This account is disabled</h1>" in notice
    if contact_web.contact:
        assert f'<p>Contact us at <a href="mailto:{CONTACT}">{CONTACT}</a> if you think this is a mistake.</p>' in notice
    else:
        assert "<p>Contact us if you think this is a mistake.</p>" in notice
    assert not re.search(r"\bkey\b|operator|server", notice, re.I)


def test_ambiguous_account_notice_says_try_again_or_contact_us(contact_web, mailer, data_dir):
    _accounts(data_dir, False, False)  # two live accounts share the address
    ask(contact_web)
    r = contact_web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    notice = _notice_text(r)
    assert r.status_code == 409 and "<h1>Sign-in couldn't be finished</h1>" in notice
    if contact_web.contact:
        assert f'<p>Please try again, or contact us at <a href="mailto:{CONTACT}">{CONTACT}</a>.</p>' in notice
    else:
        assert "<p>Please try again, or contact us.</p>" in notice
    assert not re.search(r"\bkey\b|operator|server", notice, re.I)


def test_sign_in_off_notice_has_no_server_words(settings):
    with TestClient(create_api(settings), base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as client:
        for r in (client.get("/auth/verify?token=x"), client.post("/auth/verify", data={"token": "x"}, headers=SAME)):
            assert r.status_code == 404 and "<p>Email sign-in isn't available here yet.</p>" in r.text
            assert not re.search(r"\bkey\b|operator|server", _notice_text(r), re.I)


class _Transport:
    """The least of an asyncio transport that uvicorn's h11 protocol uses."""

    def __init__(self) -> None:
        self.out = bytearray()
        self.closed = False

    def get_extra_info(self, name, default=None):
        return {"sockname": ("127.0.0.1", 8000), "peername": ("203.0.113.7", 50000)}.get(name, default)

    def write(self, data: bytes) -> None:
        self.out += data

    def is_closing(self) -> bool:
        return self.closed

    def close(self) -> None:
        self.closed = True

    def pause_reading(self) -> None: ...

    def resume_reading(self) -> None: ...

    def set_protocol(self, protocol) -> None: ...


def test_the_access_log_never_holds_a_sign_in_link(login_settings, clock, mailer):
    """uvicorn's own access log, set up as app.api.serve does it (the app first, then the
    Config that configures uvicorn's logging): it keeps each request, never its token.
    Raw HTTP goes through uvicorn's h11 protocol, so no port is opened."""
    import asyncio

    import uvicorn
    from uvicorn.lifespan.on import LifespanOn
    from uvicorn.protocols.http.h11_impl import H11Protocol
    from uvicorn.server import ServerState

    app = create_api(login_settings, clock=clock, mailer=mailer)
    config = uvicorn.Config(app, http="h11", lifespan="on", log_level="info")
    config.load()
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    access = logging.getLogger("uvicorn.access")  # uvicorn stops it propagating, so no caplog
    access.addHandler(handler)

    async def request(raw: bytes) -> bytes:
        transport = _Transport()
        protocol = H11Protocol(config, ServerState(), lifespan.state)
        protocol.connection_made(transport)  # type: ignore[arg-type]
        protocol.data_received(raw)
        for _ in range(500):
            if transport.out.count(b"HTTP/1.1 ") and b"\r\n\r\n" in transport.out and protocol.cycle.response_complete:
                break
            await asyncio.sleep(0.01)
        protocol.connection_lost(None)
        return bytes(transport.out)

    async def run() -> tuple[bytes, bytes]:
        await lifespan.startup()
        try:
            body = b'{"email": "%s", "accepted_terms": true}' % ME.encode()
            asked = await request(
                b"POST /auth/email HTTP/1.1\r\nHost: localhost:8000\r\nOrigin: " + API.encode()
                + b"\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body
            )
            cookie = re.search(rb"set-cookie: ([^;]+);", asked).group(1)  # the link works only in this browser
            opened = await request(
                b"GET /auth/verify?token=%s HTTP/1.1\r\nHost: localhost:8000\r\nCookie: %s\r\n\r\n"
                % (mailer.token().encode(), cookie)
            )
            return asked, opened
        finally:
            await lifespan.shutdown()

    lifespan = LifespanOn(config)
    try:
        asked, opened = asyncio.run(run())
    finally:
        access.removeHandler(handler)
    assert asked.startswith(b"HTTP/1.1 202") and opened.startswith(b"HTTP/1.1 200"), (asked[:200], opened[:200])
    lines = [handler.format(r) for r in records]
    assert any('"POST /auth/email HTTP/1.1" 202' in line for line in lines), lines
    assert any('"GET /auth/verify?… HTTP/1.1" 200' in line for line in lines), lines
    text = "\n".join(lines)
    assert mailer.token() not in text and "token=" not in text and ME not in text


# The signed-in marker (SIGNED_IN_COOKIE): what app/ui/header.js reads, since the session
# cookie is HttpOnly. It goes with the session cookie exactly, and carries nothing.

MARKER = "__Host-agentack_signed_in"


def _cookies(r) -> dict[str, str]:
    """Each Set-Cookie of a response, by name, as sent."""
    return {line.split("=", 1)[0]: line for line in r.headers.get_list("set-cookie")}


def _attrs(line: str) -> set[str]:
    return {part.strip().lower() for part in line.split(";")[1:]}


def test_the_marker_is_set_with_the_session_and_says_nothing(web, mailer):
    sent = _cookies(sign_in(web, mailer))
    assert set(sent) == {"__Host-agentack_session", MARKER}
    session, marker = sent["__Host-agentack_session"], sent[MARKER]
    assert marker.startswith(MARKER + "=1;")
    # Same lifetime and attributes as the session, except that a page may read it.
    assert _attrs(session) - {"httponly"} == _attrs(marker)
    assert "httponly" in _attrs(session) and "httponly" not in _attrs(marker)
    assert {"secure", "samesite=lax", "path=/", "max-age=2592000"} <= _attrs(marker)


def test_the_marker_is_renewed_with_the_session(web, mailer, clock):
    sign_in(web, mailer)
    clock.advance(hours=1)
    assert _cookies(web.get("/v1/account")) == {}
    clock.advance(days=2)
    renewed = _cookies(web.get("/v1/account"))
    assert set(renewed) == {"__Host-agentack_session", MARKER}
    assert _attrs(renewed["__Host-agentack_session"]) - {"httponly"} == _attrs(renewed[MARKER])


def test_signing_out_clears_the_marker_too(web, mailer):
    sign_in(web, mailer)
    cleared = _cookies(web.post("/auth/logout", headers=SAME))
    assert set(cleared) == {"__Host-agentack_session", MARKER}
    for line in cleared.values():
        assert "max-age=0" in _attrs(line) and "secure" in _attrs(line) and "path=/" in _attrs(line)
    assert MARKER not in {c.name for c in web.cookies.jar}


def test_an_ended_session_clears_the_marker(web, mailer, clock):
    """Expired (or ended elsewhere): the 401 takes the marker away, so the header stops
    offering Dashboard."""
    sign_in(web, mailer)
    clock.advance(days=30, seconds=1)
    r = web.get("/v1/account")
    assert r.status_code == 401
    cleared = _cookies(r)
    assert set(cleared) == {MARKER} and "max-age=0" in _attrs(cleared[MARKER])


def test_a_request_without_a_session_sets_no_cookie(web):
    assert _cookies(web.get("/v1/account")) == {}

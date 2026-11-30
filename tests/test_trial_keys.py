"""Free trial keys: POST /v1/trial-keys (Turnstile, per-IP limit, CORS), expiry on every
endpoint with a fake clock, standard keys unaffected, trial sites marked, the schema
migration, the stats command, and the sites home page that hands out the keys.

Turnstile is never called: a fake verifier stands in, except in the verifier's own tests,
which replace urlopen.
"""

from __future__ import annotations

import io
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.error import URLError
from urllib.parse import parse_qs

import pytest
from helpers import SECURITY_HEADERS, asgi_get, auth, create_site, error_code, parse_page, run_cli, site_payload
from starlette.testclient import TestClient

from app.api import turnstile as turnstile_module
from app.api.errors import KEY_EXPIRED_MESSAGE
from app.api.main import create_app as create_api
from app.api.trial import normalize_ip
from app.api.turnstile import TurnstileUnavailable, TurnstileVerifier
from app.sites.main import create_app as create_sites
from app.storage import db
from app.ui import HOME_JS_BYTES

SITES_ORIGIN = "http://localhost:8001"
SALT = "test-salt-0123456789abcdef"
TRIAL_KEY = re.compile(r"ap_trial_[A-Za-z0-9_-]{43}")
START = datetime(2026, 11, 27, 12, 0, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


class FakeTurnstile:
    """Passes every token except "bad"; "down" means Cloudflare can't be reached."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def verify(self, token: str, remote_ip: str | None) -> bool:
        self.calls.append((token, remote_ip))
        if token == "down":
            raise TurnstileUnavailable
        return token != "bad"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def fake_turnstile() -> FakeTurnstile:
    return FakeTurnstile()


@pytest.fixture
def trial_settings(settings):
    return replace(
        settings,
        turnstile_site_key="site-key-for-tests",
        turnstile_secret_key="secret-for-tests",
        ip_hash_salt=SALT,
        client_ip_header="CF-Connecting-IP",
    )


@pytest.fixture
def trial_api(trial_settings, clock, fake_turnstile):
    app = create_api(trial_settings, clock=clock, turnstile=fake_turnstile)
    with TestClient(app, base_url="http://localhost:8000", raise_server_exceptions=False) as client:
        yield client


def get_trial_key(client, ip: str = "203.0.113.7", token: str = "good", origin: str | None = None):
    headers = {"CF-Connecting-IP": ip}
    if origin:
        headers["Origin"] = origin
    return client.post("/v1/trial-keys", json={"turnstile_token": token}, headers=headers)


def trial_key(client, **kwargs) -> str:
    r = get_trial_key(client, **kwargs)
    assert r.status_code == 201, r.text
    return r.json()["key"]


def db_rows(data_dir, sql: str, *args) -> list[sqlite3.Row]:
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        return conn.execute(sql, args).fetchall()


# Issuing


def test_valid_turnstile_issues_a_one_hour_key(trial_api, data_dir, fake_turnstile):
    r = get_trial_key(trial_api)
    assert r.status_code == 201
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert set(body) == {"key", "expires_at", "ttl_seconds", "example_curl"}
    assert TRIAL_KEY.fullmatch(body["key"])
    assert body["expires_at"] == "2026-11-27T13:00:00Z"
    assert body["ttl_seconds"] == 3600
    assert f"Bearer {body['key']}" in body["example_curl"]
    assert body["example_curl"].startswith("curl -X POST http://localhost:8000/v1/sites")
    assert fake_turnstile.calls == [("good", "203.0.113.7")]

    [row] = db_rows(data_dir, "SELECT * FROM keys")
    assert (row["kind"], row["created_at"], row["expires_at"]) == ("trial", "2026-11-27T12:00:00Z", "2026-11-27T13:00:00Z")
    assert row["key_hash"] == db.hash_key(body["key"])
    assert re.fullmatch(r"[0-9a-f]{64}", row["created_ip_hash"])
    # Neither the key nor the raw IP is stored.
    stored = b"".join(p.read_bytes() for p in data_dir.glob("agentpages.db*"))
    assert body["key"].encode() not in stored
    assert b"203.0.113.7" not in stored


def test_ttl_comes_from_settings(settings, clock, fake_turnstile):
    custom = replace(settings, turnstile_secret_key="s", ip_hash_salt=SALT, trial_key_ttl_minutes=2)
    with TestClient(create_api(custom, clock=clock, turnstile=fake_turnstile)) as client:
        body = get_trial_key(client).json()
    assert (body["ttl_seconds"], body["expires_at"]) == (120, "2026-11-27T12:02:00Z")


def test_invalid_turnstile_is_rejected(trial_api, data_dir):
    r = get_trial_key(trial_api, token="bad")
    assert (r.status_code, error_code(r)) == (403, "bot_check_failed")
    assert db_rows(data_dir, "SELECT * FROM keys") == []


def test_turnstile_unreachable_is_a_friendly_503(trial_api, data_dir):
    r = get_trial_key(trial_api, token="down")
    assert (r.status_code, error_code(r)) == (503, "bot_check_unavailable")
    assert "try again" in r.json()["error"]["message"]
    assert db_rows(data_dir, "SELECT * FROM keys") == []


@pytest.mark.parametrize(
    ("kwargs", "status", "code"),
    [
        ({"content": b"{}", "headers": {"Content-Type": "text/plain"}}, 415, "unsupported_media_type"),
        ({"content": b"{nope", "headers": {"Content-Type": "application/json"}}, 400, "bad_request"),
        ({"json": {}}, 422, "validation_error"),
        ({"json": {"turnstile_token": ""}}, 422, "validation_error"),
        ({"json": {"turnstile_token": 5}}, 422, "validation_error"),
        ({"json": {"turnstile_token": "x" * 2049}}, 422, "validation_error"),
        ({"json": {"turnstile_token": "good", "extra": 1}}, 422, "validation_error"),
        ({"content": b"x" * 9000, "headers": {"Content-Type": "application/json"}}, 413, "payload_too_large"),
    ],
)
def test_bad_bodies(trial_api, fake_turnstile, kwargs, status, code):
    r = trial_api.post("/v1/trial-keys", **kwargs)
    assert (r.status_code, error_code(r)) == (status, code)
    assert fake_turnstile.calls == []


def test_disabled_without_a_turnstile_secret(api, data_dir):
    r = api.post("/v1/trial-keys", json={"turnstile_token": "good"})
    assert (r.status_code, error_code(r)) == (503, "trial_keys_disabled")
    assert db_rows(data_dir, "SELECT * FROM keys") == []


def test_secret_without_a_salt_refuses_to_start(settings):
    with pytest.raises(ValueError, match="IP_HASH_SALT"):
        create_api(replace(settings, turnstile_secret_key="s", ip_hash_salt=""))


# The per-IP limit


def test_fourth_key_from_the_same_ip_in_a_day_is_429(trial_api, clock, fake_turnstile, data_dir):
    for _ in range(3):
        trial_key(trial_api)
        clock.advance(hours=1)
    r = get_trial_key(trial_api)
    assert (r.status_code, error_code(r)) == (429, "rate_limited")
    assert r.json()["error"]["message"] == "You already got 3 free keys today. Please try again tomorrow."
    # The first key frees its slot 24 hours after it was made: 21 hours from now.
    assert r.headers["retry-after"] == str(21 * 3600)
    # Checked before Cloudflare, so the visitor's token isn't spent.
    assert len(fake_turnstile.calls) == 3
    assert len(db_rows(data_dir, "SELECT * FROM keys")) == 3

    # Another visitor is not affected.
    assert get_trial_key(trial_api, ip="198.51.100.9").status_code == 201
    # A day after the first key, one slot is free again.
    clock.advance(hours=21, seconds=1)
    assert get_trial_key(trial_api).status_code == 201
    assert get_trial_key(trial_api).status_code == 429


def test_limit_is_configurable(settings, clock, fake_turnstile):
    one = replace(settings, turnstile_secret_key="s", ip_hash_salt=SALT, trial_keys_per_ip_per_day=1)
    with TestClient(create_api(one, clock=clock, turnstile=fake_turnstile)) as client:
        assert get_trial_key(client).status_code == 201
        r = get_trial_key(client)
    assert r.status_code == 429
    assert "1 free key today" in r.json()["error"]["message"]


def test_an_ipv6_slash_64_counts_as_one_visitor(trial_api):
    for host in ("1", "2", "ffff:1"):
        assert get_trial_key(trial_api, ip=f"2001:db8:aa:bb::{host}").status_code == 201
    assert get_trial_key(trial_api, ip="2001:db8:aa:bb:1::9").status_code == 429
    assert get_trial_key(trial_api, ip="2001:db8:aa:cc::1").status_code == 201


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("203.0.113.7", "203.0.113.7"),
        (" 203.0.113.7 ", "203.0.113.7"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("2001:db8::1", "2001:db8::/64"),
        ("not an ip", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_ip(raw, normalized):
    assert normalize_ip(raw) == normalized


def test_ip_header_is_used_only_when_configured(settings, clock, fake_turnstile):
    # Without AGENTACK_CLIENT_IP_HEADER the header is ignored: one visitor (the test
    # client's peer), however the header is spoofed.
    plain = replace(settings, turnstile_secret_key="s", ip_hash_salt=SALT)
    with TestClient(create_api(plain, clock=clock, turnstile=fake_turnstile)) as client:
        statuses = [get_trial_key(client, ip=f"203.0.113.{n}").status_code for n in range(4)]
    assert statuses == [201, 201, 201, 429]


# Expiry, with the fake clock


def test_trial_key_works_until_it_expires_then_401_everywhere(trial_api, clock):
    key = trial_key(trial_api)
    site = create_site(trial_api, key)
    clock.advance(minutes=59, seconds=59)
    assert trial_api.get("/v1/sites", headers=auth(key)).status_code == 200
    assert trial_api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload()).status_code == 200

    clock.advance(seconds=1)  # exactly expires_at
    for method, path in [
        ("GET", "/v1/sites"),
        ("POST", "/v1/sites"),
        ("GET", f"/v1/sites/{site['id']}"),
        ("PUT", f"/v1/sites/{site['id']}"),
        ("DELETE", f"/v1/sites/{site['id']}"),
    ]:
        kwargs = {"json": site_payload()} if method in ("POST", "PUT") else {}
        r = trial_api.request(method, path, headers=auth(key), **kwargs)
        assert (r.status_code, error_code(r)) == (401, "key_expired"), (method, path)
        assert r.json()["error"]["message"] == KEY_EXPIRED_MESSAGE
        assert r.headers["www-authenticate"] == "Bearer"


def test_key_expiring_during_an_upload_cannot_finish_the_write(trial_api, clock, data_dir):
    # Auth passed earlier; the write re-checks under its lock with the clock at that moment.
    key = trial_key(trial_api)
    service = trial_api.app.state.service
    key_id = int(db_rows(data_dir, "SELECT id FROM keys")[0]["id"])
    clock.advance(hours=1)
    with pytest.raises(Exception) as caught:
        service.create_site(key_id, [])
    assert getattr(caught.value, "code", None) == "key_expired"
    assert db_rows(data_dir, "SELECT * FROM sites") == []


def test_standard_keys_never_expire(trial_api, clock, make_key):
    key = make_key("forever")
    create_site(trial_api, key)
    clock.advance(days=3650)
    assert trial_api.get("/v1/sites", headers=auth(key)).status_code == 200
    create_site(trial_api, key)


def test_revoked_trial_key_reads_as_invalid_not_expired(trial_api, clock):
    key = trial_key(trial_api)
    _, out, _ = run_cli("list-keys")
    assert out.splitlines()[1].split()[1:3] == ["trial", "trial"]
    assert run_cli("revoke-key", out.splitlines()[1].split()[0])[0] == 0
    clock.advance(hours=2)
    r = trial_api.get("/v1/sites", headers=auth(key))
    assert (r.status_code, error_code(r)) == (401, "unauthorized")


def test_sites_remember_their_key_kind_and_publishes_are_counted(trial_api, make_key, data_dir):
    trial = trial_key(trial_api)
    standard = make_key()
    trial_sites = [create_site(trial_api, trial)["id"] for _ in range(2)]
    standard_site = create_site(trial_api, standard)["id"]
    kinds = {row["id"]: row["key_kind"] for row in db_rows(data_dir, "SELECT id, key_kind FROM sites")}
    assert kinds == {trial_sites[0]: "trial", trial_sites[1]: "trial", standard_site: "standard"}
    counts = {row["kind"]: row["publish_count"] for row in db_rows(data_dir, "SELECT kind, publish_count FROM keys")}
    assert counts == {"trial": 2, "standard": 1}


# CORS: the sites home page is another origin


def test_cors_preflight_allows_only_the_sites_origin(trial_api):
    ok = trial_api.options(
        "/v1/trial-keys",
        headers={"Origin": SITES_ORIGIN, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
    )
    assert ok.status_code == 204
    assert ok.headers["access-control-allow-origin"] == SITES_ORIGIN
    assert ok.headers["access-control-allow-methods"] == "POST"
    assert ok.headers["access-control-allow-headers"] == "Content-Type"
    assert "access-control-allow-credentials" not in ok.headers

    evil = trial_api.options("/v1/trial-keys", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in evil.headers


def test_cors_headers_on_success_and_on_errors(trial_api):
    for _ in range(3):
        r = get_trial_key(trial_api, origin=SITES_ORIGIN)
        assert r.headers["access-control-allow-origin"] == SITES_ORIGIN
    limited = get_trial_key(trial_api, origin=SITES_ORIGIN)
    assert limited.status_code == 429
    assert limited.headers["access-control-allow-origin"] == SITES_ORIGIN
    failed = get_trial_key(trial_api, ip="198.51.100.1", token="bad", origin=SITES_ORIGIN)
    assert failed.headers["access-control-allow-origin"] == SITES_ORIGIN
    other = get_trial_key(trial_api, ip="198.51.100.2", origin="https://evil.example")
    assert "access-control-allow-origin" not in other.headers


def test_no_cors_on_the_site_routes(trial_api, make_key):
    r = trial_api.get("/v1/sites", headers={**auth(make_key()), "Origin": SITES_ORIGIN})
    assert "access-control-allow-origin" not in r.headers


# Schema migration


OLD_SCHEMA = """
CREATE TABLE keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL, revoked_at TEXT
);
CREATE TABLE sites (
    id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE, key_id INTEGER NOT NULL REFERENCES keys(id),
    version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX sites_key_id ON sites(key_id);
"""


def test_migration_keeps_existing_keys_standard_and_working(settings, data_dir):
    data_dir.mkdir(parents=True)
    key = db.generate_key()
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.executescript(OLD_SCHEMA)
        conn.execute(
            "INSERT INTO keys (name, key_hash, created_at) VALUES ('old', ?, '2026-10-01T00:00:00Z')", (db.hash_key(key),)
        )
    with TestClient(create_api(settings)) as client:
        assert client.get("/v1/sites", headers=auth(key)).status_code == 200
        site = create_site(client, key)
    [row] = db_rows(data_dir, "SELECT kind, expires_at, created_ip_hash, publish_count FROM keys")
    assert tuple(row) == ("standard", None, None, 1)
    assert db_rows(data_dir, "SELECT key_kind FROM sites WHERE id = ?", site["id"])[0]["key_kind"] == "standard"
    # Running it again changes nothing.
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.init_schema(conn)
        assert db_rows(data_dir, "SELECT COUNT(*) AS n FROM keys")[0]["n"] == 1


def test_key_kind_is_checked(settings, data_dir):
    run_cli("list-keys")  # creates the DB
    with closing(db.connect(data_dir / "agentpages.db")) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO keys (name, key_hash, created_at, kind) VALUES ('x', 'h', 'now', 'gold')")


# Measuring demand


def test_trial_stats_counts_without_personal_data(trial_api, clock, make_key):
    used, unused = trial_key(trial_api), trial_key(trial_api, ip="198.51.100.4")
    for _ in range(3):
        create_site(trial_api, used)
    create_site(trial_api, make_key())  # standard keys are not counted

    code, out, err = run_cli("trial-stats", "--json")
    assert (code, err) == (0, "")
    stats = json.loads(out)
    assert stats["created"] == 2
    assert stats["published_any"] == 1
    assert stats["publishes"] == 3
    assert stats["publishes_per_key"] == 1.5
    assert stats["publishes_per_publishing_key"] == 3.0
    assert (stats["bucket_0"], stats["bucket_1"], stats["bucket_2_3"], stats["bucket_4_plus"]) == (1, 0, 1, 0)
    assert stats["live_trial_sites"] == 3

    code, text, _ = run_cli("trial-stats")
    assert code == 0
    assert re.search(r"Trial keys that published at least 1 site\s+1", text)
    for secret in (used, unused, "203.0.113.7", "198.51.100.4"):
        assert secret not in out + text
    assert re.search(r"[0-9a-f]{64}", out + text) is None


def test_trial_stats_on_an_empty_db(settings):
    code, out, _ = run_cli("trial-stats", "--json")
    assert code == 0
    assert json.loads(out)["created"] == 0


# The Turnstile verifier itself, with urlopen replaced


class _Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_verifier_posts_secret_token_and_ip(monkeypatch):
    sent = {}

    def fake_urlopen(request, timeout):
        sent["url"] = request.full_url
        sent["fields"] = parse_qs(request.data.decode())
        sent["timeout"] = timeout
        return _Reply(b'{"success": true, "hostname": "localhost"}')

    monkeypatch.setattr(turnstile_module, "urlopen", fake_urlopen)
    assert TurnstileVerifier("sekrit").verify("tok", "203.0.113.7") is True
    assert sent["url"] == "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    assert sent["fields"] == {"secret": ["sekrit"], "response": ["tok"], "remoteip": ["203.0.113.7"]}
    assert sent["timeout"] > 0


@pytest.mark.parametrize("reply", [b'{"success": false, "error-codes": ["invalid-input-response"]}', b'{"success": "true"}', b"{}"])
def test_verifier_rejects_anything_but_success_true(monkeypatch, reply):
    monkeypatch.setattr(turnstile_module, "urlopen", lambda request, timeout: _Reply(reply))
    assert TurnstileVerifier("s").verify("tok", None) is False


@pytest.mark.parametrize("problem", [URLError("down"), TimeoutError(), b"not json", b"[1]"])
def test_verifier_unavailable(monkeypatch, problem):
    def fake_urlopen(request, timeout):
        if isinstance(problem, bytes):
            return _Reply(problem)
        raise problem

    monkeypatch.setattr(turnstile_module, "urlopen", fake_urlopen)
    with pytest.raises(TurnstileUnavailable):
        TurnstileVerifier("s").verify("tok", None)


# The sites home page


@pytest.fixture
def trial_sites(trial_settings):
    with TestClient(create_sites(trial_settings), base_url=SITES_ORIGIN, raise_server_exceptions=False) as client:
        yield client


def test_home_page_has_the_try_it_free_card(trial_sites):
    r = asgi_get(trial_sites.app, "/")
    assert r.status == 200
    text = r.body.decode()
    assert "Try it free — no sign-up" in text
    assert "Get a key that works for 1 hour. Publish a site in 30 seconds." in text
    assert ">Get a free 1-hour key</button>" in text
    assert 'id="trial-rules"' in text and '<a href="#keep">Keep your site</a>' in text
    assert 'id="keep"' in text and "Keep your site" in text
    assert 'data-sitekey="site-key-for-tests"' in text
    assert 'data-api="http://localhost:8000"' in text
    assert "agentack create-key" not in text
    scripts = parse_page(text).scripts
    assert scripts == [({"src": "/home.js", "defer": None}, "")]


def test_home_page_csp_allows_turnstile_and_the_api_only(trial_sites):
    r = asgi_get(trial_sites.app, "/")
    csp = r.headers["content-security-policy"]
    assert "sandbox" not in csp
    directives = dict(part.strip().split(" ", 1) for part in csp.split(";"))
    assert directives["default-src"] == "'none'"
    assert directives["script-src"] == "'self' https://challenges.cloudflare.com"
    assert directives["frame-src"] == "https://challenges.cloudflare.com"
    assert directives["connect-src"] == "http://localhost:8000"
    assert directives["frame-ancestors"] == "'none'"
    assert re.fullmatch(r"'sha256-[A-Za-z0-9+/]{43}='", directives["style-src"])
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_home_page_style_hash_matches_its_style(trial_sites):
    import base64
    import hashlib

    r = asgi_get(trial_sites.app, "/")
    [style] = re.findall(rb"<style>(.*?)</style>", r.body, flags=re.S)
    expected = base64.b64encode(hashlib.sha256(style).digest()).decode()
    assert f"'sha256-{expected}'" in r.headers["content-security-policy"]


def test_home_script_is_served_and_everything_else_stays_sandboxed(trial_sites):
    js = asgi_get(trial_sites.app, "/home.js")
    assert js.status == 200
    assert js.headers["content-type"] == "text/javascript; charset=utf-8"
    assert js.body == HOME_JS_BYTES
    for path in ("/home.js", "/nope", "/s/aaaaaaaaaaaaaaaa/"):
        r = asgi_get(trial_sites.app, path)
        for name, value in SECURITY_HEADERS.items():
            assert r.headers[name] == value, (path, name)
    # The 405 page for "/" is not the home page: sandboxed as usual.
    r = asgi_get(trial_sites.app, "/", method="POST")
    assert r.headers["content-security-policy"] == SECURITY_HEADERS["content-security-policy"]


def test_without_a_site_key_the_page_is_unchanged(sites):
    r = asgi_get(sites.app, "/")
    for name, value in SECURITY_HEADERS.items():
        assert r.headers[name] == value
    text = r.body.decode()
    assert "<script" not in text
    assert "agentack create-key --name &lt;label&gt;" in text
    assert asgi_get(sites.app, "/home.js").status == 404


def test_home_script_never_stores_the_key():
    source = HOME_JS_BYTES.decode()
    for banned in ("localStorage", "sessionStorage", "document.cookie", "innerHTML", "eval(", "?key="):
        assert banned not in source, banned
    assert '"/agents/dashboard#key="' in source and '"/dashboard#key="' in source


def test_api_page_lists_the_trial_endpoint(trial_api):
    text = trial_api.get("/agents/docs").text
    assert "/v1/trial-keys" in text
    assert 'href="http://localhost:8001/#try"' in text


def test_home_script_hands_a_guest_key_back_to_the_dashboard():
    # The dashboard's "Try as a guest" opens the sites home page at #guest: the key is made
    # there (the only origin with the bot check) and goes back in the URL fragment.
    source = HOME_JS_BYTES.decode()
    assert '!== "#guest"' in source
    assert "location.replace(els.dashboard.href)" in source

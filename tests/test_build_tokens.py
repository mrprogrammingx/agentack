"""The AI site builder's side of AgenTack: GET /v1/account's stable account_id, and
short-lived build tokens (POST/DELETE /v1/build-tokens, README "Build tokens")."""

from __future__ import annotations

import re
from contextlib import closing
from dataclasses import replace

import pytest
from helpers import BROWSER_BASE_URL, auth, error_code, run_cli, site_payload
from starlette.testclient import TestClient
from test_email_login import ME, SAME, FakeMailer, keys_with, sign_in
from test_trial_keys import SALT, clock, db_rows  # noqa: F401 (fixtures)

from app.api.main import create_app as create_api
from app.api.purge import purge_expired
from app.api.service import BUILD_TOKENS_PER_HOUR
from app.storage import db

API = "http://localhost:8000"
TOKEN = re.compile(r"ap_bt_[A-Za-z0-9_-]{43}")
ACCOUNT_ID = re.compile(r"acct_[A-Za-z0-9_-]{22}")


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


@pytest.fixture
def app_settings(settings):
    return replace(settings, ip_hash_salt=SALT, client_ip_header="CF-Connecting-IP")


@pytest.fixture
def client(app_settings, clock, mailer):
    """A program on the API (no browser headers), with the fake clock."""
    app = create_api(app_settings, clock=clock, mailer=mailer)
    with TestClient(app, base_url=API, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def web(app_settings, clock, mailer):
    """A browser on the API origin: it keeps cookies between requests."""
    app = create_api(app_settings, clock=clock, mailer=mailer)
    with TestClient(app, base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as c:
        yield c


def conn_of(data_dir):
    return closing(db.connect(data_dir / "agentpages.db"))


def mint(client, key: str | None = None, headers: dict | None = None):
    extra = {**(auth(key) if key else {}), **(headers or {})}
    return client.post("/v1/build-tokens", headers=extra)


def token_of(client, key: str | None = None, headers: dict | None = None) -> str:
    r = mint(client, key, headers)
    assert r.status_code == 201, r.text
    return r.json()["token"]


def account_id(client, key: str) -> str:
    r = client.get("/v1/account", headers=auth(key))
    assert r.status_code == 200, r.text
    return r.json()["account_id"]


# Part A: the account id


def test_account_id_is_opaque_stable_and_per_key(client, make_key, data_dir):
    first, second = make_key("a"), make_key("b")
    one = account_id(client, first)
    assert ACCOUNT_ID.fullmatch(one)
    assert account_id(client, first) == one  # stable
    assert account_id(client, second) != one
    (row,) = db_rows(data_dir, "SELECT id, account_id FROM keys WHERE key_hash = ?", db.hash_key(first))
    assert row["account_id"] == one  # stored, not derived on each call
    # Random, so neither the key nor its row number can be read back from it.
    assert one != db.new_account_id() and db.new_account_id() != db.new_account_id()


def test_account_id_never_holds_the_email(web, mailer, data_dir):
    sign_in(web, mailer)
    body = web.get("/v1/account").json()
    # The id is 22 random characters, so a two-letter piece like "me" can turn up by chance:
    # check for the whole address and its local part instead.
    local = ME.split("@", 1)[0].lower()
    assert ACCOUNT_ID.fullmatch(body["account_id"]) and ME.lower() not in body["account_id"].lower()
    assert len(local) < 3 or local not in body["account_id"].lower()
    assert ME not in web.get("/v1/account").text


def test_account_id_survives_a_key_rotation_and_a_sign_in(web, mailer, data_dir):
    sign_in(web, mailer)
    before = web.get("/v1/account").json()["account_id"]
    (old,) = keys_with(data_dir, ME)
    with conn_of(data_dir) as conn:
        db.begin(conn)
        new_id, _, _ = db.rotate_account_key(conn, int(old["id"]), db.hash_key(db.generate_key(db.KIND_KEPT)), "2026-11-28T00:00:00Z")
        db.commit(conn)
    assert new_id != old["id"]
    assert web.get("/v1/account").json()["account_id"] == before
    web.post("/auth/logout", headers=SAME)
    sign_in(web, mailer)
    assert web.get("/v1/account").json()["account_id"] == before


def test_keeping_guest_sites_keeps_the_guest_account_id(client, data_dir):
    with conn_of(data_dir) as conn:
        db.init_schema(conn)
        db.begin(conn)
        trial = db.create_key(conn, "t", "h1", "2026-11-27T12:00:00Z", kind=db.KIND_TRIAL, expires_at="2026-11-27T13:00:00Z")
        guest = db.account_id_of(conn, trial)
        kept, _ = db.keep_trial_key(conn, trial, "h2", ME, "2026-11-27T12:10:00Z")
        db.commit(conn)
        assert db.account_id_of(conn, kept) == guest


def test_older_databases_get_account_ids_shared_by_email(client, data_dir):
    with conn_of(data_dir) as conn:
        db.init_schema(conn)
        db.begin(conn)
        a = db.create_key(conn, "a", "h1", "2026-11-27T12:00:00Z")
        b = db.create_key(conn, "b", "h2", "2026-11-27T12:00:00Z")
        c = db.create_key(conn, "c", "h3", "2026-11-27T12:00:00Z")
        conn.execute("UPDATE keys SET email = ? WHERE id IN (?, ?)", (ME, a, b))
        conn.execute("UPDATE keys SET account_id = NULL")
        db.commit(conn)
        db.migrate(conn)
        ids = {k: db.account_id_of(conn, k) for k in (a, b, c)}
    assert all(ACCOUNT_ID.fullmatch(v) for v in ids.values())
    assert ids[a] == ids[b] != ids[c]


# Part B: minting


def test_a_key_gets_a_60_minute_token_stored_only_as_a_hash(client, make_key, data_dir):
    key = make_key()
    r = mint(client, key)
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert TOKEN.fullmatch(body["token"])
    assert body["expires_at"] == "2026-11-27T13:00:00Z" and body["expires_in"] == 3600
    assert not db.KEY_RE.fullmatch(body["token"])  # never usable as an API key
    rows = db_rows(data_dir, "SELECT * FROM build_tokens")
    assert len(rows) == 1 and rows[0]["token_hash"] == db.hash_key(body["token"])
    assert body["token"] not in str([dict(r) for r in rows])
    assert rows[0]["account_id"] == account_id(client, key)


def test_a_signed_in_browser_gets_one_from_this_origin_only(web, mailer):
    sign_in(web, mailer)
    for headers in ({}, {"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site", "Origin": API},
                    {"Sec-Fetch-Site": "same-site", "Origin": "https://shop.localhost:8000"}):
        r = mint(web, headers=headers)
        assert (r.status_code, error_code(r)) == (403, "forbidden"), headers
    assert TOKEN.fullmatch(token_of(web, headers=SAME))
    assert TOKEN.fullmatch(token_of(web, headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"}))


def test_a_bearer_key_from_a_browser_on_another_site_is_refused(client, make_key):
    key = make_key()
    for headers in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
        r = mint(client, key, headers)
        assert (r.status_code, error_code(r)) == (403, "forbidden"), headers
    assert mint(client, key, SAME).status_code == 201
    assert mint(client, key, {"Sec-Fetch-Site": "none"}).status_code == 201


def test_no_credentials_or_a_bad_key_gets_401(client):
    assert mint(client).status_code == 401
    assert mint(client, "ap_" + "x" * 43).status_code == 401


def test_a_guest_key_may_mint_too(client, data_dir):
    key = db.generate_key(db.KIND_TRIAL)
    with conn_of(data_dir) as conn:
        db.begin(conn)
        db.create_key(conn, "t", db.hash_key(key), "2026-11-27T12:00:00Z", kind=db.KIND_TRIAL, expires_at="2026-11-27T13:00:00Z")
        db.commit(conn)
    token = token_of(client, key)
    assert client.get("/v1/account", headers=auth(token)).json()["kind"] == "trial"


def test_at_most_20_tokens_per_account_per_hour(client, make_key, clock):
    key = make_key()
    for _ in range(BUILD_TOKENS_PER_HOUR):
        assert mint(client, key).status_code == 201
        clock.advance(seconds=1)
    r = mint(client, key)
    assert (r.status_code, error_code(r)) == (429, "rate_limited")
    assert 1 <= int(r.headers["retry-after"]) <= 3600
    assert mint(client, make_key("other")).status_code == 201  # per account
    clock.advance(seconds=int(r.headers["retry-after"]))
    assert mint(client, key).status_code == 201


def test_a_build_token_cannot_mint_or_revoke_tokens(client, make_key):
    token = token_of(client, make_key())
    assert mint(client, token).status_code == 401
    assert client.delete("/v1/build-tokens", headers=auth(token)).status_code == 401


# Part B: using a token


def test_a_token_acts_as_its_account_on_the_site_routes(client, make_key):
    key = make_key()
    token = token_of(client, key)
    bt = auth(token)
    me = client.get("/v1/account", headers=bt)
    assert me.status_code == 200 and me.json()["account_id"] == account_id(client, key)
    created = client.post("/v1/sites", headers=bt, json=site_payload())
    assert created.status_code == 201, created.text
    site = created.json()["id"]
    assert [s["id"] for s in client.get("/v1/sites", headers=auth(key)).json()["sites"]] == [site]
    assert client.get(f"/v1/sites/{site}", headers=bt).status_code == 200
    assert client.put(f"/v1/sites/{site}", headers=bt, json=site_payload(**{"index.html": "v2"})).status_code == 200
    assert client.patch(f"/v1/sites/{site}", headers=bt, json={"name": "my-bakery"}).status_code == 200
    assert client.get("/v1/sites", headers=bt).json()["sites"][0]["slug"] == "my-bakery"
    assert client.delete(f"/v1/sites/{site}", headers=bt).status_code == 204


def test_nothing_else_accepts_a_token(client, make_key):
    token = token_of(client, make_key())
    bt = auth(token)
    assert client.get("/v1/names/my-bakery", headers=bt).status_code == 401
    assert client.post("/v1/build-tokens", headers=bt).status_code == 401
    assert client.post("/auth/keep", headers={**bt, **SAME}, json={"email": ME, "accepted_terms": True}).status_code != 200
    assert client.get("/admin", headers=bt).status_code in (401, 404)


def test_a_token_ends_after_60_minutes(client, make_key, clock):
    token = token_of(client, make_key())
    clock.advance(minutes=59, seconds=59)
    assert client.get("/v1/account", headers=auth(token)).status_code == 200
    clock.advance(seconds=1)
    r = client.get("/v1/account", headers=auth(token))
    assert (r.status_code, error_code(r)) == (401, "unauthorized")


def test_revoking_stops_every_token_of_the_account_at_once(client, make_key):
    key = make_key()
    tokens = [token_of(client, key) for _ in range(2)]
    other = token_of(client, make_key("other"))
    r = client.delete("/v1/build-tokens", headers=auth(key))
    assert (r.status_code, r.json()) == (200, {"revoked": 2})
    assert all(client.get("/v1/sites", headers=auth(t)).status_code == 401 for t in tokens)
    assert client.get("/v1/sites", headers=auth(other)).status_code == 200


def test_revoking_must_come_from_this_origin(web, mailer):
    sign_in(web, mailer)
    token = token_of(web, headers=SAME)
    assert web.delete("/v1/build-tokens", headers={"Origin": "https://evil.example"}).status_code == 403
    assert web.delete("/v1/build-tokens", headers=SAME).json() == {"revoked": 1}
    assert web.get("/v1/account", headers=auth(token)).status_code == 401


def test_a_revoked_key_stops_its_tokens_at_once(client, make_key, revoke_key):
    key = make_key()
    token = token_of(client, key)
    revoke_key(key)
    assert client.get("/v1/account", headers=auth(token)).status_code == 401


def test_a_deleted_account_stops_its_tokens_and_they_are_gone(client, make_key, data_dir):
    key = make_key()
    token = token_of(client, key)
    (row,) = db_rows(data_dir, "SELECT id FROM keys WHERE key_hash = ?", db.hash_key(key))
    code, _, err = run_cli("delete-key", str(row["id"]), "--yes")
    assert code == 0, err
    assert client.get("/v1/account", headers=auth(token)).status_code == 401
    assert db_rows(data_dir, "SELECT * FROM build_tokens") == []


def test_a_token_follows_the_account_through_a_key_rotation(web, mailer, data_dir):
    sign_in(web, mailer)
    token = token_of(web, headers=SAME)
    (old,) = keys_with(data_dir, ME)
    with conn_of(data_dir) as conn:
        db.begin(conn)
        db.rotate_account_key(conn, int(old["id"]), db.hash_key(db.generate_key(db.KIND_KEPT)), "2026-11-27T12:30:00Z")
        db.commit(conn)
    assert web.get("/v1/sites", headers=auth(token)).status_code == 200


def test_a_guest_token_ends_with_the_guest_time(client, data_dir, clock):
    key = db.generate_key(db.KIND_TRIAL)
    with conn_of(data_dir) as conn:
        db.begin(conn)
        db.create_key(conn, "t", db.hash_key(key), "2026-11-27T12:00:00Z", kind=db.KIND_TRIAL, expires_at="2026-11-27T12:30:00Z")
        db.commit(conn)
    token = token_of(client, key)
    clock.advance(minutes=31)
    r = client.get("/v1/account", headers=auth(token))
    assert (r.status_code, error_code(r)) == (401, "key_expired")


def test_the_purger_deletes_expired_tokens(client, make_key, clock, app_settings):
    key = make_key()
    token_of(client, key)
    clock.advance(minutes=30)
    token_of(client, key)
    clock.advance(minutes=31)
    service = client.app.state.service
    report = purge_expired(service)
    assert report.build_tokens_deleted == 1
    assert len(db_rows(app_settings.data_dir, "SELECT * FROM build_tokens")) == 1


def test_expired_tokens_still_count_until_the_purger_removes_them(client, make_key, clock):
    key = make_key()
    for _ in range(BUILD_TOKENS_PER_HOUR):
        token_of(client, key)
    clock.advance(minutes=59)
    assert mint(client, key).status_code == 429

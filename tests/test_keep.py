""""Keep my sites": a guest's free key + an email, confirmed by a link. Confirming moves the
guest's sites into that email's account (made if new, never rotated) and signs the browser
in to it. Kept sites never expire and lose the banner, but a kept account keeps every trial
restriction until an operator runs upgrade-key. The old unchecked "Keep it" endpoint now
answers 410.
"""

from __future__ import annotations

import json
import re
import threading
from contextlib import closing
from dataclasses import replace
from datetime import datetime

import pytest
from helpers import BROWSER_BASE_URL, SITE_MODES, asgi_get, auth, create_site, error_code, run_cli, site_payload
from starlette.testclient import TestClient
from test_email_login import FakeMailer
from test_trial_keys import (  # noqa: F401 (fixtures)
    SALT,
    SITES_ORIGIN,
    clock,
    db_rows,
    fake_turnstile,
    trial_key,
    trial_settings,
)

from app.api.main import create_app as create_api
from app.api.purge import purge_expired
from app.sites.main import SECURITY_HEADERS, TRIAL_CSP
from app.sites.main import create_app as create_sites
from app.storage import db
from app.storage.layout import KEPT_MARKER

API = "http://localhost:8000"
SAME = {"Origin": API}
ME = "me@example.org"
PAGE = "<!doctype html><html><head><title>t</title></head><body><h1>Hi</h1></body></html>"
KEPT_KEY = re.compile(r"ap_kept_[A-Za-z0-9_-]{43}")


class _Kept:
    status_code = 201

    def __init__(self, body: dict) -> None:
        self._body = body

    def json(self) -> dict:
        return self._body


def keep(api, trial, email=ME, **_ignored):
    """Test shortcut for other test files: a kept key for a live trial key, made straight in
    the database with a plaintext key the test can use (the real flow never hands out a key;
    it is tested below). The sites move to it, the trial key is revoked, the markers become
    "kept", as a confirmed keep for a new email does."""
    service = api.app.state.service
    trial_id = service.authenticate(trial)
    key = db.generate_key(db.KIND_KEPT)
    with service._connect() as conn:
        db.begin(conn)
        _, slugs = db.keep_trial_key(conn, trial_id, db.hash_key(key), email.strip().lower(), service.now())
        db.commit(conn)
    for slug in slugs:
        service.layout.write_trial(slug, KEPT_MARKER)
    return _Kept({"key": key, "sites": [service.site_url(slug) for slug in slugs]})


def key_row(data_dir, key):
    return db_rows(data_dir, "SELECT * FROM keys WHERE key_hash = ?", db.hash_key(key))[0]


def keys_with(data_dir, email):
    return db_rows(data_dir, "SELECT * FROM keys WHERE email = ? ORDER BY id", email)


@pytest.fixture
def sites_app(trial_settings, clock):
    return create_sites(trial_settings, clock=clock)


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def trial_api(trial_settings, clock, fake_turnstile, mailer):
    """Free keys and email sign-in on, with a mailer that only records. One browser: it keeps
    cookies between requests."""
    app = create_api(trial_settings, clock=clock, turnstile=fake_turnstile, mailer=mailer)
    with TestClient(app, base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as client:
        yield client


def ask_keep(api, trial, email=ME, ip="203.0.113.7", headers=SAME, terms=True):
    """POST /auth/keep as the Keep popup sends it: with the "I agree" box ticked."""
    body = {"email": email} if terms is None else {"email": email, "accepted_terms": terms}
    return api.post("/auth/keep", json=body, headers={**auth(trial), **headers, "CF-Connecting-IP": ip})


def confirm(api, mailer):
    return api.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)


def keep_by_email(api, mailer, trial, email=ME, ip="203.0.113.7"):
    r = ask_keep(api, trial, email, ip)
    assert r.status_code == 202, r.text
    done = confirm(api, mailer)
    assert done.status_code == 303, done.text
    return done


def existing_account(data_dir, email=ME, kind=db.KIND_KEPT):
    """An account the email already has (signed in before, or from agentack-mcp)."""
    key = db.generate_key(db.KIND_KEPT)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        key_id = db.create_account_key(conn, db.hash_key(key), email, "2026-11-01T00:00:00Z")
        conn.execute("UPDATE keys SET kind = ? WHERE id = ?", (kind, key_id))
        db.commit(conn)
    return key


# The happy path


def test_keeping_moves_the_sites_into_a_new_account_and_signs_in(trial_api, mailer, data_dir):
    trial = trial_key(trial_api)
    sites = [create_site(trial_api, trial, **{"index.html": PAGE}) for _ in range(2)]
    r = ask_keep(trial_api, trial, " Me@Example.ORG ")
    assert (r.status_code, r.json()) == (202, {"status": "sent"})
    assert mailer.kinds == ["keep"] and mailer.sent[-1][0] == ME
    page = trial_api.get(f"/auth/verify?token={mailer.token()}").text
    assert "<h1>Keep your sites?</h1>" in page and ">Keep my sites</button>" in page
    assert db_rows(data_dir, "SELECT key_kind FROM sites WHERE key_kind != 'trial'") == []  # opening moves nothing

    done = confirm(trial_api, mailer)
    assert (done.status_code, done.headers["location"]) == (303, "/dashboard")
    assert done.headers["set-cookie"].startswith("__Host-agentack_session=")
    (account,) = keys_with(data_dir, ME)
    assert (account["kind"], account["expires_at"], account["revoked_at"]) == ("kept", None, None)
    assert account["kept_at"] is not None and account["email_verified_at"] is not None
    assert key_row(data_dir, trial)["revoked_at"] is not None
    assert {r["key_kind"] for r in db_rows(data_dir, "SELECT key_kind FROM sites")} == {"kept"}
    assert (data_dir / "slugs" / "trial" / sites[0]["slug"]).read_text() == KEPT_MARKER
    # Signed in to the account: the sites are there; the guest key is refused.
    listed = trial_api.get("/v1/sites").json()["sites"]
    assert {s["id"] for s in listed} == {s["id"] for s in sites}
    assert trial_api.get("/v1/sites", headers=auth(trial)).status_code == 401
    assert trial_api.get("/v1/account").json()["kind"] == "kept"


def test_keeping_into_an_existing_account_moves_the_sites_and_never_rotates(trial_api, mailer, data_dir):
    existing = existing_account(data_dir)
    own = create_site(trial_api, existing, **{"index.html": PAGE})
    trial = trial_key(trial_api)
    guest = [create_site(trial_api, trial) for _ in range(3)]
    assert trial_api.put(f"/v1/sites/{guest[0]['id']}", headers=auth(trial), json=site_payload()).status_code == 200
    keep_by_email(trial_api, mailer, trial)
    (account,) = keys_with(data_dir, ME)  # no new key for the email
    assert account["key_hash"] == db.hash_key(existing)
    listed = trial_api.get("/v1/sites", headers=auth(existing)).json()["sites"]
    assert {s["id"] for s in listed} == {own["id"], *(s["id"] for s in guest)}
    assert account["update_count"] == 1  # the guest's updates count: the limit isn't reset
    # Nothing is lost over the limit; only new publishes are refused.
    r = trial_api.post("/v1/sites", headers=auth(existing), json=site_payload())
    assert "at most 3 sites and has 4" in r.json()["error"]["message"]


def test_keeping_into_a_full_account_lifts_the_rules(trial_api, mailer, data_dir, sites_app):
    existing = existing_account(data_dir, kind=db.KIND_STANDARD)
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial, **{"index.html": PAGE})
    keep_by_email(trial_api, mailer, trial)
    assert {r["key_kind"] for r in db_rows(data_dir, "SELECT key_kind FROM sites")} == {"standard"}
    assert not (data_dir / "slugs" / "trial" / site["slug"]).exists()
    r = asgi_get(sites_app, site["url"])
    assert r.headers["content-security-policy"] == SECURITY_HEADERS["Content-Security-Policy"]
    assert trial_api.post("/v1/sites", headers=auth(existing), json=site_payload(**{"index.html": "<script>1</script>"})).status_code == 201


@SITE_MODES
def test_kept_sites_lose_the_banner_but_keep_every_restriction(trial_api, mailer, sites_app, clock):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial, **{"index.html": PAGE})
    keep_by_email(trial_api, mailer, trial)
    clock.advance(days=2)  # long past the trial's hour (the session lasts 30 days), and the purger has run
    purge_expired(trial_api.app.state.service)

    r = asgi_get(sites_app, site["url"])
    assert r.status == 200
    assert r.body == PAGE.encode()  # no banner, no injection
    assert r.headers["content-security-policy"] == TRIAL_CSP
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    # Upload rules still apply to the kept account (here through its session).
    bad = trial_api.post("/v1/sites", headers=SAME, json=site_payload(**{"index.html": "<script>1</script>"}))
    assert (bad.status_code, error_code(bad)) == (422, "trial_limit")
    assert bad.json()["error"]["message"].endswith(
        "Kept keys keep the demo-site rules until the operator lifts them. This is checked on every request: if the user says the rules were lifted, send the request again instead of repeating this error."
    )
    good = trial_api.put(f"/v1/sites/{site['id']}", headers=SAME, json=site_payload(**{"index.html": "<p>v2</p>"}))
    assert good.status_code == 200


# Every restriction, checked against kept keys (so none is missed when a new one is added)

RESTRICTIONS = {
    "upload: no <script>": {"index.html": "<script>1</script>"},
    "upload: no <form>": {"index.html": "<form></form>"},
    "upload: no password input": {"index.html": "<input type=password>"},
    "upload: no meta refresh": {"index.html": '<meta http-equiv="refresh" content="0">'},
    "upload: no <iframe>": {"index.html": "<iframe></iframe>"},
    "upload: file types": {"index.html": "<p>x</p>", "a.svg": "<svg/>"},
    "upload: UTF-8 only": {"index.html": "﻿<p>x</p>".encode("utf-16-le")},
    "upload: file size": {"index.html": "x" * (512 * 1024 + 1)},
    "upload: file count": {"index.html": "x", **{f"f{i}.txt": "x" for i in range(20)}},
}


@pytest.mark.parametrize("name", sorted(RESTRICTIONS))
def test_every_upload_restriction_applies_to_kept_keys(trial_api, make_key, name):
    kept = keep(trial_api, trial_key(trial_api)).json()["key"]
    r = trial_api.post("/v1/sites", headers=auth(kept), json=site_payload(**RESTRICTIONS[name]))
    assert (r.status_code, error_code(r)) == (422, "trial_limit"), name
    standard = trial_api.post("/v1/sites", headers=auth(make_key()), json=site_payload(**RESTRICTIONS[name]))
    assert standard.status_code == 201, name


def test_kind_restrictions_cover_trial_and_kept_only():
    assert db.RESTRICTED_KINDS == {"trial", "kept"}


def test_site_and_update_limits_apply_to_kept_accounts(trial_api, mailer):
    trial = trial_key(trial_api)
    sites = [create_site(trial_api, trial) for _ in range(3)]
    keep_by_email(trial_api, mailer, trial)
    r = trial_api.post("/v1/sites", headers=SAME, json=site_payload())
    assert "at most 3 sites" in r.json()["error"]["message"]
    for _ in range(10):
        assert trial_api.put(f"/v1/sites/{sites[0]['id']}", headers=SAME, json=site_payload()).status_code == 200
    assert trial_api.put(f"/v1/sites/{sites[0]['id']}", headers=SAME, json=site_payload()).status_code == 422


# Purger, expiry and races


def test_the_purger_never_touches_kept_sites(trial_api, mailer, clock, data_dir):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial)
    keep_by_email(trial_api, mailer, trial)
    clock.advance(days=365)
    report = purge_expired(trial_api.app.state.service)
    assert report.sites_deleted == 0 and report.failures == 0
    assert (data_dir / "sites" / site["id"]).exists()
    # The revoked trial key, now empty, is marked purged so stats stay right.
    assert key_row(data_dir, trial)["purged_at"] is not None


def test_a_link_confirmed_after_the_guest_time_does_nothing(trial_api, mailer, clock, data_dir):
    trial = trial_key(trial_api)
    create_site(trial_api, trial)
    clock.advance(minutes=50)
    assert ask_keep(trial_api, trial).status_code == 202
    clock.advance(minutes=10, seconds=1)  # the link is still good; the guest time is over
    r = confirm(trial_api, mailer)
    assert r.status_code == 400 and "Your guest time ran out" in r.text
    assert "Your guest time ended before the email was confirmed, so the guest sites are gone." in r.text
    assert "guest key" not in r.text
    assert keys_with(data_dir, ME) == [] and db_rows(data_dir, "SELECT * FROM sessions") == []
    assert {r["key_kind"] for r in db_rows(data_dir, "SELECT key_kind FROM sites")} == {"trial"}


def test_keep_racing_the_purger_is_all_or_nothing(trial_api, mailer, clock, data_dir):
    for n in range(5):
        trial = trial_key(trial_api, ip=f"198.51.100.{n}")
        sites = [create_site(trial_api, trial) for _ in range(3)]
        clock.advance(minutes=50)
        assert ask_keep(trial_api, trial, f"r{n}@example.org", ip=f"198.51.100.{n}").status_code == 202
        clock.advance(minutes=10)  # exactly at expiry: the confirmation and the purge race
        results = {}
        service = trial_api.app.state.service
        t1 = threading.Thread(target=lambda: results.setdefault("keep", confirm(trial_api, mailer)))
        t2 = threading.Thread(target=lambda: results.setdefault("purge", purge_expired(service)))
        t1.start(), t2.start(), t1.join(), t2.join()
        alive = [s for s in sites if db_rows(data_dir, "SELECT 1 FROM sites WHERE id = ?", s["id"])]
        assert alive == [] or alive == sites  # never half
        if alive:
            assert results["keep"].status_code == 303
        trial_api.post("/auth/logout", headers=SAME)
        clock.advance(minutes=1)


# Refusals


def test_only_a_live_guest_key_can_ask(trial_api, mailer, make_key, clock):
    for key in (make_key(), keep(trial_api, trial_key(trial_api)).json()["key"]):
        r = ask_keep(trial_api, key)
        assert (r.status_code, error_code(r)) == (422, "not_a_trial_key")
    expired = trial_key(trial_api, ip="198.51.100.20")
    clock.advance(hours=1)
    assert ask_keep(trial_api, expired).status_code == 401
    assert ask_keep(trial_api, "ap_trial_" + "x" * 43).status_code == 401
    r = trial_api.post("/auth/keep", json={"email": ME}, headers=SAME)
    assert r.status_code == 401
    assert mailer.sent == []


@pytest.mark.parametrize("email", ["", "nope", "a@b", "a b@example.org", "@example.org", "a@@example.org", "x" * 250 + "@example.org"])
def test_invalid_email_is_refused(trial_api, mailer, email):
    r = ask_keep(trial_api, trial_key(trial_api), email)
    assert (r.status_code, error_code(r)) == (422, "invalid_email")
    assert mailer.sent == []


@pytest.mark.parametrize("headers", [{}, {"Origin": SITES_ORIGIN}, {"Sec-Fetch-Site": "cross-site", "Origin": API}])
def test_only_this_origin_may_ask(trial_api, mailer, headers):
    r = ask_keep(trial_api, trial_key(trial_api), headers=headers)
    assert (r.status_code, error_code(r)) == (403, "forbidden")
    assert mailer.sent == []


def test_keep_links_share_the_hourly_limits_with_sign_in(trial_api, mailer):
    assert trial_api.post(
        "/auth/email", json={"email": ME, "accepted_terms": True}, headers={**SAME, "CF-Connecting-IP": "203.0.113.7"}
    ).status_code == 202
    for _ in range(2):
        assert ask_keep(trial_api, trial_key(trial_api, ip="198.51.100.1")).status_code == 202
    r = ask_keep(trial_api, trial_key(trial_api, ip="198.51.100.2"))
    assert (r.status_code, error_code(r)) == (429, "rate_limited")


def test_keeping_needs_email_sign_in_and_the_setting(trial_settings, clock, fake_turnstile, mailer):
    off = replace(trial_settings, keep_enabled=False)
    with TestClient(create_api(off, clock=clock, turnstile=fake_turnstile, mailer=mailer), base_url=BROWSER_BASE_URL) as client:
        r = ask_keep(client, trial_key(client))
        assert (r.status_code, error_code(r)) == (503, "keep_disabled")
        assert 'id="keep-sites"' not in client.get("/dashboard").text


def test_the_old_keep_endpoint_is_gone(trial_api, api):
    for client in (trial_api, api):
        r = client.post("/v1/trial-keys/keep", json={"email": ME, "turnstile_token": "good"})
        assert (r.status_code, error_code(r)) == (410, "keep_moved")
        assert "Keep my sites" in r.json()["error"]["message"]
    r = trial_api.post("/v1/trial-keys/keep", headers={"Origin": SITES_ORIGIN}, json={})
    assert r.status_code == 410 and r.headers["access-control-allow-origin"] == SITES_ORIGIN


def test_email_never_reaches_the_logs(trial_api, mailer, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    keep_by_email(trial_api, mailer, trial_key(trial_api), "secret-person@example.org")
    assert "secret-person" not in caplog.text and mailer.token() not in caplog.text
    assert "guest sites kept by email confirmation" in caplog.text


# Operator CLI


@SITE_MODES
def test_upgrade_key_lifts_the_restrictions(trial_api, sites_app, data_dir):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial, **{"index.html": PAGE})
    kept = keep(trial_api, trial).json()["key"]
    kept_id = key_row(data_dir, kept)["id"]
    code, out, _ = run_cli("upgrade-key", str(kept_id))
    assert code == 0 and "now a standard key" in out
    r = asgi_get(sites_app, site["url"])
    assert r.headers["content-security-policy"] == SECURITY_HEADERS["Content-Security-Policy"]
    assert r.headers["x-robots-tag"] == "noindex"  # the standard-site default, not the trial one
    assert trial_api.post("/v1/sites", headers=auth(kept), json=site_payload(**{"index.html": "<script>1</script>"})).status_code == 201
    assert run_cli("upgrade-key", str(kept_id))[0] == 1  # only kept keys
    assert run_cli("upgrade-key", "1")[0] == 1  # the (revoked) trial key


def test_list_kept_and_delete_key(trial_api, mailer, data_dir):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial)
    keep_by_email(trial_api, mailer, trial)
    (account,) = keys_with(data_dir, ME)
    code, out, _ = run_cli("list-kept")
    assert code == 0 and ME in out and out.splitlines()[1].split()[3] == "1"
    assert run_cli("delete-key", str(account["id"]))[0] == 2  # needs --yes
    code, out, _ = run_cli("delete-key", str(account["id"]), "--yes")
    assert code == 0 and "1 sites" in out
    assert db_rows(data_dir, "SELECT * FROM keys WHERE email IS NOT NULL") == []
    assert not (data_dir / "sites" / site["id"]).exists()
    assert run_cli("list-kept")[1] == "No kept keys.\n"
    assert run_cli("delete-key", "999", "--yes")[0] == 1


def test_stats_count_keeps(trial_api, mailer, clock, monkeypatch):
    # trial-stats reads the wall clock; pin it to the test clock, or the 24-hour and 7-day
    # windows depend on how long ago START was.
    class _ClockDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now if tz is None else clock.now.astimezone(tz)

    monkeypatch.setattr("app.cli.datetime", _ClockDatetime)
    for i in range(3):
        trial = trial_key(trial_api, ip=f"198.51.100.{i}")
        create_site(trial_api, trial)
        if i < 2:
            keep_by_email(trial_api, mailer, trial, f"s{i}@example.org", ip=f"198.51.100.{i}")
            trial_api.post("/auth/logout", headers=SAME)
    stats = json.loads(run_cli("trial-stats", "--json")[1])
    assert (stats["keeps"], stats["keeps_24h"], stats["keeps_7d"]) == (2, 2, 2)
    assert stats["keep_rate"] == round(2 / 3, 3)
    text = run_cli("trial-stats")[1]
    assert "s0@example.org" not in text and "Trials kept (Keep it)" in text

    clock.advance(days=2)
    stats = json.loads(run_cli("trial-stats", "--json")[1])
    assert (stats["keeps"], stats["keeps_24h"], stats["keeps_7d"]) == (2, 0, 2)
    clock.advance(days=6)
    stats = json.loads(run_cli("trial-stats", "--json")[1])
    assert (stats["keeps"], stats["keeps_24h"], stats["keeps_7d"]) == (2, 0, 0)


# Schema


def test_old_databases_are_widened_for_kept(settings, data_dir):
    from test_trial_keys import OLD_SCHEMA

    data_dir.mkdir(parents=True)
    key = db.generate_key()
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.executescript(OLD_SCHEMA)
        conn.execute("INSERT INTO keys (name, key_hash, created_at) VALUES ('old', ?, '2026-10-01T00:00:00Z')", (db.hash_key(key),))
    with TestClient(create_api(settings)) as client:
        create_site(client, key)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.execute("UPDATE keys SET kind = 'kept'")  # allowed after the rebuild
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert {r["name"] for r in conn.execute("PRAGMA index_list(keys)")} >= {"keys_email", "keys_trial_ip"}
        assert "trial_key_id" in {r["name"] for r in conn.execute("PRAGMA table_info(login_links)")}


# UI


@SITE_MODES
def test_banner_links_to_keep(trial_api, sites_app):
    site = create_site(trial_api, trial_key(trial_api), **{"index.html": PAGE})
    page = asgi_get(sites_app, site["url"]).body.decode()
    # The people's dashboard, whose sign-in card says where Keep my sites is.
    assert f'href="{API}/dashboard#keep-help" target="_top">Keep this site →' in page


def test_home_page_keep_card_points_to_the_dashboard(trial_settings, clock):
    plain = asgi_get(create_sites(trial_settings, clock=clock), "/").body.decode()
    assert 'id="keep"' in plain and "click <strong>Keep my sites</strong>. We email you a link" in plain
    assert '<a class="button" id="keep-open" data-clarity-mask="True" href="http://localhost:8000/agents/dashboard">Open the dashboard</a>' in plain
    assert "We use your email only to sign you in and to contact you about your sites" in plain
    assert "contact the operator of this server" in plain
    assert 'id="keep-email"' not in plain and 'id="keep-trial"' not in plain  # no unchecked email form
    with_mail = asgi_get(create_sites(replace(trial_settings, abuse_email="help@example.org"), clock=clock), "/").body.decode()
    assert 'mailto:help@example.org' in with_mail


@pytest.mark.parametrize("path", ["/dashboard", "/agents/dashboard"])
def test_dashboards_have_the_keep_button_and_popup(trial_api, path):
    page = trial_api.get(path).text
    assert '<button type="button" id="keep-sites">Keep my sites</button>' in page
    assert '<dialog id="keep-dialog" class="keep-dialog" aria-labelledby="keep-dialog-title">' in page
    assert "Confirm before your guest time runs out." in page


def test_no_keep_button_without_email_sign_in(api):
    assert 'id="keep-sites"' not in api.get("/dashboard").text

""""Keep it": a live trial key + email → a new kept key. Kept keys never expire and lose
the banner, but keep every trial restriction until an operator runs upgrade-key.
"""

from __future__ import annotations

import json
import re
import threading
from contextlib import closing
from dataclasses import replace
from datetime import datetime

import pytest
from helpers import asgi_get, auth, create_site, error_code, run_cli, site_payload
from starlette.testclient import TestClient
from test_trial_keys import (  # noqa: F401 (fixtures)
    SALT,
    SITES_ORIGIN,
    clock,
    db_rows,
    fake_turnstile,
    trial_api,
    trial_key,
    trial_settings,
)

from app.api.main import create_app as create_api
from app.api.purge import purge_expired
from app.sites.main import SECURITY_HEADERS, TRIAL_CSP
from app.sites.main import create_app as create_sites
from app.storage import db
from app.storage.layout import KEPT_MARKER

PAGE = "<!doctype html><html><head><title>t</title></head><body><h1>Hi</h1></body></html>"
KEPT_KEY = re.compile(r"ap_kept_[A-Za-z0-9_-]{43}")


@pytest.fixture
def sites_app(trial_settings, clock):
    return create_sites(trial_settings, clock=clock)


def keep(api, key, email="me@example.org", token="good", ip="203.0.113.7", origin=None):
    headers = {**auth(key), "CF-Connecting-IP": ip}
    if origin:
        headers["Origin"] = origin
    return api.post("/v1/trial-keys/keep", headers=headers, json={"email": email, "turnstile_token": token})


def key_row(data_dir, key):
    return db_rows(data_dir, "SELECT * FROM keys WHERE key_hash = ?", db.hash_key(key))[0]


# The happy path


def test_keep_moves_the_sites_to_a_new_kept_key(trial_api, sites_app, clock, data_dir):
    trial = trial_key(trial_api)
    sites = [create_site(trial_api, trial, **{"index.html": PAGE}) for _ in range(2)]
    r = keep(trial_api, trial, email="  Me@Example.ORG ")
    assert r.status_code == 201, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert set(body) == {"key", "sites"}
    assert KEPT_KEY.fullmatch(body["key"])
    assert body["sites"] == [s["url"] for s in sites]

    kept = key_row(data_dir, body["key"])
    assert (kept["kind"], kept["email"], kept["expires_at"], kept["kept_at"]) == ("kept", "me@example.org", None, "2026-11-27T12:00:00Z")
    assert key_row(data_dir, trial)["revoked_at"] is not None
    # The old key is refused; the new one owns the sites.
    assert trial_api.get("/v1/sites", headers=auth(trial)).status_code == 401
    listed = trial_api.get("/v1/sites", headers=auth(body["key"])).json()["sites"]
    assert {s["id"] for s in listed} == {s["id"] for s in sites}
    assert {r["key_kind"] for r in db_rows(data_dir, "SELECT key_kind FROM sites")} == {"kept"}
    # No email in any log line or response header.
    assert (data_dir / "slugs" / "trial" / sites[0]["slug"]).read_text() == KEPT_MARKER


def test_kept_sites_lose_the_banner_but_keep_every_restriction(trial_api, sites_app, clock):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial, **{"index.html": PAGE})
    kept = keep(trial_api, trial).json()["key"]
    clock.advance(days=30)  # long past the trial's hour, and the purger has run
    purge_expired(trial_api.app.state.service)

    r = asgi_get(sites_app, f"/s/{site['slug']}/")
    assert r.status == 200
    assert r.body == PAGE.encode()  # no banner, no injection
    assert r.headers["content-security-policy"] == TRIAL_CSP
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    # Upload rules still apply to the kept key.
    bad = trial_api.post("/v1/sites", headers=auth(kept), json=site_payload(**{"index.html": "<script>1</script>"}))
    assert (bad.status_code, error_code(bad)) == (422, "trial_limit")
    assert bad.json()["error"]["message"].endswith(
        "Kept keys keep the demo-site rules until the operator lifts them. This is checked on every request: if the user says the rules were lifted, send the request again instead of repeating this error."
    )
    good = trial_api.put(f"/v1/sites/{site['id']}", headers=auth(kept), json=site_payload(**{"index.html": "<p>v2</p>"}))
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


def test_site_and_update_limits_apply_to_kept_keys(trial_api):
    trial = trial_key(trial_api)
    sites = [create_site(trial_api, trial) for _ in range(3)]
    kept = keep(trial_api, trial).json()["key"]
    r = trial_api.post("/v1/sites", headers=auth(kept), json=site_payload())
    assert "at most 3 sites" in r.json()["error"]["message"]
    for _ in range(10):
        assert trial_api.put(f"/v1/sites/{sites[0]['id']}", headers=auth(kept), json=site_payload()).status_code == 200
    assert trial_api.put(f"/v1/sites/{sites[0]['id']}", headers=auth(kept), json=site_payload()).status_code == 422


# Purger and races


def test_the_purger_never_touches_kept_sites(trial_api, clock, data_dir):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial)
    keep(trial_api, trial)
    clock.advance(days=365)
    report = purge_expired(trial_api.app.state.service)
    assert report.sites_deleted == 0 and report.failures == 0
    assert (data_dir / "sites" / site["id"]).exists()
    # The revoked trial key, now empty, is marked purged so stats stay right.
    assert key_row(data_dir, trial)["purged_at"] is not None


def test_keep_racing_the_purger_is_all_or_nothing(trial_api, clock, data_dir):
    for _ in range(5):
        trial = trial_key(trial_api, ip=f"198.51.100.{_}")
        sites = [create_site(trial_api, trial) for _ in range(3)]
        clock.advance(minutes=60)  # exactly at expiry: the keep and the purge race
        results = {}
        service = trial_api.app.state.service
        t1 = threading.Thread(target=lambda: results.setdefault("keep", keep(trial_api, trial, email=f"r{_}@example.org", ip=f"198.51.100.{_}")))
        t2 = threading.Thread(target=lambda: results.setdefault("purge", purge_expired(service)))
        t1.start(), t2.start(), t1.join(), t2.join()
        alive = [s for s in sites if db_rows(data_dir, "SELECT 1 FROM sites WHERE id = ?", s["id"])]
        assert alive == [] or alive == sites  # never half
        if alive:
            assert results["keep"].status_code == 201
        clock.advance(minutes=1)


# Refusals


def test_expired_trial_cannot_be_kept(trial_api, clock):
    trial = trial_key(trial_api)
    clock.advance(hours=1)
    r = keep(trial_api, trial)
    assert (r.status_code, error_code(r)) == (401, "trial_expired")
    assert r.json()["error"]["message"].startswith("This trial already expired")


def test_revoked_or_purged_trial_cannot_be_kept(trial_api, clock):
    trial = trial_key(trial_api)
    run_cli("revoke-key", "1")
    assert keep(trial_api, trial).status_code == 401
    other = trial_key(trial_api, ip="198.51.100.20")
    clock.advance(hours=2)
    purge_expired(trial_api.app.state.service)
    assert keep(trial_api, other).status_code == 401


def test_a_trial_key_is_kept_once(trial_api):
    trial = trial_key(trial_api)
    assert keep(trial_api, trial).status_code == 201
    assert keep(trial_api, trial, email="other@example.org").status_code == 401  # revoked now


def test_kept_and_standard_keys_cannot_be_kept(trial_api, make_key):
    kept = keep(trial_api, trial_key(trial_api)).json()["key"]
    for key in (kept, make_key()):
        r = keep(trial_api, key, email="x@example.org")
        assert (r.status_code, error_code(r)) == (422, "not_a_trial_key")


def test_same_email_twice_is_refused(trial_api):
    assert keep(trial_api, trial_key(trial_api), email="me@example.org").status_code == 201
    r = keep(trial_api, trial_key(trial_api, ip="198.51.100.3"), email="ME@example.org", ip="198.51.100.3")
    assert (r.status_code, error_code(r)) == (409, "email_used")


@pytest.mark.parametrize("email", ["", "nope", "a@b", "a b@example.org", "@example.org", "a@@example.org", "x" * 250 + "@example.org"])
def test_invalid_email_is_refused(trial_api, email, fake_turnstile):
    r = keep(trial_api, trial_key(trial_api), email=email)
    assert (r.status_code, error_code(r)) == (422, "invalid_email")
    assert len(fake_turnstile.calls) == 1  # only the key's own check: no token spent on a bad email


def test_bot_check_and_rate_limit(trial_api):
    r = keep(trial_api, trial_key(trial_api), token="bad")
    assert (r.status_code, error_code(r)) == (403, "bot_check_failed")
    ok = [keep(trial_api, trial_key(trial_api, ip=f"198.51.100.{i}"), email=f"u{i}@example.org", ip="203.0.113.50") for i in range(3)]
    assert [x.status_code for x in ok] == [201, 201, 201]
    r = keep(trial_api, trial_key(trial_api, ip="198.51.100.9"), email="u9@example.org", ip="203.0.113.50")
    assert (r.status_code, error_code(r)) == (429, "rate_limited")
    assert "kept 3 sites today" in r.json()["error"]["message"]


def test_cors_for_the_sites_home_page(trial_api):
    pre = trial_api.options(
        "/v1/trial-keys/keep",
        headers={"Origin": SITES_ORIGIN, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization, content-type"},
    )
    assert pre.headers["access-control-allow-origin"] == SITES_ORIGIN
    assert pre.headers["access-control-allow-headers"] == "Authorization, Content-Type"
    r = keep(trial_api, trial_key(trial_api), origin=SITES_ORIGIN)
    assert r.headers["access-control-allow-origin"] == SITES_ORIGIN
    bad = keep(trial_api, "ap_trial_" + "x" * 43, origin=SITES_ORIGIN)
    assert bad.status_code == 401 and bad.headers["access-control-allow-origin"] == SITES_ORIGIN


def test_email_never_reaches_the_logs(trial_api, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    keep(trial_api, trial_key(trial_api), email="secret-person@example.org")
    keep(trial_api, trial_key(trial_api, ip="198.51.100.30"), email="secret-person@example.org", ip="198.51.100.30")
    assert "secret-person" not in caplog.text
    assert "kept as key" in caplog.text


# Operator CLI


def test_upgrade_key_lifts_the_restrictions(trial_api, sites_app, data_dir):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial, **{"index.html": PAGE})
    kept = keep(trial_api, trial).json()["key"]
    kept_id = key_row(data_dir, kept)["id"]
    code, out, _ = run_cli("upgrade-key", str(kept_id))
    assert code == 0 and "now a standard key" in out
    r = asgi_get(sites_app, f"/s/{site['slug']}/")
    assert r.headers["content-security-policy"] == SECURITY_HEADERS["Content-Security-Policy"]
    assert r.headers["x-robots-tag"] == "noindex"  # the standard-site default, not the trial one
    assert trial_api.post("/v1/sites", headers=auth(kept), json=site_payload(**{"index.html": "<script>1</script>"})).status_code == 201
    assert run_cli("upgrade-key", str(kept_id))[0] == 1  # only kept keys
    assert run_cli("upgrade-key", "1")[0] == 1  # the (revoked) trial key


def test_list_kept_and_delete_key(trial_api, sites_app, data_dir):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial)
    kept = keep(trial_api, trial, email="me@example.org").json()["key"]
    kept_id = key_row(data_dir, kept)["id"]
    code, out, _ = run_cli("list-kept")
    assert code == 0 and "me@example.org" in out and out.splitlines()[1].split()[3] == "1"
    assert run_cli("delete-key", str(kept_id))[0] == 2  # needs --yes
    code, out, _ = run_cli("delete-key", str(kept_id), "--yes")
    assert code == 0 and "1 sites" in out
    assert db_rows(data_dir, "SELECT * FROM keys WHERE email IS NOT NULL") == []
    assert not (data_dir / "sites" / site["id"]).exists()
    assert run_cli("list-kept")[1] == "No kept keys.\n"
    assert run_cli("delete-key", "999", "--yes")[0] == 1


def test_stats_count_keeps(trial_api, clock, monkeypatch):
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
            assert keep(trial_api, trial, email=f"s{i}@example.org", ip=f"198.51.100.{i}").status_code == 201
    keep(trial_api, trial_key(trial_api, ip="198.51.100.40"), email="bad")
    stats = json.loads(run_cli("trial-stats", "--json")[1])
    assert (stats["keeps"], stats["keeps_24h"], stats["keeps_7d"]) == (2, 2, 2)
    assert stats["keep_rate"] == round(2 / 3, 3)
    assert stats["keep_rejected_invalid_email"] == 1 and stats["keep_rejected_total"] == 1
    assert "rejected_invalid_email" not in stats  # upload rejections stay separate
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


# UI


def test_banner_links_to_keep(trial_api, sites_app):
    site = create_site(trial_api, trial_key(trial_api), **{"index.html": PAGE})
    assert 'href="/#keep"' in asgi_get(sites_app, f"/s/{site['slug']}/").body.decode()


def test_home_page_keep_card_has_the_privacy_line(trial_settings, clock):
    plain = asgi_get(create_sites(trial_settings, clock=clock), "/").body.decode()
    assert 'id="keep"' in plain and "We use your email only to contact you about your sites" in plain
    assert "contact the operator of this server" in plain
    with_mail = asgi_get(create_sites(replace(trial_settings, abuse_email="help@example.org"), clock=clock), "/").body.decode()
    assert 'mailto:help@example.org' in with_mail


def test_dashboard_has_the_keep_button(trial_api):
    page = trial_api.get("/dashboard").text
    assert 'id="keep-sites" data-sites="http://localhost:8001"' in page


def test_keep_needs_trial_keys_on(api, make_key):
    r = api.post("/v1/trial-keys/keep", headers=auth(make_key()), json={"email": "a@example.org", "turnstile_token": "t"})
    assert (r.status_code, error_code(r)) == (503, "trial_keys_disabled")


def test_keep_limits_come_from_settings(settings, clock, fake_turnstile):
    two = replace(settings, turnstile_secret_key="s", ip_hash_salt=SALT, kept_keys_per_email=2, client_ip_header="CF-Connecting-IP")
    with TestClient(create_api(two, clock=clock, turnstile=fake_turnstile)) as client:
        assert keep(client, trial_key(client, ip="198.51.100.1"), ip="198.51.100.1").status_code == 201
        assert keep(client, trial_key(client, ip="198.51.100.2"), ip="198.51.100.2").status_code == 201
        assert keep(client, trial_key(client, ip="198.51.100.3"), ip="198.51.100.3").status_code == 409


def test_agent_dashboard_has_the_keep_button_too(trial_api):
    page = trial_api.get("/agents/dashboard").text
    assert 'id="keep-sites" data-sites="http://localhost:8001"' in page

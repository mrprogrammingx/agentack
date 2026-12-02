"""/admin lists and detail pages: sites, temporary sites, keys, names (read-only)."""

from __future__ import annotations

import re
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from helpers import auth, create_site, run_cli
from starlette.testclient import TestClient
from test_admin import IP, PASSWORD, admin_api, admin_settings, login, signed_in  # noqa: F401 (fixtures)
from test_trial_keys import (  # noqa: F401 (fixtures)
    SALT,
    START,
    clock,
    fake_turnstile,
    trial_key,
    trial_settings,
)

from app.api import admin_views
from app.api.main import create_app as create_api
from app.api.purge import purge_expired
from app.storage import db

PAGES = ["/admin/sites", "/admin/temporary", "/admin/keys", "/admin/names"]
EMAIL = "person@example.com"


def service(client):
    return client.app.state.service


def connect(client):
    return closing(db.connect(service(client).layout.db_path))


def kept_key(client, email: str = EMAIL) -> tuple[str, int]:
    """A kept key with an email, made the way an email sign-in makes one."""
    key = db.generate_key(db.KIND_KEPT)
    with connect(client) as conn:
        db.begin(conn)
        key_id = db.create_account_key(conn, db.hash_key(key), email, db.iso(START))
        db.commit(conn)
    return key, key_id


def key_id_of(client, key: str) -> int:
    with connect(client) as conn:
        return int(db.find_unrevoked_key(conn, db.hash_key(key))["id"])


def text_of(page: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


# Same guarantees as /admin


def test_pages_are_404_without_a_password(trial_settings, clock, fake_turnstile):
    with TestClient(create_api(trial_settings, clock=clock, turnstile=fake_turnstile)) as client:
        for path in [*PAGES, "/admin/keys/1", "/admin/sites/x"]:
            r = client.get(path)
            assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("path", [*PAGES, "/admin/keys/1", "/admin/sites/8f14e45f-ceea-467f-a8f0-6c1f1d4a1a1a"])
def test_pages_need_sign_in(admin_api, make_key, path):
    key = make_key("secret-name-xyz")
    create_site(admin_api, key)
    r = admin_api.get(path)
    assert r.status_code == 200 and 'name="password"' in r.text
    assert "secret-name-xyz" not in r.text and "<table" not in r.text


def test_forged_cookie_sees_nothing(admin_api):
    admin_api.cookies.set("ap_admin", "9999999999.deadbeef")
    for path in PAGES:
        assert 'name="password"' in admin_api.get(path).text


@pytest.mark.parametrize("path", PAGES)
def test_headers_and_no_scripts(admin_api, make_key, path):
    create_site(admin_api, make_key())
    signed_in(admin_api)
    for r in (admin_api.get(path), admin_api.head(path)):
        assert r.status_code == 200
        assert r.headers["x-robots-tag"] == "noindex, nofollow"
        assert r.headers["cache-control"] == "no-store"
        assert "script-src 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-frame-options"] == "DENY"
        assert "<script" not in r.text and " style=" not in r.text
    assert admin_api.head(path).content == b""


def test_session_expiry_applies_to_the_lists(admin_api, clock):
    signed_in(admin_api)
    assert "<h1>Keys</h1>" in admin_api.get("/admin/keys").text
    clock.advance(hours=12, minutes=1)
    assert 'name="password"' in admin_api.get("/admin/keys").text


def test_nav_on_every_page(admin_api):
    signed_in(admin_api)
    for path in ["/admin", *PAGES]:
        page = admin_api.get(path).text
        for target, _ in admin_views.SECTIONS:
            assert f'href="{target}"' in page
        assert f'href="{path}" aria-current="page"' in page
        assert 'action="/admin/logout"' in page


# Never a secret


def test_no_key_hash_ip_or_secret_anywhere(admin_api, make_key, data_dir):
    standard = make_key("std")
    create_site(admin_api, standard)
    trial = trial_key(admin_api)
    create_site(admin_api, trial)
    kept, kept_id = kept_key(admin_api)
    with connect(admin_api) as conn:
        hashes = [r["key_hash"] for r in conn.execute("SELECT key_hash FROM keys")]
        ip_hashes = [r["created_ip_hash"] for r in conn.execute("SELECT created_ip_hash FROM keys") if r["created_ip_hash"]]
        site_id = conn.execute("SELECT id FROM sites LIMIT 1").fetchone()["id"]
    assert ip_hashes  # the trial key has one
    signed_in(admin_api)
    cookie = admin_api.cookies.get("ap_admin")
    paths = ["/admin", *PAGES, f"/admin/keys/{kept_id}", f"/admin/keys/{key_id_of(admin_api, trial)}",
             f"/admin/sites/{site_id}", "/admin/keys?q=ap_"]
    for path in paths:
        page = admin_api.get(path).text
        for secret in (standard, trial, kept, *hashes, *ip_hashes, PASSWORD, SALT, cookie, "203.0.113.7", str(data_dir)):
            assert secret not in page, (path, secret)


def test_email_only_on_key_pages(admin_api):
    _, kept_id = kept_key(admin_api)
    signed_in(admin_api)
    assert EMAIL in admin_api.get("/admin/keys").text
    assert EMAIL in admin_api.get(f"/admin/keys/{kept_id}").text
    for path in ["/admin", "/admin/sites", "/admin/temporary", "/admin/names"]:
        assert EMAIL not in admin_api.get(path).text


# Sites


def test_sites_list_shows_every_column(admin_api, make_key):
    key = make_key("owner")
    site = create_site(admin_api, key, **{"index.html": "<h1>hi</h1>", "a.css": "body{}"})
    trial = trial_key(admin_api)
    tsite = create_site(admin_api, trial)
    page = signed_in(admin_api).get("/admin/sites").text
    files = service(admin_api).list_files(site["id"], 1)
    assert len(files) == 2
    assert f'href="/admin/sites/{site["id"]}">{site["slug"]}</a>' in page
    assert f'href="{site["url"]}"' in page and f'href="{tsite["url"]}"' in page
    owner = key_id_of(admin_api, key)
    assert f'href="/admin/keys/{owner}">{owner} (standard)</a>' in page
    total = sum(f["size"] for f in files)
    assert f"2 · {admin_views.size(total)}" in page
    # Times in UTC with a relative hint; the trial site's expiry is in the future.
    assert "2026-11-27 12:00 UTC" in page
    assert "admin-badge-trial" in page and "admin-badge-standard" in page
    assert re.search(r"Trial expires.*in (\d+ min|\d+ h)", text_of(page))


def test_sites_search_filter_and_sort(admin_api, make_key):
    key = make_key()
    a = create_site(admin_api, key, **{"index.html": "<title>Alpha page</title>"})
    b = create_site(admin_api, key, **{"index.html": "<title>Beta page</title>"})
    trial = trial_key(admin_api)
    t = create_site(admin_api, trial)
    signed_in(admin_api)
    page = admin_api.get("/admin/sites", params={"q": "alpha"}).text
    assert a["slug"] in page and b["slug"] not in page
    page = admin_api.get("/admin/sites", params={"kind": "trial"}).text
    assert t["slug"] in page and a["slug"] not in page
    page = admin_api.get("/admin/sites", params={"key": str(key_id_of(admin_api, key))}).text
    assert a["slug"] in page and b["slug"] in page and t["slug"] not in page
    page = admin_api.get("/admin/sites", params={"sort": "name"}).text
    assert page.index(a["slug"]) < page.index(b["slug"])
    assert 'value="name" selected' in page
    # LIKE wildcards are matched literally.
    assert "No sites match." in admin_api.get("/admin/sites", params={"q": "%"}).text
    assert "No sites match." in admin_api.get("/admin/sites", params={"q": "_"}).text


@pytest.mark.parametrize("params", [{"page": "0"}, {"page": "-1"}, {"page": "x"}, {"page": "99999999"},
                                    {"sort": "slug; DROP TABLE sites"}, {"kind": "evil"}, {"q": "x" * 5000},
                                    {"key": "1 OR 1=1"}, {"key": "99999999999999999999999"}])
def test_bad_parameters_fall_back(admin_api, make_key, params):
    create_site(admin_api, make_key())
    r = signed_in(admin_api).get("/admin/sites", params=params)
    assert r.status_code == 200 and "<h1>Sites</h1>" in r.text
    with connect(admin_api) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sites").fetchone()[0] == 1


def test_pagination(admin_api, make_key, monkeypatch):
    monkeypatch.setattr(admin_views, "PAGE_SIZE", 2)
    key = make_key()
    slugs = [create_site(admin_api, key, **{"index.html": f"<title>page {n}</title>"})["slug"] for n in range(5)]
    signed_in(admin_api)
    first = admin_api.get("/admin/sites", params={"sort": "name"}).text
    assert "1–2 of 5" in first and 'rel="next"' in first and 'rel="prev"' not in first
    assert slugs[0] in first and slugs[2] not in first
    last = admin_api.get("/admin/sites", params={"sort": "name", "page": "3"}).text
    assert "5–5 of 5" in last and slugs[4] in last and 'rel="next"' not in last
    assert 'href="/admin/sites?sort=name&amp;page=2" rel="prev"' in last


def test_site_detail(admin_api, make_key):
    key = make_key("owner-name")
    site = create_site(admin_api, key, **{"index.html": "<h1>x</h1>", "img/a.png": b"\x89PNG"})
    r = admin_api.patch(f"/v1/sites/{site['id']}", headers=auth(key), json={"name": "new-name-here"})
    assert r.status_code == 200, r.text
    page = signed_in(admin_api).get(f"/admin/sites/{site['id']}").text
    assert "<h1>Site new-name-here</h1>" in page
    assert "owner-name" in page and "<code>img/a.png</code>" in page
    hold_end = service(admin_api).hold_end(db.iso(START))
    assert site["slug"] in page and hold_end[:16].replace("T", " ") in page
    assert "renamed (1 old name)" in page
    assert "to new-name-here until" in page  # the redirect file on disk


@pytest.mark.parametrize("site_id", ["nope", "8f14e45f-ceea-467f-a8f0-6c1f1d4a1a1a", "8F14E45F-CEEA-467F-A8F0-6C1F1D4A1A1A"])
def test_unknown_site_is_404(admin_api, site_id):
    r = signed_in(admin_api).get(f"/admin/sites/{site_id}")
    assert r.status_code == 404 and "No site with this id." in r.text
    assert r.headers["cache-control"] == "no-store"


# Temporary sites


def test_temporary_sites_sorted_by_expiry_with_limits(admin_api, clock, make_key):
    first = trial_key(admin_api, ip="203.0.113.1")
    clock.advance(minutes=10)
    second = trial_key(admin_api, ip="203.0.113.2")
    s2 = create_site(admin_api, second)
    s1 = create_site(admin_api, first)
    create_site(admin_api, first)
    standard = create_site(admin_api, make_key())
    page = signed_in(admin_api).get("/admin/temporary").text
    assert page.index(s1["slug"]) < page.index(s2["slug"])  # the first key expires first
    assert standard["slug"] not in page
    limits = service(admin_api).trial_limits
    assert f"2 / {limits.max_sites}" in page and f"1 / {limits.max_sites}" in page
    assert f"0 / {limits.max_updates}" in page
    assert re.search(r"<td>(\d+ h( \d+ min)?|\d+ min)</td>", page)


def test_expired_then_purged(admin_api, clock):
    key = trial_key(admin_api)
    site = create_site(admin_api, key)
    clock.advance(days=1)
    signed_in(admin_api)
    page = admin_api.get("/admin/temporary").text
    assert "expired, waiting for the purge" in page and site["slug"] in page
    purge_expired(service(admin_api))
    page = admin_api.get("/admin/temporary").text
    assert "No trial sites live now." in page
    purged = page[page.index("Recently purged"):]
    assert site["slug"] in purged and "Marker removed" in purged
    overview = admin_api.get("/admin").text
    assert "1 purged trial sites still show" in overview


# Keys


def test_keys_list_and_filters(admin_api, make_key, clock):
    std = make_key("standard-one")
    create_site(admin_api, std)
    trial = trial_key(admin_api)
    _, kept_id = kept_key(admin_api)
    signed_in(admin_api)
    page = admin_api.get("/admin/keys").text
    assert "standard-one" in page and EMAIL in page
    assert page.index(f'href="/admin/keys/{kept_id}"') < page.index("standard-one")  # newest first
    assert "1 / 10" in page  # the standard key's sites and limit
    assert "(no limit)" in page  # standard keys have no update limit
    kept_only = admin_api.get("/admin/keys", params={"kind": "kept"}).text
    assert EMAIL in kept_only and "standard-one" not in kept_only
    by_email = admin_api.get("/admin/keys", params={"q": "person@"}).text
    assert EMAIL in by_email and "standard-one" not in by_email
    clock.advance(days=1)
    signed_in(admin_api)  # the 12-hour session ended too
    expired = admin_api.get("/admin/keys", params={"state": "expired"}).text
    trial_id = key_id_of(admin_api, trial)
    assert f'href="/admin/keys/{trial_id}"' in expired and "standard-one" not in expired
    active = admin_api.get("/admin/keys", params={"state": "active"}).text
    assert f'href="/admin/keys/{trial_id}"' not in active and "standard-one" in active


def test_key_detail_lists_its_sites_and_matches_the_account_endpoint(admin_api, make_key):
    trial = trial_key(admin_api)
    site = create_site(admin_api, trial)
    r = admin_api.put(f"/v1/sites/{site['id']}", headers=auth(trial), json={"files": [{"path": "index.html", "content": "v2"}]})
    assert r.status_code == 200, r.text
    account = admin_api.get("/v1/account", headers=auth(trial)).json()
    page = signed_in(admin_api).get(f"/admin/keys/{key_id_of(admin_api, trial)}").text
    assert f'{account["sites"]["used"]} / {account["sites"]["limit"]}' in page
    assert f'{account["updates"]["used"]} / {account["updates"]["limit"]}' in page
    assert site["slug"] in page and "<h2>Its sites</h2>" in page
    assert "Owner key" not in page


def test_revoked_key_shows_as_revoked(admin_api, make_key):
    key = make_key()
    key_id = key_id_of(admin_api, key)
    code, _, err = run_cli("revoke-key", str(key_id))
    assert code == 0, err
    page = signed_in(admin_api).get(f"/admin/keys/{key_id}").text
    assert "admin-badge-warn\">revoked" in page
    assert f'href="/admin/keys/{key_id}"' in admin_api.get("/admin/keys", params={"state": "revoked"}).text


@pytest.mark.parametrize("raw", ["0", "abc", "-1", "99999999999999999999999", "12"])
def test_unknown_key_is_404(admin_api, raw):
    r = signed_in(admin_api).get(f"/admin/keys/{raw}")
    assert r.status_code == 404 and "No key with this id." in r.text


# Names


def test_names_after_delete_rename_and_operator_delete(admin_api, make_key):
    key = make_key()
    key_id = key_id_of(admin_api, key)
    gone = create_site(admin_api, key, **{"index.html": "<title>Gone soon</title>"})
    assert admin_api.delete(f"/v1/sites/{gone['id']}", headers=auth(key)).status_code == 204
    moved = create_site(admin_api, key, **{"index.html": "<title>Old name</title>"})
    assert admin_api.patch(f"/v1/sites/{moved['id']}", headers=auth(key), json={"name": "fresh-name"}).status_code == 200
    abuse = create_site(admin_api, key, **{"index.html": "<title>Bad site</title>"})
    code, _, err = run_cli("delete-site", abuse["slug"], "--yes")
    assert code == 0, err
    page = signed_in(admin_api).get("/admin/names").text
    latest = page[page.index("Latest renames"):page.index("Released names")]
    assert moved["slug"] in latest and "fresh-name" in latest and gone["slug"] not in latest
    assert f"everyone but <a href=\"/admin/keys/{key_id}\">" in page
    assert "everyone (an operator delete)" in page
    hold_end = service(admin_api).hold_end(db.iso(START))
    assert hold_end[:16].replace("T", " ") + " UTC" in page
    only_deleted = admin_api.get("/admin/names", params={"kind": "deleted"}).text
    assert gone["slug"] in only_deleted.split("Released names")[1]
    assert moved["slug"] not in only_deleted.split("Released names")[1]


def test_names_hold_ends(admin_api, make_key, clock):
    key = make_key()
    site = create_site(admin_api, key)
    admin_api.delete(f"/v1/sites/{site['id']}", headers=auth(key))
    signed_in(admin_api)
    assert site["slug"] in admin_api.get("/admin/names", params={"state": "held"}).text.split("Released names")[1]
    clock.advance(days=91)
    signed_in(admin_api)
    held = admin_api.get("/admin/names", params={"state": "held"}).text.split("Released names")[1]
    over = admin_api.get("/admin/names", params={"state": "over"}).text.split("Released names")[1]
    assert site["slug"] not in held and site["slug"] in over and "admin-badge-ok\">free" in over


def test_release_name_matches_the_cli(admin_api, make_key):
    key = make_key()
    site = create_site(admin_api, key)
    code, _, _ = run_cli("delete-site", site["slug"], "--yes")
    assert code == 0
    signed_in(admin_api)
    assert site["slug"] in admin_api.get("/admin/names").text
    code, out, _ = run_cli("release-name", site["slug"])
    assert code == 0 and "Released" in out
    assert site["slug"] not in admin_api.get("/admin/names").text


# Overview


def test_overview_activity_and_per_day(admin_api, make_key):
    key = make_key()
    site = create_site(admin_api, key)
    admin_api.put(f"/v1/sites/{site['id']}", headers=auth(key), json={"files": [{"path": "index.html", "content": "2"}]})
    trial_key(admin_api)
    page = signed_in(admin_api).get("/admin").text
    assert '<span class="stat-value">1</span> <span class="stat-label">publishes, all keys (new sites)</span>' in page
    assert '<span class="stat-value">1</span> <span class="stat-label">updates, all keys (new versions)</span>' in page
    assert "Per day, last 14 days (UTC days)" in page
    # The row for today: 1 trial key, 0 kept, 1 site created, 1 updated, 0 purged, 0 renames.
    assert "<tr><td>2026-11-27</td><td>1</td><td>0</td><td>1</td><td>1</td><td>0</td><td>0</td></tr>" in page
    assert "Not recorded by the server" in page


def test_overview_counts_match_trial_stats(admin_api, make_key):
    for ip in ("203.0.113.1", "203.0.113.2"):
        create_site(admin_api, trial_key(admin_api, ip=ip))
    with connect(admin_api) as conn:
        stats = db.trial_stats(conn, START)
        overview = db.admin_overview(conn, START, hold_start=service(admin_api).hold_start())
    assert sum(day["trials"] for day in overview["per_day"].values()) == stats["created"] == 2
    assert overview["publishes"] == stats["publishes"] == 2


# Pieces


@pytest.mark.parametrize(
    ("delta", "words"),
    [
        (timedelta(seconds=30), "now"),
        (timedelta(minutes=23, seconds=5), "in 23 min"),
        (-timedelta(minutes=5), "5 min ago"),
        (timedelta(hours=3, minutes=10), "in 3 h 10 min"),
        (timedelta(hours=30), "in 30 h"),
        (-timedelta(days=3, hours=1), "3 days ago"),
    ],
)
def test_relative(delta, words):
    now = datetime(2026, 12, 1, tzinfo=UTC)
    assert admin_views.relative(now + delta, now) == words


def test_when_escapes_odd_values():
    now = datetime(2026, 12, 1, tzinfo=UTC)
    assert admin_views.when(None, now) == '<span class="hint">–</span>'
    assert admin_views.when("<b>", now) == "&lt;b&gt;"


def test_escaping_of_user_values(admin_api, make_key):
    make_key('<img src=x onerror="1">')
    page = signed_in(admin_api).get("/admin/keys").text
    assert "<img src=x" not in page and "&lt;img src=x onerror=&quot;1&quot;&gt;" in page


def test_admin_indexes_exist(admin_api):
    with connect(admin_api) as conn:
        names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    for name in ("sites_created", "sites_updated", "keys_created", "keys_trial_expiry", "keys_kept_at",
                 "keys_purged_at", "released_names_released"):
        assert name in names


def test_queries_use_indexes(admin_api):
    with connect(admin_api) as conn:
        plan = " ".join(r["detail"] for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT s.id FROM sites s ORDER BY s.updated_at DESC, s.id LIMIT 50"))
        assert "sites_updated" in plan
        plan = " ".join(r["detail"] for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT COUNT(*) FROM keys WHERE (kept_at IS NOT NULL) AND kept_at >= '2026-11-01'"))
        assert "keys_kept_at" in plan


def test_other_ip_header_settings_still_work(admin_settings, clock, fake_turnstile):
    app = create_api(replace(admin_settings, client_ip_header=""), clock=clock, turnstile=fake_turnstile)
    with TestClient(app, base_url="http://localhost:8000") as client:
        assert login(client, headers={}).status_code == 303
        assert "<h1>Keys</h1>" in client.get("/admin/keys").text

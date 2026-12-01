"""Renaming a site (README "Renaming"): PATCH /v1/sites/{id}, the old name's hold and its
301 redirect (which never outlives the hold), the daily limit, every step of the rename and
what startup recovery does after a crash between any two of them."""

from __future__ import annotations

import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from conftest import key_id_of
from helpers import SITE_MODES, asgi_get, auth, error_code, run_cli, site_at, site_payload

from app.api import service as service_module
from app.names import RESERVED_LABELS
from app.sites.main import create_app as create_sites
from app.storage import db
from app.storage.layout import MARKER_DIRNAMES, MOVED_DIRNAME

PAGE = {"index.html": "<title>Page</title><p>hello</p>", "about/index.html": "about"}


def publish(api, key, name, files=None):
    body = site_payload(**(files or PAGE))
    body["name"] = name
    r = api.post("/v1/sites", headers=auth(key), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def rename(api, key, site, name, **kwargs):
    return api.patch(f"/v1/sites/{site['id']}", headers=auth(key), json={"name": name, **kwargs})


def kept_key(data_dir):
    key = db.generate_key(db.KIND_KEPT)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        db.create_key(conn, "kept", db.hash_key(key), db.utc_now(), kind=db.KIND_KEPT)
        db.commit(conn)
    return key


def trial_key(data_dir):
    key = db.generate_key(db.KIND_TRIAL)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        db.create_key(conn, "t", db.hash_key(key), db.utc_now(), kind=db.KIND_TRIAL, expires_at="2999-01-01T00:00:00Z")
        db.commit(conn)
    return key


def released(data_dir, name):
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        return conn.execute("SELECT * FROM released_names WHERE name = ?", (name,)).fetchone()


def moved_file(data_dir, name):
    path = data_dir / "slugs" / MOVED_DIRNAME / name
    return path.read_text() if path.exists() else None


def sites_at(settings, when):
    """A sites server whose clock reads `when`."""
    return create_sites(settings, clock=lambda: when)


def later(days):
    return datetime.now(UTC) + timedelta(days=days)


@pytest.fixture
def owner(api, make_key):
    key = make_key()
    return key, publish(api, key, "first-name")


# 1. The API


@SITE_MODES
def test_a_renamed_site_answers_at_its_new_name_and_the_old_one_redirects(api, sites, owner, settings):
    key, site = owner
    r = rename(api, key, site, "  Second-Name ")
    assert r.status_code == 200, r.text
    assert r.json() == {"id": site["id"], "slug": "second-name", "url": site_at(settings, "second-name"), "version": 1}
    assert api.get(f"/v1/sites/{site['id']}", headers=auth(key)).json()["slug"] == "second-name"
    assert [s["slug"] for s in api.get("/v1/sites", headers=auth(key)).json()["sites"]] == ["second-name"]
    assert asgi_get(sites.app, site_at(settings, "second-name", "about/")).body == b"about"
    r = asgi_get(sites.app, site_at(settings, "first-name", "about/?x=1&y=%20"))
    assert (r.status, r.headers["location"]) == (301, site_at(settings, "second-name", "about/?x=1&y=%20"))
    assert r.headers["cache-control"] == "no-cache"  # taking the old name back later must work
    head = asgi_get(sites.app, site_at(settings, "first-name"), method="HEAD")
    assert (head.status, head.headers["location"]) == (301, site_at(settings, "second-name"))


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"name": "my site"}, 400, "name_invalid"),
        ({"name": ""}, 400, "name_invalid"),
        ({"name": "ab"}, 400, "name_invalid"),
        ({}, 422, "validation_error"),
        ({"name": 7}, 422, "validation_error"),
        ({"name": "fine-name", "files": []}, 422, "validation_error"),
        ({"name": "x" * 300}, 422, "validation_error"),
    ],
)
def test_bad_rename_bodies(api, owner, body, status, code):
    key, site = owner
    r = api.patch(f"/v1/sites/{site['id']}", headers=auth(key), json=body)
    assert (r.status_code, error_code(r)) == (status, code)


def test_rename_requests_are_checked_like_uploads(api, owner):
    key, site = owner
    url = f"/v1/sites/{site['id']}"
    r = api.patch(url, headers={**auth(key), "Content-Type": "text/plain"}, content=b'{"name":"x-y-z"}')
    assert (r.status_code, error_code(r)) == (415, "unsupported_media_type")
    r = api.patch(url, headers={**auth(key), "Content-Type": "application/json"}, content=b"{nope")
    assert (r.status_code, error_code(r)) == (400, "bad_request")
    r = api.patch(url, headers={**auth(key), "Content-Type": "application/json"}, content=b" " * 5000)
    assert (r.status_code, error_code(r)) == (413, "payload_too_large")
    assert api.patch(url, json={"name": "x-y-z"}).status_code == 401


def test_only_the_owner_renames_and_never_with_a_trial_key(api, owner, make_key, data_dir):
    _, site = owner
    other = make_key("other")
    r = rename(api, other, site, "stolen-name")
    assert (r.status_code, error_code(r)) == (404, "not_found")
    trial = trial_key(data_dir)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        conn.execute("UPDATE sites SET key_id = ? WHERE id = ?", (key_id_of(data_dir, trial), site["id"]))
        db.commit(conn)
    r = rename(api, trial, site, "trial-rename")
    assert (r.status_code, error_code(r)) == (403, "name_not_allowed")


def test_unavailable_new_names_get_one_answer(api, owner, make_key):
    key, site = owner
    other = make_key("other")
    publish(api, other, "taken-elsewhere")
    gone = publish(api, other, "gone-elsewhere")
    api.delete(f"/v1/sites/{gone['id']}", headers=auth(other))
    answers = set()
    for name in ("taken-elsewhere", "gone-elsewhere", "moved", "www", "agents", "paypal-login", "my-cock"):
        r = rename(api, key, site, name)
        assert (r.status_code, error_code(r)) == (409, "name_unavailable"), name
        answers.add(r.text)
    assert len(answers) == 1
    assert api.get(f"/v1/sites/{site['id']}", headers=auth(key)).json()["slug"] == "first-name"


def test_renaming_to_the_same_name_changes_nothing(api, owner, data_dir):
    key, site = owner
    for _ in range(7):
        r = rename(api, key, site, "First-Name")
        assert (r.status_code, r.json()["slug"]) == (200, "first-name")
    assert released(data_dir, "first-name") is None and moved_file(data_dir, "first-name") is None
    assert rename(api, key, site, "now-renamed").status_code == 200  # never counted


def test_kept_keys_can_rename_and_the_marker_moves(api, data_dir):
    key = kept_key(data_dir)
    site = publish(api, key, "kept-one")
    assert (data_dir / "slugs" / "trial" / "kept-one").read_text() == "kept"
    assert rename(api, key, site, "kept-two").status_code == 200
    assert (data_dir / "slugs" / "trial" / "kept-two").read_text() == "kept"
    assert not (data_dir / "slugs" / "trial" / "kept-one").exists()


def test_a_stray_marker_never_restricts_a_standard_site(api, owner, data_dir):
    key, site = owner
    (data_dir / "slugs" / "trial").mkdir(exist_ok=True)
    (data_dir / "slugs" / "trial" / "clean-name").write_text("kept")
    assert rename(api, key, site, "clean-name").status_code == 200
    assert not (data_dir / "slugs" / "trial" / "clean-name").exists()


def test_two_renames_to_one_name_give_it_once(api, make_key):
    key = make_key()
    a, b = publish(api, key, "site-a"), publish(api, key, "site-b")
    service = api.app.state.service
    key_id = service.authenticate(key)
    results = []

    def attempt(site):
        try:
            results.append(service.rename_site(key_id, site["id"], "wanted-name")["id"])
        except Exception as exc:
            results.append(getattr(exc, "code", repr(exc)))

    threads = [threading.Thread(target=attempt, args=(s,)) for s in (a, b, a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [r for r in results if r != "name_unavailable"]
    assert len(winners) == 1 or (len(winners) == 2 and winners[0] == winners[1])


# 2. The old name's hold and redirect


def test_the_old_name_is_held_for_the_renaming_key_only(api, sites, owner, make_key, data_dir, settings):
    key, site = owner
    other = make_key("other")
    rename(api, key, site, "second-name")
    row = released(data_dir, "first-name")
    assert (row["key_id"], row["moved_site"]) == (key_id_of(data_dir, key), site["id"])
    r = api.post("/v1/sites", headers=auth(other), json={**site_payload(), "name": "first-name"})
    assert (r.status_code, error_code(r)) == (409, "name_unavailable")
    assert api.get("/v1/names/first-name", headers=auth(other)).json()["available"] is False
    assert api.get("/v1/names/first-name", headers=auth(key)).json()["available"] is True
    # The owner takes it back for a new site: that site answers, the redirect is gone.
    fresh = publish(api, key, "first-name", {"index.html": "fresh"})
    assert moved_file(data_dir, "first-name") is None and released(data_dir, "first-name") is None
    assert asgi_get(sites.app, fresh["url"]).body == b"fresh"


def test_the_redirect_ends_with_the_hold(api, owner, make_key, data_dir, settings):
    key, site = owner
    rename(api, key, site, "second-name")
    row = released(data_dir, "first-name")
    end = datetime.strptime(row["released_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) + timedelta(days=90)
    assert moved_file(data_dir, "first-name") == f"second-name {end.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    old = site_at(settings, "first-name")
    assert asgi_get(sites_at(settings, end - timedelta(seconds=1)), old).status == 301
    # From the hold's end the file is ignored, whether or not the purger has run yet.
    assert asgi_get(sites_at(settings, end), old).status == 404
    # And the name is free for everyone at the same moment.
    service = api.app.state.service
    service.clock = lambda: end + timedelta(seconds=1)
    assert service.prune_moved() == 1 and moved_file(data_dir, "first-name") is None
    other = make_key("other")
    assert api.get("/v1/names/first-name", headers=auth(other)).json()["available"] is True


def test_the_purger_removes_ended_redirects(api, owner, data_dir):
    from app.api.purge import purge_expired

    key, site = owner
    rename(api, key, site, "second-name")
    service = api.app.state.service
    assert purge_expired(service).redirects_pruned == 0
    service.clock = lambda: later(91)
    assert purge_expired(service).redirects_pruned == 1
    assert moved_file(data_dir, "first-name") is None


def test_renames_point_every_old_name_straight_at_the_newest(api, sites, owner, data_dir, settings):
    key, site = owner
    for name in ("second-name", "third-name"):
        assert rename(api, key, site, name).status_code == 200
    for old in ("first-name", "second-name"):
        assert moved_file(data_dir, old).startswith("third-name ")
        assert asgi_get(sites.app, site_at(settings, old)).headers["location"] == site_at(settings, "third-name")
    # Back to the first name: it answers itself again, the others point at it.
    assert rename(api, key, site, "first-name").status_code == 200
    assert moved_file(data_dir, "first-name") is None and released(data_dir, "first-name") is None
    assert asgi_get(sites.app, site_at(settings, "first-name")).status == 200
    for old in ("second-name", "third-name"):
        assert moved_file(data_dir, old).startswith("first-name ")


def test_deleting_the_site_ends_its_redirects_but_not_their_holds(api, sites, owner, make_key, data_dir, settings):
    key, site = owner
    rename(api, key, site, "second-name")
    assert api.delete(f"/v1/sites/{site['id']}", headers=auth(key)).status_code == 204
    assert moved_file(data_dir, "first-name") is None
    assert asgi_get(sites.app, site_at(settings, "first-name")).status == 404
    other = make_key("other")
    for name in ("first-name", "second-name"):
        assert api.get(f"/v1/names/{name}", headers=auth(other)).json()["available"] is False
        assert api.get(f"/v1/names/{name}", headers=auth(key)).json()["available"] is True


def test_an_abuse_delete_holds_the_old_names_from_the_owner_too(api, owner, data_dir):
    key, site = owner
    rename(api, key, site, "second-name")
    assert run_cli("delete-site", "second-name", "--yes")[0] == 0
    assert moved_file(data_dir, "first-name") is None
    for name in ("first-name", "second-name"):
        assert released(data_dir, name)["key_id"] is None
        r = api.post("/v1/sites", headers=auth(key), json={**site_payload(), "name": name})
        assert (r.status_code, error_code(r)) == (409, "name_unavailable"), name


def test_release_name_ends_the_redirect(api, sites, owner, make_key, settings, data_dir):
    key, site = owner
    rename(api, key, site, "second-name")
    code, out, _ = run_cli("release-name", "first-name")
    assert code == 0 and out == "Released 'first-name': any key can take it now.\n"
    assert moved_file(data_dir, "first-name") is None
    assert asgi_get(sites.app, site_at(settings, "first-name")).status == 404
    assert publish(api, make_key("other"), "first-name")["slug"] == "first-name"


def test_site_info_names_the_new_name_for_an_old_one(api, owner):
    key, site = owner
    rename(api, key, site, "second-name")
    code, _, err = run_cli("site-info", "first-name")
    assert code == 1 and err == "error: no live site named 'first-name'; it was renamed to 'second-name'\n"
    assert key not in err


# 3. The daily limit


def test_five_renames_a_day_per_site(api, owner, make_key):
    key, site = owner
    other_site = publish(api, key, "other-site")
    for n in range(1, 6):
        assert rename(api, key, site, f"name-{n}").status_code == 200
    r = rename(api, key, site, "name-6")
    assert (r.status_code, error_code(r)) == (429, "rate_limited")
    assert 82800 < int(r.headers["retry-after"]) <= 86401
    assert rename(api, key, other_site, "other-renamed").status_code == 200
    api.app.state.service.clock = lambda: later(1) + timedelta(minutes=1)
    assert rename(api, key, site, "name-6").status_code == 200


# 4. The sites server's reading of slugs/moved/


SUB = pytest.mark.parametrize("sites_mode", ["subdomain"], indirect=True)


@SUB
def test_old_s_links_to_an_old_name_reach_the_new_one(api, sites, owner, settings):
    key, site = owner
    rename(api, key, site, "second-name")
    r = asgi_get(sites.app, "http://localhost:8001/s/first-name/about/")
    assert (r.status, r.headers["location"]) == (301, "http://first-name.localhost:8001/about/")
    r = asgi_get(sites.app, r.headers["location"])
    assert (r.status, r.headers["location"]) == (301, "http://second-name.localhost:8001/about/")


def test_a_live_site_always_wins_over_a_redirect(api, sites, owner, data_dir, settings):
    key, site = owner
    (data_dir / "slugs" / MOVED_DIRNAME).mkdir(exist_ok=True)
    (data_dir / "slugs" / MOVED_DIRNAME / "first-name").write_text("elsewhere 2999-01-01T00:00:00Z")
    assert asgi_get(sites.app, site_at(settings, "first-name")).status == 200


@pytest.mark.parametrize(
    "content",
    ["", "second-name", "second-name 2999-01-01", "www 2999-01-01T00:00:00Z", "a--b 2999-01-01T00:00:00Z",
     "second-name 2999-01-01T00:00:00Z\n", "Second-Name 2999-01-01T00:00:00Z", "x" * 100],
)
def test_a_bad_redirect_file_is_a_plain_404(sites, data_dir, settings, content):
    not_found_body = asgi_get(sites.app, site_at(settings, "never-existed")).body
    (data_dir / "slugs" / MOVED_DIRNAME).mkdir(parents=True, exist_ok=True)
    (data_dir / "slugs" / MOVED_DIRNAME / "first-name").write_text(content)
    r = asgi_get(sites.app, site_at(settings, "first-name"))
    assert (r.status, r.body) == (404, not_found_body)


def test_moved_is_reserved_like_the_other_marker_directories():
    assert MOVED_DIRNAME in MARKER_DIRNAMES <= RESERVED_LABELS


# 5. Each step, and what recovery does after a crash between two of them


def state(api, sites, key, site, settings, data_dir):
    slugs = data_dir / "slugs"
    return {
        "db": api.get(f"/v1/sites/{site['id']}", headers=auth(key)).json()["slug"],
        "pointers": sorted(p.name for p in slugs.iterdir() if p.is_file()),
        "markers": sorted(p.name for p in (slugs / "trial").iterdir()) if (slugs / "trial").exists() else [],
        "moved": sorted(p.name for p in (slugs / MOVED_DIRNAME).iterdir()) if (slugs / MOVED_DIRNAME).exists() else [],
        "old": asgi_get(sites.app, site_at(settings, "first-name")).status,
        "new": asgi_get(sites.app, site_at(settings, "second-name")).status,
    }


BEFORE = {"db": "first-name", "pointers": ["first-name"], "markers": [], "moved": [], "old": 200, "new": 404}
AFTER = {"db": "second-name", "pointers": ["second-name"], "markers": [], "moved": ["first-name"], "old": 301, "new": 200}


@pytest.mark.parametrize(
    ("target", "method"),
    [
        ("layout", "write_slug"),  # step 1
        ("layout", "write_moved"),  # step 2
        ("db", "rename_site"),  # step 3, inside the transaction
        ("db", "record_rename"),
    ],
)
def test_a_failure_before_commit_undoes_every_file(api, sites, owner, settings, data_dir, monkeypatch, target, method):
    key, site = owner
    obj = api.app.state.service.layout if target == "layout" else service_module.db

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(obj, method, boom)
    assert rename(api, key, site, "second-name").status_code == 500
    monkeypatch.undo()
    assert state(api, sites, key, site, settings, data_dir) == BEFORE
    assert released(data_dir, "first-name") is None
    assert rename(api, key, site, "second-name").status_code == 200  # nothing was counted


def test_a_failure_after_commit_still_renames_and_recovery_tidies(api, sites, owner, settings, data_dir, monkeypatch, restart_api):
    key, site = owner
    layout = api.app.state.service.layout

    def boom(name):
        raise OSError("disk full")

    monkeypatch.setattr(layout, "remove_slug", boom)
    assert rename(api, key, site, "second-name").status_code == 200
    monkeypatch.undo()
    assert state(api, sites, key, site, settings, data_dir)["pointers"] == ["first-name", "second-name"]
    restart_api()
    assert state(api, sites, key, site, settings, data_dir) == AFTER


def crash_after(step, data_dir, site):
    """Write what a rename from first-name to second-name leaves on disk if the process dies
    right after `step` (1: new pointer, 2: redirect, 3: COMMIT, 4: old pointer removed)."""
    slugs = data_dir / "slugs"
    (slugs / "trial").mkdir(exist_ok=True)
    (slugs / MOVED_DIRNAME).mkdir(exist_ok=True)
    (slugs / "second-name").write_text(site["id"])
    (slugs / "trial" / "second-name").write_text("kept")
    if step >= 2:
        (slugs / MOVED_DIRNAME / "first-name").write_text("second-name 2999-01-01T00:00:00Z")
    if step >= 3:
        now = db.utc_now()
        with closing(db.connect(data_dir / "agentpages.db")) as conn:
            db.begin(conn)
            db.rename_site(conn, site["id"], "second-name")
            key_id = conn.execute("SELECT key_id FROM sites WHERE id = ?", (site["id"],)).fetchone()["key_id"]
            db.release_name(conn, "first-name", key_id, now, moved_site=site["id"])
            db.commit(conn)
        (slugs / "trial" / "first-name").write_text("kept")
    if step >= 4:
        (slugs / "first-name").unlink()


@pytest.mark.parametrize("step", [1, 2])
def test_a_crash_before_commit_keeps_the_old_name(api, sites, owner, settings, data_dir, restart_api, step):
    key, site = owner
    crash_after(step, data_dir, site)
    restart_api()
    assert state(api, sites, key, site, settings, data_dir) == BEFORE


@pytest.mark.parametrize("step", [3, 4])
def test_a_crash_after_commit_finishes_on_the_new_name(api, sites, owner, settings, data_dir, restart_api, step):
    key, site = owner
    crash_after(step, data_dir, site)
    restart_api()
    assert state(api, sites, key, site, settings, data_dir) == AFTER
    # The redirect is rebuilt from the DB: the real end of the hold, not the file's.
    assert not moved_file(data_dir, "first-name").endswith("2999-01-01T00:00:00Z")


def test_recovery_rebuilds_lost_redirects_and_drops_stray_ones(api, sites, owner, settings, data_dir, restart_api):
    key, site = owner
    rename(api, key, site, "second-name")
    rename(api, key, site, "third-name")
    moved = data_dir / "slugs" / MOVED_DIRNAME
    good = moved_file(data_dir, "first-name")
    (moved / "first-name").unlink()
    (moved / "second-name").write_text("elsewhere 2999-01-01T00:00:00Z")
    (moved / "stray-name").write_text("third-name 2999-01-01T00:00:00Z")
    restart_api()
    assert moved_file(data_dir, "first-name") == good
    assert moved_file(data_dir, "second-name").startswith("third-name ")
    assert moved_file(data_dir, "stray-name") is None


def test_recovery_leaves_pointers_to_unknown_sites_alone(api, owner, data_dir, restart_api):
    (data_dir / "slugs" / "orphan-name").write_text("11111111-1111-4111-8111-111111111111")
    restart_api()
    assert (data_dir / "slugs" / "orphan-name").exists()


def test_an_old_database_gets_the_rename_columns(settings, data_dir):
    data_dir.mkdir(parents=True)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.executescript(
            db.KEYS_DDL.format(name="keys") + ";" + db.SITES_DDL.format(name="sites") + ";"
            "CREATE TABLE released_names (name TEXT PRIMARY KEY, released_at TEXT NOT NULL, key_id INTEGER);"
            "INSERT INTO released_names VALUES ('old-one', '2026-12-01T00:00:00Z', 1);"
        )
        db.init_schema(conn)
        assert "moved_site" in {r["name"] for r in conn.execute("PRAGMA table_info(released_names)")}
        assert conn.execute("SELECT moved_site FROM released_names").fetchone()["moved_site"] is None
        assert conn.execute("SELECT COUNT(*) AS n FROM site_renames").fetchone()["n"] == 0

"""The scheduled purge (agentack purge-expired): expired trial keys lose their sites and
are marked purged; nothing else is ever touched. Time comes from the fake clock.
"""

from __future__ import annotations

import json
import logging
import threading
from contextlib import closing
from datetime import UTC, datetime

import pytest
from helpers import SITE_MODES, asgi_get, auth, create_site, run_cli, site_at, site_payload
from starlette.testclient import TestClient
from test_trial_keys import (  # noqa: F401 (fixtures)
    FakeClock,
    clock,
    db_rows,
    fake_turnstile,
    get_trial_key,
    trial_api,
    trial_key,
    trial_settings,
)

from app.api.main import create_app as create_api
from app.api.purge import TRIAL_IP_HASH_DAYS, purge_expired
from app.api.service import PurgeRefused
from app.sites.main import create_app as create_sites
from app.sites.main import error_pages
from app.storage import db


@pytest.fixture
def service(trial_api):
    return trial_api.app.state.service


@pytest.fixture
def sites_app(trial_settings, clock):
    return create_sites(trial_settings, clock=clock)


def key_id(data_dir, key: str) -> int:
    return int(db_rows(data_dir, "SELECT id FROM keys WHERE key_hash = ?", db.hash_key(key))[0]["id"])


def disk_state(data_dir) -> tuple[set[str], set[str], set[str]]:
    slugs = {p.name for p in (data_dir / "slugs").iterdir() if p.is_file()}
    expired = {p.name for p in (data_dir / "slugs" / "expired").iterdir()} if (data_dir / "slugs" / "expired").exists() else set()
    sites = {p.name for p in (data_dir / "sites").iterdir()}
    return slugs, expired, sites


@SITE_MODES
def test_expired_trial_key_loses_its_sites_and_is_marked_purged(
    trial_api, service, clock, data_dir, sites_app, trial_settings
):
    key = trial_key(trial_api)
    made = [create_site(trial_api, key, **{"index.html": "<h1>demo</h1>", "a.txt": "x" * 100}) for _ in range(2)]
    assert asgi_get(sites_app, made[0]["url"]).status == 200

    clock.advance(hours=1)
    report = purge_expired(service)
    assert (report.keys_purged, report.sites_deleted, report.failures) == (1, 2, 0)
    # Both files of both sites, plus each site's "current" pointer ("v1").
    assert report.bytes_freed == 2 * (len("<h1>demo</h1>") + 100 + len("v1"))

    slugs, expired, sites = disk_state(data_dir)
    assert slugs == set() and sites == set()
    assert expired == {site["slug"] for site in made}
    assert db_rows(data_dir, "SELECT * FROM sites") == []
    [row] = db_rows(data_dir, "SELECT kind, purged_at, publish_count FROM keys")
    assert (row["kind"], row["purged_at"], row["publish_count"]) == ("trial", "2026-11-27T13:00:00Z", 2)

    # The old URL, and any path under it, is the friendly expired page.
    pages = error_pages(trial_settings)
    for url in (made[0]["url"], f"{made[1]['url']}a.txt"):
        r = asgi_get(sites_app, url)
        assert (r.status, r.body) == (410, pages.expired)
        assert b"This demo site has expired" in r.body
        assert b'<meta name="robots" content="noindex">' in r.body
        assert r.headers["content-security-policy"].startswith("sandbox")
    # Any other miss is still the one generic 404.
    assert asgi_get(sites_app, site_at(trial_settings, "aaaaaaaaaaaaaaaa")).body == pages.not_found


def test_trial_stats_keep_counting_purged_keys(trial_api, service, clock):
    key = trial_key(trial_api)
    create_site(trial_api, key)
    clock.advance(hours=2)
    purge_expired(service)
    stats = json.loads(run_cli("trial-stats", "--json")[1])
    assert (stats["created"], stats["published_any"], stats["publishes"], stats["purged"]) == (1, 1, 1, 1)
    assert stats["live_trial_sites"] == 0


def test_unexpired_trial_key_is_untouched(trial_api, service, clock, data_dir):
    key = trial_key(trial_api)
    site = create_site(trial_api, key)
    clock.advance(minutes=59, seconds=59)
    assert purge_expired(service).sites_deleted == 0
    assert trial_api.get(f"/v1/sites/{site['id']}", headers=auth(key)).status_code == 200
    assert db_rows(data_dir, "SELECT purged_at FROM keys")[0]["purged_at"] is None


def test_standard_keys_are_never_touched(trial_api, service, clock, make_key, data_dir):
    standard = make_key("old")
    site = create_site(trial_api, standard)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        # Old created_at, and even an expires_at in the past: kind decides.
        conn.execute("UPDATE keys SET created_at = '2001-01-01T00:00:00Z', expires_at = '2001-01-02T00:00:00Z'")
    clock.advance(days=3650)
    report = purge_expired(service)
    assert (report.sites_deleted, report.keys_purged) == (0, 0)
    assert db_rows(data_dir, "SELECT id FROM sites")[0]["id"] == site["id"]
    # The guard under the lock refuses even when asked directly.
    with pytest.raises(PurgeRefused):
        service.purge_site(key_id(data_dir, standard), site["id"])
    assert service.mark_key_purged(key_id(data_dir, standard)) is False
    assert db_rows(data_dir, "SELECT purged_at FROM keys")[0]["purged_at"] is None


def test_a_trial_key_turned_standard_keeps_its_sites(trial_api, service, clock, data_dir):
    # What a later "Keep it" step will do: the key's current kind protects its sites.
    key = trial_key(trial_api)
    site = create_site(trial_api, key)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.execute("UPDATE keys SET kind = 'standard', expires_at = NULL")
    clock.advance(hours=5)
    assert purge_expired(service).sites_deleted == 0
    assert db_rows(data_dir, "SELECT key_kind FROM sites WHERE id = ?", site["id"])[0]["key_kind"] == "trial"


def test_dry_run_deletes_nothing(trial_api, service, clock, data_dir):
    key = trial_key(trial_api)
    site = create_site(trial_api, key)
    clock.advance(hours=1)
    before = disk_state(data_dir)
    report = purge_expired(service, dry_run=True)
    assert [(p.key_id, p.slugs) for p in report.planned] == [(key_id(data_dir, key), [site["slug"]])]
    assert (report.sites_deleted, report.keys_purged) == (0, 0)
    assert disk_state(data_dir) == before
    assert db_rows(data_dir, "SELECT purged_at FROM keys")[0]["purged_at"] is None


def test_running_twice_is_safe(trial_api, service, clock):
    create_site(trial_api, trial_key(trial_api))
    clock.advance(hours=1)
    assert purge_expired(service).keys_purged == 1
    again = purge_expired(service)
    assert (again.keys_purged, again.sites_deleted, again.failures) == (0, 0, 0)


def test_a_key_without_sites_is_still_marked_purged(trial_api, service, clock, data_dir):
    trial_key(trial_api)
    clock.advance(hours=1)
    assert purge_expired(service).keys_purged == 1
    assert db_rows(data_dir, "SELECT purged_at FROM keys")[0]["purged_at"] is not None


def test_a_failing_site_is_logged_and_the_run_goes_on(trial_api, service, clock, data_dir, monkeypatch, caplog):
    first = trial_key(trial_api)
    second = trial_key(trial_api, ip="198.51.100.3")
    broken = create_site(trial_api, first)
    create_site(trial_api, second)
    clock.advance(hours=1)
    real = service.purge_site

    def flaky(kid, site_id):
        if site_id == broken["id"]:
            raise OSError("disk trouble")
        return real(kid, site_id)

    monkeypatch.setattr(service, "purge_site", flaky)
    caplog.set_level(logging.INFO, logger="agentack")
    report = purge_expired(service)
    assert (report.sites_deleted, report.keys_purged, report.failures) == (1, 1, 1)
    # The first key keeps its site and stays unpurged, for the next run.
    assert [row["id"] for row in db_rows(data_dir, "SELECT id FROM sites")] == [broken["id"]]
    assert "will retry next run" in caplog.text
    monkeypatch.setattr(service, "purge_site", real)
    assert purge_expired(service).keys_purged == 1
    assert db_rows(data_dir, "SELECT * FROM sites") == []


def test_logs_hold_counts_only(trial_api, service, clock, caplog):
    key = trial_key(trial_api)
    site = create_site(trial_api, key)
    clock.advance(hours=1)
    caplog.set_level(logging.INFO, logger="agentack")
    purge_expired(service)
    assert "1 trial keys purged, 1 sites deleted" in caplog.text
    for secret in (key, site["slug"], site["id"], "203.0.113.7"):
        assert secret not in caplog.text


def test_concurrent_publishes_during_a_purge_stay_consistent(trial_api, service, clock, make_key, data_dir):
    expired = trial_key(trial_api)
    for _ in range(3):
        create_site(trial_api, expired)
    clock.advance(hours=1)
    fresh = trial_key(trial_api, ip="198.51.100.8")  # made after the clock moved: still valid
    standard = make_key()
    errors: list[BaseException] = []

    def publish(key: str, times: int) -> None:
        try:
            for _ in range(times):
                r = trial_api.post("/v1/sites", headers=auth(key), json=site_payload())
                assert r.status_code == 201, r.text
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    # A trial key may own 3 sites; a standard key 10.
    threads = [threading.Thread(target=publish, args=(fresh, 3)), threading.Thread(target=publish, args=(standard, 4))]
    threads.append(threading.Thread(target=lambda: [purge_expired(service) for _ in range(3)]))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []

    rows = db_rows(data_dir, "SELECT id, slug, key_id, version FROM sites")
    assert len(rows) == 7
    assert key_id(data_dir, expired) not in {row["key_id"] for row in rows}
    layout = service.layout
    for row in rows:
        assert layout.read_slug(row["slug"]) == row["id"]
        assert layout.read_current(row["id"]) == row["version"]
    slugs, expired_markers, sites = disk_state(data_dir)
    assert slugs == {row["slug"] for row in rows}
    assert sites == {row["id"] for row in rows}
    assert len(expired_markers) == 3


def test_expired_keys_cannot_publish_after_the_purge(trial_api, service, clock):
    key = trial_key(trial_api)
    clock.advance(hours=1)
    purge_expired(service)
    r = trial_api.post("/v1/sites", headers=auth(key), json=site_payload())
    assert r.status_code == 401


def test_restart_does_not_count_the_markers_as_orphans(trial_api, service, clock, trial_settings, caplog):
    create_site(trial_api, trial_key(trial_api))
    clock.advance(hours=1)
    purge_expired(service)
    caplog.set_level(logging.WARNING, logger="agentack")
    with TestClient(create_api(trial_settings)):
        pass
    assert "orphan" not in caplog.text


# The hashed IP of a trial key: only the per-IP daily limit reads it, so it goes after
# TRIAL_IP_HASH_DAYS.


def ip_hashes(data_dir) -> dict[int, str | None]:
    return {int(r["id"]): r["created_ip_hash"] for r in db_rows(data_dir, "SELECT id, created_ip_hash FROM keys")}


def test_old_trial_ip_hashes_are_cleared_and_new_ones_stay(trial_api, service, clock, data_dir):
    old = key_id(data_dir, trial_key(trial_api))
    create_site(trial_api, trial_key(trial_api, ip="198.51.100.4"))
    clock.advance(days=TRIAL_IP_HASH_DAYS, seconds=1)
    fresh = key_id(data_dir, trial_key(trial_api, ip="198.51.100.5"))
    before = json.loads(run_cli("trial-stats", "--json")[1])

    report = purge_expired(service)
    assert report.ip_hashes_cleared == 2
    hashes = ip_hashes(data_dir)
    assert hashes[old] is None and hashes[old + 1] is None
    assert hashes[fresh] is not None
    # Counts, kinds and purge state are untouched: trial-stats reads the same.
    after = json.loads(run_cli("trial-stats", "--json")[1])
    assert after == {**before, "purged": 2, "live_trial_sites": 0}
    assert {r["kind"] for r in db_rows(data_dir, "SELECT kind FROM keys")} == {"trial"}
    assert purge_expired(service).ip_hashes_cleared == 0


def test_trial_ip_hashes_stay_until_the_cutoff(trial_api, service, clock, data_dir):
    kid = key_id(data_dir, trial_key(trial_api))
    clock.advance(days=TRIAL_IP_HASH_DAYS)
    assert purge_expired(service).ip_hashes_cleared == 0
    assert ip_hashes(data_dir)[kid] is not None
    clock.advance(seconds=1)
    assert purge_expired(service).ip_hashes_cleared == 1
    assert ip_hashes(data_dir)[kid] is None


def test_the_daily_limit_still_holds_after_a_purge(trial_api, service, clock):
    for _ in range(3):
        trial_key(trial_api)
    clock.advance(hours=23)
    purge_expired(service)
    assert get_trial_key(trial_api).status_code == 429


def test_ip_hashes_of_other_kinds_are_cleared_at_once(trial_api, service, clock, make_key, data_dir):
    # Kept keys made by the old keep flow, and account keys rotated before rotation stopped
    # copying it, may hold an IP hash; only the trial daily limit reads one, so they go on the
    # next purge, however new. A fresh trial key keeps its own.
    make_key("standard")
    trial_key(trial_api)
    fresh = key_id(data_dir, trial_key(trial_api, ip="198.51.100.9"))
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.execute("UPDATE keys SET created_ip_hash = 'h' WHERE id <> ?", (fresh,))
        conn.execute("UPDATE keys SET kind = 'kept', expires_at = NULL WHERE kind = 'trial' AND id <> ?", (fresh,))
    assert purge_expired(service).ip_hashes_cleared == 2
    hashes = ip_hashes(data_dir)
    assert hashes[fresh] is not None
    assert [h for kid, h in hashes.items() if kid != fresh] == [None, None]
    assert purge_expired(service).ip_hashes_cleared == 0


def test_a_rotated_account_key_gets_no_ip_hash(trial_api, data_dir):
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        old = db.create_key(conn, "account", db.hash_key(db.generate_key(db.KIND_KEPT)), "2026-12-01T00:00:00Z",
                            kind=db.KIND_KEPT, created_ip_hash="h")
        new_id, kind, _ = db.rotate_account_key(conn, old, db.hash_key(db.generate_key(db.KIND_KEPT)), "2026-12-01T00:00:01Z")
    assert kind == db.KIND_KEPT
    assert ip_hashes(data_dir)[new_id] is None


def test_a_kept_key_gets_no_ip_hash(trial_api, data_dir):
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        trial = db.create_key(conn, "t", db.hash_key(db.generate_key(db.KIND_TRIAL)), "2026-12-01T00:00:00Z",
                              kind=db.KIND_TRIAL, created_ip_hash="h")
        kept, _ = db.keep_trial_key(conn, trial, db.hash_key(db.generate_key(db.KIND_KEPT)), "a@example.com",
                                    "2026-12-01T00:00:01Z")
    assert ip_hashes(data_dir)[kept] is None


def test_dry_run_keeps_ip_hashes(trial_api, service, clock, data_dir):
    kid = key_id(data_dir, trial_key(trial_api))
    clock.advance(days=TRIAL_IP_HASH_DAYS + 1)
    purge_expired(service, dry_run=True)
    assert ip_hashes(data_dir)[kid] is not None


def test_clearing_ip_hashes_logs_a_count_only(trial_api, service, clock, data_dir, caplog):
    kid = key_id(data_dir, trial_key(trial_api))
    stored = ip_hashes(data_dir)[kid]
    clock.advance(days=TRIAL_IP_HASH_DAYS + 1)
    caplog.set_level(logging.INFO, logger="agentack")
    purge_expired(service)
    assert "1 old IP hashes cleared" in caplog.text
    assert stored not in caplog.text and "203.0.113.7" not in caplog.text


# The CLI, on the real clock: keys made "in 2020" by the fake clock are long expired.


@pytest.fixture
def old_trial_api(trial_settings, fake_turnstile):
    old = FakeClock(datetime(2020, 1, 1, tzinfo=UTC))
    with TestClient(create_api(trial_settings, clock=old, turnstile=fake_turnstile)) as client:
        yield client


def test_cli_dry_run_then_purge(old_trial_api, data_dir):
    key = trial_key(old_trial_api)
    site = create_site(old_trial_api, key)

    code, out, err = run_cli("purge-expired", "--dry-run")
    assert code == 0
    assert out == f"Would purge trial key 1 (expired 2020-01-01T01:00:00Z): {site['slug']}\n"
    assert len(db_rows(data_dir, "SELECT * FROM sites")) == 1

    code, out, _ = run_cli("purge-expired")
    assert code == 0
    assert out.startswith("Purged 1 trial keys, deleted 1 sites, freed ")
    assert db_rows(data_dir, "SELECT * FROM sites") == []
    assert run_cli("purge-expired", "--dry-run")[1] == "Nothing to purge.\n"


def test_cli_purge_options(settings):
    assert run_cli("purge-expired", "--dry-run", "--loop")[0] == 2
    assert run_cli("purge-expired")[0] == 0


def test_the_privacy_policy_states_the_ip_hash_period(trial_api):
    page = trial_api.get("/privacy")
    assert page.status_code == 200
    assert f"deleted {TRIAL_IP_HASH_DAYS} days after the account is made" in page.text
    assert "not yet deleted" not in page.text

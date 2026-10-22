"""Startup recovery, from crash states written straight to disk (no real SIGKILL)."""

import logging
import shutil
import sqlite3
from contextlib import closing

import pytest
from helpers import auth, create_site, run_cli, site_payload


@pytest.fixture
def one_site(api, make_key, data_dir):
    key = make_key()
    site = create_site(api, key, **{"index.html": "v1"})
    return key, site, data_dir / "sites" / site["id"]


def test_current_pointing_at_a_stray_version_is_reset(sites, one_site, restart_api):
    _, site, site_dir = one_site
    (site_dir / "v2").mkdir()
    (site_dir / "v2" / "index.html").write_text("stray")
    (site_dir / "current").write_text("v2")  # a crash between PUT steps 3 and 4
    assert sites.get(f"/s/{site['slug']}/").text == "stray"
    restart_api()
    assert (site_dir / "current").read_text() == "v1"
    assert sites.get(f"/s/{site['slug']}/").text == "v1"


@pytest.mark.parametrize("state", ["missing", "v9", "garbage\n"])
def test_bad_current_is_repaired(sites, one_site, restart_api, state):
    _, site, site_dir = one_site
    if state == "missing":
        (site_dir / "current").unlink()
    else:
        (site_dir / "current").write_text(state)
    assert sites.get(f"/s/{site['slug']}/").status_code == 404
    restart_api()
    assert (site_dir / "current").read_text() == "v1"
    assert sites.get(f"/s/{site['slug']}/").text == "v1"


@pytest.mark.parametrize("state", ["missing", "other id"])
def test_bad_slug_file_is_repaired(sites, one_site, data_dir, restart_api, state):
    _, site, _ = one_site
    slug_file = data_dir / "slugs" / site["slug"]
    if state == "missing":
        slug_file.unlink()  # a crash after POST's COMMIT, before the slug file
    else:
        slug_file.write_text("00000000-0000-4000-8000-000000000000")
    restart_api()
    assert slug_file.read_text() == site["id"]
    assert sites.get(f"/s/{site['slug']}/").text == "v1"


def test_stray_next_version_survives_restart_and_is_cleared_by_the_next_put(api, sites, one_site, restart_api):
    key, site, site_dir = one_site
    (site_dir / "v2").mkdir()
    (site_dir / "v2" / "half.html").write_text("partial")  # a crash mid PUT step 2
    restart_api()
    assert sorted(p.name for p in site_dir.iterdir()) == ["current", "v1", "v2"]
    assert sites.get(f"/s/{site['slug']}/").text == "v1"
    r = api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload(**{"index.html": "new"}))
    assert (r.status_code, r.json()["version"]) == (200, 2)
    assert sorted(p.name for p in site_dir.iterdir()) == ["current", "v2"]
    assert not (site_dir / "v2" / "half.html").exists()
    assert sites.get(f"/s/{site['slug']}/").text == "new"


def test_old_version_left_after_commit_is_cleared_by_the_next_put(api, one_site):
    key, site, site_dir = one_site
    api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload())
    shutil.copytree(site_dir / "v2", site_dir / "v1")  # a crash after COMMIT, before cleanup
    api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload())
    assert sorted(p.name for p in site_dir.iterdir()) == ["current", "v3"]


def test_orphans_are_logged_not_deleted(one_site, data_dir, restart_api, caplog):
    orphan_id = "11111111-1111-4111-8111-111111111111"
    orphan_dir = data_dir / "sites" / orphan_id
    (orphan_dir / "v1").mkdir(parents=True)
    (orphan_dir / "current").write_text("v1")
    orphan_slug = data_dir / "slugs" / "aaaaaaaaaaaaaaaa"
    orphan_slug.write_text(orphan_id)
    temp_file = data_dir / "slugs" / ".abc.xyz.tmp"
    temp_file.write_text("junk")
    with caplog.at_level(logging.WARNING, logger="agentpages.api"):
        restart_api()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("2 orphan entries" in m and "1 in" in m and "not deleting" in m for m in warnings), warnings
    assert orphan_dir.exists() and orphan_slug.exists() and temp_file.exists()


def _tree(root):
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None) for p in sorted(root.rglob("*"))}


def test_db_loss_deletes_nothing(api, sites, make_key, data_dir, restart_api):
    key = make_key()
    first = create_site(api, key, **{"index.html": "one"})
    create_site(api, key, **{"index.html": "two"})
    before = {name: _tree(data_dir / name) for name in ("sites", "slugs")}
    for f in data_dir.glob("agentpages.db*"):
        f.unlink()
    for step in ("restart", "restart", "cli", "restart"):
        if step == "cli":
            code, _, err = run_cli("create-key", "--name", "after-loss")
            assert code == 0, err
        else:
            restart_api()
        assert {name: _tree(data_dir / name) for name in ("sites", "slugs")} == before
        assert sites.get(f"/s/{first['slug']}/").text == "one"  # the orphan is still served
    # The new DB knows nothing about the old sites.
    new_key = make_key("new")
    assert api.get("/v1/sites", headers=auth(new_key)).json() == {"sites": []}


def test_restored_backup_points_at_a_deleted_version_until_the_next_put(api, sites, one_site, data_dir, restart_api):
    key, site, site_dir = one_site
    backup = data_dir.parent / "backup.db"
    with closing(sqlite3.connect(data_dir / "agentpages.db")) as src, closing(sqlite3.connect(backup)) as dst:
        src.backup(dst)
    api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload(**{"index.html": "v2"}))
    assert not (site_dir / "v1").exists()

    for f in data_dir.glob("agentpages.db*"):
        f.unlink()
    shutil.copy(backup, data_dir / "agentpages.db")
    restart_api()
    assert (site_dir / "current").read_text() == "v1"  # the backup's version, already deleted
    assert sites.get(f"/s/{site['slug']}/").status_code == 404

    r = api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload(**{"index.html": "fixed"}))
    assert (r.status_code, r.json()["version"]) == (200, 2)
    assert sites.get(f"/s/{site['slug']}/").text == "fixed"
    assert sorted(p.name for p in site_dir.iterdir()) == ["current", "v2"]

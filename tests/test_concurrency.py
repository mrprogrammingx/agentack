"""Concurrent writers and revocation mid-upload. No sleeps: threads meet at a barrier."""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from helpers import auth, create_site, error_code, site_payload
from starlette.testclient import TestClient

from app.storage import db


def _run_together(app, n, fn):
    """Run fn(client, i) in n threads, each with its own TestClient, released together."""
    barrier = threading.Barrier(n, timeout=30)

    def task(i):
        client = TestClient(app, raise_server_exceptions=False)
        barrier.wait()
        return fn(client, i)

    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(task, range(n)))


def test_20_concurrent_puts_on_one_site(api, sites, make_key, data_dir):
    key = make_key()
    site = create_site(api, key)
    results = _run_together(
        api.app,
        20,
        lambda c, i: c.put(f"/v1/sites/{site['id']}", headers=auth(key),
                           json=site_payload(**{"index.html": f"put {i}", "pad.txt": "x" * 1000})),
    )
    assert {r.status_code for r in results} == {200}
    versions = sorted(r.json()["version"] for r in results)
    assert versions == list(range(2, 22))

    assert api.get(f"/v1/sites/{site['id']}", headers=auth(key)).json()["version"] == 21
    site_dir = data_dir / "sites" / site["id"]
    assert (site_dir / "current").read_text() == "v21"
    assert sorted(p.name for p in site_dir.iterdir()) == ["current", "v21"]
    winner = next(i for i, r in enumerate(results) if r.json()["version"] == 21)
    assert sites.get(f"/s/{site['slug']}/").text == f"put {winner}"


def test_15_concurrent_posts_respect_the_10_site_limit(api, make_key, data_dir):
    key = make_key()
    results = _run_together(api.app, 15, lambda c, i: c.post("/v1/sites", headers=auth(key), json=site_payload()))
    assert sum(r.status_code == 201 for r in results) == 10
    rejected = [r for r in results if r.status_code != 201]
    assert len(rejected) == 5
    assert {(r.status_code, error_code(r)) for r in rejected} == {(422, "site_limit_reached")}

    listed = api.get("/v1/sites", headers=auth(key)).json()["sites"]
    assert len(listed) == 10
    # No orphan folders from the rejected POSTs, and every site is published.
    assert {p.name for p in (data_dir / "sites").iterdir()} == {s["id"] for s in listed}
    for s in listed:
        assert (data_dir / "slugs" / s["slug"]).read_text() == s["id"]


def _revoke_in_db(data_dir, key):
    with closing(sqlite3.connect(data_dir / "agentpages.db")) as conn:
        conn.execute("UPDATE keys SET revoked_at = ? WHERE key_hash = ?", (db.utc_now(), db.hash_key(key)))
        conn.commit()


def test_key_revoked_while_its_put_body_streams(api, sites, make_key, data_dir):
    key = make_key()
    site = create_site(api, key, **{"index.html": "original"})

    def body():
        yield b'{"files":[{"path":"index.html",'
        _revoke_in_db(data_dir, key)  # auth already passed; the body is still streaming
        yield b'"content":"defaced"}]}'

    r = api.put(f"/v1/sites/{site['id']}", headers={**auth(key), "Content-Type": "application/json"}, content=body())
    assert (r.status_code, error_code(r)) == (401, "unauthorized")
    assert r.headers["www-authenticate"] == "Bearer"
    site_dir = data_dir / "sites" / site["id"]
    assert sorted(p.name for p in site_dir.iterdir()) == ["current", "v1"]
    assert sites.get(f"/s/{site['slug']}/").text == "original"


def test_key_revoked_while_its_post_body_streams(api, make_key, data_dir):
    key = make_key()

    def body():
        yield b'{"files":[{"path":"index.html",'
        _revoke_in_db(data_dir, key)
        yield b'"content":"x"}]}'

    r = api.post("/v1/sites", headers={**auth(key), "Content-Type": "application/json"}, content=body())
    assert (r.status_code, error_code(r)) == (401, "unauthorized")
    assert list((data_dir / "sites").iterdir()) == []
    assert list((data_dir / "slugs").iterdir()) == []


def test_revoked_key_cannot_delete(api, make_key, revoke_key, data_dir):
    key = make_key()
    site = create_site(api, key)
    revoke_key(key)
    r = api.delete(f"/v1/sites/{site['id']}", headers=auth(key))
    assert (r.status_code, error_code(r)) == (401, "unauthorized")
    assert (data_dir / "sites" / site["id"]).exists()

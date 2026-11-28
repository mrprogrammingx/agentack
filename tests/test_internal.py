"""The internal key endpoint for agentpages-mcp: POST /internal/v1/accounts/key.

A verified email gets its key: a new kept key, or its existing kept/standard key rotated
(sites moved, old key revoked, kind kept). Only on the separate internal app, only with
the internal secret.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import replace

import pytest
import uvicorn
from helpers import auth, create_site, error_code, run_cli
from starlette.testclient import TestClient
from test_keep import PAGE, keep, key_row
from test_trial_keys import (  # noqa: F401 (fixtures)
    clock,
    db_rows,
    fake_turnstile,
    trial_api,
    trial_key,
    trial_settings,
)

from app.api import serve as serve_module
from app.api.internal import ACCOUNT_KEY_PATH, create_internal_app

SECRET = "internal-secret-for-tests-0123456789abcdef"
EMAIL = "someone@example.org"
KEPT_KEY = re.compile(r"ap_kept_[A-Za-z0-9_-]{43}")
STANDARD_KEY = re.compile(r"ap_[A-Za-z0-9_-]{43}")


@pytest.fixture
def internal_settings(trial_settings):
    return replace(trial_settings, internal_secret=SECRET)


@pytest.fixture
def internal(internal_settings, clock, trial_api):
    # trial_api first: its startup creates the data dir and runs the migration.
    with TestClient(create_internal_app(internal_settings, clock=clock), base_url="http://api:8002") as client:
        yield client


def account_key(client, email=EMAIL, secret=SECRET, **kwargs):
    headers = {"Authorization": f"Bearer {secret}"} if secret is not None else {}
    return client.post(ACCOUNT_KEY_PATH, headers=headers, json={"email": email}, **kwargs)


def test_new_email_gets_a_new_kept_key(internal, trial_api, data_dir):
    r = account_key(internal, email="  SomeOne@Example.ORG ")
    assert r.status_code == 201, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert set(body) == {"key", "kind", "sites"}
    assert KEPT_KEY.fullmatch(body["key"]) and body["kind"] == "kept" and body["sites"] == []
    row = key_row(data_dir, body["key"])
    assert (row["kind"], row["email"], row["expires_at"], row["kept_at"]) == ("kept", EMAIL, None, None)
    assert row["email_verified_at"] == "2026-11-27T12:00:00Z"
    # The key works, with every trial restriction (it is a kept key).
    assert trial_api.get("/v1/sites", headers=auth(body["key"])).status_code == 200
    r = trial_api.post("/v1/sites", headers=auth(body["key"]), json={"files": [{"path": "a.js", "content": "x"}, {"path": "index.html", "content": PAGE}]})
    assert error_code(r) == "trial_limit"


def test_second_call_rotates_the_key_and_moves_the_sites(internal, trial_api, data_dir):
    first = account_key(internal).json()["key"]
    site = create_site(trial_api, first, **{"index.html": PAGE})
    r = account_key(internal)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "kept" and body["key"] != first and body["sites"] == [site["url"]]
    # The old key is revoked and holds no email any more; the new one owns the site.
    assert key_row(data_dir, first)["revoked_at"] is not None
    assert key_row(data_dir, first)["email"] is None
    assert trial_api.get("/v1/sites", headers=auth(first)).status_code == 401
    assert [s["id"] for s in trial_api.get("/v1/sites", headers=auth(body["key"])).json()["sites"]] == [site["id"]]
    assert len(db_rows(data_dir, "SELECT id FROM keys WHERE email = ? AND revoked_at IS NULL", EMAIL)) == 1


def test_a_kept_it_key_is_linked_to_the_account(internal, trial_api, data_dir):
    trial = trial_key(trial_api)
    site = create_site(trial_api, trial, **{"index.html": PAGE})
    kept = keep(trial_api, trial, email=EMAIL).json()["key"]
    trial_api.put(f"/v1/sites/{site['id']}", headers=auth(kept), json={"files": [{"path": "index.html", "content": PAGE}]})
    before = key_row(data_dir, kept)

    r = account_key(internal)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "kept" and body["sites"] == [site["url"]]
    new = key_row(data_dir, body["key"])
    # The keep record and the counters move with the key (the update limit can't be reset).
    assert (new["kept_at"], new["update_count"], new["publish_count"]) == (
        before["kept_at"], before["update_count"], before["publish_count"]
    )
    assert new["update_count"] == 1
    assert key_row(data_dir, kept)["revoked_at"] is not None
    assert {r["key_kind"] for r in db_rows(data_dir, "SELECT key_kind FROM sites")} == {"kept"}
    # "Keep it" still counts one keep, and the email still can't keep a second trial.
    assert run_cli("trial-stats", "--json")[1].count('"keeps": 1') == 1
    assert error_code(keep(trial_api, trial_key(trial_api, ip="203.0.113.9"), email=EMAIL, ip="203.0.113.9")) == "email_used"


def test_a_standard_key_stays_standard(internal, trial_api, data_dir):
    kept = account_key(internal).json()["key"]
    create_site(trial_api, kept, **{"index.html": PAGE})
    code, out, err = run_cli("upgrade-key", str(key_row(data_dir, kept)["id"]))
    assert code == 0, err

    body = account_key(internal).json()
    assert body["kind"] == "standard"
    assert STANDARD_KEY.fullmatch(body["key"]) and not body["key"].startswith(("ap_kept_", "ap_trial_"))
    assert key_row(data_dir, body["key"])["kind"] == "standard"
    # Rotation leaves each site's recorded kind as it was (upgrade-key doesn't change it either).
    assert {r["key_kind"] for r in db_rows(data_dir, "SELECT key_kind FROM sites")} == {"kept"}
    # Standard: scripts are allowed now.
    r = trial_api.post("/v1/sites", headers=auth(body["key"]), json={"files": [{"path": "index.html", "content": "<script src=a.js></script>"}, {"path": "a.js", "content": "1"}]})
    assert r.status_code == 201, r.text


def test_an_operator_revoked_key_is_not_replaced(internal, data_dir):
    kept = account_key(internal).json()["key"]
    assert run_cli("revoke-key", str(key_row(data_dir, kept)["id"]))[0] == 0
    r = account_key(internal)
    assert r.status_code == 403 and error_code(r) == "key_revoked"


@pytest.mark.parametrize("secret", [None, "", "wrong-secret", SECRET + "x", SECRET[:-1]])
def test_missing_or_wrong_secret_is_401(internal, data_dir, secret):
    r = account_key(internal, secret=secret)
    assert r.status_code == 401 and error_code(r) == "unauthorized"
    assert db_rows(data_dir, "SELECT id FROM keys WHERE email IS NOT NULL") == []


def test_other_schemes_are_401(internal):
    r = internal.post(ACCOUNT_KEY_PATH, headers={"Authorization": f"Basic {SECRET}"}, json={"email": EMAIL})
    assert r.status_code == 401


@pytest.mark.parametrize("email", ["", "no-at-sign", "a@b", "two@@example.org", "x" * 300 + "@example.org"])
def test_invalid_email_is_422(internal, email):
    r = account_key(internal, email=email)
    assert r.status_code == 422 and error_code(r) == "invalid_email"


def test_bad_bodies(internal):
    headers = {"Authorization": f"Bearer {SECRET}"}
    assert internal.post(ACCOUNT_KEY_PATH, headers=headers, json={"email": EMAIL, "x": 1}).status_code == 422
    assert internal.post(ACCOUNT_KEY_PATH, headers=headers, json={"email": 5}).status_code == 422
    assert internal.post(ACCOUNT_KEY_PATH, headers={**headers, "Content-Type": "application/json"}, content=b"{").status_code == 400


def test_not_mounted_on_the_public_app(trial_api, internal):
    for headers in ({}, {"Authorization": f"Bearer {SECRET}"}):
        r = trial_api.post(ACCOUNT_KEY_PATH, headers=headers, json={"email": EMAIL})
        assert r.status_code == 404, r.text


def test_internal_app_has_nothing_else(internal):
    assert internal.get("/v1/healthz").status_code == 404
    assert internal.get(ACCOUNT_KEY_PATH, headers={"Authorization": f"Bearer {SECRET}"}).status_code == 405


@pytest.mark.parametrize("secret", ["", "too-short"])
def test_internal_app_refuses_to_start_without_a_long_secret(trial_settings, secret):
    with pytest.raises(ValueError, match="AGENTPAGES_INTERNAL_SECRET"):
        create_internal_app(replace(trial_settings, internal_secret=secret))


def test_key_and_email_never_reach_the_logs(internal, caplog):
    caplog.set_level(logging.DEBUG)
    key1 = account_key(internal).json()["key"]
    key2 = account_key(internal).json()["key"]
    text = caplog.text
    assert "account key" in text
    for secret in (key1, key2, EMAIL, SECRET):
        assert secret not in text


def test_old_databases_get_the_verified_column(settings, data_dir):
    import sqlite3

    data_dir.mkdir(parents=True)
    conn = sqlite3.connect(data_dir / "agentpages.db")
    conn.executescript(
        "CREATE TABLE keys (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE,"
        " created_at TEXT NOT NULL, revoked_at TEXT);"
        "CREATE TABLE sites (id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE, key_id INTEGER NOT NULL REFERENCES keys(id),"
        " version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
        "INSERT INTO keys (name, key_hash, created_at) VALUES ('old', 'h', '2026-01-01T00:00:00Z');"
    )
    conn.commit()
    conn.close()
    assert run_cli("list-keys")[0] == 0
    row = db_rows(data_dir, "SELECT kind, email_verified_at FROM keys")[0]
    assert (row["kind"], row["email_verified_at"]) == ("standard", None)


# The launcher


def test_launcher_runs_only_the_public_app_without_a_secret(settings, monkeypatch):
    started = []

    async def fake_serve(public, internal):
        started.append((public, internal))

    monkeypatch.setattr(serve_module, "serve", fake_serve)
    serve_module.main(["--port", "8123"])
    (public, internal), = started
    assert public.config.port == 8123 and internal is None


def test_launcher_runs_the_internal_app_on_its_own_port(settings, monkeypatch):
    monkeypatch.setenv("AGENTPAGES_INTERNAL_SECRET", SECRET)
    monkeypatch.setenv("AGENTPAGES_INTERNAL_PORT", "8124")
    from app import config

    config.get_settings.cache_clear()
    started = []

    async def fake_serve(public, internal):
        started.append((public, internal))

    monkeypatch.setattr(serve_module, "serve", fake_serve)
    serve_module.main(["--host", "0.0.0.0", "--port", "8123"])
    (public, internal), = started
    assert (public.config.host, public.config.port) == ("0.0.0.0", 8123)
    assert internal.config.port == 8124
    # Only the public app has the public routes; only the internal app has the key route.
    paths = {getattr(r, "path", "") for r in internal.config.app.routes}
    assert ACCOUNT_KEY_PATH in paths and "/v1/sites" not in paths
    assert ACCOUNT_KEY_PATH not in {getattr(r, "path", "") for r in public.config.app.routes}


def test_launcher_refuses_a_short_secret(settings, monkeypatch):
    monkeypatch.setenv("AGENTPAGES_INTERNAL_SECRET", "short")
    from app import config

    config.get_settings.cache_clear()
    with pytest.raises(ValueError):
        serve_module.main([])


def test_internal_server_stops_with_the_public_one():
    class FakeServer:
        def __init__(self) -> None:
            self.should_exit = False
            self.done = False

        async def serve(self) -> None:
            while not self.should_exit:
                await asyncio.sleep(0.01)
            self.done = True

    public, internal = FakeServer(), FakeServer()

    async def run():
        task = asyncio.create_task(serve_module.serve(public, internal))
        await asyncio.sleep(0.05)
        public.should_exit = True
        await asyncio.wait_for(task, 2)

    asyncio.run(run())
    assert public.done and internal.done


def test_public_server_stops_when_the_internal_one_fails():
    class Public:
        should_exit = False

        async def serve(self) -> None:
            while not self.should_exit:
                await asyncio.sleep(0.01)

    class Broken:
        should_exit = False

        async def serve(self) -> None:
            raise OSError("address in use")

    public = Public()

    async def run():
        await asyncio.wait_for(serve_module.serve(public, Broken()), 2)

    asyncio.run(run())
    assert public.should_exit


def test_inner_server_leaves_signals_alone():
    server = serve_module._InnerServer(uvicorn.Config(lambda *a: None))
    with server.capture_signals():
        pass

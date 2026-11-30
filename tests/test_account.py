"""GET /v1/account: a key's kind, limits and usage, and how to get past the limits. And the
limit errors say how much is used and whom to ask."""

from __future__ import annotations

from dataclasses import replace

import pytest
from helpers import auth, create_site, error_code, site_payload
from starlette.testclient import TestClient
from test_keep import keep
from test_trial_keys import (  # noqa: F401 (fixtures)
    clock,
    fake_turnstile,
    trial_api,
    trial_key,
    trial_settings,
)

from app.api.main import create_app as create_api

PAGE = "<!doctype html><html><head><title>t</title></head><body><h1>Hi</h1></body></html>"
CONTACT = "help@example.org"


@pytest.fixture
def contact_api(trial_settings, clock, fake_turnstile):
    settings = replace(trial_settings, contact_email=CONTACT)
    app = create_api(settings, clock=clock, turnstile=fake_turnstile)
    with TestClient(app, base_url="http://localhost:8000", raise_server_exceptions=False) as client:
        yield client


def test_standard_key(api, make_key):
    key = make_key()
    create_site(api, key)
    r = api.get("/v1/account", headers=auth(key))
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "standard"
    assert body["expires_at"] is None and body["expires_in"] is None
    assert body["sites"] == {"used": 1, "limit": 10}
    assert body["updates"] == {"used": 0, "limit": None}
    assert body["uploads"] == {"max_files": 100, "max_file_bytes": 1024 * 1024}
    assert body["next_step"] is None and body["contact"] is None


def test_trial_key_counts_down_by_the_server_clock(trial_api, clock):
    key = trial_key(trial_api)
    assert trial_api.get("/v1/account", headers=auth(key)).json()["expires_in"] == 3600
    clock.advance(minutes=59, seconds=30)
    assert trial_api.get("/v1/account", headers=auth(key)).json()["expires_in"] == 30


def test_trial_key_counts_sites_and_updates_and_says_how_to_keep(trial_api):
    key = trial_key(trial_api)
    site = create_site(trial_api, key, **{"index.html": PAGE})
    assert trial_api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload(**{"index.html": PAGE})).status_code == 200
    body = trial_api.get("/v1/account", headers=auth(key)).json()
    assert body["kind"] == "trial"
    assert body["expires_at"] is not None
    assert body["sites"] == {"used": 1, "limit": 3}
    assert body["updates"] == {"used": 1, "limit": 10}
    assert body["uploads"]["max_files"] == 20 and "html" in body["uploads"]["file_types"]
    assert body["uploads"]["rules"] == "http://localhost:8001/#trial-rules"
    assert body["expires_at"] in body["next_step"] and "Keep it" in body["next_step"]


def test_kept_key_says_whom_to_ask(contact_api):
    trial = trial_key(contact_api)
    kept = keep(contact_api, trial).json()["key"]
    body = contact_api.get("/v1/account", headers=auth(kept)).json()
    assert (body["kind"], body["expires_at"], body["contact"]) == ("kept", None, CONTACT)
    assert body["next_step"] == f"This key has the free-trial limits. To have them lifted, email {CONTACT}."


def test_kept_key_without_a_contact_points_at_the_operator(trial_api):
    kept = keep(trial_api, trial_key(trial_api)).json()["key"]
    body = trial_api.get("/v1/account", headers=auth(kept)).json()
    assert body["contact"] is None
    assert body["next_step"].endswith("ask the operator of this server.")


def test_the_reply_holds_no_key_name_or_email(contact_api):
    trial = trial_key(contact_api)
    kept = keep(contact_api, trial, email="private@example.org").json()["key"]
    text = contact_api.get("/v1/account", headers=auth(kept)).text
    assert "private@example.org" not in text and kept not in text and trial not in text


def test_site_limit_error_says_how_many_and_whom_to_ask(contact_api):
    kept = keep(contact_api, trial_key(contact_api)).json()["key"]
    for _ in range(3):
        create_site(contact_api, kept, **{"index.html": PAGE})
    r = contact_api.post("/v1/sites", headers=auth(kept), json=site_payload(**{"index.html": PAGE}))
    assert (r.status_code, error_code(r)) == (422, "trial_limit")
    message = r.json()["error"]["message"]
    assert "at most 3 sites and has 3" in message
    assert f"to ask, email {CONTACT}." in message
    assert message.endswith("send the request again instead of repeating this error.")


def test_standard_site_limit_names_the_contact(settings, make_key):
    app = create_api(replace(settings, contact_email=CONTACT))
    with TestClient(app, base_url="http://localhost:8000", raise_server_exceptions=False) as client:
        key = make_key()
        for _ in range(10):
            create_site(client, key)
        r = client.post("/v1/sites", headers=auth(key), json=site_payload())
    assert (r.status_code, error_code(r)) == (422, "site_limit_reached")
    assert r.json()["error"]["message"] == (
        f"this key already owns 10 sites; delete one to publish another; to have the limit raised, email {CONTACT}"
    )

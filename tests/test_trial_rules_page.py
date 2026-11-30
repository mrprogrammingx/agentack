"""The free trial's rules on the pages: every number and list comes from the settings and
constants the API enforces, on both the sites home page and the API page; trial upload
errors link to them.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from helpers import asgi_get, auth, create_site, site_payload
from starlette.testclient import TestClient
from test_trial_keys import (  # noqa: F401 (fixtures)
    SALT,
    clock,
    fake_turnstile,
    trial_api,
    trial_key,
    trial_settings,
)

from app import trial_rules
from app.api.main import create_app as create_api
from app.sites.main import create_app as create_sites


def pages(settings, clock, turnstile) -> tuple[str, str]:
    """(sites home, API docs) for these settings."""
    sites = asgi_get(create_sites(settings, clock=clock), "/").body.decode()
    with TestClient(create_api(settings, clock=clock, turnstile=turnstile)) as api:
        return sites, api.get("/agents/docs").text


def rules_of(page: str) -> str:
    start = page.index('id="trial-rules"')
    return page[start : page.index("</div>", start)]


def test_default_rules_on_both_pages(trial_settings, clock, fake_turnstile):
    for page in pages(trial_settings, clock, fake_turnstile):
        rules = rules_of(page)
        assert "The free trial includes:" in rules
        assert "Up to 3 sites, 20 files and 2 MB per site (512 KB per file)" in rules
        for ext in ("html", "css", "png", "jpg", "jpeg", "webp", "ico", "txt", "json"):
            assert f"<code>.{ext}</code>" in rules
        assert "your site is removed after 1 hour" in rules
        assert "Not allowed on trial sites:</strong> JavaScript, forms, password fields, redirects, iframes and SVG files." in rules
        assert "3 free keys per day." in rules


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"trial_max_sites": 5}, "Up to 5 sites,"),
        ({"trial_max_sites": 1}, "Up to 1 site,"),
        ({"trial_max_files": 7}, " 7 files and "),
        ({"trial_max_site_bytes": 3 * 1024 * 1024}, "and 3 MB per site"),
        ({"trial_max_file_bytes": 256 * 1024}, "(256 KB per file)"),
        ({"trial_key_ttl_minutes": 90}, "removed after 90 minutes"),
        ({"trial_key_ttl_minutes": 120}, "removed after 2 hours"),
        ({"trial_keys_per_ip_per_day": 7}, "7 free keys per day."),
        ({"trial_keys_per_ip_per_day": 1}, "1 free key per day."),
    ],
)
def test_each_setting_changes_both_pages(trial_settings, clock, fake_turnstile, change, expected):
    for page in pages(replace(trial_settings, **change), clock, fake_turnstile):
        assert expected in rules_of(page)


def test_extensions_come_from_the_enforced_list(trial_settings, clock, fake_turnstile, monkeypatch):
    monkeypatch.setattr(trial_rules, "TRIAL_EXTENSIONS", frozenset({"html", "gif"}))
    for page in pages(trial_settings, clock, fake_turnstile):
        rules = rules_of(page)
        assert "<code>.gif</code>" in rules and "<code>.png</code>" not in rules


def test_the_upload_rule_uses_the_same_list(trial_api, monkeypatch):
    monkeypatch.setattr(trial_rules, "TRIAL_EXTENSIONS", frozenset({"html"}))
    from app.api import service

    monkeypatch.setattr(service, "TRIAL_EXTENSIONS", trial_rules.TRIAL_EXTENSIONS)
    r = trial_api.post("/v1/sites", headers=auth(trial_key(trial_api)), json=site_payload(**{"index.html": "x", "a.css": "x"}))
    assert r.status_code == 422


def test_no_rules_when_trial_keys_are_off(settings, clock):
    sites = asgi_get(create_sites(settings, clock=clock), "/").body.decode()
    with TestClient(create_api(settings)) as api:
        api_page = api.get("/agents/docs").text
    for page in (sites, api_page):
        assert 'id="trial-rules"' not in page and "The free trial includes" not in page
    assert "Limits for free trial keys" not in api_page


def test_api_page_headings(trial_settings, clock, fake_turnstile):
    _, api_page = pages(trial_settings, clock, fake_turnstile)
    assert api_page.index("Limits for full keys") < api_page.index("Limits for free trial keys")
    assert 'href="http://localhost:8001/#keep">Keep your site</a>' in api_page


def test_keep_flag(trial_settings, clock, fake_turnstile):
    on_sites, _ = pages(trial_settings, clock, fake_turnstile)
    assert '<a href="#keep">Keep your site</a>' in rules_of(on_sites) and 'id="keep"' in on_sites
    off = replace(trial_settings, keep_enabled=False)
    off_sites, off_api = pages(off, clock, fake_turnstile)
    for page in (off_sites, off_api):
        assert "stays online. (coming soon)" in rules_of(page)
    assert 'id="keep"' not in off_sites  # no keep card
    with TestClient(create_api(off, clock=clock, turnstile=fake_turnstile)) as api:
        assert 'id="keep-sites"' not in api.get("/dashboard").text
        key = trial_key(api)
        site = create_site(api, key, **{"index.html": "<body><p>x</p></body>"})
        r = api.post("/v1/trial-keys/keep", headers={**auth(key), "CF-Connecting-IP": "203.0.113.7"},
                     json={"email": "a@example.org", "turnstile_token": "good"})
        assert (r.status_code, r.json()["error"]["code"]) == (503, "keep_disabled")
    page = asgi_get(create_sites(off, clock=clock), f"/s/{site['slug']}/").body.decode()
    assert "Keep this site" not in page and "Demo site" in page


@pytest.mark.parametrize(
    ("contact", "abuse", "expected"),
    [("full@example.org", "abuse@example.org", "full@example.org"), ("", "abuse@example.org", "abuse@example.org"), ("", "", None)],
)
def test_full_key_contact_line(trial_settings, clock, fake_turnstile, contact, abuse, expected):
    for page in pages(replace(trial_settings, contact_email=contact, abuse_email=abuse), clock, fake_turnstile):
        rules = rules_of(page)
        if expected:
            assert f'Need JavaScript or forms? <a href="mailto:{expected}">Ask for a full key</a>.' in rules
        else:
            assert "Ask for a full key" not in rules


# Trial upload errors link to the rules

DOCS = "http://localhost:8001/#trial-rules"
REJECTIONS = {
    "file_too_large": {"index.html": "x" * (512 * 1024 + 1)},
    "site_too_large": {"index.html": "x", **{f"f{i}.txt": "x" * (500 * 1024) for i in range(5)}},
    "too_many_files": {"index.html": "x", **{f"f{i}.txt": "x" for i in range(20)}},
    "file_type": {"index.html": "x", "a.svg": "<svg/>"},
    "script": {"index.html": "<script>1</script>"},
    "form": {"index.html": "<form></form>"},
    "credentials": {"index.html": "<input type=password>"},
    "redirect": {"index.html": '<meta http-equiv="refresh" content="0">'},
    "embed": {"index.html": "<iframe></iframe>"},
    "encoding": {"index.html": b"<p>caf\xe9</p>"},
}


@pytest.mark.parametrize("reason", sorted(REJECTIONS))
def test_every_trial_rejection_links_to_the_rules(trial_api, reason):
    r = trial_api.post("/v1/sites", headers=auth(trial_key(trial_api)), json=site_payload(**REJECTIONS[reason]))
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["docs"] == DOCS
    assert set(error) == {"code", "message", "docs"}
    assert "docs" not in error["message"] and "#trial-rules" not in error["message"]  # text unchanged


def test_site_and_update_limits_link_too(trial_api):
    key = trial_key(trial_api)
    sites = [create_site(trial_api, key) for _ in range(3)]
    assert trial_api.post("/v1/sites", headers=auth(key), json=site_payload()).json()["error"]["docs"] == DOCS
    for _ in range(10):
        trial_api.put(f"/v1/sites/{sites[0]['id']}", headers=auth(key), json=site_payload())
    r = trial_api.put(f"/v1/sites/{sites[0]['id']}", headers=auth(key), json=site_payload())
    assert r.json()["error"]["docs"] == DOCS


def test_standard_key_errors_have_no_docs_link(trial_api, make_key):
    key = make_key()
    for _ in range(10):
        create_site(trial_api, key)
    r = trial_api.post("/v1/sites", headers=auth(key), json=site_payload())
    assert r.status_code == 422 and "docs" not in r.json()["error"]
    bad = trial_api.post("/v1/sites", headers=auth(key), json={"files": []})
    assert "docs" not in bad.json()["error"]
    assert "docs" not in trial_api.get("/v1/sites", headers=auth("ap_" + "Q" * 43)).json()["error"]


def test_keep_card_uses_the_ttl_too(trial_settings, clock, fake_turnstile):
    sites, _ = pages(replace(trial_settings, trial_key_ttl_minutes=5), clock, fake_turnstile)
    assert "disappear after 5 minutes" in sites and "after an hour" not in sites

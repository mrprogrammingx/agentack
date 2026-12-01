"""Trial sites: the "Demo site" banner and noindex. Standard sites are byte-for-byte as
before. The sites server learns a site is a trial site from slugs/trial/{slug}.
"""

from __future__ import annotations

import base64
from contextlib import closing

import pytest
from helpers import SITE_MODES, asgi_get, auth, create_site, parse_page, site_payload
from test_trial_keys import (  # noqa: F401 (fixtures)
    clock,
    db_rows,
    fake_turnstile,
    trial_api,
    trial_key,
    trial_settings,
)

from app.api.purge import purge_expired
from app.sites import banner
from app.sites.main import create_app as create_sites
from app.sites.main import error_pages
from app.storage import db

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg==")
PAGE = "<!doctype html><html><head><title>t</title></head><body><h1>Hi</h1></body></html>"
FILES = {"index.html": PAGE, "bare.html": "<p>no body tag</p>", "style.css": "h1{color:red}", "data.json": "{}", "dot.png": PNG}

# Every test here runs with sites under /s/ and on their own subdomains.
pytestmark = SITE_MODES


@pytest.fixture
def sites_app(trial_settings, clock):
    return create_sites(trial_settings, clock=clock)


@pytest.fixture
def trial_site(trial_api):
    return create_site(trial_api, trial_key(trial_api), **FILES)


@pytest.fixture
def standard_site(trial_api, make_key):
    return create_site(trial_api, make_key(), **FILES)


def get(app, site, path="", **kwargs):
    return asgi_get(app, f"{site['url']}{path}", **kwargs)


def test_trial_html_gets_meta_robots_and_the_banner_right_after_body(sites_app, trial_site):
    r = get(sites_app, trial_site)
    assert r.status == 200
    body = r.body.decode()
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    assert r.headers["cache-control"] == "no-store"
    assert "etag" not in r.headers and "last-modified" not in r.headers
    assert int(r.headers["content-length"]) == len(r.body)
    assert body.startswith("<!doctype html><html><head><meta name=\"robots\" content=\"noindex, nofollow\"><title>")
    after_body = body.split("<body>", 1)[1]
    assert after_body.startswith('<agentack-demo id="agentack-demo" data-expires="2026-11-27T13:00:00Z"')
    assert "Demo site" in body and "made with AgenTack" in body and "expires at 13:00 UTC" in body
    # Visitors of a trial site are people: the bar sends them to the people's pages.
    assert 'href="http://localhost:8000/" target="_top">Make your own →' in body
    assert 'href="http://localhost:8000/dashboard#keep-help" target="_top">Keep this site →' in body
    assert "/#try" not in body and "/#keep" not in body
    assert after_body.endswith("<h1>Hi</h1></body></html>")
    # Still sandboxed like every site page.
    assert r.headers["content-security-policy"].startswith("sandbox")


def test_page_without_a_body_tag_gets_the_banner_first(sites_app, trial_site):
    body = get(sites_app, trial_site, "bare.html").body.decode()
    assert body.startswith('<meta name="robots" content="noindex, nofollow"><agentack-demo ')
    assert body.endswith("<p>no body tag</p>")


@pytest.mark.parametrize("path", ["style.css", "data.json", "dot.png"])
def test_other_files_are_unchanged_but_noindexed(sites_app, trial_site, path, data_dir):
    r = get(sites_app, trial_site, path)
    assert r.status == 200
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    assert r.body == (FILES[path] if isinstance(FILES[path], bytes) else FILES[path].encode())
    assert int(r.headers["content-length"]) == len(r.body)
    # Unchanged bytes keep their ETag and 304s.
    again = get(sites_app, trial_site, path, headers={"If-None-Match": r.headers["etag"]})
    assert again.status == 304
    assert again.headers["x-robots-tag"] == "noindex, nofollow"


@pytest.mark.parametrize("path", ["", "style.css", "dot.png"])
def test_head_has_the_get_headers(sites_app, trial_site, path):
    got, head = get(sites_app, trial_site, path), get(sites_app, trial_site, path, method="HEAD")
    assert head.body == b""
    assert head.headers == got.headers


def test_trial_html_ignores_range_and_conditionals(sites_app, trial_site):
    full = get(sites_app, trial_site)
    ranged = get(sites_app, trial_site, headers={"Range": "bytes=0-9", "If-None-Match": "*", "If-Modified-Since": "Sat, 01 Jan 2100 00:00:00 GMT"})
    assert ranged.status == 200
    assert ranged.body == full.body
    assert "content-range" not in ranged.headers


def test_standard_sites_are_byte_for_byte_unchanged(sites_app, standard_site, data_dir):
    for path, content in FILES.items():
        r = get(sites_app, standard_site, "" if path == "index.html" else path)
        expected = content if isinstance(content, bytes) else content.encode()
        assert r.body == expected, path
        assert r.headers["x-robots-tag"] == "noindex"  # a header only; the bytes are unchanged
        assert b"agentack-demo" not in r.body
        assert r.headers["cache-control"] == "no-cache"
        assert "etag" in r.headers
    assert not (data_dir / "slugs" / "trial").exists()


def test_marker_follows_the_site_through_update_and_delete(trial_api, data_dir):
    key = trial_key(trial_api)
    site = create_site(trial_api, key)
    marker = data_dir / "slugs" / "trial" / site["slug"]
    assert marker.read_text() == "2026-11-27T13:00:00Z"
    marker.unlink()  # lost; the next update writes it again
    assert trial_api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload()).status_code == 200
    assert marker.read_text() == "2026-11-27T13:00:00Z"
    assert trial_api.delete(f"/v1/sites/{site['id']}", headers=auth(key)).status_code == 204
    assert not marker.exists()


def test_after_the_purge_the_marker_is_gone_and_the_expired_page_shows(
    trial_api, sites_app, trial_site, clock, data_dir, trial_settings
):
    clock.advance(hours=1)
    purge_expired(trial_api.app.state.service)
    assert not (data_dir / "slugs" / "trial" / trial_site["slug"]).exists()
    r = get(sites_app, trial_site)
    assert (r.status, r.body) == (410, error_pages(trial_settings).expired)


def test_keep_it_only_has_to_drop_the_marker(trial_api, sites_app, trial_site, data_dir):
    (data_dir / "slugs" / "trial" / trial_site["slug"]).unlink()
    r = get(sites_app, trial_site)
    assert r.body == PAGE.encode() and r.headers["x-robots-tag"] == "noindex"  # standard-site default


def test_restart_rewrites_a_lost_marker(trial_api, trial_site, data_dir, trial_settings):
    from starlette.testclient import TestClient

    from app.api.main import create_app as create_api

    marker = data_dir / "slugs" / "trial" / trial_site["slug"]
    marker.unlink()
    with TestClient(create_api(trial_settings)):
        pass
    assert marker.read_text() == "2026-11-27T13:00:00Z"


def test_a_tampered_marker_is_ignored(sites_app, standard_site, data_dir):
    trial_dir = data_dir / "slugs" / "trial"
    trial_dir.mkdir()
    (trial_dir / standard_site["slug"]).write_text("<script>alert(1)</script>")
    r = get(sites_app, standard_site)
    assert r.body == PAGE.encode()


# The banner itself: hard to hide, no external files, works without script.


def test_banner_is_self_contained_and_pinned():
    html = banner.banner_html("2026-11-27T13:00:00Z").decode()
    parts = parse_page(html)
    host = next(attrs for tag, attrs in parts.tags if tag == "agentack-demo")
    style = host["style"]
    for rule in ("display:block!important", "position:fixed!important", "z-index:2147483647!important",
                 "visibility:visible!important", "opacity:1!important", "top:0!important"):
        assert rule in style, rule
    # Declarative Shadow DOM: built by the parser, no script needed.
    assert '<template shadowrootmode="open">' in html
    # Spacer keeps the page's content clear of the fixed bar.
    assert f"height:{banner.BANNER_HEIGHT_PX}px!important" in html.split('aria-hidden="true"', 1)[1]
    # Nothing loads from anywhere.
    for marker in ("src=", "url(", "@import", "http://", "https://"):
        assert marker not in html, marker
    # The static text is there before any script runs.
    assert "expires at 13:00 UTC" in html


def test_purge_tests_still_see_no_trial_dir_as_orphan(trial_api, trial_site, trial_settings, caplog):
    import logging

    from starlette.testclient import TestClient

    from app.api.main import create_app as create_api

    caplog.set_level(logging.WARNING, logger="agentack")
    with TestClient(create_api(trial_settings)):
        pass
    assert "orphan" not in caplog.text


def test_db_all_sites_reports_kind_for_recovery(trial_api, trial_site, data_dir):
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        [row] = db.all_sites(conn)
    assert (row["kind"], row["expires_at"]) == ("trial", "2026-11-27T13:00:00Z")

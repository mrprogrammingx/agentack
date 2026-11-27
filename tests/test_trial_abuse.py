"""Abuse protection for trial sites: the locked-down CSP, banner placement by a real HTML
tokenizer, expiry by time, upload rules for trial keys, and the operator tools. Standard
keys and their sites are never affected.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from helpers import asgi_get, auth, create_site, error_code, run_cli, site_payload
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
from app.sites.main import SECURITY_HEADERS, TRIAL_CSP
from app.sites.main import create_app as create_sites
from app.storage import htmlscan
from app.ui.pages import SITES_404, SITES_EXPIRED

PAGE = "<!doctype html><html><head><title>t</title></head><body><h1>Hi</h1></body></html>"


@pytest.fixture
def sites_app(trial_settings, clock):
    return create_sites(replace(trial_settings, abuse_email="abuse@example.org"), clock=clock)


def publish(api, key, **files):
    return api.post("/v1/sites", headers=auth(key), json=site_payload(**files))


def directives(csp: str) -> dict[str, str]:
    return dict((part.strip() + " ").split(" ", 1) for part in csp.split(";"))


# 1. The CSP


def test_trial_csp_blocks_everything_but_the_banner_script():
    d = {k: v.strip() for k, v in directives(TRIAL_CSP).items()}
    assert d["sandbox"] == "allow-scripts allow-popups"  # no allow-forms
    assert d["script-src"] == f"'{banner.SCRIPT_HASH}'"
    for name in ("form-action", "connect-src", "object-src", "base-uri", "frame-src", "worker-src", "manifest-src",
                 "frame-ancestors", "default-src", "child-src"):
        assert d[name] == "'none'", name
    assert "'unsafe-inline'" in d["style-src"] and "https:" in d["img-src"] and "https:" in d["font-src"]


def test_script_hash_matches_the_script_in_the_page(trial_api, sites_app):
    site = create_site(trial_api, trial_key(trial_api), **{"index.html": PAGE})
    body = asgi_get(sites_app, f"/s/{site['slug']}/").body.decode()
    [script] = re.findall(r"<script>(.*?)</script>", body, flags=re.S)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"'sha256-{digest}'" in TRIAL_CSP


@pytest.mark.parametrize("path", ["", "style.css", "dot.png"])
def test_csp_on_every_trial_response_including_304(trial_api, sites_app, path):
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg==")
    site = create_site(trial_api, trial_key(trial_api), **{"index.html": PAGE, "style.css": "h1{}", "dot.png": png})
    r = asgi_get(sites_app, f"/s/{site['slug']}/{path}")
    assert r.headers["content-security-policy"] == TRIAL_CSP
    if path:
        again = asgi_get(sites_app, f"/s/{site['slug']}/{path}", headers={"If-None-Match": r.headers["etag"]})
        assert again.status == 304
        assert again.headers["content-security-policy"] == TRIAL_CSP
        assert again.headers["x-robots-tag"] == "noindex, nofollow"
    head = asgi_get(sites_app, f"/s/{site['slug']}/{path}", method="HEAD")
    assert head.headers == r.headers


def test_standard_sites_keep_the_plain_sandbox(trial_api, sites_app, make_key):
    site = create_site(trial_api, make_key(), **{"index.html": "<form><input type=password></form><script>1</script>"})
    r = asgi_get(sites_app, f"/s/{site['slug']}/")
    assert r.headers["content-security-policy"] == SECURITY_HEADERS["Content-Security-Policy"]
    assert b"agentpages-demo" not in r.body


# 2. Banner placement


@pytest.mark.parametrize(
    ("page", "expected_prefix"),
    [
        # Attack (b): "<body>" inside a head script string.
        ('<!DOCTYPE html><html><head><script>var s="<body>";</script></head><body class="x"><p>x</p>',
         '<!DOCTYPE html><html><head><meta name="robots"'),
        ("<!-- <body> --><template><body></template><body><p>x", "<!-- <body> --><template><body></template><body><meta"),
        ("<!doctype html><html><head><title>t</title></head><p>no body", '<!doctype html><html><head><meta name="robots"'),
        ("<!DOCTYPE html>\n<p>no head, no body", '<!DOCTYPE html><meta name="robots" content="noindex, nofollow"><agentpages-demo'),
        ("<p>nothing at all", '<meta name="robots" content="noindex, nofollow"><agentpages-demo'),
    ],
)
def test_banner_is_placed_by_the_tokenizer(page, expected_prefix):
    out = banner.inject(page.encode(), "2026-11-27T13:00:00Z").decode()
    assert out.startswith(expected_prefix)
    assert out.count("<agentpages-demo ") == 1
    banner_at = out.index("<agentpages-demo ")
    # Never inside a script, never before the doctype.
    assert out.rfind("<script>", 0, banner_at) <= out.rfind("</script>", 0, banner_at)
    if "<body" in page and "<template><body>" not in page:
        assert re.search(r'<body[^>]*>(<meta[^>]*>)?$', out[:banner_at])


def test_banner_goes_after_head_when_there_is_no_body():
    out = banner.inject(b"<!doctype html><html><head><title>t</title></head><p>x</p>", "2026-11-27T13:00:00Z").decode()
    assert out.index("</head>") < out.index("<agentpages-demo")


def test_report_link_when_an_abuse_address_is_set(trial_api, sites_app, trial_settings, clock):
    site = create_site(trial_api, trial_key(trial_api), **{"index.html": PAGE})
    body = asgi_get(sites_app, f"/s/{site['slug']}/").body.decode()
    assert "Report abuse" in body
    assert f"mailto:abuse@example.org?subject=Abuse%20report%3A%20http%3A//localhost%3A8001/s/{site['slug']}/" in body
    plain = create_sites(trial_settings, clock=clock)
    assert "Report abuse" not in asgi_get(plain, f"/s/{site['slug']}/").body.decode()


# 3. Expired by time


def test_expired_page_is_served_before_the_purger_runs(trial_api, sites_app, clock, data_dir):
    site = create_site(trial_api, trial_key(trial_api), **{"index.html": PAGE, "style.css": "h1{}"})
    clock.advance(minutes=59, seconds=59)
    assert asgi_get(sites_app, f"/s/{site['slug']}/").status == 200
    clock.advance(seconds=1)
    for path in ("", "style.css"):
        r = asgi_get(sites_app, f"/s/{site['slug']}/{path}")
        assert (r.status, r.body) == (404, SITES_EXPIRED)
    assert (data_dir / "sites" / site["id"]).exists()  # the purger still deletes the files
    purge_expired(trial_api.app.state.service)
    assert not (data_dir / "sites" / site["id"]).exists()


# 4. Upload rules for trial keys


@pytest.mark.parametrize(
    ("files", "reason", "words"),
    [
        ({"index.html": "<form action=x></form>"}, "form", "<form>"),
        ({"index.html": "<input type=Password>"}, "credentials", "passwords"),
        ({"index.html": '<input autocomplete="cc-number">'}, "credentials", "card numbers"),
        ({"index.html": '<input autocomplete="one-time-code">'}, "credentials", "one-time codes"),
        ({"index.html": '<meta http-equiv="refresh" content="0; url=https://evil.example/">'}, "redirect", "redirect"),
        ({"index.html": "<meta http-equiv=refresh content='0;URL=//evil.example'>"}, "redirect", "redirect"),
        ({"index.html": "<iframe src=x></iframe>"}, "embed", "<iframe>"),
        ({"index.html": "<object></object>"}, "embed", "<object>"),
        ({"index.html": "<embed src=x>"}, "embed", "<embed>"),
        ({"index.html": "<script>alert(1)</script>"}, "script", "JavaScript"),
        ({"index.html": "<p>x</p>", "a.svg": "<svg/>"}, "file_type", "'a.svg'"),
        ({"index.html": "<p>x</p>", "a.js": "1"}, "file_type", "'a.js'"),
        ({"index.html": "x" * (512 * 1024 + 1)}, "file_too_large", "512 KB per file"),
        ({"index.html": "<p>x</p>", **{f"f{i}.txt": "x" for i in range(20)}}, "too_many_files", "at most 20 files"),
        ({"index.html": "<p>x</p>", **{f"f{i}.txt": "x" * (500 * 1024) for i in range(5)}}, "site_too_large", "2 MB in all"),
    ],
)
def test_trial_upload_rules(trial_api, files, reason, words):
    r = publish(trial_api, trial_key(trial_api), **files)
    assert (r.status_code, error_code(r)) == (422, "trial_limit"), r.text
    message = r.json()["error"]["message"]
    assert words in message
    assert message.endswith("Permanent keys don't have this limit.")
    stats = json.loads(run_cli("trial-stats", "--json")[1])
    assert stats[f"rejected_{reason}"] == 1 and stats["rejected_total"] == 1


@pytest.mark.parametrize(
    "html",
    [
        '<meta http-equiv="refresh" content="3; url=/next.html">',
        '<meta http-equiv="refresh" content="10">',
        "<!-- <form><script> --><p>comment</p>",
        "<style>/* <form> <script> */ p{}</style>",
        '<p title="<script>">attribute</p>',
        "<input type=text name=q autocomplete=off>",
    ],
)
def test_allowed_html_passes(trial_api, html):
    assert publish(trial_api, trial_key(trial_api), **{"index.html": html}).status_code == 201


def test_a_normal_static_site_passes(trial_api):
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg==")
    files = {"index.html": PAGE, "about/index.html": PAGE, "style.css": "body{}", "logo.png": png, "photo.jpg": b"\xff\xd8",
             "favicon.ico": b"\x00", "robots.txt": "x", "data.json": "{}", "pic.webp": b"RIFF"}
    assert publish(trial_api, trial_key(trial_api), **files).status_code == 201


def test_site_and_update_limits(trial_api, make_key):
    key = trial_key(trial_api)
    sites = [create_site(trial_api, key) for _ in range(3)]
    r = publish(trial_api, key)
    assert (r.status_code, error_code(r)) == (422, "trial_limit")
    assert "at most 3 sites" in r.json()["error"]["message"]
    for _ in range(10):
        assert trial_api.put(f"/v1/sites/{sites[0]['id']}", headers=auth(key), json=site_payload()).status_code == 200
    r = trial_api.put(f"/v1/sites/{sites[1]['id']}", headers=auth(key), json=site_payload())
    assert (r.status_code, error_code(r)) == (422, "trial_limit")
    assert "at most 10 times" in r.json()["error"]["message"]


def test_updates_are_checked_too(trial_api):
    key = trial_key(trial_api)
    site = create_site(trial_api, key)
    r = trial_api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload(**{"index.html": "<form></form>"}))
    assert (r.status_code, error_code(r)) == (422, "trial_limit")


def test_limits_come_from_settings(settings, clock, fake_turnstile):
    from starlette.testclient import TestClient

    from app.api.main import create_app as create_api
    from test_trial_keys import SALT

    tight = replace(settings, turnstile_secret_key="s", ip_hash_salt=SALT, trial_max_files=2, trial_max_sites=1)
    with TestClient(create_api(tight, clock=clock, turnstile=fake_turnstile)) as client:
        key = trial_key(client)
        r = publish(client, key, **{"index.html": "x", "a.txt": "x", "b.txt": "x"})
        assert "at most 2 files" in r.json()["error"]["message"]
        create_site(client, key)
        assert "at most 1 sites" in publish(client, key).json()["error"]["message"]


def test_standard_keys_are_never_limited(trial_api, make_key):
    key = make_key()
    files = {"index.html": "<form><input type=password></form><script>1</script><iframe></iframe>", "a.svg": "<svg/>",
             "a.js": "1", **{f"f{i}.txt": "x" for i in range(25)}}
    for _ in range(5):
        create_site(trial_api, key, **files)
    assert json.loads(run_cli("trial-stats", "--json")[1])["rejected_total"] == 0


@pytest.mark.parametrize(
    ("html", "reasons"),
    [
        ("<FORM></FORM><INPUT TYPE=PASSWORD><IFRAME></IFRAME><SCRIPT></SCRIPT>", {"form", "credentials", "embed", "script"}),
        ("<template><form></form></template>", {"form"}),
        ("<p>fine</p>", set()),
    ],
)
def test_tokenizer_rules(html, reasons):
    assert {r for r, _ in htmlscan.scan(html.encode()).violations} == reasons


# 5. Operator tools


def test_trial_disable_takes_trial_sites_down_at_once(trial_api, sites_app, make_key, data_dir):
    trial_site = create_site(trial_api, trial_key(trial_api), **{"index.html": PAGE})
    standard = make_key()
    standard_site = create_site(trial_api, standard)
    assert run_cli("trial-disable")[0] == 2  # needs --yes
    assert asgi_get(sites_app, f"/s/{trial_site['slug']}/").status == 200

    code, out, _ = run_cli("trial-disable", "--yes")
    assert code == 0 and out.startswith("Revoked 1 trial keys; 1 sites now show as expired.")
    # The sites server's clock is the fake one (12:00); the marker now says 12:00 too.
    assert asgi_get(sites_app, f"/s/{trial_site['slug']}/").body == SITES_EXPIRED
    assert asgi_get(sites_app, f"/s/{standard_site['slug']}/").status == 200
    assert trial_api.get("/v1/sites", headers=auth(standard)).status_code == 200


def test_site_info_and_delete_site(trial_api, sites_app):
    key = trial_key(trial_api)
    site = create_site(trial_api, key, **{"index.html": PAGE})
    code, out, _ = run_cli("site-info", site["slug"])
    assert code == 0 and "Owned by key 1 (trial), kind trial" in out
    assert run_cli("delete-site", site["slug"])[0] == 2  # needs --yes
    code, out, _ = run_cli("delete-site", site["slug"], "--yes")
    assert code == 0 and "agentpages revoke-key 1" in out
    assert asgi_get(sites_app, f"/s/{site['slug']}/").body == SITES_404
    assert run_cli("site-info", site["slug"])[0] == 1


def test_old_expired_markers_are_pruned(trial_api, clock, data_dir):
    service = trial_api.app.state.service
    service.layout.mark_expired("aaaaaaaaaaaaaaaa")
    service.layout.mark_expired("bbbbbbbbbbbbbbbb")
    old = time.time() - 31 * 86400
    os.utime(service.layout.expired_dir / "aaaaaaaaaaaaaaaa", (old, old))
    service.clock = lambda: datetime.now(UTC)  # file mtimes are real time
    assert purge_expired(service).markers_pruned == 1
    assert sorted(p.name for p in service.layout.expired_dir.iterdir()) == ["bbbbbbbbbbbbbbbb"]

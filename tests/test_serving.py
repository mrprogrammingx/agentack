"""Sites server: headers, content types, caching, and every way to reach a file it must not serve."""

import os

import pytest
from helpers import SECURITY_HEADERS, SITE_MODES, asgi_get, create_site, site_at

from app.sites.main import SecurityHeadersMiddleware
from app.storage.layout import Layout

FILES = {
    "index.html": "<h1>root</h1>",
    "style.css": "h1{}",
    "app.js": "1",
    "logo.svg": "<svg/>",
    "img.png": b"\x89PNG",
    "pic.jpg": b"\xff\xd8",
    "pic.jpeg": b"\xff\xd8",
    "img.webp": b"RIFF",
    "anim.gif": b"GIF89a",
    "img.avif": b"\0\0\0\x1cftypavif",
    "fonts/body.woff2": b"wOF2",
    "fonts/body.woff": b"wOFF",
    "fonts/head.ttf": b"\0\1\0\0",
    "fonts/head.otf": b"OTTO",
    "clip.mp4": b"\0\0\0\x18ftypmp42",
    "clip.webm": b"\x1aE\xdf\xa3",
    "favicon.ico": b"\0\0",
    "notes.txt": "0123456789",
    "data.json": "{}",
    "sub/index.html": "<h1>sub</h1>",
}
CONTENT_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "logo.svg": "image/svg+xml",
    "img.png": "image/png",
    "pic.jpg": "image/jpeg",
    "pic.jpeg": "image/jpeg",
    "img.webp": "image/webp",
    "anim.gif": "image/gif",
    "img.avif": "image/avif",
    "fonts/body.woff2": "font/woff2",
    "fonts/body.woff": "font/woff",
    "fonts/head.ttf": "font/ttf",
    "fonts/head.otf": "font/otf",
    "clip.mp4": "video/mp4",
    "clip.webm": "video/webm",
    "favicon.ico": "image/x-icon",
    "notes.txt": "text/plain; charset=utf-8",
    "data.json": "application/json",
}


@pytest.fixture
def site(api, make_key):
    return create_site(api, make_key(), **FILES)


UNKNOWN = "aaaaaaaaaaaaaaaa"


@pytest.fixture
def not_found_body(sites, settings):
    return asgi_get(sites.app, site_at(settings, UNKNOWN)).body


def assert_security_headers(headers):
    for name, value in SECURITY_HEADERS.items():
        assert headers.get(name) == value, name
    assert "set-cookie" not in headers


@pytest.mark.parametrize(("path", "content_type"), CONTENT_TYPES.items())
@SITE_MODES
def test_content_type_per_extension(sites, site, path, content_type):
    r = sites.get(f"{site['url']}{path}")
    assert r.status_code == 200
    assert r.headers["content-type"] == content_type
    expected = FILES[path]
    assert r.content == (expected if isinstance(expected, bytes) else expected.encode())


@SITE_MODES
def test_folder_index(sites, site):
    assert sites.get(f"{site['url']}sub/").text == "<h1>sub</h1>"


@pytest.mark.parametrize(
    ("label", "method", "path", "headers", "status"),
    [
        ("200", "GET", "{site}", {}, 200),
        ("304", "GET", "{site}notes.txt", {"If-None-Match": "{etag}"}, 304),
        ("redirect", "GET", "{sites}/s/{slug}", {}, "redirect"),
        ("404 unknown slug", "GET", "{unknown}", {}, 404),
        ("404 outside /s/", "GET", "{sites}/nope", {}, 404),
        ("405 POST", "POST", "{site}", {}, 405),
        ("405 OPTIONS", "OPTIONS", "{site}", {}, 405),
        ("healthz", "GET", "{sites}/healthz", {}, 200),
    ],
)
@SITE_MODES
def test_security_headers_on_every_status(sites, site, settings, sites_mode, label, method, path, headers, status):
    etag = sites.get(f"{site['url']}notes.txt").headers["etag"]
    if status == "redirect":  # path mode: /s/<slug> → /s/<slug>/; subdomains: → the site's own host
        status = 308 if sites_mode == "path" else 301
    r = asgi_get(
        sites.app,
        path.format(slug=site["slug"], site=site["url"], unknown=site_at(settings, UNKNOWN), sites=settings.sites_base_url),
        method=method,
        headers={k: v.format(etag=etag) for k, v in headers.items()},
    )
    assert r.status == status
    assert_security_headers(r.headers)
    assert not any(k.lower() == b"set-cookie" for k, _ in r.raw_headers)


@SITE_MODES
def test_security_headers_on_a_forced_500(sites, site, monkeypatch):
    def boom(self, slug):
        raise RuntimeError("boom at /private/secret/module.py")

    monkeypatch.setattr(Layout, "read_slug", boom)
    r = asgi_get(sites.app, f"{site['url']}")
    assert r.status == 500
    assert_security_headers(r.headers)
    assert b"boom" not in r.body and b"/private" not in r.body and b"Traceback" not in r.body


def test_wrapper_strips_set_cookie_and_overrides_headers():
    async def inner(scope, receive, send):
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"set-cookie", b"a=b"), (b"cache-control", b"max-age=999"), (b"content-security-policy", b"none")],
        })
        await send({"type": "http.response.body", "body": b"ok"})

    r = asgi_get(SecurityHeadersMiddleware(inner), "/")
    assert r.status == 200
    assert_security_headers(r.headers)
    assert [k for k, _ in r.raw_headers].count(b"cache-control") == 1


@SITE_MODES
def test_head(sites, site):
    r = sites.head(f"{site['url']}notes.txt")
    assert r.status_code == 200
    assert r.content == b""
    assert r.headers["content-length"] == "10"
    assert_security_headers(r.headers)


@SITE_MODES
def test_etag_and_if_modified_since(sites, site):
    url = f"{site['url']}notes.txt"
    first = sites.get(url)
    etag, last_modified = first.headers["etag"], first.headers["last-modified"]
    for headers in ({"If-None-Match": etag}, {"If-None-Match": "W/" + etag}, {"If-None-Match": f'"x", {etag}'},
                    {"If-None-Match": "*"}, {"If-Modified-Since": last_modified}):
        r = sites.get(url, headers=headers)
        assert (r.status_code, r.content) == (304, b""), headers
        assert r.headers["etag"] == etag
    for headers in ({"If-None-Match": '"other"'}, {"If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"},
                    {"If-Modified-Since": "garbage"}, {"If-None-Match": '"other"', "If-Modified-Since": last_modified}):
        assert sites.get(url, headers=headers).status_code == 200, headers


@SITE_MODES
def test_etag_changes_after_put(api, sites, make_key):
    key = make_key()
    site = create_site(api, key)
    before = sites.get(f"{site['url']}").headers["etag"]
    api.put(f"/v1/sites/{site['id']}", headers={"Authorization": f"Bearer {key}"}, json={"files": [{"path": "index.html", "content": "new!"}]})
    r = sites.get(f"{site['url']}", headers={"If-None-Match": before})
    assert (r.status_code, r.text) == (200, "new!")


@pytest.mark.parametrize("value", ["bytes=0-1", "bytes=5-", "bytes=0-1,4-5", "bytes=zz"])
@SITE_MODES
def test_range_is_ignored(sites, site, value):
    r = sites.get(f"{site['url']}notes.txt", headers={"Range": value})
    assert (r.status_code, r.content) == (200, b"0123456789")


@pytest.mark.parametrize(
    "raw",
    [
        "{site}../../agentpages.db",
        "{site}sub/../index.html",
        "{site}./index.html",
        "{site}%2e%2e/%2e%2e/agentpages.db",
        "{site}%2E%2E/index.html",
        "{site}sub%2findex.html",
        "{site}sub%2Findex.html",
        "{site}sub%5cindex.html",
        "{site}index.html%00",
        "{site}.current",
        "{site}.hidden.html",
        "{site}/index.html",
        "{site}sub",
        "{site}missing.html",
        "{site}notes.TXT.bak",
        "{site}index.html;x",
        "{site}%ff.html",
        "{site}" + "a/" * 3000 + "x.html",
        "{sites}/s%2F{slug}/",
        "{sites}/s%2f{slug}",
        "{sites}/s/{slug}%2f",
        "{unknown}",
        "{sites}/s/NOT-A-SLUG/",
        "{sites}/s/{slug}_x/",
        "{sites}/s/{slug};x/",
        "{sites}/s//{slug}/",
    ],
)
@SITE_MODES
def test_traversal_and_misses_are_identical_404s(sites, site, settings, not_found_body, raw):
    r = asgi_get(sites.app, raw.format(slug=site["slug"], site=site["url"], unknown=site_at(settings, UNKNOWN), sites=settings.sites_base_url))
    assert r.status == 404
    assert r.body == not_found_body
    assert_security_headers(r.headers)


# Path mode only (AGENTACK_SITES_DOMAIN empty, the tests' default): with sites on
# subdomains, /s/<slug> is a 301 to the site's host instead (test_site_addresses.py).


def test_redirect_drops_query(sites, site):
    r = asgi_get(sites.app, f"/s/{site['slug']}?x=1")
    assert r.status == 308
    assert r.headers["location"] == f"/s/{site['slug']}/"
    assert_security_headers(r.headers)


def test_redirect_needs_a_valid_slug_but_not_an_existing_one(sites):
    assert asgi_get(sites.app, "/s/aaaaaaaaaaaaaaaa").status == 308
    assert asgi_get(sites.app, "/s/NOT-A-SLUG").status == 404


# Planted symlinks and tampered pointer files on disk.


@pytest.fixture
def disk(site, data_dir, tmp_path):
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "secret.txt").write_text("TOP-SECRET")
    (secret / "index.html").write_text("TOP-SECRET")
    (secret / "current").write_text("v1")
    (secret / "slug").write_text(site["id"])
    site_dir = data_dir / "sites" / site["id"]
    return {"site": site_dir, "v1": site_dir / "v1", "slug": data_dir / "slugs" / site["slug"], "secret": secret}


def _replace_with_symlink(path, target):
    path.rename(path.with_name(path.name + ".bak"))
    os.symlink(target, path)


@pytest.mark.parametrize(
    ("label", "plant", "url"),
    [
        ("file symlink inside the version", lambda d: os.symlink(d["secret"] / "secret.txt", d["v1"] / "secret.txt"), "secret.txt"),
        ("in-site alias symlink", lambda d: os.symlink("notes.txt", d["v1"] / "alias.txt"), "alias.txt"),
        ("directory symlink", lambda d: os.symlink(d["secret"], d["v1"] / "dir"), "dir/secret.txt"),
        ("current is a symlink", lambda d: _replace_with_symlink(d["site"] / "current", d["secret"] / "current"), ""),
        ("slug file is a symlink", lambda d: _replace_with_symlink(d["slug"], d["secret"] / "slug"), ""),
    ],
)
@SITE_MODES
def test_symlinks_are_never_followed(sites, site, disk, not_found_body, label, plant, url):
    plant(disk)
    r = asgi_get(sites.app, f"{site['url']}{url}")
    assert (r.status, r.body) == (404, not_found_body)
    assert b"SECRET" not in r.body


@SITE_MODES
def test_symlinked_site_dir(sites, site, disk, data_dir, tmp_path, not_found_body):
    fake = tmp_path / "fake-site"
    (fake / "v1").mkdir(parents=True)
    (fake / "current").write_text("v1")
    (fake / "v1" / "index.html").write_text("TOP-SECRET")
    _replace_with_symlink(disk["site"], fake)
    r = asgi_get(sites.app, f"{site['url']}")
    assert (r.status, r.body) == (404, not_found_body)


@pytest.mark.parametrize(
    ("which", "content"),
    [
        ("slug", b"../.."),
        ("slug", b"../../etc"),
        ("slug", b"a" * 10_000),
        ("slug", b"\x00"),
        ("slug", None),  # the real id + a trailing newline
        ("current", b"v0"),
        ("current", b"v01"),
        ("current", b"-1"),
        ("current", b"v1\n"),
        ("current", b"../../slugs"),
        ("current", b"v99"),
        ("current", b"v1\x00"),
    ],
)
@SITE_MODES
def test_tampered_pointer_files(sites, site, disk, not_found_body, which, content):
    path = disk["slug"] if which == "slug" else disk["site"] / "current"
    path.write_bytes(content if content is not None else site["id"].encode() + b"\n")
    r = asgi_get(sites.app, f"{site['url']}")
    assert (r.status, r.body) == (404, not_found_body)


@SITE_MODES
def test_slug_pointing_at_another_valid_site_serves_it(api, sites, make_key, site, disk):
    # By design: pointer files are written only by the API, so a valid id is trusted.
    other = create_site(api, make_key("other"), **{"index.html": "OTHER"})
    disk["slug"].write_text(other["id"])
    assert sites.get(f"{site['url']}").text == "OTHER"

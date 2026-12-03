"""Sites on their own subdomains (AGENTACK_SITES_DOMAIN, app/siteurl.py): the one URL
builder, routing by Host, the 301 from every old /s/ link, per-site behavior at the new
address, and the browser-security side of putting users' sites next to the product's own
hosts: __Host- cookies, same-origin checks, no CORS.

The settings here are production-shaped, on example domains: the API at https://example.com,
the sites host at https://sites.example.com and sites at https://<slug>.example.com/.
"""

from __future__ import annotations

import re
from dataclasses import replace
from urllib.parse import urljoin, urlsplit

import pytest
from helpers import SECURITY_HEADERS, asgi_get, auth, create_site, parse_page, site_payload
from starlette.testclient import TestClient
from test_email_login import FakeMailer
from test_trial_keys import (  # noqa: F401 (fixtures)
    clock,
    db_rows,
    fake_turnstile,
    trial_key,
    trial_settings,
)

from app.api.internal import ACCOUNT_KEY_PATH, create_internal_app
from app.api.main import create_app as create_api
from app.api.purge import purge_expired
from app.config import load_settings
from app.sites import banner
from app.sites.main import TRIAL_CSP, error_pages
from app.sites.main import create_app as create_sites
from app.siteurl import SLUG_PLACEHOLDER, host_name, site_url, sites_frame_source, slug_for_host
from app.storage.layout import RESERVED_LABELS
from app.ui.pages import DEMO_SLUG, SITES_404
from app.ui.seo import SITE_ROBOTS_TXT, SITES_ROBOTS_TXT, sites_robots_txt

API = "https://example.com"
SITES = "https://sites.example.com"
DOMAIN = "example.com"
SANDBOX = SECURITY_HEADERS["content-security-policy"]
UNKNOWN = "aaaaaaaaaaaaaaaa"
SECRET = "internal-secret-for-tests-0123456789abcdef"
ME = "me@example.org"
SAME = {"Origin": API}


def at(slug: str, rel: str = "") -> str:
    return f"https://{slug}.{DOMAIN}/{rel}"


@pytest.fixture
def prod(trial_settings):
    return replace(
        trial_settings,
        api_base_url=API,
        sites_base_url=SITES,
        sites_domain=DOMAIN,
        abuse_email="abuse@example.org",
        internal_secret=SECRET,
    )


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def web(prod, clock, fake_turnstile, mailer):
    """A browser on the API host (https, so its __Host- cookies round-trip)."""
    app = create_api(prod, clock=clock, turnstile=fake_turnstile, mailer=mailer)
    with TestClient(app, base_url=API, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def sites_app(prod, clock, web):
    # web first: its startup creates the data dir.
    return create_sites(prod, clock=clock)


@pytest.fixture
def pages(prod):
    return error_pages(prod)


PAGE = '<!doctype html><html><head><link rel="stylesheet" href="/style.css"></head><body><h1>Hi</h1></body></html>'


@pytest.fixture
def site(web, make_key):
    return create_site(
        web, make_key(), **{"index.html": PAGE, "style.css": "h1{}", "notes.txt": "0123456789", "sub/index.html": "SUB"}
    )


# 1. The one URL builder


def test_site_url_in_both_modes():
    assert site_url("k3vq7m2xw4tpa5re", "https://sites.example.com/") == "https://sites.example.com/s/k3vq7m2xw4tpa5re/"
    assert site_url("k3vq7m2xw4tpa5re", "https://sites.example.com", DOMAIN) == "https://k3vq7m2xw4tpa5re.example.com/"
    # The scheme comes from the sites base URL, the port from the domain.
    assert site_url("k3vq7m2xw4tpa5re", "http://localhost:8001", "localhost:8001") == "http://k3vq7m2xw4tpa5re.localhost:8001/"
    # A separate domain later is just a new AGENTACK_SITES_DOMAIN.
    assert site_url("k3vq7m2xw4tpa5re", SITES, "example-sites.net") == "https://k3vq7m2xw4tpa5re.example-sites.net/"


def test_nothing_else_builds_a_site_url():
    """Every caller goes through site_url(): no other code in app/ writes "/s/{"."""
    from pathlib import Path

    # The sites server's own path-mode route: the relative 308 that adds the slash, and the
    # prefix it strips before a 301 (an old /s/ link, a renamed site's old name). Neither is
    # an address handed to anyone: relocate() builds the Location with site_url().
    route = {
        'return RedirectResponse(f"/s/{slug}/", status_code=308)',
        'return self.relocate(scope, f"/s/{slug}", slug)',
        'return self.relocate(scope, "" if own_host else f"/s/{slug}", target)',
    }
    root = Path(__file__).resolve().parent.parent / "app"
    offenders = [
        f"{path.relative_to(root)}:{n}"
        for path in root.rglob("*.py")
        if path.name != "siteurl.py"
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r"/s/\{", line) and line.strip() not in route
    ]
    assert offenders == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", ""), ("Example.COM", "example.com"), ("localhost:8001", "localhost:8001"), (" sites.example.net ", "sites.example.net")],
)
def test_the_setting_is_a_domain_with_an_optional_port(monkeypatch, value, expected):
    monkeypatch.setenv("AGENTACK_SITES_DOMAIN", value)
    assert load_settings().sites_domain == expected


@pytest.mark.parametrize("value", ["https://example.com", "example.com/", "*.example.com", "a..b", "-a.example.com", "a b"])
def test_a_bad_setting_stops_the_server(monkeypatch, value):
    monkeypatch.setenv("AGENTACK_SITES_DOMAIN", value)
    with pytest.raises(ValueError, match="AGENTACK_SITES_DOMAIN"):
        load_settings()


@pytest.mark.parametrize(
    ("host", "slug"),
    [
        ("k3vq7m2xw4tpa5re.example.com", "k3vq7m2xw4tpa5re"),
        ("K3VQ7M2XW4TPA5RE.Example.COM", "k3vq7m2xw4tpa5re"),  # compared in lowercase
        ("k3vq7m2xw4tpa5re.example.com:443", "k3vq7m2xw4tpa5re"),  # any port stripped
        ("k3vq7m2xw4tpa5re.example.com:8443", "k3vq7m2xw4tpa5re"),
        ("a.k3vq7m2xw4tpa5re.example.com", None),  # two labels
        ("k3vq7m2xw4tpa5re.a.example.com", None),
        ("my-site.example.com", "my-site"),  # a chosen name
        ("My-Site.Example.COM", "my-site"),
        ("nope.example.com", "nope"),  # any valid name: the pointer file decides if it's a site
        ("ab.example.com", None),  # 2 characters
        ("a" * 31 + ".example.com", None),  # 31 characters, not an old slug
        ("1abc.example.com", None),  # starts with a digit
        ("abc-.example.com", None),
        ("-abc.example.com", None),
        ("ab--cd.example.com", None),
        ("xn--bcher-kva.example.com", None),  # punycode
        ("my_site.example.com", None),
        ("www.example.com", None),
        ("trial.example.com", None),  # a directory inside data/slugs/
        ("expired.example.com", None),
        ("sites.example.com", None),
        ("example.com", None),
        ("k3vq7m2xw4tpa5reexample.com", None),  # no dot
        ("k3vq7m2xw4tpa5re.example.com.evil.test", None),
        ("k3vq7m2xw4tpa5re.notexample.com", None),
        ("k3vq7m2xw4tpa5re.example.com.", None),  # a trailing dot is another name
        ("", None),
        ("[::1]:8001", None),
    ],
)
def test_slug_for_host(host, slug):
    assert slug_for_host(host, DOMAIN) == slug
    assert slug_for_host(host, "") is None  # path mode never reads Host


def test_ports_are_stripped_the_same_way_on_both_sides():
    assert host_name("localhost:8001") == host_name("LOCALHOST") == "localhost"
    assert host_name("[::1]:8001") == "[::1]"
    for host in ("k3vq7m2xw4tpa5re.localhost:8001", "k3vq7m2xw4tpa5re.localhost", "k3vq7m2xw4tpa5re.localhost:9"):
        assert slug_for_host(host, "localhost:8001") == "k3vq7m2xw4tpa5re"


def test_reserved_names_are_never_slugs(monkeypatch):
    from app.api import service

    assert {"www", "api", "mcp", "sites"} <= RESERVED_LABELS
    for name in RESERVED_LABELS:
        # Every reserved label has the name shape, and the host is still no site's.
        assert slug_for_host(f"{name}.{DOMAIN}", DOMAIN) is None
    # And new_slug() draws again rather than hand one out.
    draws = iter([b"\x00" * 10, b"\x01" * 10])
    monkeypatch.setattr(service.secrets, "token_bytes", lambda n: next(draws))
    monkeypatch.setattr(service, "RESERVED_LABELS", frozenset({"aaaaaaaaaaaaaaaa"}))
    assert service.new_slug() == "aeaqcaibaeaqcaib"


# 2. Routing by Host


def test_a_site_is_served_at_the_root_of_its_own_host(sites_app, site):
    assert site["url"] == at(site["slug"])
    r = asgi_get(sites_app, at(site["slug"]))
    assert (r.status, r.body) == (200, PAGE.encode())
    assert r.headers["content-security-policy"] == SANDBOX  # never the home page's CSP
    assert r.headers["x-robots-tag"] == "noindex"
    assert asgi_get(sites_app, at(site["slug"], "index.html")).body == PAGE.encode()
    assert asgi_get(sites_app, at(site["slug"], "sub/")).body == b"SUB"
    assert asgi_get(sites_app, at(site["slug"], "sub")).status == 404  # folders need the slash, as before


@pytest.mark.parametrize(
    "host",
    ["{slug}.EXAMPLE.com", "{SLUG}.example.com", "{slug}.example.com:443", "{slug}.example.com:8443"],
)
def test_host_case_and_ports(sites_app, site, host):
    host = host.format(slug=site["slug"], SLUG=site["slug"].upper())
    r = asgi_get(sites_app, "/notes.txt", headers={"Host": host})
    assert (r.status, r.body) == (200, b"0123456789")


@pytest.mark.parametrize(
    "host",
    [
        "a.{slug}.example.com",
        "{slug}.a.example.com",
        "no.example.com",  # too short to be a name
        "my--site.example.com",
        "www.example.com",
        "mcp.example.com",
        "trial.example.com",
        "expired.example.com",
        "api.example.com",
        UNKNOWN + ".example.com",
        "example.com",
        "evil.test",
        "{slug}.evil.test",
        "127.0.0.1:8001",
        "",
    ],
)
def test_every_other_host_is_the_plain_404(sites_app, site, pages, host):
    headers = {"Host": host.format(slug=site["slug"])} if host else {}
    for path in ("/", "/index.html", "/robots.txt" if host != UNKNOWN + ".example.com" else "/x", f"/s/{site['slug']}/"):
        r = asgi_get(sites_app, path, headers=headers)
        assert (r.status, r.body) == (404, pages.not_found), (host, path)
        assert r.headers["content-security-policy"] == SANDBOX
    assert asgi_get(sites_app, "/", method="POST", headers=headers).status in (404, 405)


def test_the_404_is_the_same_bytes_for_every_miss(sites_app, site, pages):
    misses = [
        asgi_get(sites_app, at(site["slug"], "missing.html")),
        asgi_get(sites_app, at(UNKNOWN)),
        asgi_get(sites_app, "/", headers={"Host": "evil.test"}),
        asgi_get(sites_app, f"{SITES}/nope"),
        asgi_get(sites_app, f"{SITES}/s/NOT-A-SLUG/"),
    ]
    assert {(r.status, r.body) for r in misses} == {(404, pages.not_found)}
    # With sites on subdomains, "/" on a site's host is the site: the page links home in full.
    page = pages.not_found.decode()
    assert f'<a class="button" href="{SITES}/">Go to AgenTack home</a>' in page
    assert "<code>/docs/</code>" in page and "/s/" not in page


def test_healthz_answers_the_container_health_check(sites_app):
    # docker-compose asks http://127.0.0.1:8001/healthz.
    for headers in ({"Host": "127.0.0.1:8001"}, {"Host": "sites.example.com"}, {}):
        r = asgi_get(sites_app, "/healthz", headers=headers)
        assert (r.status, r.body) == (200, b'{"status":"ok"}')


def test_the_sites_host_keeps_its_own_pages(sites_app):
    home = asgi_get(sites_app, f"{SITES}/")
    assert home.status == 200 and b"Static websites, published by AI agents" in home.body
    assert "sandbox" not in home.headers["content-security-policy"]  # the home page's own strict CSP
    assert "https://&lt;slug&gt;.example.com/" in home.body.decode()
    assert asgi_get(sites_app, f"{SITES}/robots.txt").body == sites_robots_txt(SITES, indexed=True).encode()
    assert asgi_get(sites_app, f"{SITES}/home.js").status == 200
    assert asgi_get(sites_app, f"{SITES}/guest").status == 200
    assert asgi_get(sites_app, f"{SITES}/favicon.svg").status == 200
    assert asgi_get(sites_app, f"{SITES}/favicon.ico").status == 200


def test_with_sites_on_their_own_hosts_the_sites_home_page_is_in_search(sites_app):
    """The sites host now carries only its own pages, so its home page is indexable and the
    host has a sitemap that lists that page alone: never /guest, never a user's site."""
    page = asgi_get(sites_app, f"{SITES}/").body.decode()
    assert 'name="robots"' not in page and f'<link rel="canonical" href="{SITES}/">' in page
    assert 'content="noindex"' in asgi_get(sites_app, f"{SITES}/guest").body.decode()

    robots = asgi_get(sites_app, f"{SITES}/robots.txt").body.decode()
    assert robots.startswith(SITES_ROBOTS_TXT) and robots.endswith(f"\nSitemap: {SITES}/sitemap.xml\n")

    sitemap = asgi_get(sites_app, f"{SITES}/sitemap.xml")
    assert sitemap.status == 200 and sitemap.headers["content-type"].startswith("application/xml")
    locs = re.findall(r"<loc>(.*?)</loc>", sitemap.body.decode())
    assert locs == [f"{SITES}/"]


def test_the_sites_hosts_sitemap_never_answers_on_a_sites_own_host(web, sites_app, make_key):
    # On a site's host /sitemap.xml belongs to the site (uploads can't be .xml, so it's the
    # plain 404), never the sites host's sitemap; on an unknown site's host, the plain 404.
    site = create_site(web, make_key(), **{"index.html": PAGE})
    for host in (site["slug"], UNKNOWN):
        r = asgi_get(sites_app, at(host, "sitemap.xml"))
        assert r.status == 404 and b"<urlset" not in r.body


def test_a_sites_index_at_the_root_never_gets_the_home_pages_headers(web, sites_app, make_key):
    """The home page and /guest leave the sandbox; "/" and "/guest" on a site's host are the
    site's own files and keep it, whatever they contain."""
    site = create_site(web, make_key(), **{"index.html": "<script>document.cookie='x=1'</script>"})
    for rel in ("", "guest"):
        r = asgi_get(sites_app, at(site["slug"], rel))
        assert r.headers["content-security-policy"] == SANDBOX, rel
        assert "x-frame-options" not in r.headers


def test_root_absolute_links_now_work(web, sites_app, make_key):
    png = b"\x89PNG\r\n\x1a\n"
    page = (
        '<!doctype html><html><head><link rel="stylesheet" href="/css/site.css"></head><body>'
        '<img src="/img/logo.png" alt=""><a href="/about/">About</a><script src="/app.js"></script></body></html>'
    )
    site = create_site(
        web,
        make_key(),
        **{"index.html": page, "css/site.css": "h1{}", "img/logo.png": png, "about/index.html": "ABOUT", "app.js": "1"},
    )
    refs = [attrs.get("href") or attrs.get("src") for tag, attrs in parse_page(page).tags if tag in ("link", "img", "a", "script")]
    assert refs == ["/css/site.css", "/img/logo.png", "/about/", "/app.js"]
    expected = {"/css/site.css": "text/css", "/img/logo.png": "image/png", "/about/": "text/html", "/app.js": "text/javascript"}
    for ref in refs:
        # Resolved the way a browser resolves it, against the page's own address.
        r = asgi_get(sites_app, urljoin(site["url"], ref))
        assert r.status == 200, ref
        assert r.headers["content-type"].startswith(expected[ref]), ref
    # Under the old address the same link pointed at the sites host, where it was a 404.
    old = urljoin(f"{SITES}/s/{site['slug']}/", "/css/site.css")
    assert old == f"{SITES}/css/site.css" and asgi_get(sites_app, old).status == 404


def test_robots_txt_on_a_sites_own_host(web, sites_app, site, make_key):
    # No robots.txt of its own: the default, the same for every slug, unknown ones too.
    for url in (at(site["slug"], "robots.txt"), at(UNKNOWN, "robots.txt")):
        r = asgi_get(sites_app, url)
        assert (r.status, r.body) == (200, SITE_ROBOTS_TXT.encode())
        assert r.headers["content-type"] == "text/plain; charset=utf-8"
    groups = SITE_ROBOTS_TXT.split("\n\n")
    # Search engines may fetch everything, so they read each page's noindex ...
    assert groups[0].endswith("User-agent: *\nAllow: /") and "Disallow" not in groups[0]
    # ... and training crawlers, which ignore noindex, stay out of the whole host.
    assert "User-agent: GPTBot\n" in groups[1] and groups[1].rstrip().endswith("Disallow: /")
    # A site's own robots.txt wins, served like any other file of the site.
    own = create_site(web, make_key("own"), **{"index.html": "x", "robots.txt": "User-agent: *\nDisallow: /private/\n"})
    r = asgi_get(sites_app, at(own["slug"], "robots.txt"))
    assert r.body == b"User-agent: *\nDisallow: /private/\n" and r.headers["x-robots-tag"] == "noindex"


def test_default_favicon_range_conditional_head_and_405(sites_app, site):
    icon = asgi_get(sites_app, at(site["slug"], "favicon.ico"))
    assert icon.status == 200 and icon.headers["content-type"].startswith("image/")
    ranged = asgi_get(sites_app, at(site["slug"], "notes.txt"), headers={"Range": "bytes=0-1"})
    assert (ranged.status, ranged.body) == (200, b"0123456789")
    etag = ranged.headers["etag"]
    assert asgi_get(sites_app, at(site["slug"], "notes.txt"), headers={"If-None-Match": etag}).status == 304
    head = asgi_get(sites_app, at(site["slug"], "notes.txt"), method="HEAD")
    assert head.body == b"" and head.headers["content-length"] == "10"
    post = asgi_get(sites_app, at(site["slug"]), method="POST")
    assert post.status == 405 and post.headers["allow"] == "GET, HEAD"


@pytest.mark.parametrize(
    "rel", ["sub%2findex.html", "sub%5Cindex.html", "index.html%00", "%2e%2e/%2e%2e/agentpages.db", "../agentpages.db", ".current"]
)
def test_traversal_on_a_sites_own_host(sites_app, site, pages, rel):
    r = asgi_get(sites_app, at(site["slug"], rel))
    assert (r.status, r.body) == (404, pages.not_found)


# 3. Old links: 301 from the sites host


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/s/{slug}", "https://{slug}.example.com/"),
        ("/s/{slug}/", "https://{slug}.example.com/"),
        ("/s/{slug}/notes.txt", "https://{slug}.example.com/notes.txt"),
        ("/s/{slug}/sub/", "https://{slug}.example.com/sub/"),
        ("/s/{slug}/?x=1", "https://{slug}.example.com/?x=1"),
        ("/s/{slug}/a/b.html?q=1&r=a%20b", "https://{slug}.example.com/a/b.html?q=1&r=a%20b"),
        ("/s/{slug}?x=1", "https://{slug}.example.com/?x=1"),
        ("/s/{slug}/my%20page.html", "https://{slug}.example.com/my%20page.html"),
        ("/s/{slug}/caf\xe9.html", "https://{slug}.example.com/caf%E9.html"),
        ("/s/{slug}/a\"b<c>.html?x=\"y\"", "https://{slug}.example.com/a%22b%3Cc%3E.html?x=%22y%22"),
    ],
)
def test_old_links_are_moved_permanently_keeping_path_and_query(sites_app, site, old, new):
    r = asgi_get(sites_app, SITES + old.format(slug=site["slug"]))
    assert r.status == 301
    assert r.headers["location"] == new.format(slug=site["slug"])
    assert r.body == b""
    assert r.headers["content-security-policy"] == SANDBOX and r.headers["cache-control"] == "no-cache"
    # Following it serves the site.
    assert asgi_get(sites_app, r.headers["location"]).status in (200, 404)


def test_moved_needs_a_valid_slug_but_not_an_existing_one(sites_app, pages):
    r = asgi_get(sites_app, f"{SITES}/s/{UNKNOWN}/x.html")
    assert (r.status, r.headers["location"]) == (301, at(UNKNOWN, "x.html"))
    assert (asgi_get(sites_app, r.headers["location"]).status) == 404
    for bad in ("/s/NOT-A-SLUG/", "/s/", "/s//x/", f"/s/{UNKNOWN}_x/", "/s/trial/", "/s/my--site/", f"/s/{UNKNOWN}%2f", f"/s%2f{UNKNOWN}/"):
        r = asgi_get(sites_app, SITES + bad)
        assert (r.status, r.body) == (404, pages.not_found), bad


@pytest.mark.parametrize(
    "path",
    [
        "/s/{slug}//evil.test/",
        "/s/{slug}/\\evil.test",
        "/s/{slug}/@evil.test",
        "/s/{slug}/..//evil.test",
        "/s/{slug}/%2e%2e/evil.test",
        "/s/{slug}/x?next=https://evil.test/",
        "/s/{slug}/https://evil.test",
        "/s/{slug}/%0d%0aLocation:%20https://evil.test",
    ],
)
def test_no_open_redirect(sites_app, site, path):
    """The target is the configured domain and the validated slug; the request's Host,
    X-Forwarded-Host and path can only ever change what comes after the first "/"."""
    headers = {"Host": "sites.example.com", "X-Forwarded-Host": "evil.test", "Forwarded": "host=evil.test"}
    r = asgi_get(sites_app, path.format(slug=site["slug"]), headers=headers)
    assert r.status == 301
    target = urlsplit(r.headers["location"])
    assert (target.scheme, target.netloc) == ("https", f"{site['slug']}.example.com")
    assert "\r" not in r.headers["location"] and "\n" not in r.headers["location"]
    # A browser resolving it stays on the site's host too.
    assert urlsplit(urljoin(r.headers["location"], ".")).netloc == f"{site['slug']}.example.com"


def test_the_redirect_is_never_built_from_the_host(sites_app, site, pages):
    # A Host that isn't the sites host gets no redirect at all.
    for host in ("evil.test", "sites.example.com.evil.test", f"{site['slug']}.evil.test"):
        r = asgi_get(sites_app, f"/s/{site['slug']}/", headers={"Host": host})
        assert (r.status, r.body) == (404, pages.not_found)
        assert "location" not in r.headers


# 4. Trial, kept and purged sites at the new address


def test_a_trial_site_at_its_own_host(web, sites_app):
    site = create_site(web, trial_key(web), **{"index.html": PAGE, "style.css": "h1{}"})
    assert site["url"] == at(site["slug"])
    r = asgi_get(sites_app, site["url"])
    body = r.body.decode()
    assert r.status == 200
    assert r.headers["content-security-policy"] == TRIAL_CSP and "allow-same-origin" not in TRIAL_CSP
    assert r.headers["x-robots-tag"] == banner.ROBOTS and r.headers["cache-control"] == "no-store"
    assert "<agentack-demo" in body and '<meta name="robots" content="noindex, nofollow">' in body
    # The bar's links: the people's pages on the API host, and the report names the new address.
    assert f'href="{API}/" target="_top">Make your own' in body
    assert f'href="{API}/dashboard#keep-help" target="_top">Keep this site' in body
    assert "Abuse%20report%3A%20https%3A//" + site["slug"] + ".example.com/" in body
    css = asgi_get(sites_app, at(site["slug"], "style.css"))
    assert css.headers["content-security-policy"] == TRIAL_CSP and css.body == b"h1{}"


def test_a_kept_site_at_its_own_host(web, sites_app, mailer, data_dir):
    trial = trial_key(web)
    site = create_site(web, trial, **{"index.html": PAGE})
    r = web.post("/auth/keep", json={"email": ME, "accepted_terms": True}, headers={**auth(trial), **SAME})
    assert r.status_code == 202, r.text
    done = web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    assert done.status_code == 303
    r = asgi_get(sites_app, site["url"])
    assert (r.status, r.body) == (200, PAGE.encode())  # no banner
    assert r.headers["content-security-policy"] == TRIAL_CSP and r.headers["x-robots-tag"] == banner.ROBOTS


def test_a_purged_trial_site_is_410_at_both_addresses(web, sites_app, clock, pages):
    site = create_site(web, trial_key(web), **{"index.html": PAGE})
    clock.advance(hours=2)
    r = asgi_get(sites_app, site["url"])
    assert (r.status, r.body) == (410, pages.expired)  # expired by time, before the purger
    purge_expired(web.app.state.service)
    for url in (site["url"], at(site["slug"], "style.css")):
        r = asgi_get(sites_app, url)
        assert (r.status, r.body) == (410, pages.expired)
        assert r.headers["content-security-policy"] == SANDBOX
    old = asgi_get(sites_app, f"{SITES}/s/{site['slug']}/")
    assert old.status == 301 and asgi_get(sites_app, old.headers["location"]).status == 410
    assert f'href="{SITES}/">Go to AgenTack home' in pages.expired.decode()


# 5. Every place that shows a site's address


def test_api_urls(web, make_key):
    key = make_key()
    site = create_site(web, key)
    assert site["url"] == at(site["slug"])
    listed = web.get("/v1/sites", headers=auth(key)).json()["sites"]
    assert [s["url"] for s in listed] == [at(site["slug"])]
    assert web.get(f"/v1/sites/{site['id']}", headers=auth(key)).json()["url"] == at(site["slug"])
    updated = web.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload()).json()
    assert updated["url"] == at(site["slug"])


def test_internal_urls(prod, web, mailer, clock):
    """The internal key endpoint (agentack-mcp) hands back an email's sites by the same URLs."""
    trial = trial_key(web)
    site = create_site(web, trial)
    assert web.post("/auth/keep", json={"email": ME, "accepted_terms": True}, headers={**auth(trial), **SAME}).status_code == 202
    assert web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False).status_code == 303
    with TestClient(create_internal_app(prod, clock=clock), base_url="http://api:8002") as internal:
        r = internal.post(ACCOUNT_KEY_PATH, headers={"Authorization": f"Bearer {SECRET}"}, json={"email": ME})
    assert r.status_code == 200, r.text
    assert r.json()["sites"] == [at(site["slug"])]


def test_llms_txt_docs_home_and_demo(web):
    pattern = f"https://{SLUG_PLACEHOLDER}.example.com/"
    llms = web.get("/llms.txt").text
    assert f"Sites are served at {pattern}" in llms and f"The JSON reply includes the live URL, `{pattern}`" in llms
    assert f"Every site gets its own address, {pattern}" in llms and "/s/" not in llms
    assert "/s/" not in web.get("/llms-full.txt").text
    escaped = "https://&lt;slug&gt;.example.com/"
    for path in ("/", "/agents/docs"):
        page = web.get(path).text
        assert escaped in page, path
        assert "/s/&lt;slug&gt;" not in page, path
    home = web.get("/").text
    assert f'<span class="demo-url">{DEMO_SLUG}.example.com/</span>' in home


def test_path_mode_still_shows_the_old_addresses(trial_settings, clock, fake_turnstile):
    """AGENTACK_SITES_DOMAIN empty: nothing changes until it is turned on."""
    s = replace(trial_settings, api_base_url=API, sites_base_url=SITES)
    with TestClient(create_api(s, clock=clock, turnstile=fake_turnstile), base_url=API) as client:
        assert f"Sites are served at {SITES}/s/<slug>/" in client.get("/llms.txt").text
        assert f'<span class="demo-url">sites.example.com/s/{DEMO_SLUG}/</span>' in client.get("/").text
        key = trial_key(client)
        site = create_site(client, key)
        assert site["url"] == f"{SITES}/s/{site['slug']}/"
    app = create_sites(s, clock=clock)
    assert asgi_get(app, site["url"]).status == 200
    assert asgi_get(app, f"{SITES}/s/{site['slug']}").status == 308
    # Host is ignored, as before, and the 404 is the old page.
    assert asgi_get(app, "/s/aaaaaaaaaaaaaaaa/", headers={"Host": "evil.test"}).body == SITES_404
    # A subdomain means nothing in path mode: Host is never read, so "/" is the home page.
    assert asgi_get(app, at(site["slug"])).body == asgi_get(app, f"{SITES}/").body


# 6. Cookies: __Host- names, never a Domain


def sign_in(web, mailer, email=ME):
    assert web.post("/auth/email", json={"email": email, "accepted_terms": True}, headers=SAME).status_code == 202
    r = web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303
    return r


def test_the_cookies_are_host_only_secure_and_path_root(web, mailer):
    asked = web.post("/auth/email", json={"email": ME, "accepted_terms": True}, headers=SAME)
    signin = asked.headers["set-cookie"]
    assert signin.startswith("__Host-agentack_signin=")
    r = web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False)
    session = r.headers["set-cookie"]
    assert session.startswith("__Host-agentack_session=")
    for cookie in (signin, session):
        parts = [p.strip().lower() for p in cookie.split(";")]
        assert "secure" in parts and "path=/" in parts and "httponly" in parts and "samesite=lax" in parts
        assert not any(p.startswith("domain") for p in parts)
    assert web.get("/v1/sites").status_code == 200


def test_no_set_cookie_anywhere_has_a_domain(prod, clock, fake_turnstile, mailer, make_key):
    """Every Set-Cookie the API sends, in every flow that sets one, and none from the sites
    server: none names a Domain, so no cookie ever reaches a user's site."""
    seen: list[str] = []
    api = create_api(replace(prod, admin_password="correct-horse-battery-staple-42"), clock=clock, turnstile=fake_turnstile, mailer=mailer)

    async def recording(scope, receive, send):
        async def capture(message):
            if message["type"] == "http.response.start":
                seen.extend(v.decode() for k, v in message["headers"] if k.lower() == b"set-cookie")
            await send(message)

        await api(scope, receive, capture)

    with TestClient(recording, base_url=API, raise_server_exceptions=False) as web:
        assert web.post("/auth/email", json={"email": ME, "accepted_terms": True}, headers=SAME).status_code == 202
        assert web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False).status_code == 303
        clock.advance(days=2)
        assert web.get("/v1/account").status_code == 200  # renewed: a fresh cookie
        assert web.post("/auth/logout", headers=SAME).status_code == 204
        trial = trial_key(web)
        assert web.post("/auth/keep", json={"email": "k@example.org", "accepted_terms": True}, headers={**auth(trial), **SAME}).status_code == 202
        assert web.post("/auth/verify", data={"token": mailer.token()}, headers=SAME, follow_redirects=False).status_code == 303
        login = web.post(
            "/admin/login",
            content="password=correct-horse-battery-staple-42",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": API},
            follow_redirects=False,
        )
        assert login.status_code == 303
        assert web.post("/admin/logout", headers={"Origin": API}, follow_redirects=False).status_code == 303
        # And every page and endpoint that answers GET.
        for route in api.routes:
            path = getattr(route, "path", "")
            if "{" not in path and "GET" in getattr(route, "methods", ()):
                web.get(path)
    names = {cookie.split("=", 1)[0] for cookie in seen}
    # __Host-agentack_signed_in: the session's non-secret marker for the page header.
    assert names == {"__Host-agentack_signin", "__Host-agentack_session", "__Host-agentack_signed_in", "ap_admin"}, names
    for cookie in seen:
        assert "domain" not in cookie.lower(), cookie
    assert not any(cookie.startswith("agentack_") for cookie in seen)  # the old name is never written


def test_the_sites_server_never_sets_a_cookie(sites_app, site):
    for url in (at(site["slug"]), at(UNKNOWN), f"{SITES}/", f"{SITES}/s/{site['slug']}/", f"{SITES}/guest"):
        r = asgi_get(sites_app, url)
        assert not any(name.lower() == b"set-cookie" for name, _ in r.raw_headers), url


def test_the_old_session_cookie_still_works_for_one_release(web, mailer, data_dir):
    sign_in(web, mailer)
    session = web.cookies.get("__Host-agentack_session")
    web.cookies.clear()
    web.cookies.set("agentack_session", session)  # a browser signed in before the deploy
    assert web.get("/v1/sites").status_code == 200
    assert '<section id="signin" hidden' in web.get("/dashboard").text
    # Its first /v1/account writes the new name; nothing ever writes the old one.
    r = web.get("/v1/account")
    assert r.status_code == 200
    assert r.headers["set-cookie"].startswith("__Host-agentack_session=" + session + ";")
    assert "agentack_session=" not in r.headers["set-cookie"].replace("__Host-agentack_session=", "")
    assert web.cookies.get("__Host-agentack_session") == session
    # Signing out ends that session, whichever name carried it.
    web.cookies.clear()
    web.cookies.set("agentack_session", session)
    assert web.post("/auth/logout", headers=SAME).status_code == 204
    assert db_rows(data_dir, "SELECT * FROM sessions") == []
    assert web.get("/v1/sites").status_code == 401


def test_the_new_cookie_wins_over_the_old_one(web, mailer):
    sign_in(web, mailer)
    web.cookies.set("agentack_session", "x" * 43)  # a dead old cookie beside a live new one
    assert web.get("/v1/sites").status_code == 200


# 7. Same-origin checks: a site's subdomain is another origin


SITE_ORIGINS = [
    {"Origin": f"https://{UNKNOWN}.example.com"},
    {"Origin": f"https://{UNKNOWN}.example.com", "Sec-Fetch-Site": "same-site"},
    {"Sec-Fetch-Site": "same-site"},
    {"Origin": "null", "Sec-Fetch-Site": "cross-site"},  # a sandboxed site's own fetch or form
    {"Origin": "https://sites.example.com"},
]


@pytest.mark.parametrize("headers", SITE_ORIGINS)
def test_auth_endpoints_refuse_a_sites_origin(web, mailer, headers):
    trial = trial_key(web)
    body = {"email": ME, "accepted_terms": True}
    assert web.post("/auth/email", json=body, headers=headers).status_code == 403
    assert web.post("/auth/keep", json=body, headers={**auth(trial), **headers}).status_code == 403
    assert mailer.sent == []
    sign_in(web, mailer)
    assert web.post("/auth/logout", headers=headers).status_code == 403
    assert web.get("/v1/sites").status_code == 200  # still signed in


@pytest.mark.parametrize("headers", SITE_ORIGINS)
def test_dashboard_writes_refuse_a_sites_origin(web, mailer, make_key, headers):
    sign_in(web, mailer)
    site = create_site(web, make_key("x"))  # with a key: an id to aim the writes at
    mine = web.post("/v1/sites", json=site_payload(), headers=SAME)
    assert mine.status_code == 201  # the session works from the API's own origin
    mine = mine.json()
    for method, path in (("POST", "/v1/sites"), ("PUT", f"/v1/sites/{mine['id']}"), ("DELETE", f"/v1/sites/{mine['id']}")):
        r = web.request(method, path, json=site_payload() if method != "DELETE" else None, headers=headers)
        assert r.status_code == 401, (method, path, r.status_code)
    assert web.get(f"/v1/sites/{mine['id']}").json()["version"] == 1
    assert site["id"] != mine["id"]


def test_there_is_no_cors_for_a_sites_origin(web, make_key):
    origin = f"https://{UNKNOWN}.example.com"
    preflight = web.options(
        "/v1/trial-keys", headers={"Origin": origin, "Access-Control-Request-Method": "POST"}
    )
    assert "access-control-allow-origin" not in preflight.headers
    key = trial_key(web, origin=origin)  # the key is made (no cookie involved), but the browser can't read it
    assert key
    r = web.post("/v1/trial-keys", json={"turnstile_token": "good"}, headers={"Origin": origin, "CF-Connecting-IP": "198.51.100.30"})
    assert "access-control-allow-origin" not in r.headers
    for path in ("/v1/sites", "/v1/account", "/dashboard", "/"):
        r = web.get(path, headers={**auth(make_key()), "Origin": origin})
        assert not any(h.startswith("access-control-") for h in r.headers), path
    # The one CORS answer there is: the sites home page, exactly, and never with credentials.
    ok = web.options("/v1/trial-keys", headers={"Origin": SITES, "Access-Control-Request-Method": "POST"})
    assert ok.headers["access-control-allow-origin"] == SITES
    assert "access-control-allow-credentials" not in ok.headers


@pytest.mark.parametrize(
    ("base", "domain", "expected"),
    [
        ("https://sites.example.com", "", "https://sites.example.com"),
        ("https://Sites.Example.com/", "", "https://sites.example.com"),
        ("https://sites.example.com", "Example.com", "https://*.example.com"),
        ("http://localhost:8001", "localhost:8001", "http://*.localhost:8001"),
    ],
)
def test_the_frame_source_matches_every_site_address(base, domain, expected):
    """/build's CSP frame-src for the live site: one source covering site_url()'s answers."""
    assert sites_frame_source(base, domain) == expected

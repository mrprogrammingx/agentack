"""The shared UI module and the sites server's HTML error pages."""

import pathlib
import re
import subprocess
import sys

import pytest
from helpers import SECURITY_HEADERS, asgi_get, create_site, offsite_references, parse_page

from app.storage.layout import Layout
from app.ui import FAVICON_LINKS, FAVICONS, UI_CSS, logo_img, render_page
from app.ui.pages import SITES_404, SITES_405, SITES_500, api_landing, sites_landing

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = "text/html; charset=utf-8"


def assert_sites_headers(headers):
    for name, value in SECURITY_HEADERS.items():
        assert headers.get(name) == value, name
    assert "set-cookie" not in headers


@pytest.fixture
def slug(api, make_key):
    return create_site(api, make_key(), **{"index.html": "<h1>hi</h1>", "sub/index.html": "sub"})["slug"]


# Every kind of miss gets the same static 404 page. These sites-server tests run in path
# mode (AGENTACK_SITES_DOMAIN empty, the default): the /s/<slug>/ routes themselves. The
# same checks for sites on their own subdomains are in test_site_addresses.py.

MISSES = [
    "/nope",
    "/dashboard",
    "/ui.css",
    "/s/",
    "/s/NOT-A-SLUG/",
    "/s/aaaaaaaaaaaaaaaa/",
    "/s/aaaaaaaaaaaaaaaa/index.html",
    "/s/{slug}/missing.html",
    "/s/{slug}/.hidden.html",
    "/s/{slug}/sub",
    "/s/{slug}/file.exe",
    "/s/{slug}/%2e%2e/%2e%2e/agentpages.db",
    "/s/{slug}/sub%2findex.html",
    "/s/{slug}/sub%5Cindex.html",
    "/s/{slug}/index.html%00",
    "/s/{slug}//index.html",
    "/s%2F{slug}/",
]


@pytest.mark.parametrize("raw", MISSES)
def test_every_miss_is_the_same_html_404(sites, slug, raw):
    r = asgi_get(sites.app, raw.format(slug=slug))
    assert r.status == 404
    assert r.headers["content-type"] == HTML
    assert r.body == SITES_404
    assert_sites_headers(r.headers)


def test_404_page_content():
    page = SITES_404.decode()
    assert "<h1>Page not found</h1>" in page
    assert ">404<" in page
    assert '<meta name="robots" content="noindex">' in page
    assert '<a class="button" href="/">Go to AgenTack home</a>' in page
    assert "trailing slash" in page
    assert "<script" not in page


NEEDLES = ["<script>alert(1)</script>", "é漢字", "reflect-me-4c1f", "y" * 3000]


@pytest.mark.parametrize("needle", NEEDLES)
@pytest.mark.parametrize("where", ["path", "site path", "query", "header"])
def test_404_never_reflects_the_request(sites, slug, needle, where):
    from urllib.parse import quote

    encoded = quote(needle, safe="")
    raw, headers = {
        "path": (f"/{encoded}", {}),
        "site path": (f"/s/{slug}/{encoded}.html", {}),
        "query": (f"/s/{slug}/missing.html?q={encoded}", {}),
        "header": (f"/s/{slug}/missing.html", {"X-Probe": encoded, "Referer": encoded}),
    }[where]
    r = asgi_get(sites.app, raw, headers=headers)
    assert r.status == 404
    assert r.body == SITES_404
    for text in (needle, encoded, "alert(1)", "reflect-me"):
        assert text.encode() not in r.body


def test_nul_and_encoded_nul_are_not_reflected(sites, slug):
    for raw in (f"/s/{slug}/a%00b.html", "/%00reflect-me-4c1f"):
        r = asgi_get(sites.app, raw)
        assert (r.status, r.body) == (404, SITES_404)
        assert b"%00" not in r.body and b"\x00" not in r.body


@pytest.mark.parametrize("raw", ["/s/{slug}/missing.html", "/nope", "/s/{slug}/", "/healthz"])
def test_head_has_get_headers_and_no_body(sites, slug, raw):
    url = raw.format(slug=slug)
    get, head = asgi_get(sites.app, url), asgi_get(sites.app, url, method="HEAD")
    assert head.status == get.status
    assert head.body == b""
    assert get.body != b""
    assert head.headers == get.headers


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def test_405_is_an_html_page_with_allow(sites, slug, method):
    r = asgi_get(sites.app, f"/s/{slug}/", method=method)
    assert r.status == 405
    assert r.headers["allow"] == "GET, HEAD"
    assert r.headers["content-type"] == HTML
    assert r.body == SITES_405
    assert b"<h1>Method not allowed</h1>" in r.body
    assert_sites_headers(r.headers)


def test_500_page_carries_the_headers(sites, slug, monkeypatch):
    def boom(self, value):
        raise RuntimeError("boom /private/secret.py")

    monkeypatch.setattr(Layout, "read_slug", boom)
    for method in ("GET", "HEAD"):
        r = asgi_get(sites.app, f"/s/{slug}/", method=method)
        assert r.status == 500
        assert r.headers["content-type"] == HTML
        assert_sites_headers(r.headers)
        assert r.body == (SITES_500 if method == "GET" else b"")
    assert b"boom" not in SITES_500 and b"/private" not in SITES_500


def test_healthz_and_redirect_unchanged(sites, slug):
    r = asgi_get(sites.app, "/healthz")
    assert (r.status, r.headers["content-type"], r.body) == (200, "application/json", b'{"status":"ok"}')
    r = asgi_get(sites.app, f"/s/{slug}?x=1")
    assert (r.status, r.headers["location"], r.body) == (308, f"/s/{slug}/", b"")
    assert_sites_headers(r.headers)


def test_pages_need_no_disk_reads_per_request(sites, slug, monkeypatch):
    def no_disk(*args, **kwargs):
        raise AssertionError("the UI read a file during a request")

    monkeypatch.setattr(pathlib.Path, "read_text", no_disk)
    monkeypatch.setattr(pathlib.Path, "read_bytes", no_disk)
    assert asgi_get(sites.app, "/nope").body == SITES_404
    assert asgi_get(sites.app, "/s/x/", method="POST").body == SITES_405


def test_sites_server_never_imports_the_db_or_the_api():
    code = (
        "import sys, app.sites.main\n"
        "bad = sorted(m for m in sys.modules if m in ('sqlite3', '_sqlite3') "
        "or m == 'app.storage.db' or m == 'app.api' or m.startswith('app.api.'))\n"
        "print(bad)\n"
        "sys.exit(1 if bad else 0)\n"
    )
    p = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr


# Every page is self-contained and well-formed.


@pytest.mark.parametrize("page", [SITES_404, SITES_405, SITES_500], ids=["404", "405", "500"])
def test_error_pages_are_self_contained(page):
    text = page.decode()
    assert offsite_references(text) == []
    parts = parse_page(text)
    names = [tag for tag, _ in parts.tags]
    assert names.count("main") == 1 and names.count("h1") == 1
    assert parts.scripts == []
    assert ('html', {'lang': 'en'}) in parts.tags
    assert ("meta", {"charset": "utf-8"}) in parts.tags
    assert ("meta", {"name": "viewport", "content": "width=device-width, initial-scale=1"}) in parts.tags
    assert ("link", {"rel": "icon", "href": "/agentack-favicon.svg", "type": "image/svg+xml"}) in parts.tags
    assert ("link", {"rel": "icon", "href": "/agentack-icon-192.png", "sizes": "192x192", "type": "image/png"}) in parts.tags
    assert ("link", {"rel": "apple-touch-icon", "href": "/agentack-apple-touch-icon.png"}) in parts.tags
    assert parts.styles == [f"\n{UI_CSS}"]


@pytest.mark.parametrize("page", [SITES_404, SITES_405, SITES_500], ids=["404", "405", "500"])
def test_error_pages_have_decorative_art_and_a_way_home(page):
    text = page.decode()
    svgs = [attrs for tag, attrs in parse_page(text).tags if tag == "svg"]
    assert len(svgs) >= 1 and '<img class="brand-logo" src="/agentack-logo.png"' in text  # illustration, logo
    assert all(attrs.get("aria-hidden") == "true" and attrs.get("focusable") == "false" for attrs in svgs)
    assert '<a class="button" href="/">Go to AgenTack home</a>' in text


def test_home_pages_share_the_hero_terminal_and_steps(sites, api):
    for text, hero in ((asgi_get(sites.app, "/").body.decode(), {"hero", "hero-copy"}), (api.get("/").text, {"ag-hero"})):
        tags = parse_page(text).tags
        classes = [attrs.get("class") for _, attrs in tags]
        assert hero | {"hero-actions", "term", "steps"} <= set(classes)
        assert classes.count("step") == 3
        assert text.count('<span class="t-line') == 5 and '<span class="caret"></span>' in text
        assert all(attrs.get("aria-hidden") == "true" for tag, attrs in tags if tag == "svg")
    home = asgi_get(sites.app, "/").body.decode()
    assert '<a class="button" href="http://localhost:8000/agents/dashboard" data-track="open_dashboard_click">Open the dashboard</a>' in home
    assert '<a class="button ghost" href="http://localhost:8000/agents/docs" data-track="read_api_click">Read the API</a>' in home
    docs = api.get("/agents/docs").text
    assert '<a class="button ghost" href="#reference" data-track="read_api_click">Read the API</a>' in docs
    assert 'id="reference"' in docs
    assert '<a class="button" href="/agents/docs" data-track="read_api_click">Read the API docs</a>' in api.get("/").text


def test_api_home_has_the_agentack_header_and_the_works_today_hero(api):
    text = api.get("/").text
    assert '<body class="ag-home"' in text
    assert '<img src="/agentack-logo.png" alt="AgenTack"' in text
    assert '<link rel="icon" href="/agentack-favicon.svg" type="image/svg+xml">' in text
    assert "Docs</a>" not in text.split("</header>")[0]  # no agent page in the header
    assert '<a href="/connect">' not in text  # no MCP URL in tests: no /connect, so no Connect
    assert ">GitHub</a>" not in text  # no repository configured in tests
    # Signed out by default (the page is cached); header.js switches to Dashboard.
    assert '<a class="ag-pill ag-pill-outline ag-auth ag-out" href="/login">Sign in</a>' in text
    assert '<a class="ag-pill ag-pill-navy ag-auth ag-in" href="/dashboard" data-track="open_dashboard_click">Dashboard</a>' in text
    assert '<a class="ag-pill ag-pill-navy ag-auth ag-out" href="/login">Start free</a>' in text
    assert '<h1 id="ag-title">Ask your agent for a site. Get a live link back.</h1>' in text
    # The unfinished builder is no longer on the first screen: no disabled controls anywhere.
    assert "<textarea" not in text and "disabled" not in text and "ag-box" not in text
    assert "Coming soon" not in text and "soon-band" not in text  # no build URL in tests: no prompt box either
    assert "<script>" not in text and " style=" not in text
    for path in ("/agentack-logo.svg", "/agentack-favicon.svg"):
        r = api.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    # The header's logo: the real one, a transparent PNG sharp at 4x its 36 px height.
    r = api.get("/agentack-logo.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(r.content[20:24], "big") == 144
    assert r.content[25] == 6  # colour type 6: RGBA, so the page shows through


def test_brand_pages_link_png_icons_search_engines_and_phones_can_use(api, sites):
    # Google shows a PNG favicon (a multiple of 48px) more reliably than an SVG one, and phones
    # use the apple-touch-icon. Both are the brand mark, on the product's and the sites' hosts.
    text = api.get("/").text
    assert '<link rel="icon" href="/agentack-icon-192.png" sizes="192x192" type="image/png">' in text
    assert '<link rel="apple-touch-icon" href="/agentack-apple-touch-icon.png">' in text
    for path, size in (("/agentack-icon-192.png", 192), ("/agentack-apple-touch-icon.png", 180)):
        body = FAVICONS[path][0]
        assert body.startswith(b"\x89PNG\r\n\x1a\n"), path
        assert int.from_bytes(body[16:20], "big") == int.from_bytes(body[20:24], "big") == size, path
        for client in (api, sites):
            r = client.get(path)
            assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == body, path


def test_render_page():
    inline = render_page("<Hi & bye>", "<p>x</p>", "inline")
    assert "<title>&lt;Hi &amp; bye&gt; · AgenTack</title>" in inline
    assert "<style>" in inline and 'href="/ui.css"' not in inline
    assert logo_img() in inline and 'src="/agentack-logo.png"' in inline
    # On a site's own host "/" is that site: the logo comes from the AgenTack home instead.
    away = render_page("T", "<p>x</p>", "inline", home_href="https://sites.example.test/")
    assert 'src="https://sites.example.test/agentack-logo.png"' in away
    # In dark mode the white-lettered logo, from the same place.
    assert '<source srcset="/agentack-logo-dark.png" media="(prefers-color-scheme: dark)">' in inline
    assert 'srcset="https://sites.example.test/agentack-logo-dark.png"' in away
    linked = render_page("T", "<p>x</p>", "link", scripts=("/dashboard.js",))
    assert '<link rel="stylesheet" href="/ui.css">' in linked and "<style" not in linked
    assert '<script src="/dashboard.js" defer></script>' in linked
    assert 'name="robots"' not in linked
    assert 'name="robots" content="noindex"' in render_page("T", "", "link", noindex=True)
    with pytest.raises(ValueError):
        render_page("T", "", "external")


def test_stylesheet_is_self_contained_and_accessible():
    assert re.search(r"@import|url\(", UI_CSS, flags=re.I) is None
    # Light and dark, following the device; the .ag-home pages (home, /build, the dashboard)
    # stay light, so the dark colours are set on every other page's body only.
    assert "color-scheme: light dark;" in UI_CSS
    assert "@media (prefers-color-scheme: dark) {\n  body:not(.ag-home) {" in UI_CSS
    assert "prefers-reduced-motion: reduce" in UI_CSS
    assert ":focus-visible" in UI_CSS
    assert "max-width: 42rem" in UI_CSS
    assert "font-size: 1rem" in UI_CSS


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})\s*;", block))


def _rgb(hex_color: str) -> list[int]:
    return [int(hex_color[i : i + 2], 16) for i in (1, 3, 5)]


def _contrast(a: str, b: str) -> float:
    def luminance(hex_color):
        channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


TEXT_PAIRS = [
    ("text", "bg"), ("text", "surface"), ("text", "code-bg"), ("muted", "bg"), ("muted", "surface"),
    ("link", "bg"), ("link", "surface"), ("on-accent", "accent"), ("on-danger", "danger"),
    ("danger", "bg"), ("danger", "surface"), ("success", "bg"), ("success", "surface"),
    ("on-accent", "accent-hover"), ("muted", "code-bg"), ("link", "code-bg"), ("badge-text", "badge-bg"),
    ("get-text", "get-bg"), ("post-text", "post-bg"), ("put-text", "put-bg"), ("delete-text", "delete-bg"),
    ("get-text", "surface"), ("post-text", "surface"), ("put-text", "surface"),
    ("text", "info-bg"), ("link", "info-bg"), ("text", "danger-bg"), ("danger", "danger-bg"),
    ("hero-ink", "hero-base"), ("hero-muted", "hero-base"),
    ("term-text", "term-bg"), ("term-muted", "term-bg"), ("term-ok", "term-bg"), ("term-prompt", "term-bg"),
]
UI_PAIRS = [
    ("border-strong", "bg"), ("focus", "bg"), ("focus", "surface"), ("accent", "bg"),
    ("border-strong", "surface"), ("accent", "surface"), ("term-caret", "term-bg"),
]


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_colour_tokens_meet_wcag_aa(mode):
    tokens = _tokens(_block(UI_CSS, ":root {"))
    if mode == "dark":
        dark = _tokens(_block(UI_CSS, "@media (prefers-color-scheme: dark) {"))
        assert len(dark) >= 12
        tokens = {**tokens, **dark}
    for a, b in TEXT_PAIRS:
        assert _contrast(tokens[a], tokens[b]) >= 4.5, (mode, a, b)
    for a, b in UI_PAIRS:
        assert _contrast(tokens[a], tokens[b]) >= 3.0, (mode, a, b)


def test_hero_text_stays_aa_where_the_aurora_is_brightest():
    # Every aurora blob at full strength over the hero's lightest base colour, in order.
    tokens = _tokens(_block(UI_CSS, ":root {"))
    hero = UI_CSS.split("\n.hero {", 1)[1].split("}", 1)[0]
    base = max([tokens["hero-base"], *re.findall(r"#[0-9a-fA-F]{6}", hero)], key=lambda h: sum(_rgb(h)))
    colour = _rgb(base)
    layers = "".join(re.findall(r"\n\.hero::(?:before|after) \{([^}]*)\}", UI_CSS))
    blobs = re.findall(r"rgba\((\d+), (\d+), (\d+), ([\d.]+)\)", layers)
    assert len(blobs) >= 4
    for *rgb, alpha in blobs:
        colour = [round(float(alpha) * int(c) + (1 - float(alpha)) * b) for c, b in zip(rgb, colour)]
    brightest = "#" + "".join(f"{c:02x}" for c in colour)
    for ink in ("hero-ink", "hero-muted"):
        assert _contrast(tokens[ink], brightest) >= 4.5, (ink, brightest)


def _block(css: str, header: str) -> str:
    """The whole at-rule that starts with header, up to its matching brace."""
    start = css.index(header)
    depth = 0
    for i in range(css.index("{", start), len(css)):
        depth += {"{": 1, "}": -1}.get(css[i], 0)
        if depth == 0:
            return css[start : i + 1]
    raise AssertionError(f"unclosed {header}")


def test_all_motion_waits_for_no_preference():
    calm = UI_CSS.replace(_block(UI_CSS, "@media (prefers-reduced-motion: no-preference)"), "")
    reduce = _block(calm, "@media (prefers-reduced-motion: reduce)")
    assert "animation: none !important;" in reduce and "transition: none !important;" in reduce
    calm = calm.replace(reduce, "")
    assert re.search(r"\b(animation|transition|will-change|scroll-behavior)[\w-]*\s*:", calm) is None


# Landing pages.


def test_sites_home_page(sites):
    r = asgi_get(sites.app, "/")
    assert r.status == 200
    assert r.headers["content-type"] == HTML
    assert_sites_headers(r.headers)
    text = r.body.decode()
    assert "<h1>Static websites, published by AI agents.</h1>" in text
    assert "<code>http://localhost:8001/s/&lt;slug&gt;/</code>" in text
    assert "curl -X POST http://localhost:8000/v1/sites" in text
    assert "Authorization: Bearer $AGENTACK_API_KEY" in text
    assert "agentack create-key --name &lt;label&gt;" in text
    assert '<a href="http://localhost:8000/agents/dashboard" data-track="open_dashboard_click">dashboard</a>' in text
    assert "<script" not in text
    assert offsite_references(text) == []
    head = asgi_get(sites.app, "/", method="HEAD")
    assert (head.status, head.body, head.headers) == (200, b"", r.headers)


def test_sites_home_page_uses_the_configured_urls(settings):
    from dataclasses import replace

    from app.sites.main import create_app

    custom = replace(settings, api_base_url="https://api.example.test/", sites_base_url="https://pages.example.test")
    text = asgi_get(create_app(custom), "/").body.decode()
    assert "curl -X POST https://api.example.test/v1/sites" in text
    assert '<a href="https://api.example.test/agents/dashboard" data-track="open_dashboard_click">' in text
    assert "https://pages.example.test/s/&lt;slug&gt;/" in text


HOSTILE = 'http://x/"><script>alert(1)</script><img src=x onerror=alert(2)>'


def test_landing_pages_escape_every_interpolated_value():
    pages = [
        sites_landing(HOSTILE, HOSTILE),
        api_landing(HOSTILE, HOSTILE, max_body_bytes=1, max_file_bytes=1, max_files=1, max_sites_per_key=1,
                    extensions=["<b>"]),
    ]
    for page in pages:
        text = page.decode()
        assert "<script>alert" not in text and "<img src=x" not in text and "<b>" not in text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text
        assert not [tag for tag, attrs in parse_page(text).tags if any(a.startswith("on") for a in attrs)]


# Favicons: real root URLs (search engines ignore data: URIs), on both hosts.

FAVICON_TYPES = {
    "/favicon.svg": "image/svg+xml",
    "/favicon.png": "image/png",
    "/favicon.ico": "image/x-icon",
    "/apple-touch-icon.png": "image/png",
}


def test_favicon_links_point_at_the_served_files():
    page = render_page("T", "", "link")
    for link in FAVICON_LINKS:
        assert link in page
    assert "data:image" not in page
    hrefs = {attrs["href"] for tag, attrs in parse_page(page).tags if tag == "link"}
    # The agentack-* names: no browser holds an old orange copy of them.
    assert {"/agentack-favicon.svg", "/agentack-icon-192.png", "/agentack-apple-touch-icon.png"} <= hrefs
    assert hrefs <= {*FAVICONS, "/ui.css"}


def test_favicon_files_are_what_they_claim():
    assert FAVICONS["/favicon.svg"][0].startswith(b"<svg")
    for path in ("/favicon.png", "/apple-touch-icon.png"):
        assert FAVICONS[path][0].startswith(b"\x89PNG\r\n\x1a\n")
    # PNG width/height from IHDR: at least 48 and a multiple of 48 for the search favicon.
    width = int.from_bytes(FAVICONS["/favicon.png"][0][16:20], "big")
    assert width >= 48 and width % 48 == 0
    assert FAVICONS["/favicon.ico"][0][:4] == b"\0\0\1\0"


@pytest.mark.parametrize(("path", "content_type"), FAVICON_TYPES.items())
def test_favicons_on_the_sites_host(sites, path, content_type):
    r = sites.get(path)
    assert r.status_code == 200
    assert r.headers["content-type"] == content_type
    assert r.headers["cache-control"] == "public, max-age=604800"
    assert r.content == FAVICONS[path][0]


@pytest.mark.parametrize(("path", "content_type"), FAVICON_TYPES.items())
def test_favicons_on_the_api_host(api, path, content_type):
    r = api.get(path)
    assert r.status_code == 200
    assert r.headers["content-type"] == content_type
    assert r.headers["cache-control"] == "public, max-age=604800"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.content == FAVICONS[path][0]
    head = api.head(path)
    assert head.status_code == 200 and head.content == b""


def test_a_site_without_a_favicon_gets_the_default(sites, slug):
    r = sites.get(f"/s/{slug}/favicon.ico")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/x-icon"
    assert r.content == FAVICONS["/favicon.ico"][0]


def test_a_sites_own_favicon_wins(api, sites, make_key):
    own = b"\0\0\1\0own-icon"
    site = create_site(api, make_key(), **{"index.html": "<h1>hi</h1>", "favicon.ico": own})
    r = sites.get(f"/s/{site['slug']}/favicon.ico")
    assert r.status_code == 200
    assert r.content == own
    assert r.headers["cache-control"] == "no-cache"


def test_the_fallback_is_only_for_favicon_ico(sites, slug):
    assert sites.get(f"/s/{slug}/sub/favicon.ico").status_code == 404
    assert sites.get(f"/s/{slug}/favicon.png").status_code == 404

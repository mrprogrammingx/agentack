"""The API server's fixed HTML routes: exact headers, HEAD, JSON errors, and no change to /v1."""

import pathlib
import re

import pytest
from helpers import asgi_get, auth, offsite_references, parse_page

from app.ui import UI_CSS_BYTES

# Literal copies on purpose: a changed header value in the app must fail here.
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
PAGE_HEADERS = {
    "content-security-policy": CSP,
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "cache-control": "no-store",
}
ROUTES = {
    "/": "text/html; charset=utf-8",
    "/agents/docs": "text/html; charset=utf-8",
    "/ui.css": "text/css; charset=utf-8",
    "/login": "text/html; charset=utf-8",
    "/dashboard": "text/html; charset=utf-8",
    "/agents/login": "text/html; charset=utf-8",
    "/agents/dashboard": "text/html; charset=utf-8",
    "/dashboard.js": "text/javascript; charset=utf-8",
    "/header.js": "text/javascript; charset=utf-8",
}
# The people's pages differ with the email sign-in session cookie (no sign-in flash).
VARY_COOKIE = {"/login", "/dashboard"}
# The public product pages may be cached; everything else is no-store.
PUBLIC_CACHE = {"/": "public, max-age=300", "/agents/docs": "public, max-age=300"}
NOT_FOUND = b'{"error":{"code":"not_found","message":"not found"}}'


def _headers(r) -> dict[str, str]:
    return {k.lower(): v for k, v in r.headers.items()}


@pytest.mark.parametrize(("path", "content_type"), ROUTES.items())
def test_exact_headers(api, path, content_type):
    r = api.get(path)
    assert r.status_code == 200
    cache = PUBLIC_CACHE.get(path, "no-store")
    vary = {"vary": "Cookie"} if path in VARY_COOKIE else {}
    assert _headers(r) == {
        **PAGE_HEADERS, "cache-control": cache, "content-type": content_type, "content-length": str(len(r.content)), **vary
    }
    assert r.content


@pytest.mark.parametrize("path", ROUTES)
def test_head_has_the_same_headers_and_no_body(api, path):
    get, head = api.get(path), api.head(path)
    assert head.status_code == 200
    assert head.content == b""
    assert _headers(head) == _headers(get)


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
@pytest.mark.parametrize("path", ROUTES)
def test_other_methods_get_the_json_405(api, path, method):
    r = api.request(method, path)
    assert r.status_code == 405
    assert r.content == b'{"error":{"code":"method_not_allowed","message":"method not allowed"}}'
    assert r.headers["content-type"] == "application/json"
    assert set(r.headers["allow"].replace(" ", "").split(",")) == {"GET", "HEAD"}
    assert "content-security-policy" not in r.headers


@pytest.mark.parametrize(
    "path",
    ["/dashboard/", "/docs/", "/agents", "/agents/", "/agents/docs/", "/redoc", "/openapi.json", "/favicon.gif",
     "/v1/nope", "/ui.css/", "/index.html"],
)
def test_everything_else_is_still_the_json_404(api, path):
    r = api.get(path)
    assert r.status_code == 404
    assert r.content == NOT_FOUND
    assert _headers(r) == {
        "content-type": "application/json", "content-length": str(len(NOT_FOUND)), "cache-control": "no-store"
    }


BROWSER = {"accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


@pytest.mark.parametrize("path", ["/ffdf", "/agents/", "/index.html", "/some/deep/page", "/favicon.gif"])
def test_a_browser_gets_the_404_page(api, path):
    r = api.get(path, headers=BROWSER)
    assert r.status_code == 404 and r.headers["content-type"] == "text/html; charset=utf-8"
    page = r.text
    assert "<h1>Page not found</h1>" in page and 'name="robots" content="noindex' in page
    assert 'src="/agentack-logo.png"' in page and 'href="/"' in page
    # The pages' strict headers, never cached, and the path is never echoed.
    assert r.headers["content-security-policy"].startswith("default-src 'none'")
    assert r.headers["cache-control"] == "no-store" and r.headers["x-frame-options"] == "DENY"
    assert "zq-lost" not in api.get("/zq-lost/page", headers=BROWSER).text
    assert api.head(path, headers=BROWSER).content == b""


@pytest.mark.parametrize(("method", "path", "headers"), [
    ("GET", "/v1/nope", BROWSER),  # the API's own paths: JSON even in a browser
    ("GET", "/auth/nope", BROWSER),
    ("GET", "/ffdf", {"accept": "application/json"}),  # API clients
    ("GET", "/ffdf", {}),  # curl and friends
    ("POST", "/ffdf", BROWSER),
])
def test_the_api_and_non_browsers_keep_the_json_404(api, method, path, headers):
    r = api.request(method, path, headers=headers)
    assert r.headers["content-type"] == "application/json"
    if r.status_code == 404:
        assert r.content == NOT_FOUND


@pytest.mark.parametrize(("method", "path", "status"), [
    ("GET", "/clients/not-there-yet.svg", 404),  # a file asked for while a deploy is rolling out
    ("GET", "/v1/sites", 401),
    ("POST", "/", 405),
    ("GET", "/connect", 404),  # no MCP URL in the test settings
])
def test_errors_are_never_cached(api, method, path, status):
    # Cloudflare caches 404s for static-looking paths when the origin says nothing, so a
    # logo requested a moment before its deploy stayed "not found" for hours.
    r = api.request(method, path)
    assert r.status_code == status
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("raw", ["//", "//ui.css", "/ui.css%00", "/./ui.css"])
def test_raw_path_variants_are_the_json_404(api, raw):
    # httpx would normalize these; send them exactly as written.
    r = asgi_get(api.app, raw)
    assert (r.status, r.body) == (404, NOT_FOUND)


def test_v1_responses_are_unchanged(api, make_key):
    r = api.get("/v1/healthz")
    assert (r.content, _headers(r)) == (b'{"status":"ok"}', {"content-type": "application/json", "content-length": "15"})
    key = make_key()
    r = api.get("/v1/sites", headers=auth(key))
    assert (r.content, _headers(r)) == (b'{"sites":[]}', {"content-type": "application/json", "content-length": "12"})
    r = api.get("/v1/sites")
    body = b'{"error":{"code":"unauthorized","message":"missing API key"}}'
    assert (r.content, _headers(r)) == (
        body,
        {"content-type": "application/json", "content-length": str(len(body)), "www-authenticate": "Bearer",
         "cache-control": "no-store"},
    )


def test_no_cors_headers_anywhere(api, make_key):
    key = make_key()
    origin = {"Origin": "https://evil.example"}
    responses = [api.get(path, headers=origin) for path in (*ROUTES, "/v1/healthz", "/nope")]
    responses.append(api.get("/v1/sites", headers={**origin, **auth(key)}))
    responses.append(
        api.options("/v1/sites", headers={**origin, "Access-Control-Request-Method": "DELETE",
                                          "Access-Control-Request-Headers": "authorization"})
    )
    for r in responses:
        assert not [h for h in r.headers if h.lower().startswith("access-control-")], r.request.url
        assert "set-cookie" not in r.headers


@pytest.mark.parametrize("path", [p for p, t in ROUTES.items() if t.startswith("text/html")])
def test_html_pages_have_no_inline_code_and_load_nothing_off_origin(api, path):
    text = api.get(path).text
    parts = parse_page(text)
    assert parts.styles == []
    # Executable scripts are external only; JSON-LD data blocks are never run (CSP-safe).
    code = [(a, t) for a, t in parts.scripts if a.get("type") != "application/ld+json"]
    assert all(attrs.get("src") and inline.strip() == "" for attrs, inline in code)
    assert all(not a.get("src") for a, t in parts.scripts if a.get("type") == "application/ld+json")
    for tag, attrs in parts.tags:
        assert not [a for a in attrs if a.lower().startswith("on")], tag
        assert "style" not in attrs, tag
    assert offsite_references(text) == []
    assert '<link rel="stylesheet" href="/ui.css">' in text


def test_stylesheet_body(api):
    assert api.get("/ui.css").content == UI_CSS_BYTES


def _visible_text(html: str) -> str:
    """The page's text with tags removed and whitespace collapsed, as a reader sees it."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_old_docs_address_moves_permanently_to_the_agents_docs(api):
    for method in ("GET", "HEAD"):
        r = api.request(method, "/docs", follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (301, "/agents/docs")
    assert api.get("/docs").url.path == "/agents/docs"


def test_agent_login_and_dashboard_are_one_page(api):
    login, dashboard = api.get("/agents/login").text, api.get("/agents/dashboard").text
    assert login == dashboard
    assert 'data-login-path="/agents/login" data-dashboard-path="/agents/dashboard"' in login
    # The agent sign-in is the API key form only: no guest button, nothing folded away.
    assert 'id="guest"' not in login and "<details" not in login
    assert '<h2 id="signin-title">Sign in</h2>' in login
    assert "Welcome! Paste your API key. It starts with <code>ap_</code>." in login
    # The people's pages are a different page with their own two addresses.
    assert "data-login-path" not in api.get("/dashboard").text.replace('data-login-path="/login"', "")


def test_login_and_dashboard_for_people_are_one_light_page(api):
    login, dashboard = api.get("/login").text, api.get("/dashboard").text
    assert login == dashboard
    assert 'data-login-path="/login" data-dashboard-path="/dashboard"' in login
    # The light AgenTack look and header, like the home page.
    assert '<body class="ag-home ag-app ag-dash"' in login
    assert '<img src="/agentack-logo.png" alt="AgenTack"' in login
    assert '<a class="ag-pill ag-pill-navy ag-auth ag-out" href="/login">Start free</a>' in login
    # The only agent link is the footer's "For developers", marked for developers.
    assert 'data-words="people"' in login
    assert login.replace('<a href="/agents/docs" data-audience="developers">For developers</a>', "").count("/agents/") == 0
    assert '<h2 id="signin-title">Welcome to AgenTack</h2>' in login
    # Email sign-in is shown but not live yet.
    assert '<button type="button" class="secondary email-button" disabled aria-disabled="true">' in login
    assert '<span class="soon-pill">Coming soon</span>' in login
    # The agent page keeps its dark look.
    agents = api.get("/agents/login").text
    assert "ag-app" not in agents and '<section id="dash-hero" class="hero hero-compact" data-signed-out>' in agents


def test_docs_page_content(api):
    text = api.get("/agents/docs").text
    assert "<code>http://localhost:8000</code>" in text
    assert "Authorization: Bearer ap_…" in text
    for method, path in [("POST", "/v1/sites"), ("GET", "/v1/sites"), ("GET", "/v1/sites/{id}"),
                         ("PUT", "/v1/sites/{id}"), ("DELETE", "/v1/sites/{id}")]:
        pill = f'<code class="method method-{method.lower()}">{method}</code>'
        assert f"<tr><td>{pill}</td><td><code>{path}</code></td>" in text
    for limit in ("5 MiB per request body", "1 MiB per file", "100 files per site", "10 sites per key"):
        assert limit in _visible_text(text)
    for ext in ("html", "css", "js", "svg", "png", "jpg", "jpeg", "webp", "ico", "txt", "json"):
        assert f"<code>{ext}</code>" in text
    assert 'href="/agents/dashboard"' in text and 'href="/dashboard"' not in text
    assert 'href="http://localhost:8001/"' in text
    # Only JSON-LD data blocks, which browsers never run.
    assert "<script" not in re.sub(r'<script type="application/ld\+json">.*?</script>', "", text)


def test_endpoint_table_keeps_method_and_path_on_one_line(api):
    text = api.get("/agents/docs").text
    assert '<div class="table-wrap"><table class="endpoints">' in text
    css = UI_CSS_BYTES.decode()
    rule = css.split(".endpoints td:nth-child(-n + 2),\n.endpoints td:nth-child(-n + 2) code {", 1)[1].split("}", 1)[0]
    assert "white-space: nowrap;" in rule
    assert "overflow-wrap: normal;" in rule
    assert ".table-wrap {\n  margin: 0 0 1rem;\n  overflow-x: auto;\n}" in css


def test_pages_need_no_disk_reads_per_request(api, monkeypatch):
    def no_disk(*args, **kwargs):
        raise AssertionError("a page read a file during a request")

    monkeypatch.setattr(pathlib.Path, "read_text", no_disk)
    monkeypatch.setattr(pathlib.Path, "read_bytes", no_disk)
    for path in ROUTES:
        assert api.get(path).status_code == 200


# The home page's demo video: whole, in ranges (Safari asks for video in pieces), and its poster.
def test_demo_video_whole_and_head(api):
    from app.ui import DEMO_VIDEO_BYTES

    r = api.get("/agentack-demo.mp4")
    assert r.status_code == 200
    assert r.headers["content-type"] == "video/mp4"
    assert r.headers["accept-ranges"] == "bytes"
    assert r.headers["content-length"] == str(len(DEMO_VIDEO_BYTES))
    assert r.content == DEMO_VIDEO_BYTES
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-content-type-options"] == "nosniff"
    head = api.head("/agentack-demo.mp4")
    assert head.status_code == 200 and head.content == b""
    assert head.headers["content-length"] == str(len(DEMO_VIDEO_BYTES))


@pytest.mark.parametrize(
    ("header", "first", "last"),
    [("bytes=0-1", 0, 1), ("bytes=100-", 100, None), ("bytes=-10", None, None), ("bytes=5-999999999", 5, None)],
)
def test_demo_video_ranges(api, header, first, last):
    from app.ui import DEMO_VIDEO_BYTES

    size = len(DEMO_VIDEO_BYTES)
    if first is None:
        first = size - 10
    if last is None:
        last = size - 1
    r = api.get("/agentack-demo.mp4", headers={"Range": header})
    assert r.status_code == 206
    assert r.headers["content-range"] == f"bytes {first}-{last}/{size}"
    assert r.headers["content-length"] == str(last - first + 1)
    assert r.content == DEMO_VIDEO_BYTES[first : last + 1]


@pytest.mark.parametrize("header", ["bytes=999999999-", "bytes=10-5", "bytes=-0"])
def test_demo_video_unsatisfiable_range(api, header):
    from app.ui import DEMO_VIDEO_BYTES

    r = api.get("/agentack-demo.mp4", headers={"Range": header})
    assert r.status_code == 416
    assert r.headers["content-range"] == f"bytes */{len(DEMO_VIDEO_BYTES)}"
    assert r.content == b""


@pytest.mark.parametrize("header", ["items=0-1", "bytes=0-1,5-9", "bytes=a-b"])
def test_demo_video_unusable_range_sends_whole_file(api, header):
    from app.ui import DEMO_VIDEO_BYTES

    r = api.get("/agentack-demo.mp4", headers={"Range": header})
    assert r.status_code == 200 and r.content == DEMO_VIDEO_BYTES


def test_demo_poster(api):
    from app.ui import DEMO_POSTER_BYTES

    r = api.get("/agentack-demo-poster.jpg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content == DEMO_POSTER_BYTES and DEMO_POSTER_BYTES[:3] == b"\xff\xd8\xff"


def test_large_demo_poster_is_served_and_offered_by_srcset(api):
    from app.ui import DEMO_POSTER_LARGE_BYTES

    r = api.get("/agentack-demo-poster-1920.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.content == DEMO_POSTER_LARGE_BYTES and DEMO_POSTER_LARGE_BYTES[:3] == b"\xff\xd8\xff"
    assert len(DEMO_POSTER_LARGE_BYTES) < 160_000
    page = api.get("/").text
    if 'class="ag-demo"' in page:
        assert "/agentack-demo-poster-1920.jpg 1920w" in page


def test_vertical_demo_video_answers_ranges(api):
    from app.ui import DEMO_VERTICAL_BYTES

    size = len(DEMO_VERTICAL_BYTES)
    r = api.get("/agentack-demo-vertical.mp4", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == DEMO_VERTICAL_BYTES[10:20]
    assert r.headers["content-range"] == f"bytes 10-19/{size}" and r.headers["accept-ranges"] == "bytes"
    whole = api.head("/agentack-demo-vertical.mp4")
    assert whole.status_code == 200 and whole.headers["content-length"] == str(size)
    assert whole.headers["content-type"] == "video/mp4"


def test_vertical_demo_poster_is_small(api):
    from app.ui import DEMO_VERTICAL_POSTER_BYTES

    r = api.get("/agentack-demo-vertical-poster.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.content == DEMO_VERTICAL_POSTER_BYTES and DEMO_VERTICAL_POSTER_BYTES[:3] == b"\xff\xd8\xff"
    assert len(DEMO_VERTICAL_POSTER_BYTES) < 80_000

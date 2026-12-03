"""Build with AI (/build): the page, its script and CSP, the links to it, the Privacy
section, and the AGENTACK_BUILD_URL / AGENTACK_BUILD_PROVIDERS settings."""

from __future__ import annotations

import html
from dataclasses import replace

import pytest
from helpers import BROWSER_BASE_URL, parse_page, same_origin_or_data
from starlette.testclient import TestClient
from test_email_login import SAME, FakeMailer, sign_in
from test_trial_keys import SALT, clock  # noqa: F401 (fixtures)

from app import config
from app.api.main import create_app as create_api
from app.api.pages import PAGE_CSP
from app.ui import HEADER_JS_URL

BUILD = "https://build.example.com"
PROVIDERS = "Google (Gemini) & <OpenRouter>"


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


def client_for(settings, clock, mailer, base_url="http://localhost:8000"):
    return TestClient(create_api(settings, clock=clock, mailer=mailer), base_url=base_url, raise_server_exceptions=False)


@pytest.fixture
def build_settings(settings):
    return replace(settings, ip_hash_salt=SALT, build_url=BUILD, build_providers=PROVIDERS)


@pytest.fixture
def on(build_settings, clock, mailer):
    with client_for(build_settings, clock, mailer) as c:
        yield c


@pytest.fixture
def off(settings, clock, mailer):
    with client_for(replace(settings, ip_hash_salt=SALT), clock, mailer) as c:
        yield c


def test_without_a_build_url_there_is_no_page_and_no_link(off):
    assert off.get("/build").status_code == 404
    assert off.get("/build.js").status_code == 404
    assert off.get("/qr.js").status_code == 404
    for path in ("/", "/dashboard", "/privacy"):
        page = off.get(path).text
        assert "/build" not in page.replace("/build.js", ""), path
        assert "Build with AI" not in page, path
    home = off.get("/").text
    # No builder: no prompt box and no "Coming soon"; using your own agent is the first screen.
    assert "Coming soon" not in home and "soon-band" not in home and 'id="home-form"' not in home
    assert "/compose.js" not in home and off.get("/compose.js").status_code == 404


def test_the_page_is_light_noindex_and_runs_only_its_own_script(on):
    r = on.get("/build")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    parts = parse_page(r.text)
    scripts = [attrs.get("src") for attrs, text in parts.scripts]
    # The header's sign-in state (in <head>, not deferred), then the QR code encoder
    # (deferred scripts run in order), then the page's own.
    assert scripts == [HEADER_JS_URL, "/qr.js", "/build.js"]
    assert all(text.strip() == "" for _, text in parts.scripts)  # no inline script
    assert not parts.styles
    assert all(not name.startswith("on") for _, attrs in parts.tags for name in attrs)
    assert all(same_origin_or_data(attrs.get("src")) for tag, attrs in parts.tags if tag in ("img", "script"))
    assert '<meta name="robots" content="noindex">' in r.text
    assert 'class="ag-home ag-app ag-build"' in r.text
    assert f'data-build-url="{BUILD}"' in r.text
    # Signed out: the sign-in card first, the chat hidden.
    assert '<div id="build-signin" class="signin-host">' in r.text and '<div class="card signin-card">' in r.text
    assert '<div id="build-chat" class="build-studio" hidden>' in r.text
    for words in ("5 to 10 minutes", "you can leave and come back", "Never type personal or secret information"):
        assert words in r.text
    assert 'id="build-message"' in r.text and 'id="build-send"' in r.text
    # The build service takes messages of up to 4000 characters (agentack-agents BuildRequest).
    assert 'maxlength="4000"' in r.text and 'data-max-chars="4000"' in r.text
    # "Your builds" (GET /v1/chats), filled by build.js, hidden until there is one.
    assert '<section id="build-history" class="build-history" aria-labelledby="build-history-title" hidden>' in r.text
    assert 'id="build-chats"' in r.text and '<button type="button" id="build-more" class="build-ghost" hidden>' in r.text
    # The split view: the chat, then the preview with its sandboxed frame (no src until a draft).
    assert '<div id="build-chat" class="build-studio" hidden>' in r.text
    assert '<section id="build-preview" class="build-preview" aria-label="Preview" hidden>' in r.text
    frames = [attrs for tag, attrs in parts.tags if tag == "iframe"]
    assert frames == [{"id": "build-frame", "title": "Preview of your site", "sandbox": "allow-scripts allow-forms allow-popups",
                       "referrerpolicy": "no-referrer", "hidden": None}]
    assert "allow-same-origin" not in r.text and "srcdoc" not in r.text
    for words in ('id="build-width-desktop"', 'id="build-width-phone"', 'aria-pressed="true"', 'id="build-page"',
                  'id="build-reload"', 'id="build-open"', 'id="build-view-chat"', 'id="build-view-preview"'):
        assert words in r.text, words
    # Photos: 3, PNG / JPEG / WebP, 6 MB in all; metadata removed, part of the public site.
    assert ('<input type="file" id="build-photo-input" class="visually-hidden" accept="image/png,image/jpeg,image/webp" '
            'multiple tabindex="-1" aria-hidden="true">') in r.text
    assert 'data-max-photos="3" data-max-photo-bytes="6000000"' in r.text
    for words in ("up to 3 and 6 MB in all", "Photos lose their metadata", "part of your public site"):
        assert words in r.text, words
    # The prompt box: the photo button (an inline image-plus icon, no icon font or CDN) and
    # the round send arrow; the chat column docks it at the bottom.
    buttons = {attrs.get("id"): attrs for tag, attrs in parts.tags if tag == "button"}
    assert buttons["build-photo-add"]["aria-label"] == "Add photos" and buttons["build-photo-add"]["class"] == "composer-icon"
    assert buttons["build-send"] == {"type": "submit", "id": "build-send", "class": "composer-send", "aria-label": "Send"}
    assert '<form id="build-form" class="composer" method="post" novalidate>' in r.text
    assert r.text.index('id="build-log"') < r.text.index('class="build-dock"') < r.text.index('id="build-form"')
    # (The header's Menu and the sign-in card's developers' disclosure are the page's only <details>.)
    after_header = r.text.split("</header>", 1)[1]
    assert "Choose Files" not in r.text and after_header.count("<details") == 1
    assert '<details class="key-signin" data-audience="developers">' in after_header
    # One heading, the limits as a pill, the Privacy Policy link kept.
    assert r.text.count("<h1") == 1 and '<h1 id="build-title" class="build-title">Build with AI</h1>' in r.text
    assert '<p id="build-limits" data-clarity-mask="True" class="build-pill" hidden></p>' in r.text
    assert 'href="/privacy#builder">Privacy Policy</a>' in r.text
    assert 'data-sites-frame="http://localhost:8001"' in r.text  # path mode: the sites host
    assert "build-steps" not in r.text  # the progress feed replaced the stage pills
    for path in ("/build.js", "/qr.js"):
        js = on.get(path)
        assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript"), path
        assert js.headers["content-security-policy"] == PAGE_CSP, path
    # The live site's card and the preview bar's QR button and popover, filled by build.js;
    # the address bar has its own element, the preview's words sit under the frame.
    assert '<section id="build-site" class="build-site-card" aria-label="Your site is live" hidden></section>' in r.text
    assert r.text.index('id="build-log"') < r.text.index('id="build-site"') < r.text.index('id="build-status"')
    assert buttons["build-qr"]["aria-controls"] == "build-qr-pop" and "hidden" in buttons["build-qr"]
    assert r.text.index('id="build-qr"') < r.text.index('id="build-open"')
    assert '<div id="build-qr-pop" class="build-qr-pop" role="dialog" aria-label="QR code for your site" hidden></div>' in r.text
    assert '<p id="build-address" class="build-address"></p>' in r.text
    assert '<p id="build-preview-note" class="build-preview-note" aria-live="polite"></p>' in r.text
    assert r.text.index('id="build-frame"') < r.text.index('id="build-preview-note"')


def test_only_the_build_page_may_connect_to_frame_and_show_blobs(on):
    csp = on.get("/build").headers["content-security-policy"]
    # Path mode (no AGENTACK_SITES_DOMAIN): every site lives on the sites host.
    assert csp == (
        PAGE_CSP.replace("connect-src 'self';", f"connect-src 'self' {BUILD}; frame-src {BUILD} http://localhost:8001;")
        .replace("img-src 'self' data:;", "img-src 'self' data: blob:;")
    )
    assert "script-src 'self';" in csp and "frame-ancestors 'none'" in csp and "default-src 'none'" in csp
    assert "child-src" not in csp and "unsafe" not in csp
    for path in ("/", "/dashboard", "/login", "/privacy", "/agents/dashboard", "/dashboard.js", "/build.js", "/qr.js"):
        other = on.get(path).headers["content-security-policy"]
        assert BUILD not in other and "frame-src" not in other and "blob:" not in other, path
    assert BUILD not in on.get("/v1/healthz").headers.get("content-security-policy", "")
    r = on.get("/build")
    assert r.headers["x-frame-options"] == "DENY"  # /build itself still can't be framed


def test_with_site_subdomains_the_frame_source_is_the_sites_wildcard(build_settings, clock, mailer):
    settings = replace(build_settings, sites_base_url="https://sites.example.com", sites_domain="example.com")
    with client_for(settings, clock, mailer) as c:
        r = c.get("/build")
        assert f"frame-src {BUILD} https://*.example.com;" in r.headers["content-security-policy"]
        assert 'data-sites-frame="https://*.example.com"' in r.text


def test_a_build_url_with_a_path_allows_only_its_origin(build_settings, clock, mailer):
    with client_for(replace(build_settings, build_url="https://example.com/builder"), clock, mailer) as c:
        csp = c.get("/build").headers["content-security-policy"]
        assert "connect-src 'self' https://example.com;" in csp
        assert 'data-build-url="https://example.com/builder"' in c.get("/build").text


def test_a_signed_in_browser_starts_on_the_chat(build_settings, clock, mailer):
    with client_for(build_settings, clock, mailer, BROWSER_BASE_URL) as web:
        sign_in(web, mailer)
        r = web.get("/build")
        assert r.headers["vary"] == "Cookie"
        assert '<div id="build-signin" class="signin-host" hidden>' in r.text
        assert '<div id="build-chat" class="build-studio">' in r.text and "Loading…" in r.text
        assert web.post("/v1/build-tokens", headers=SAME).status_code == 201


def test_home_dashboard_and_header_link_to_build(on):
    home = on.get("/").text
    assert '<a href="/build">Build with AI</a>' in home  # header
    assert 'id="home-form"' in home and "Coming soon" not in home
    dashboard = on.get("/dashboard").text
    assert 'id="build-card"' in dashboard and '<a class="button" href="/build">Build with AI</a>' in dashboard
    assert 'id="build-card"' not in on.get("/agents/dashboard").text


def test_privacy_says_what_the_builder_sends_where(on):
    page = on.get("/privacy").text
    text = html.unescape(page)
    assert 'id="builder"' in page
    assert PROVIDERS in text and html.escape(PROVIDERS) in page  # escaped, named
    for words in (
        "AgenTack’s build service",
        "Free tiers of these providers may use what they receive to improve their models",
        "Never type personal or secret information into the builder",
        "Build tokens",
        # Photos: to the build service only; the providers get the place, size and role.
        "Photos you add",
        "removes their metadata",
        "publishes them as part of your site",
        "the original photos you sent are never stored or logged",
        "The AI model providers do not receive the photos themselves",
        "A preview link works for 30 minutes",
    ):
        assert words in text, words


def test_privacy_without_named_providers_still_reads_well(build_settings, clock, mailer):
    with client_for(replace(build_settings, build_providers=""), clock, mailer) as c:
        text = html.unescape(c.get("/privacy").text)
        assert "sends them to its AI model providers to plan" in text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("", ""), ("https://build.example.com/", "https://build.example.com"), ("http://localhost:8010", "http://localhost:8010"),
     ("https://example.com/a/b", "https://example.com/a/b")],
)
def test_the_build_url_setting(monkeypatch, raw, expected):
    monkeypatch.setenv("AGENTACK_BUILD_URL", raw)
    assert config.load_settings().build_url == expected


@pytest.mark.parametrize(
    "raw", ["build.example.com", "ftp://example.com", "https://example.com; script-src *", "https://a.example, https://b",
            "https://example.com/?x=1", "https://exa mple.com", "javascript:alert(1)"],
)
def test_a_bad_build_url_stops_the_start(monkeypatch, raw):
    monkeypatch.setenv("AGENTACK_BUILD_URL", raw)
    with pytest.raises(ValueError, match="AGENTACK_BUILD_URL"):
        config.load_settings()


def test_the_providers_setting_is_plain_text(monkeypatch):
    monkeypatch.setenv("AGENTACK_BUILD_PROVIDERS", "  Google (Gemini)   and OpenRouter ")
    assert config.load_settings().build_providers == "Google (Gemini) and OpenRouter"
    monkeypatch.setenv("AGENTACK_BUILD_PROVIDERS", "x" * 201)
    with pytest.raises(ValueError):
        config.load_settings()


def test_the_home_page_prompt_box_hands_over_to_build(on):
    r = on.get("/")
    home = r.text
    # The first screen: the headline, then the prompt box; using your own agent right under it.
    assert '<h1 id="ag-title">Build a website by describing it</h1>' in home and home.count("<h1") == 1
    assert home.index('class="ag-hero ag-hero-build"') < home.index('id="home-form"') < home.index('class="section agent-band"')
    assert '<p class="eyebrow">Or use your own agent</p>' in home
    assert '<h2 id="agent-title">Ask your agent for a site. Get a live link back.</h2>' in home
    # The box: + bottom left, the send arrow bottom right; no mic, no "Build ▾".
    assert '<form id="home-form" class="composer" method="post" novalidate data-max-chars="4000" ' in home
    parts = parse_page(home)
    buttons = {attrs.get("id"): attrs for tag, attrs in parts.tags if tag == "button" and attrs.get("id")}
    assert buttons["home-photo-add"]["aria-label"] == "Add photos" and buttons["home-send"]["aria-label"] == "Send"
    assert "Voice" not in home and "ag-mode" not in home and "▾" not in home
    assert 'aria-disabled="true"' not in home and "Coming soon" not in home
    assert '<textarea id="home-message" data-clarity-mask="True"' in home
    # Its own script is /compose.js (after the header's /header.js); no inline script, and the home page's CSP is unchanged
    # (data: thumbnails, no blob:, no build service).
    assert [attrs.get("src") for attrs, _ in parts.scripts if attrs.get("src")] == [HEADER_JS_URL, "/compose.js"]
    assert all(text.strip() == "" for attrs, text in parts.scripts if attrs.get("type") != "application/ld+json")
    assert r.headers["content-security-policy"] == PAGE_CSP and "form-action 'none'" in PAGE_CSP
    js = on.get("/compose.js")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    assert js.headers["content-security-policy"] == PAGE_CSP
    # It hands over under the same names build.js reads.
    from app.ui.pages import BUILD_HANDOFF_DB, BUILD_HANDOFF_KEY

    build_js = on.get("/build.js").text
    for name in (BUILD_HANDOFF_KEY, BUILD_HANDOFF_DB):
        assert f'"{name}"' in js.text and f'"{name}"' in build_js, name
    # The sign-in card can say a request waits for sign-in.
    assert 'id="build-signin-note" class="hint" hidden' in on.get("/build").text


def test_the_home_page_shows_the_demo_video_under_the_prompt_box(on, off):
    home = on.get("/").text
    parts = parse_page(home)
    videos = [attrs for tag, attrs in parts.tags if tag == "video"]
    assert len(videos) == 1
    video = videos[0]
    # Never plays by itself (it has sound), loads nothing until asked, and has the browser's controls.
    assert "controls" in video and "autoplay" not in video and "muted" not in video
    from app.ui.pages import CLEAR_POSTER

    # Its poster is a clear pixel: the real one is the <picture> under it (below).
    assert video.get("preload") == "none" and video.get("poster") == CLEAR_POSTER
    assert CLEAR_POSTER.startswith("data:image/gif;base64,")
    assert "img-src 'self' data:" in on.get("/").headers["content-security-policy"]
    # Phones get the vertical cut first; every other screen (and a browser without
    # <source media>) the wide one.
    sources = [(a.get("src"), a.get("media")) for tag, a in parts.tags if tag == "source" and "src" in a]
    assert sources == [("/agentack-demo-vertical.mp4", "(max-width: 40rem)"), ("/agentack-demo.mp4", None)]
    # A video has one poster attribute, so the poster is a <picture> under it: one image per
    # screen, the vertical one under the same breakpoint as the vertical video.
    pictures = [(a.get("srcset"), a.get("media")) for tag, a in parts.tags if tag == "source" and "srcset" in a]
    assert pictures == [("/agentack-demo-vertical-poster.jpg", "(max-width: 40rem)")]
    imgs = [a for tag, a in parts.tags if tag == "img" and a.get("src") == "/agentack-demo-poster.jpg"]
    assert len(imgs) == 1 and imgs[0]["alt"] == "" and imgs[0]["loading"] == "lazy"
    # Right under the prompt box, before using your own agent.
    assert home.index('id="home-form"') < home.index('class="ag-demo"') < home.index("Or use your own agent")
    # Its files come from this host, which the page's CSP allows for media.
    assert "media-src 'self'" in on.get("/").headers["content-security-policy"]
    for path in ("/agentack-demo.mp4", "/agentack-demo-vertical.mp4"):
        assert on.get(path, headers={"Range": "bytes=0-1"}).status_code == 206, path
    for path in ("/agentack-demo-poster.jpg", "/agentack-demo-vertical-poster.jpg"):
        assert on.get(path).headers["content-type"] == "image/jpeg", path
    # Without a builder there is no prompt box, so no demo of it either.
    assert 'class="ag-demo"' not in off.get("/").text

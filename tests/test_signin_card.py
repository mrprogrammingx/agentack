"""The people's sign-in card on /login and /build, every Privacy link, and the logo on the
sites' error pages."""

from __future__ import annotations

import re
from dataclasses import replace
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest
from helpers import asgi_get
from starlette.testclient import TestClient
from test_build_page import BUILD, client_for, mailer  # noqa: F401 (fixture)
from test_trial_keys import SALT, clock  # noqa: F401 (fixture)

from app.sites.main import create_app as create_sites
from app.ui import DASHBOARD_JS_BYTES, FAVICONS


@pytest.fixture
def full_settings(settings):
    """Free keys, email sign-in (the FakeMailer) and the builder all on."""
    return replace(
        settings, ip_hash_salt=SALT, build_url=BUILD, turnstile_site_key="site-key-for-tests",
        turnstile_secret_key="secret-for-tests",
    )


@pytest.fixture
def web(full_settings, clock, mailer):  # noqa: F811
    with client_for(full_settings, clock, mailer) as c:
        yield c


def test_build_leads_with_the_guest_then_email_then_the_api_key(web):
    page = web.get("/build").text
    card = page.split('<div id="build-signin" class="signin-host">', 1)[1].split('<div id="build-chat"', 1)[0]
    guest = card.index('<a class="button guest-button" id="build-guest" href="http://localhost:8001/guest?next=build">'
                       "Try as a guest</a>")
    email = card.index('href="/login?next=build#email"')
    key = card.index('<details class="key-signin" data-audience="developers">')
    assert guest < email < key
    assert 'href="/login?next=build#key-signin"' in card
    # The guest's limits are plain on the card, and what a guest may build sits right under
    # the guest button, before the other ways in (not after the developers' disclosure).
    assert "Guest sites stay online for 1 hour, up to 3 sites." in card
    note = card.index("Guests can use the builder too: each build becomes one of your guest sites.")
    assert guest < note < email
    assert "When guest building is paused" not in card
    # build.js still finds the note for a request handed over from the home page.
    assert '<p id="build-signin-note" class="hint" hidden>' in card


def test_login_and_build_use_the_same_card(web):
    login, build = web.get("/login").text, web.get("/build").text
    for page in (login, build):
        assert page.count('<div class="signin-stage">') == 1
        assert '<span class="signin-mark" aria-hidden="true"><img src="/agentack-icon-192.png" alt="" width="44" height="44">' in page
        assert "Welcome to AgenTack</h2>" in page and '<p class="signin-or"><span>or</span></p>' in page
        assert '<div class="signin-options">' in page
    # On /login the email form is the real one, a soft field with a mail icon.
    assert '<span class="soft-field"><svg class="icon"' in login and 'id="email" data-clarity-mask="True" type="email"' in login
    assert login.index('id="guest"') < login.index('id="email-start"') < login.index('id="key-signin"')


def test_the_icon_tile_is_served_by_the_api_host(web):
    r = web.get("/agentack-icon-192.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_the_dashboard_goes_back_to_build_only_for_the_fixed_value():
    js = DASHBOARD_JS_BYTES.decode()
    assert 'new URLSearchParams(location.search).get("next") === "build"' in js
    assert 'const BUILD_PATH = "/build";' in js and "location.replace(BUILD_PATH);" in js
    # Nothing from the address becomes a place to go.
    assert not re.search(r"location\.(replace|assign)\((?!BUILD_PATH|api )", js.replace("location.replace(path", ""))


# 1: Privacy always goes to AgenTack's own page.

API_PAGES = (
    "/", "/build", "/login", "/dashboard", "/connect", "/pricing", "/security", "/about", "/terms", "/privacy",
    "/personal-website", "/cv-portfolio", "/publish-ai-website", "/agents/docs", "/agents/login", "/agents/mcp",
    "/no-such-page",
)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text = ""

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href") or "", ""

    def handle_data(self, data):
        if self._href is not None:
            self._text += data

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, self._text.strip()))
            self._href = None


def _privacy_links(page: str) -> list[str]:
    parser = _Links()
    parser.feed(page)
    return [href for href, text in parser.links if "privacy" in text.lower()]


def test_every_privacy_link_is_agentacks_own_page(web, full_settings):
    api_host = urlsplit(full_settings.api_base_url).netloc
    seen = 0
    for path in API_PAGES:
        for href in _privacy_links(web.get(path).text):
            parts = urlsplit(href)
            assert parts.netloc in ("", api_host) and parts.path == "/privacy", (path, href)
            assert parts.fragment in ("", "builder"), (path, href)
            seen += 1
    with TestClient(create_sites(full_settings), base_url=full_settings.sites_base_url) as sites:
        for path in ("/", "/guest", "/no-such-page"):
            for href in _privacy_links(sites.get(path).text):
                parts = urlsplit(href)
                assert parts.netloc in ("", api_host) and parts.path == "/privacy", (path, href)
                seen += 1
    assert seen > len(API_PAGES)  # the footer on every page, and the prompt notes and terms lines


# 6: the logo on the sites' error pages.


def _csp_allows_image(csp: str, src: str, page_origin: str) -> bool:
    directives = {p.split(" ", 1)[0]: p.split(" ", 1)[1:] for p in (d.strip() for d in csp.split(";")) if p}
    sources = directives.get("img-src") or directives.get("default-src")
    if sources is None:
        return True  # no image rule: any image may load
    allowed = sources[0].split() if sources else []
    parts = urlsplit(src)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else page_origin
    return ("'self'" in allowed and origin == page_origin) or f"{parts.scheme}:" in allowed or origin in allowed


@pytest.mark.parametrize("sites_mode", ["subdomain"], indirect=True)
def test_the_error_pages_logo_is_allowed_by_their_csp_and_served(settings, sites_mode):
    app = create_sites(settings)
    site_host = "no-such-site." + urlsplit(settings.sites_base_url).hostname
    for path, host in (("/no-such-page", urlsplit(settings.sites_base_url).netloc), ("/", site_host)):
        r = asgi_get(app, path, headers={"host": host})
        assert r.status == 404
        csp = r.headers["content-security-policy"]
        page = r.body.decode()
        srcs = re.findall(r'<(?:img|source)[^>]* (?:src|srcset)="([^"]+)"', page)
        assert srcs, page[:400]
        for src in srcs:
            assert _csp_allows_image(csp, src, f"http://{host}"), (csp, src)
            # And the sites host itself serves it.
            assert urlsplit(src).path in FAVICONS
            served = asgi_get(app, urlsplit(src).path, headers={"host": urlsplit(src).netloc or host})
            assert served.status == 200 and served.headers["content-type"] == "image/png"


class _Text(HTMLParser):
    """The page as a visitor meets it: headings, and text outside hidden parts. An element
    with the hidden attribute or the visually-hidden class (screen readers only) and all
    its children count as not on screen."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, bool]] = []
        self.h1: list[tuple[str, bool]] = []  # (text, shown on screen)
        self.shown_text: list[str] = []
        self._h1_text: list[str] | None = None

    def _shown(self) -> bool:
        return not any(hidden for _, hidden in self.stack)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        hidden = "hidden" in a or "visually-hidden" in (a.get("class") or "").split() or tag in ("script", "style", "title", "head")
        if tag == "h1":
            self._h1_text = []
            self._h1_shown = self._shown() and not hidden
        if tag not in self.VOID:
            self.stack.append((tag, hidden))

    def handle_endtag(self, tag):
        if tag == "h1" and self._h1_text is not None:
            self.h1.append(("".join(self._h1_text).strip(), self._h1_shown))
            self._h1_text = None
        while self.stack:
            if self.stack.pop()[0] == tag:
                break

    def handle_data(self, data):
        if self._h1_text is not None:
            self._h1_text.append(data)
        if self._shown() and data.strip():
            self.shown_text.append(data.strip())


def _read(page: str) -> _Text:
    reader = _Text()
    reader.feed(page)
    return reader


def _main(page: str) -> str:
    return page.split("<main", 1)[1].split("</main>", 1)[0]


def test_signed_out_the_sign_in_card_is_the_page_not_the_dashboard(web):
    """/login and /dashboard signed out: one <h1>, for screen readers ("Sign in to
    AgenTack"), the card's "Welcome to AgenTack" as the visible title, and nothing on
    screen that calls the page a dashboard; the tab says Sign in."""
    for path in ("/login", "/dashboard"):
        page = web.get(path).text
        seen = _read(_main(page))
        assert seen.h1 == [("Sign in to AgenTack", False)], path
        assert "Dashboard" not in seen.shown_text, path
        assert not any(t.startswith("Publish, update and share") for t in seen.shown_text), path
        assert "Welcome to AgenTack" in seen.shown_text, path
        assert "<title>Sign in · AgenTack</title>" in page, path


def test_signed_in_start_shows_the_dashboard_heading_and_title(full_settings, clock, mailer):  # noqa: F811
    """A browser with a session cookie gets the signed-in start: the visible Dashboard
    <h1> and its line, the tab titled Dashboard, still one <h1>."""
    from app.ui.pages import signed_in_start

    with client_for(full_settings, clock, mailer) as c:
        page = signed_in_start(c.get("/login").content).decode()
    seen = _read(_main(page))
    assert seen.h1 == [("Dashboard", True)]
    assert "Publish, update and share the sites you and your agents make." in seen.shown_text
    assert "<title>Dashboard · AgenTack</title>" in page


def test_the_agent_sign_in_is_not_titled_dashboard_either(web):
    page = web.get("/agents/login").text
    seen = _read(_main(page))
    assert seen.h1 == [("Sign in to AgenTack", False)]
    assert "Dashboard" not in seen.shown_text and "Your sites" not in seen.shown_text
    assert "Sign in" in seen.shown_text and "<title>Sign in · AgenTack</title>" in page


def test_each_consent_line_says_what_it_covers(web):
    """The guest line names the guest choice; the email form keeps its own box. Never the
    same "By continuing you agree" asked twice on one card."""
    for path in ("/login", "/build"):
        page = web.get(path).text
        assert "By continuing you agree" not in page, path
        assert "Trying as a guest means you agree to the" in page, path
    assert 'id="email-agree"' in web.get("/login").text or "I agree to the" in web.get("/login").text


def test_the_dashboard_page_header_does_not_link_to_itself(web):
    """On /login and /dashboard the header's Dashboard and Start free would lead back to
    the same page: the page is marked (ag-dash) and ui.css hides them there."""
    page = web.get("/login").text
    assert '<body class="ag-home ag-app ag-dash"' in page
    assert ".ag-dash .ag-cta,\n.ag-dash .ag-menu-panel .ag-auth {\n  display: none;\n}" in web.get("/ui.css").text


def test_the_site_count_is_said_once(web):
    """The plan line shows the count; the list's own count goes to a screen-reader-only
    live region instead of a second box with the same number."""
    page = web.get("/login").text
    assert '<p id="status-quiet" class="visually-hidden" role="status" aria-live="polite"></p>' in page
    js = DASHBOARD_JS_BYTES.decode()
    assert "els.quiet.textContent = words;" in js


def test_the_guest_page_uses_the_real_guest_time(settings, clock):  # noqa: F811
    """The guest hop's line follows AGENTACK trial time, like the sign-in card, not a fixed
    "an hour"."""
    s = replace(
        settings, ip_hash_salt=SALT, trial_key_ttl_minutes=90,
        turnstile_site_key="site-key-for-tests", turnstile_secret_key="secret-for-tests",
    )
    page = asgi_get(create_sites(s, clock=clock), "/guest").body.decode()
    assert "your guest sites stay online for 1 hour 30 minutes" in page or "for 90 minutes" in page
    assert "for an hour" not in page

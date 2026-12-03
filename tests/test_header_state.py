"""The AgenTack header follows the visitor's sign-in, as a visitor sees it in Chrome.

Signed out: Sign in and Start free. Signed in with an account (an email session, or an API
key in this tab): Dashboard. Signed in as a guest: Dashboard and Keep my sites. On phones
the row keeps the navy pill and the Menu holds the rest. The pages themselves always carry
the signed-out header (they may be cached); app/ui/header.js switches it in the browser.

Uses the headless-Chrome harness of test_mobile_layout.py, on https origins (the session
cookies are __Host-, so Secure). Skipped where there is no Chrome. With HEADER_SHOTS=<dir>
it also saves a screenshot of each header it reads.
"""

from __future__ import annotations

import base64
import os
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from helpers import run_cli
from starlette.testclient import TestClient
from test_email_login import FakeMailer
from test_mobile_layout import Browser, _chrome
from test_trial_keys import FakeTurnstile

from app import config
from app.api.main import create_app as create_api
from app.sites.main import create_app as create_sites
from app.ui import HEADER_JS_URL

API = "https://app.example.test"
APEX = "https://example.test"
SITES = "https://sites.example.test"
PAGES = ("/", "/build", "/login", "/personal-website", "/pricing")
STATES = ("out", "email", "key", "guest")
NAV = {"Connect", "Build with AI", "GitHub"}

# Server side: the HTML is the same for everyone and signed out.

PUBLIC = ("/", "/agents/docs", "/pricing", "/security", "/about", "/terms", "/privacy", "/personal-website",
          "/cv-portfolio", "/publish-ai-website", "/login", "/dashboard")


def _header(text: str) -> str:
    return text.split('<header class="ag-header">', 1)[1].split("</header>", 1)[0]


def test_every_page_ships_the_signed_out_header_and_header_js(api):
    seen = 0
    for path in PUBLIC:
        r = api.get(path, headers={"Cookie": "__Host-agentack_session=x; __Host-agentack_signed_in=1"})
        if r.status_code == 404:  # a page this configuration does not have
            continue
        seen += 1
        assert r.status_code == 200, path
        if path == "/agents/docs":  # the developers' page: no AgenTack header, no header.js
            assert "/header.js" not in r.text
            continue
        header = _header(r.text)
        # Signed out unless header.js says otherwise: the signed-in buttons are only hidden.
        assert '<a class="ag-pill ag-pill-outline ag-auth ag-out" href="/login">Sign in</a>' in header, path
        assert '<a class="ag-pill ag-pill-navy ag-auth ag-out" href="/login">Start free</a>' in header, path
        assert 'class="ag-pill ag-pill-navy ag-auth ag-in" href="/dashboard"' in header, path
        assert "data-ag-signed" not in r.text, path
        # In <head>, before the body, not deferred: the first paint has the right buttons.
        head = r.text.split("</head>", 1)[0]
        assert f'<script src="{HEADER_JS_URL}"></script>' in head, path
    assert seen >= 4


def test_public_pages_stay_the_same_for_a_signed_in_browser(api):
    """They are cached (public, max-age=300): no per-visitor state may reach their HTML."""
    for path in ("/", "/pricing", "/personal-website"):
        plain = api.get(path)
        signed = api.get(path, headers={"Cookie": "__Host-agentack_session=x; __Host-agentack_signed_in=1"})
        assert plain.text == signed.text and plain.headers["cache-control"] == "public, max-age=300", path
        assert "vary" not in plain.headers, path


def test_header_js_is_served_and_reads_only_the_marker_and_this_tab(api):
    from app.ui import HEADER_JS_BYTES

    r = api.get("/header.js")
    assert r.status_code == 200 and r.headers["content-type"] == "text/javascript; charset=utf-8"
    js = HEADER_JS_BYTES.decode()
    assert r.content == HEADER_JS_BYTES
    assert "__Host-agentack_signed_in=1" in js and "agentack.dashboard.key" in js
    assert "__Host-agentack_session" not in js  # HttpOnly: never readable anyway
    # Only same-origin requests, to a literal path.
    assert js.count(".fetch(") == 1 and '.fetch("/v1/account"' in js
    assert "http" not in js.replace("HttpOnly", "")
    assert '"use strict";' in js and js.rstrip().endswith("})();")


def test_the_keep_button_is_there_only_with_keep_on():
    from app.ui.pages import KEEP_HELP_PATH, header_html

    assert KEEP_HELP_PATH == "/dashboard#keep-help"
    with_keep = header_html("/", "", "/dashboard", "/login", KEEP_HELP_PATH)
    assert '<a class="ag-pill ag-pill-outline ag-auth ag-guest" href="/dashboard#keep-help">Keep my sites</a>' in with_keep
    assert '<a class="ag-auth ag-guest" href="/dashboard#keep-help">Keep my sites</a>' in with_keep
    assert "Keep my sites" not in header_html("/", "", "/dashboard", "/login")


def test_the_agent_dashboard_link_lands_on_the_agent_sign_in(api):
    """"Open the dashboard" on /agents/docs and the agent pages: signed out it is the
    agent sign-in page, not an error."""
    docs = api.get("/agents/docs").text
    assert 'href="/agents/dashboard"' in docs or "/agents/dashboard" in docs
    r = api.get("/agents/dashboard")
    assert r.status_code == 200 and "<title>Sign in · AgenTack</title>" in r.text


def test_the_sites_host_never_loads_header_js(sites):
    r = sites.get("/")
    assert r.status_code == 200 and "/header.js" not in r.text
    assert "Already signed in to AgenTack?" in r.text or "trial-button" not in r.text


# The header's visible buttons and links, and the Menu panel's (opened first) on phones.
_READ = (
    "(() => { const shown = (e) => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';"
    " const words = (sel) => [...document.querySelectorAll(sel)].filter(shown).map((e) => e.textContent.trim());"
    " const menu = document.querySelector('.ag-menu'); let panel = [];"
    " if (menu && shown(menu.querySelector('summary'))) { menu.open = true;"
    " panel = words('.ag-menu-panel a'); menu.open = false; }"
    " return { row: words('.ag-header .ag-cta a'), nav: words('.ag-header > .ag-nav a'), menu: panel,"
    " wide: document.documentElement.scrollWidth > document.documentElement.clientWidth }; })()"
)


@pytest.fixture
def chrome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Browser, dict[str, str]]]:
    found = _chrome()
    if found is None:
        pytest.skip("no Chrome or Chromium (set CHROME_PATH)")
    env = {
        "AGENTACK_DATA_DIR": str(tmp_path / "data"), "AGENTACK_API_BASE_URL": API, "AGENTACK_SITES_BASE_URL": SITES,
        "AGENTACK_SITES_DOMAIN": "example.test", "AGENTACK_BUILD_URL": "https://build.example.test",
        "AGENTACK_MCP_URL": "https://mcp.example.test/mcp", "AGENTACK_GITHUB_URL": "https://github.com/example/agentack",
        "TURNSTILE_SITE_KEY": "site-key-for-tests", "TURNSTILE_SECRET_KEY": "secret-for-tests",
        "IP_HASH_SALT": "header-state-test-salt-0123456789",
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    config.get_settings.cache_clear()
    settings = config.get_settings()
    mailer = FakeMailer()
    app = create_api(settings, mailer=mailer, turnstile=FakeTurnstile())
    with (
        TestClient(app, base_url=API, raise_server_exceptions=False) as api,
        TestClient(create_sites(settings), base_url=SITES, raise_server_exceptions=False) as sites,
    ):
        code, out, err = run_cli("create-key", "--name", "header")
        assert code == 0, err
        full_key = out.strip().splitlines()[-1]
        guest = api.post("/v1/trial-keys", json={"turnstile_token": "good"})
        assert guest.status_code == 201, guest.text
        # A real email session: the link, then its confirm button (as a browser on this origin).
        assert api.post("/auth/email", json={"email": "me@example.org", "accepted_terms": True},
                        headers={"Origin": API}).status_code == 202
        token = urlsplit(mailer.sent[-1][1]).query.split("token=")[1].split("&")[0]
        signed = api.post("/auth/verify", data={"token": token}, headers={"Origin": API}, follow_redirects=False)
        assert signed.status_code == 303, signed.text
        cookies = {c.name: c.value for c in api.cookies.jar}
        api.cookies.clear()

        def answer(method: str, url: str, headers: dict[str, str]):
            client = api if urlsplit(url).hostname == urlsplit(API).hostname else sites
            keep = {k: v for k, v in headers.items() if k.lower() in ("cookie", "range", "accept", "authorization", "content-type")}
            r = client.request(method, url, headers=keep, follow_redirects=False)
            return r.status_code, [(k, v) for k, v in r.headers.multi_items() if k.lower() not in ("content-length", "content-encoding")], r.content

        browser = Browser(found, tmp_path / "chrome", answer)
        try:
            try:
                target = browser.send("Target.createTarget", {"url": "about:blank"}, timeout=30)
            except (TimeoutError, OSError) as exc:
                pytest.skip(f"Chrome did not start: {exc}")
            browser.session = browser.send("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True})["sessionId"]
            browser.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
            browser.send("Page.enable")
            browser.send("Network.enable")
            yield browser, {"key": full_key, "guest": guest.json()["key"], **cookies}
        finally:
            browser.close()
    config.get_settings.cache_clear()


def _go(browser: Browser, url: str) -> None:
    browser.send("Page.navigate", {"url": url})
    browser.wait_for("Page.loadEventFired")


def _eval(browser: Browser, expression: str):
    return browser.send("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})["result"].get("value")


def _sign(browser: Browser, creds: dict[str, str], state: str) -> None:
    """A fresh tab state, then the sign-in: cookies for an email session, the key in this
    tab's sessionStorage (where dashboard.js keeps it) for an API key or a guest."""
    browser.send("Network.clearBrowserCookies")
    _go(browser, API + "/robots.txt")
    _eval(browser, "sessionStorage.clear()")
    if state == "email":
        for name in ("__Host-agentack_session", "__Host-agentack_signed_in"):
            browser.send("Network.setCookie", {"name": name, "value": creds[name], "url": API + "/", "secure": True,
                                               "httpOnly": name.endswith("session"), "sameSite": "Lax"})
    elif state in ("key", "guest"):
        _eval(browser, f"sessionStorage.setItem('agentack.dashboard.key', {creds[state]!r})")


def _size(browser: Browser, width: int) -> None:
    browser.send("Emulation.setDeviceMetricsOverride",
                 {"width": width, "height": 800, "deviceScaleFactor": 1, "mobile": width < 768})


def _read(browser: Browser, url: str, state: str, shot: str = "") -> dict:
    _go(browser, url)
    seen = _eval(browser, _READ)
    if state in ("key", "guest"):  # the first page asks /v1/account; wait for its answer
        for _ in range(40):
            if _eval(browser, "sessionStorage.getItem('agentack.header.kind') !== null"):
                break
            time.sleep(0.1)
        seen = _eval(browser, _READ)
    shots = os.environ.get("HEADER_SHOTS")
    if shots and shot:
        png = browser.send("Page.captureScreenshot", {"format": "png", "clip": {
            "x": 0, "y": 0, "width": _eval(browser, "innerWidth"), "height": 90 if "menu" not in shot else 420, "scale": 1}})
        if "menu" in shot:
            _eval(browser, "document.querySelector('.ag-menu').open = true")
            png = browser.send("Page.captureScreenshot", {"format": "png", "clip": {
                "x": 0, "y": 0, "width": _eval(browser, "innerWidth"), "height": 420, "scale": 1}})
            _eval(browser, "document.querySelector('.ag-menu').open = false")
        Path(shots).mkdir(parents=True, exist_ok=True)
        (Path(shots) / f"{shot}.png").write_bytes(base64.b64decode(png["data"]))
    return seen


# What each state shows: the row on a wide screen, the row on a phone, and the sign-in
# words in the phone Menu (the nav links are there too).
WANT = {
    "out": (["Sign in", "Start free"], ["Start free"], ["Sign in"]),
    "email": (["Dashboard"], ["Dashboard"], []),
    "key": (["Dashboard"], ["Dashboard"], []),
    "guest": (["Keep my sites", "Dashboard"], ["Dashboard"], ["Keep my sites"]),
}


@pytest.mark.parametrize("width", [390, 1280])
def test_the_header_follows_the_sign_in(chrome, width):
    browser, creds = chrome
    _size(browser, width)
    wrong = {}
    for state in STATES:
        _sign(browser, creds, state)
        wide_row, phone_row, menu_words = WANT[state]
        for path in PAGES:
            seen = _read(browser, API + path, state, shot=f"{state}-{width}-{path.strip('/') or 'home'}")
            menu_auth = [w for w in seen["menu"] if w not in NAV]
            if path == "/login":
                # The dashboard page: its own card is the sign-in, so the header's sign-in
                # buttons step aside in every state (they would lead back to this page).
                want = {"row": [], "menu_auth": []}
            elif width < 768:
                want = {"row": phone_row, "menu_auth": menu_words}
            else:
                want = {"row": wide_row, "menu_auth": []}
            got = {"row": seen["row"], "menu_auth": menu_auth}
            if got != want or seen["wide"]:
                wrong[(state, path)] = (got, want, seen["wide"])
            if width < 768:
                assert set(seen["menu"]) >= NAV - {"GitHub"} or path == "/build", (state, path, seen)
    assert wrong == {}, wrong


@pytest.mark.parametrize("width", [390, 1440])
def test_header_screens_for_review(chrome, width):
    """Not an assertion of its own: with HEADER_SHOTS set, a home-page header (and its open
    Menu on a phone) in every state, for the screen-by-screen review."""
    if not os.environ.get("HEADER_SHOTS"):
        pytest.skip("set HEADER_SHOTS=<dir> to save the review screenshots")
    browser, creds = chrome
    _size(browser, width)
    for state in STATES:
        _sign(browser, creds, state)
        for path in PAGES:
            name = f"review-{state}-{width}-{path.strip('/') or 'home'}"
            _read(browser, API + path, state, shot=name + ("-menu" if width < 768 else ""))


def test_the_keep_button_leads_to_the_keep_flow(chrome):
    browser, creds = chrome
    _size(browser, 1280)
    _sign(browser, creds, "guest")
    _read(browser, API + "/", "guest")
    href = _eval(browser, "[...document.querySelectorAll('.ag-cta a')].find((a) => a.textContent.trim() === 'Keep my sites').href")
    assert href == API + "/dashboard#keep-help"


def test_the_sites_home_offers_start_free_and_sign_in_and_fits(chrome):
    """agentack.site cannot see a sign-in on agentack.app: its header and buttons read right
    either way, and Sign in goes to agentack.app's /login (which sends a signed-in browser
    on to its dashboard)."""
    browser, _ = chrome
    for width in (390, 1280):
        _size(browser, width)
        _go(browser, APEX + "/")
        seen = _eval(browser, _READ)
        assert not seen["wide"], width
        # The hero's pair (the closing section has the same pair again).
        buttons = _eval(browser, "[...document.querySelectorAll('.sd-hero .sd-actions a')].map((a) => [a.textContent.trim(), a.href])")
        assert [b[0] for b in buttons] == ["Start free", "Sign in"], buttons
        assert all(b[1] == API + "/login" for b in buttons), buttons
        if width < 768:
            assert seen["row"] == ["Start free"] and "Sign in" in seen["menu"], seen
        else:
            assert seen["row"] == ["Sign in", "Start free"], seen
        links = _eval(browser, "[...document.querySelectorAll('.ag-header a')].filter((a) => /Sign in|Start free/.test(a.textContent)).map((a) => a.href)")
        assert links and all(h == API + "/login" for h in links), links


def test_pages_load_a_versioned_header_js_cached_for_a_year(api):
    """A blocking script in <head>: fetched again on every page view it would hold up the
    first paint. The page's address carries the file's hash, so a browser keeps it; the
    plain address, or an old hash, is never cached."""
    from app.ui import HEADER_JS_BYTES, HEADER_JS_VERSION

    assert HEADER_JS_URL == f"/header.js?v={HEADER_JS_VERSION}" and len(HEADER_JS_VERSION) == 16
    assert f'<script src="{HEADER_JS_URL}"></script>' in api.get("/").text
    current = api.get(HEADER_JS_URL)
    assert current.content == HEADER_JS_BYTES
    assert current.headers["cache-control"] == "public, max-age=31536000, immutable"
    for other in ("/header.js", "/header.js?v=0000000000000000"):
        r = api.get(other)
        assert r.content == HEADER_JS_BYTES and r.headers["cache-control"] == "no-store", other

"""Every page fits a 360 px phone: no sideways scrolling.

A real browser lays the pages out: headless Chrome, driven over its DevTools pipe (no port,
no extra package). Chrome's own requests never reach the network: the Fetch domain pauses
each one and this test answers it from the API and sites apps' TestClients, so the pages
load exactly as served, with their CSP. Skipped where there is no Chrome (CHROME_PATH, or
a usual install place).
"""

from __future__ import annotations

import base64
import json
import os
import select
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from helpers import create_site, run_cli
from starlette.testclient import TestClient

from app import config
from app.api.main import create_app as create_api
from app.sites.main import create_app as create_sites
from app.storage.layout import Layout

WIDTH = 360
API = "http://app.example.test"
APEX = "http://example.test"
SITES = "http://sites.example.test"

API_PAGES = (
    "/", "/build", "/login", "/dashboard", "/connect", "/pricing", "/security", "/about", "/terms",
    "/privacy", "/personal-website", "/cv-portfolio", "/publish-ai-website", "/ai-website-builder", "/agents/docs",
    "/agents/login", "/agents/dashboard", "/agents/mcp", "/no-such-page",
)
APEX_PAGES = ("/", "/from-chatgpt", "/from-claude", "/from-gemini", "/from-grok", "/from-cursor", "/site-names")

_CHROMES = (
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)


def _chrome() -> str | None:
    for name in (os.environ.get("CHROME_PATH", ""), *_CHROMES):
        if name and (found := shutil.which(name) or (name if Path(name).is_file() else None)):
            return found
    return None


class Browser:
    """Just enough of the DevTools protocol: commands, events, and answering paused requests."""

    def __init__(self, chrome: str, profile: Path, answer) -> None:
        to_chrome_r, self._to_chrome = os.pipe()
        self._from_chrome, from_chrome_w = os.pipe()

        def fds() -> None:  # Chrome reads commands on fd 3 and writes replies on fd 4.
            os.dup2(to_chrome_r, 3)
            os.dup2(from_chrome_w, 4)

        self.proc = subprocess.Popen(
            [chrome, "--headless=new", "--remote-debugging-pipe", f"--user-data-dir={profile}", "--no-first-run",
             "--no-default-browser-check", "--disable-gpu", "--hide-scrollbars", "--disable-extensions",
             "--disable-features=HttpsUpgrades,HttpsFirstBalancedModeAutoEnable", "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            preexec_fn=fds, close_fds=False,  # noqa: PLW1509 (no threads here)
        )
        os.close(to_chrome_r)
        os.close(from_chrome_w)
        self._answer = answer
        self._buf = b""
        self._id = 0
        self._events: list[dict] = []
        self.session = ""
        self.urls: list[str] = []
        self.key = ""

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait()
        os.close(self._to_chrome)
        os.close(self._from_chrome)

    def _read(self, timeout: float) -> dict:
        while b"\0" not in self._buf:
            ready, _, _ = select.select([self._from_chrome], [], [], timeout)
            if not ready:
                raise TimeoutError("Chrome stopped answering")
            chunk = os.read(self._from_chrome, 1 << 20)
            if not chunk:
                raise TimeoutError("Chrome closed the pipe")
            self._buf += chunk
        raw, self._buf = self._buf.split(b"\0", 1)
        return json.loads(raw)

    def _pump(self, timeout: float) -> dict:
        """The next message that is not a paused request (those are answered here)."""
        while True:
            msg = self._read(timeout)
            if msg.get("method") == "Fetch.requestPaused":
                self._fulfil(msg["params"])
                continue
            return msg

    def send(self, method: str, params: dict | None = None, timeout: float = 20) -> dict:
        self._id += 1
        mine = self._id  # answering paused requests while waiting takes more ids
        msg = {"id": mine, "method": method, "params": params or {}}
        if self.session and not method.startswith("Target."):
            msg["sessionId"] = self.session
        os.write(self._to_chrome, json.dumps(msg).encode() + b"\0")
        while True:
            reply = self._pump(timeout)
            if reply.get("id") == mine:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error']}")
                return reply.get("result", {})
            if "method" in reply:
                self._events.append(reply)

    def wait_for(self, event: str, timeout: float = 20) -> None:
        for i, msg in enumerate(self._events):
            if msg["method"] == event:
                del self._events[: i + 1]
                return
        while (msg := self._pump(timeout)).get("method") != event:
            pass

    def _fulfil(self, params: dict) -> None:
        request = params["request"]
        status, headers, body = self._answer(request["method"], request["url"], request.get("headers", {}))
        self._id += 1
        msg = {
            "id": self._id, "sessionId": self.session, "method": "Fetch.fulfillRequest",
            "params": {"requestId": params["requestId"], "responseCode": status,
                       "responseHeaders": [{"name": k, "value": v} for k, v in headers],
                       "body": base64.b64encode(body).decode()},
        }
        os.write(self._to_chrome, json.dumps(msg).encode() + b"\0")
        # Its reply comes back like any other; send() and wait_for() skip it.


@pytest.fixture
def phone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Browser]:
    chrome = _chrome()
    if chrome is None:
        pytest.skip("no Chrome or Chromium (set CHROME_PATH)")
    env = {
        "AGENTACK_DATA_DIR": str(tmp_path / "data"), "AGENTACK_API_BASE_URL": API, "AGENTACK_SITES_BASE_URL": SITES,
        "AGENTACK_SITES_DOMAIN": "example.test", "AGENTACK_BUILD_URL": "http://build.example.test",
        "AGENTACK_MCP_URL": "https://mcp.example.test/mcp", "AGENTACK_GITHUB_URL": "https://github.com/example/agentack",
        "TURNSTILE_SITE_KEY": "1x00000000000000000000AA", "TURNSTILE_SECRET_KEY": "1x0000000000000000000000000000000AA",
        "IP_HASH_SALT": "mobile-layout-test-salt-0123456789",
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    config.get_settings.cache_clear()
    settings = config.get_settings()
    with (
        TestClient(create_api(settings), base_url=API, raise_server_exceptions=False) as api,
        TestClient(create_sites(settings), base_url=SITES, raise_server_exceptions=False) as sites,
    ):
        # A trial site (so it wears the "Demo site" bar) and an expired one.
        code, out, err = run_cli("create-key", "--name", "phone")
        assert code == 0, err
        key = out.strip().splitlines()[-1]
        # A user's page that is itself phone-ready, so what is measured is AgenTack's bar on it.
        page = (
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>Hello</title></head><body><h1>Hello</h1></body></html>"
        )
        site = create_site(api, out.strip().splitlines()[-1], **{"index.html": page})
        slug = urlsplit(site["url"]).hostname.split(".")[0]
        layout = Layout(settings.data_dir)
        layout.write_trial(slug, "2099-01-01T00:00:00Z")
        layout.mark_expired("gone-site")

        def answer(method: str, url: str, headers: dict[str, str]) -> tuple[int, list[tuple[str, str]], bytes]:
            client = api if urlsplit(url).hostname == urlsplit(API).hostname else sites
            keep = {k: v for k, v in headers.items() if k.lower() in ("cookie", "range", "accept", "authorization", "content-type")}
            r = client.request(method, url, headers=keep, follow_redirects=False)
            return r.status_code, [(k, v) for k, v in r.headers.multi_items() if k.lower() not in ("content-length", "content-encoding")], r.content

        browser = Browser(chrome, tmp_path / "chrome", answer)
        try:
            try:
                target = browser.send("Target.createTarget", {"url": "about:blank"}, timeout=30)
            except (TimeoutError, OSError) as exc:
                pytest.skip(f"Chrome did not start: {exc}")
            attached = browser.send("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True})
            browser.session = attached["sessionId"]
            browser.send("Emulation.setDeviceMetricsOverride",
                         {"width": WIDTH, "height": 740, "deviceScaleFactor": 1, "mobile": True})
            browser.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
            browser.send("Page.enable")
            browser.urls = [API + p for p in API_PAGES] + [APEX + p for p in APEX_PAGES] + [
                SITES + "/", f"http://{slug}.example.test/", "http://gone-site.example.test/",
            ]
            browser.key = key
            yield browser
        finally:
            browser.close()
    config.get_settings.cache_clear()


def test_no_page_scrolls_sideways_on_a_360px_phone(phone):
    wide = {}
    for url in phone.urls:
        phone.send("Page.navigate", {"url": url})
        phone.wait_for("Page.loadEventFired")
        result = phone.send("Runtime.evaluate", {
            "expression": "document.fonts.ready.then(() => [document.documentElement.scrollWidth,"
                          " document.documentElement.clientWidth, document.title])",
            "awaitPromise": True, "returnByValue": True,
        })
        scroll, client, title = result["result"]["value"]
        assert client == WIDTH and title, (url, client, title)
        if scroll > client:
            wide[url] = scroll
    assert wide == {}, f"wider than {WIDTH} px: {wide}"


def test_the_newest_pages_fit_a_320px_phone(phone):
    """The narrowest phone: nothing on /ai-website-builder, the comparison table's page or a
    guide with the new opening scrolls sideways (the table scrolls in its own box). 360 and
    1024 px are covered with every page above and below."""
    phone.send("Emulation.setDeviceMetricsOverride", {"width": 320, "height": 640, "deviceScaleFactor": 1, "mobile": True})
    for path in ("/ai-website-builder", "/publish-ai-website", "/personal-website", "/connect"):
        scroll, client = _measure(phone, API + path,
                                  "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert client == 320 and scroll <= client, (path, scroll, client)
    for path in ("/from-claude", "/from-chatgpt"):
        scroll, client = _measure(phone, APEX + path,
                                  "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert client == 320 and scroll <= client, (path, scroll, client)


def _measure(browser: Browser, url: str, expression: str):
    browser.send("Page.navigate", {"url": url})
    browser.wait_for("Page.loadEventFired")
    result = browser.send("Runtime.evaluate", {
        "expression": f"document.fonts.ready.then(() => ({expression}))", "awaitPromise": True, "returnByValue": True,
    })
    return result["result"]["value"]


def _desktop(browser: Browser, width: int, height: int = 720) -> None:
    browser.send("Emulation.setDeviceMetricsOverride",
                 {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})


def test_no_page_scrolls_sideways_or_wraps_its_header_at_1024px(phone):
    """The narrowest desktop: nothing wider than the window, and the header's links and
    buttons on one line (their middles at one height)."""
    _desktop(phone, 1024)
    wide, wrapped = {}, {}
    for url in phone.urls:
        scroll, client, rows = _measure(phone, url, (
            "[document.documentElement.scrollWidth, document.documentElement.clientWidth,"
            " new Set([...document.querySelectorAll('header a, header button')]"
            ".filter(e => e.getClientRects().length).map(e => { const b = e.getBoundingClientRect();"
            " return Math.round((b.top + b.bottom) / 4); })).size]"
        ))
        if scroll > client:
            wide[url] = scroll
        if rows > 1:
            wrapped[url] = rows
    assert wide == {}, f"wider than 1024 px: {wide}"
    assert wrapped == {}, f"header on more than one line at 1024 px: {wrapped}"


def test_running_text_keeps_a_readable_measure_on_wide_screens(phone):
    """At 1440 px no paragraph of the guides, legal pages or the home page's sections runs
    wider than --measure (38rem: about 80 characters)."""
    _desktop(phone, 1440, 900)
    too_wide = {}
    for path in ("/", "/about", "/terms", "/privacy", "/security", "/pricing", "/personal-website", "/ai-website-builder",
                 "/publish-ai-website"):
        widest = _measure(phone, API + path, (
            "Math.max(0, ...[...document.querySelectorAll('.legal > p, .legal > ul > li, .section > p, .ag-demo-text')]"
            ".map(e => e.getBoundingClientRect().width))"
        ))
        if widest > 38 * 16 + 1:
            too_wide[path] = widest
    for url in (APEX + "/from-chatgpt", APEX + "/site-names"):
        widest = _measure(phone, url, "Math.max(0, ...[...document.querySelectorAll('.sd-guide > section:not(.sd-faq) p')]"
                                      ".map(e => e.getBoundingClientRect().width))")
        if widest > 38 * 16 + 1:
            too_wide[url] = widest
    assert too_wide == {}, f"text wider than 38rem: {too_wide}"


def test_start_free_and_menu_share_one_middle_on_phones(phone):
    """Under 48rem the header shows Start free and Menu side by side: their vertical
    middles match within 1 px (Menu used to ride a few pixels high on a text baseline)."""
    off = {}
    for width in (360, 390):
        phone.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": 740, "deviceScaleFactor": 1, "mobile": True})
        # Not /login: there Start free would lead to the same page, so it steps aside (below).
        for url in (API + "/", API + "/build", APEX + "/"):
            start, menu = _measure(phone, url, (
                # Start free is the navy pill; the outline one (Dashboard) is hidden on phones.
                "[document.querySelector('.ag-cta .ag-pill-navy'), document.querySelector('.ag-menu-button')]"
                ".map(e => { const b = e.getBoundingClientRect(); return (b.top + b.bottom) / 2; })"
            ))
            if abs(start - menu) > 1:
                off[(width, url)] = (start, menu)
    assert off == {}, f"Start free and Menu not centred together: {off}"
    shown = _measure(phone, API + "/login", "getComputedStyle(document.querySelector('.ag-cta')).display")
    assert shown == "none", "the header's Start free and Dashboard lead back to /login itself"


def test_no_terminal_card_is_clipped_on_phones(phone):
    """At 320, 360 and 390 px every .term pre either fits or scrolls sideways in its own box."""
    clipped = {}
    for width in (320, 360, 390):
        phone.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": 740, "deviceScaleFactor": 1, "mobile": True})
        for url in (API + "/", API + "/agents/docs", SITES + "/"):
            found = _measure(phone, url, (
                "[...document.querySelectorAll('.term pre')].map(pre => {"
                " const scrolls = ['auto', 'scroll'].includes(getComputedStyle(pre).overflowX);"
                " const fits = pre.scrollWidth <= pre.clientWidth + 1;"
                " const card = pre.closest('.term').getBoundingClientRect();"
                " return [fits || scrolls, card.right <= document.documentElement.clientWidth + 1]; })"
            ))
            for i, (ok, inside) in enumerate(found):
                if not (ok and inside):
                    clipped[(width, url, i)] = (ok, inside)
    assert clipped == {}, f"terminal cards cut off: {clipped}"


# What a visitor sees on the people's dashboard page, read in the browser after the
# scripts ran: visible headings in <main> (not the screen-reader-only ones), the status
# boxes that show, the tab's title, and whether "Your sites" wears a focus box.
_SEEN = (
    "(() => { const shown = (e) => { const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2"
    " && getComputedStyle(e).visibility !== 'hidden'; };"
    " const heads = [...document.querySelectorAll('main h1, main h2')].filter(shown).map((e) => e.textContent.trim());"
    " const boxes = [...document.querySelectorAll('main .status')].filter((e) => shown(e) && e.textContent.trim())"
    ".map((e) => e.textContent.trim());"
    " const t = document.getElementById('sites-title');"
    " const ring = t && document.activeElement === t ? getComputedStyle(t).outlineStyle : 'none';"
    " return { heads, boxes, title: document.title, ring }; })()"
)


@pytest.mark.parametrize("width", [390, 1280])
def test_the_dashboard_page_reads_right_signed_out_and_signed_in(phone, width):
    """Signed out, /login is a sign-in page: no heading on screen calls it a dashboard and
    the tab says Sign in. Signed in (an API key handed over in the address), the Dashboard
    heading shows, the tab follows, the site count is shown once, and the heading the
    script focuses has no focus box."""
    phone.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": 800, "deviceScaleFactor": 1, "mobile": width < 768})
    out = _measure(phone, API + "/login", _SEEN)
    assert "Dashboard" not in out["heads"] and "Welcome to AgenTack" in out["heads"], out
    assert out["title"] == "Sign in · AgenTack", out
    phone.send("Page.navigate", {"url": "about:blank"})
    phone.wait_for("Page.loadEventFired")
    phone.send("Page.navigate", {"url": API + "/dashboard#key=" + phone.key})
    phone.wait_for("Page.loadEventFired")
    signed_in = None
    for _ in range(40):  # the sites load after the page: wait for the dashboard to show
        signed_in = phone.send("Runtime.evaluate", {"expression": _SEEN, "returnByValue": True})["result"]["value"]
        if "Your sites" in signed_in["heads"] and signed_in["boxes"]:
            break
        time.sleep(0.1)
    assert signed_in["heads"][0] == "Dashboard" and "Welcome to AgenTack" not in signed_in["heads"], signed_in
    assert signed_in["title"] == "Dashboard · AgenTack", signed_in
    assert not any(b.startswith("You have ") for b in signed_in["boxes"]), signed_in
    assert signed_in["ring"] == "none", signed_in


# /pricing: the Monthly / Annual switch (two radios and CSS :has(), no script of its own).

_PRICES = (
    "(() => [...document.querySelectorAll('.pr-card')].map((card) => ({"
    " plan: card.querySelector('.pr-name').textContent,"
    " price: [...card.querySelectorAll('.pr-price')].filter((e) => e.getClientRects().length)"
    ".map((e) => e.textContent.replace(/\\s+/g, ' ').trim()),"
    " links: [...card.querySelectorAll('.pr-btn')].filter((e) => e.getClientRects().length)"
    ".map((e) => e.getAttribute('href')) })))()"
)
_MONTHLY = [
    {"plan": "Free", "price": ["$0 forever"], "links": ["/login"]},
    {"plan": "Pro", "price": ["$9 / mo"], "links": ["/login?plan=pro"]},
    {"plan": "Scale", "price": ["$19 / mo"], "links": ["/login?plan=scale"]},
]
_ANNUAL = [
    {"plan": "Free", "price": ["$0 forever"], "links": ["/login"]},
    {"plan": "Pro", "price": ["$7 / mo, billed yearly"], "links": ["/login?plan=pro&billing=annual"]},
    {"plan": "Scale", "price": ["$15 / mo, billed yearly"], "links": ["/login?plan=scale&billing=annual"]},
]


@pytest.mark.parametrize("width", [390, 1440])
def test_pricing_switch_shows_monthly_then_annual_prices(phone, width):
    phone.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": 900, "deviceScaleFactor": 1, "mobile": width < 768})
    assert _measure(phone, API + "/pricing", _PRICES) == _MONTHLY
    phone.send("Runtime.evaluate", {"expression": "document.querySelector('label[for=billing-annual]').click()"})
    shown = phone.send("Runtime.evaluate", {"expression": _PRICES, "returnByValue": True})["result"]["value"]
    assert shown == _ANNUAL
    phone.send("Runtime.evaluate", {"expression": "document.querySelector('label[for=billing-monthly]').click()"})
    assert phone.send("Runtime.evaluate", {"expression": _PRICES, "returnByValue": True})["result"]["value"] == _MONTHLY


def test_pricing_fits_stacks_on_phones_and_pro_stands_out(phone):
    layout = (
        "(() => { const cards = [...document.querySelectorAll('.pr-card')].map((c) => c.getBoundingClientRect());"
        " const pro = getComputedStyle(document.querySelector('.pr-pro'));"
        " const free = getComputedStyle(document.querySelector('.pr-free'));"
        " return { scroll: document.documentElement.scrollWidth, client: document.documentElement.clientWidth,"
        " tops: cards.map((r) => Math.round(r.top)), lefts: cards.map((r) => Math.round(r.left)),"
        " proImage: pro.backgroundImage, proColor: pro.color, freeImage: free.backgroundImage,"
        " tag: document.querySelector('.pr-pro .pr-tag').textContent }; })()"
    )
    for width in (320, 390, 1440):
        phone.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": 900, "deviceScaleFactor": 1, "mobile": width < 768})
        for state in ("monthly", "annual"):
            out = _measure(phone, API + "/pricing", layout) if state == "monthly" else phone.send("Runtime.evaluate", {
                "expression": f"document.querySelector('label[for=billing-annual]').click(), {layout}", "returnByValue": True,
            })["result"]["value"]
            assert out["scroll"] <= out["client"] == width, (width, state, out)
            if width < 768:  # stacked: one column, each card below the last
                assert len(set(out["lefts"])) == 1 and out["tops"] == sorted(out["tops"]), (width, out)
            else:  # side by side: one row of three
                assert out["lefts"] == sorted(out["lefts"]) and len(set(out["lefts"])) == 3, (width, out)
            assert "linear-gradient" in out["proImage"] and out["freeImage"] == "none", out
            assert out["proColor"] == "rgb(255, 255, 255)" and out["tag"] == "Most popular", out


def _plan_note(phone):
    for _ in range(50):
        note = phone.send("Runtime.evaluate", {
            "expression": "(() => { const n = document.getElementById('plan-choice'); return n && n.textContent; })()",
            "returnByValue": True,
        })["result"]["value"]
        if note:
            return note
        time.sleep(0.1)
    return None


def _choose_and_sign_in(phone, link_expression: str) -> str | None:
    """Click a plan button on /pricing, then sign in on /login with the test's API key."""
    phone.send("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 900, "deviceScaleFactor": 1, "mobile": True})
    _measure(phone, API + "/pricing", "true")
    phone.send("Runtime.evaluate", {"expression": link_expression})
    phone.wait_for("Page.loadEventFired")
    assert "/login?plan=" in phone.send("Runtime.evaluate", {"expression": "location.href", "returnByValue": True})["result"]["value"]
    phone.send("Runtime.evaluate", {"expression": (
        f"document.getElementById('api-key').value = {json.dumps(phone.key)};"
        " document.getElementById('signin-form').requestSubmit();"
    )})
    return _plan_note(phone)


def test_choosing_a_plan_carries_it_through_the_sign_in(phone):
    """The test's key is a standard key, which the page calls Pro."""
    note = _choose_and_sign_in(phone, "document.querySelector('.pr-pro .pr-btn.pr-m').click()")
    assert note == "Your account is already on Pro.", note
    phone.send("Page.navigate", {"url": "about:blank"})
    phone.wait_for("Page.loadEventFired")
    note = _choose_and_sign_in(
        phone,
        "document.querySelector('label[for=billing-annual]').click(); document.querySelector('.pr-scale .pr-btn.pr-a').click()",
    )
    assert note is not None and note.startswith(
        "You chose Scale (annual). We'll switch your account and email you when it's done."), note

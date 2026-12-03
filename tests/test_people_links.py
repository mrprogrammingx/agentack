"""The people's pages never send people to the agent pages by accident.

People's pages: / , /login, /dashboard (also as sent with a session cookie), /connect,
/about, /privacy, /terms and the sites server's /guest. The footer's "For developers" link
is marked too. Agent pages: /agents/* and the sites home's API-key cards
(/#try, /#keep). A people's page may link to an agent page only from inside an element
marked data-audience="developers" (pages.DEVELOPERS): the home page's "For developers"
sections and the /connect "For developers" lines."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from helpers import asgi_get

from app import config
from app.api.main import create_app as create_api
from app.sites.main import create_app as create_sites

API = "http://localhost:8000"
SITES = "http://localhost:8001"
MCP = "https://mcp.example.com/mcp"
UI = Path(__file__).resolve().parent.parent / "app" / "ui"
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Links(HTMLParser):
    """Every <a href>, with whether it sits inside a data-audience="developers" element."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []
        self.links: list[tuple[str, bool]] = []

    def _devs(self) -> bool:
        return any(dev for _, dev in self.stack)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        dev = a.get("data-audience") == "developers"
        if tag == "a" and a.get("href") is not None:
            self.links.append((a["href"], dev or self._devs()))
        if tag not in VOID:
            self.stack.append((tag, dev))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def links(page: str) -> list[tuple[str, bool]]:
    parser = _Links()
    parser.feed(page)
    parser.close()
    return parser.links


def agent_target(href: str) -> bool:
    """/agents/... on the API host, or the sites home's #try / #keep card."""
    parts = urlsplit(href)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""
    if origin in ("", API) and parts.path.startswith("/agents/"):
        return True
    if parts.fragment in ("try", "keep") and origin in ("", SITES) and parts.path in ("", "/"):
        return True
    return False


# About, Privacy and Terms: people's pages for links, but written precisely, so they may
# say "key" and "operator" (see the words test below).
LEGAL = ("/about", "/privacy", "/terms")
# The people's guides: people's pages in every way, words included.
GUIDES = ("/personal-website", "/cv-portfolio", "/publish-ai-website")
# The AI website builder page: a people's page too, but only with a build URL.
BUILDER = "/ai-website-builder"
BUILD = "https://build.example.com"

COMBOS = [
    pytest.param((True, True), id="mcp+free-keys"),
    pytest.param((True, False), id="mcp-only"),
    pytest.param((False, True), id="free-keys-only"),
    pytest.param((False, False), id="neither"),
    pytest.param((True, True, True), id="mcp+free-keys+build"),
]


@pytest.fixture
def people_pages(settings: config.Settings, request) -> Iterator[dict[str, str]]:
    mcp, free, build = (*request.param, False)[:3]
    s = replace(
        settings,
        build_url=BUILD if build else "",
        mcp_url=MCP if mcp else "",
        turnstile_secret_key="test-secret" if free else "",
        turnstile_site_key="test-site-key" if free else "",
        ip_hash_salt="people-links-test-salt-0123456789",
    )
    with TestClient(create_api(s), base_url=API) as api:
        pages = {
            "/": api.get("/").text,
            "/login": api.get("/login").text,
            "/dashboard": api.get("/dashboard").text,
            "/dashboard (session)": api.get("/dashboard", headers={"Cookie": "__Host-agentack_session=x"}).text,
            **{path: api.get(path).text for path in LEGAL + GUIDES},
        }
        r = api.get(BUILDER)
        assert r.status_code == (200 if build else 404)
        if build:
            pages[BUILDER] = r.text
        r = api.get("/connect")
        assert r.status_code == (200 if mcp else 404)
        if mcp:
            pages["/connect"] = r.text
    guest = asgi_get(create_sites(s), "/guest")
    assert guest.status == (200 if free else 404)
    if free:
        pages["/guest"] = guest.body.decode()
    yield pages


@pytest.mark.parametrize("people_pages", COMBOS, indirect=True)
def test_people_pages_link_to_agent_pages_only_from_developer_sections(people_pages):
    for name, page in people_pages.items():
        found = links(page)
        assert found, name
        stray = [href for href, dev in found if agent_target(href) and not dev]
        assert stray == [], (name, stray)


@pytest.mark.parametrize("people_pages", COMBOS, indirect=True)
def test_the_header_names_only_people_pages(people_pages):
    for name, page in people_pages.items():
        if name == "/guest":
            continue  # the guest hop has no header
        header = page.split("<header", 1)[1].split("</header>", 1)[0]
        hrefs = [href for href, _ in links("<header" + header + "</header>")]
        assert not any(agent_target(h) for h in hrefs), (name, hrefs)
        assert '<a class="ag-pill ag-pill-navy ag-auth ag-out" href="/login">Start free</a>' in header, name
        assert ('href="/connect">Connect</a>' in header) == ("/connect" in people_pages), name


@pytest.mark.parametrize("people_pages", COMBOS[:1], indirect=True)
def test_developer_links_are_labelled(people_pages):
    home, connect = people_pages["/"], people_pages["/connect"]
    dev = [href for href, d in links(home) if d and agent_target(href)]
    assert "/agents/docs" in dev and "/agents/dashboard" in dev
    assert '<p class="eyebrow">For developers</p>' in home
    assert '<a class="button ghost" href="/agents/dashboard" data-track="open_dashboard_click">Agent dashboard</a>' in home
    assert "Try it free" not in home and f"{SITES}/#try" not in home
    assert '<p class="hint" data-audience="developers">For developers: <a href="/agents/docs#mcp">API docs</a></p>' in connect
    assert '<p class="connect-dev" data-audience="developers">For developers:' in connect


@pytest.mark.parametrize("people_pages", COMBOS[:1], indirect=True)
def test_connect_has_steps_for_other_mcp_apps(people_pages):
    home, connect = people_pages["/"], people_pages["/connect"]
    section = connect.split('<section id="other-clients"', 1)[1].split("</section>", 1)[0]
    assert f'<p class="connect-url"><code>{MCP}</code></p>' in section
    assert "In your app’s settings, add a custom MCP server or connector with this URL." in section
    assert "When it asks you to sign in, use your email" in section
    assert "AgenTack isn’t tested with ChatGPT’s own apps yet." in section
    assert "Other apps get their own steps here once we have tested them." in section
    assert section.rstrip().endswith('For developers: <a href="/agents/docs#mcp">API docs</a></p>')
    # Every "Other MCP clients" link (hero, popup, the MCP section) goes there.
    other = [href for href, _ in links(home) if href.endswith("#other-clients")]
    assert other == ["/connect#other-clients"] * 3, other


@pytest.mark.parametrize("people_pages", COMBOS[:1], indirect=True)
def test_faq_cost_is_in_peoples_words(people_pages):
    home = people_pages["/"]
    faq = home.split('<section id="faq"', 1)[1]
    cost = faq.split("<h3>How much does AgenTack cost?</h3>\n<p>", 1)[1].split("</p>", 1)[0]
    assert cost == (
        "Trying it is free with no sign-up: guest sites stay online for 1 hour, up to 3 sites. "
        "Add your email to keep them, still free. Free accounts hold up to 3 sites, free forever. "
        "Pro and Scale cost more: Pro $9 a month and Scale $19 a month ($7 and $15 a month paid yearly). "
        "There is no online checkout yet: choose a plan on the pricing page and we switch your account."
    )
    assert "key" not in cost and SITES not in cost


# The sites home's API-key cards; "#keep-help" (the people's dashboard note) is fine.
SITES_CARD = re.compile(r"#(?:try|keep)(?![\w-])")


def test_the_peoples_scripts_never_point_at_agent_pages():
    for name in ("guest.js",):
        source = (UI / name).read_text()
        assert "/agents/" not in source and not SITES_CARD.search(source), name
    # dashboard.js serves both dashboards; it names the agent paths only in comments and
    # takes its addresses from the page (data-login-path / data-dashboard-path).
    code = "\n".join(line for line in (UI / "dashboard.js").read_text().splitlines() if not line.strip().startswith("//"))
    assert "/agents/" not in code and not SITES_CARD.search(code)


API_WORDS = ("key", "put ", "bearer", "endpoint", "base64", "<slug>", "410", "header", "request body")


@pytest.mark.parametrize("people_pages", COMBOS, indirect=True)
def test_faq_answers_use_no_api_words(people_pages):
    from html import unescape

    home = people_pages["/"]
    faq = home.split('<section id="faq"', 1)[1].split("</section>", 1)[0]
    answers = [unescape(a) for a in re.findall(r"</h3>\n<p>(.*?)</p>", faq, re.S)]
    # 11 questions, plus "How do I publish a website from Claude?" with an MCP URL.
    # With a build URL, also "Can AgenTack make the website for me?".
    assert len(answers) == 11 + ("/connect" in people_pages) + (BUILDER in people_pages)
    for answer in answers:
        lowered = answer.lower()
        assert not [w for w in API_WORDS if w in lowered], answer
    lifetime = next(a for a in answers if a.startswith("Sites in an account"))
    assert lifetime.startswith("Sites in an account stay online until you delete them; publishing an update replaces the whole site.")


@pytest.mark.parametrize("people_pages", COMBOS[:1], indirect=True)
def test_the_keep_note_is_in_the_markup_but_shows_only_at_keep_help(people_pages):
    from app.ui import UI_CSS

    for name in ("/login", "/dashboard"):
        assert '<p class="hint keep-help" id="keep-help">Made a site as a guest?' in people_pages[name], name
    # Hidden on every other visit; :target (from /dashboard#keep-help) shows it, and stays
    # when dashboard.js moves the address to /login.
    assert re.search(r"\.keep-help \{\n  display: none;\n\}", UI_CSS)
    target = re.search(r"\.keep-help:target \{(.*?)\}", UI_CSS, re.S).group(1)
    assert "display: block;" in target and "outline:" in target and "background:" in target


def test_the_peoples_dashboard_names_the_contact_address(settings):
    from app.ui.pages import dashboard_page

    page = dashboard_page("http://localhost:8001", contact_email='help@example.org"><b>').decode()
    assert 'data-contact="help@example.org&quot;&gt;&lt;b&gt;"' in page and "<b>" not in page
    assert "data-contact" not in dashboard_page("http://localhost:8001").decode()
    assert "data-contact" not in dashboard_page("http://localhost:8001", contact_email="x@example.org", agents=True).decode()
    with TestClient(create_api(replace(settings, contact_email="help@example.org")), base_url=API) as api:
        assert 'data-contact="help@example.org"' in api.get("/login").text
        assert "data-contact" not in api.get("/agents/login").text


@pytest.mark.parametrize("people_pages", COMBOS, indirect=True)
def test_people_pages_say_no_key_or_operator_outside_developer_parts(people_pages):
    class Visible(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.stack: list[tuple[str, bool]] = []
            self.text: list[str] = []

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            hidden = a.get("data-audience") == "developers" or tag in ("script", "style", "template", "head")
            if tag not in VOID:
                self.stack.append((tag, hidden))
            for name in ("placeholder", "aria-label", "title", "alt"):
                if a.get(name) and not any(h for _, h in self.stack):
                    self.text.append(a[name])

        def handle_endtag(self, tag):
            for i in range(len(self.stack) - 1, -1, -1):
                if self.stack[i][0] == tag:
                    del self.stack[i:]
                    break

        def handle_data(self, data):
            if data.strip() and not any(h for _, h in self.stack):
                self.text.append(data.strip())

    for name, page in people_pages.items():
        if name in LEGAL:
            continue  # the legal pages name keys and the operator on purpose
        parser = Visible()
        parser.feed(page)
        found = [t for t in parser.text if re.search(r"\bkeys?\b|operator", t, re.I)]
        assert found == [], (name, found)

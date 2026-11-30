"""The home page's "Works today with your agent" section: the chat demo, the connect
buttons, the "Try it in your browser" popup, and the /connect page for people."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from html import escape

import pytest
from fastapi.testclient import TestClient
from helpers import offsite_references, parse_page

from app import config, trial_rules
from app.api.main import create_app as create_api
from app.ui import UI_CSS_BYTES
from app.ui.pages import DEMO_ASKS, DEMO_ORDER, DEMO_SLUG, ProductFacts, TrialInfo, api_home, connect_page

MCP = "https://mcp.example.com/mcp"
API = "http://localhost:8000"
SITES = "http://localhost:8001"


def _facts(trial: bool = True, mcp: bool = True, keep: bool = True) -> ProductFacts:
    return ProductFacts(
        API, SITES, 5 * 2**20, 2**20, 200, 10, ("html", "css"),
        trial=TrialInfo(trial_rules.TrialLimits(max_sites=3), 60, 5, keep) if trial else None,
        mcp_url=MCP if mcp else "",
    )


def _section(page: str) -> str:
    return re.search(r'<section class="section demo-band".*?</section>\n', page, re.S).group(0)


def _home(**kwargs) -> str:
    return api_home(_facts(**kwargs)).decode()


@pytest.fixture
def mcp_api(settings: config.Settings) -> Iterator[TestClient]:
    with TestClient(create_api(replace(settings, mcp_url=MCP)), base_url=API) as client:
        yield client


def test_the_section_sits_right_under_the_hero():
    page = _home()
    assert page.index("</section>", page.index('class="ag-hero"')) < page.index("demo-band") < page.index('class="how"')
    section = _section(page)
    assert '<p class="eyebrow">Works today with your agent</p>' in section
    assert '<h2 id="demo-title">Ask your agent for a site. Get a live link back.</h2>' in section
    assert "Your agent writes the page, AgenTack puts it online, and you get the link. " in section
    assert page.count("<h1") == 1


def test_the_demo_is_hidden_from_screen_readers_with_a_visible_caption():
    section = _section(_home())
    demo = re.search(r'<figure class="demo">.*?</figure>', section, re.S).group(0)
    assert '<div class="demo-chat" aria-hidden="true">' in demo
    caption = re.search(r"<figcaption>(.*?)</figcaption>", demo, re.S).group(1)
    assert caption.startswith("Examples: you ask for a personal website, a portfolio from your CV")
    assert 'aria-hidden' not in caption
    # The example link is text, never a link, and uses the README's example slug.
    chat = demo.split("<figcaption>")[0]
    assert "<a " not in chat
    assert f'<span class="demo-url">localhost:8001/s/{DEMO_SLUG}/</span>' in chat
    assert "create_website" in chat and "Publishing with AgenTack…" in chat
    assert '<span class="demo-v demo-v1"><span class="demo-line">Make a personal website</span>' in chat


def test_the_demo_plays_three_requests_and_each_names_agentack():
    chat = _section(_home()).split("<figcaption>")[0]
    assert len(DEMO_ASKS) == 3
    for n, (lines, title, button) in enumerate(DEMO_ASKS, 1):
        # Named on purpose: with a plain "publish it", Claude uses its own Artifacts instead.
        assert lines[-1] == "and publish it with AgenTack."
        # Three short lines: the typing animation has three, and they must fit a 320 px phone.
        assert len(lines) == 3 and all(len(line) <= 30 for line in lines), lines
        ask = "".join(f'<span class="demo-line">{escape(line)}</span>' for line in lines)
        assert f'<span class="demo-v demo-v{n}">{ask}</span>' in chat
        assert f'<span class="demo-v demo-v{n}">{escape(title)}</span>' in chat
        assert f'<span class="demo-v demo-v{n}">{escape(button)}</span>' in chat
    # The request, the card's title and its button each swap in one grid cell.
    assert chat.count(" demo-swap") == 3


def test_the_personal_site_comes_back_between_the_others():
    # 1 2 1 3: the personal site every other round, twice as often as each of the others.
    assert DEMO_ORDER == (1, 2, 1, 3)
    css = UI_CSS_BYTES.decode()
    rounds = {1: [], 2: [], 3: []}
    for n in rounds:
        frames = re.search(r"@keyframes demo-show-%d \{(.*?)\n  \}" % n, css, re.S).group(1)
        for stops, value in re.findall(r"([\d%, ]+)\{ visibility: (\w+); \}", frames):
            for stop in stops.replace("%", "").split(","):
                rounds[n].append((int(stop), value))
    def shown(n: int, round_: int) -> bool:
        at = round_ * 25
        return max((stop, value) for stop, value in rounds[n] if stop <= at)[1] == "visible"
    for round_, n in enumerate(DEMO_ORDER):
        assert [shown(v, round_) for v in (1, 2, 3)] == [v == n for v in (1, 2, 3)], (round_, n)
    # Still, without motion: only the first one.
    assert ".demo-v2,\n.demo-v3 {\n  visibility: hidden;\n}" in css


@pytest.mark.parametrize("kwargs", [{}, {"trial": False}, {"mcp": False}, {"trial": False, "mcp": False}])
def test_no_script_no_style_and_nothing_offsite(kwargs):
    page = _home(**kwargs)
    section = _section(page)
    assert "<script" not in section and " style=" not in section and "<style" not in section
    assert offsite_references(page) == []
    for tag, attrs in parse_page(section).tags:
        for name in ("href", "src"):
            if name in attrs:
                assert attrs[name].startswith("/"), (tag, attrs)
    assert page.count("<h1") == 1


def test_connect_buttons_lead_to_connect_and_the_docs():
    section = _section(_home())
    actions = section.split('<div class="demo-actions">')[1]
    assert actions.startswith('\n<div class="clients">\n<a class="client-btn" href="/connect#claude">')
    assert "Add to Claude</a>" in actions
    assert '<a class="client-more" href="/agents/docs#mcp">Other MCP clients <span aria-hidden="true">→</span></a>' in actions
    assert "ChatGPT" not in section and "official" not in section.lower() and "partner" not in section.lower()


def test_the_claude_logo_shows_only_when_its_file_is_there():
    from app.ui.pages import _demo_section

    without = _demo_section(_facts(), logos={})
    assert '<a class="client-btn" href="/connect#claude">Add to Claude</a>' in without
    with_logo = _demo_section(_facts(), logos={"claude": "/clients/claude.svg"})
    assert '<img src="/clients/claude.svg" alt="" width="20" height="20">Add to Claude</a>' in with_logo


def test_the_popup_opens_and_closes_without_script():
    section = _section(_home())
    tags = parse_page(section).tags
    openers = [a for t, a in tags if t == "button" and a.get("popovertarget") and "popovertargetaction" not in a]
    assert [a["popovertarget"] for a in openers] == ["start-choice"]
    popups = [a for t, a in tags if a.get("id") == "start-choice"]
    assert len(popups) == 1 and "popover" in popups[0] and popups[0]["aria-labelledby"] == "start-choice-title"
    close = [a for t, a in tags if a.get("popovertargetaction") == "hide"]
    assert close == [{"type": "button", "class": "start-close", "popovertarget": "start-choice",
                      "popovertargetaction": "hide", "aria-label": "Close"}]
    assert '<h3 id="start-choice-title">How do you want to start?</h3>' in section
    assert "Both are free to try. Pick the one that fits." in section
    assert "<h4>I have my website files</h4>" in section and "<h4>I want my agent to build it</h4>" in section
    assert "Pick a folder with an <code>index.html</code>. No sign-up needed: guest sites stay online for 1 hour, up to 3 sites. Add your email to keep them, still free.</p>" in section
    # Never "free for 1 hour": the hour is the guest sites', and keeping them is free too.
    assert "free for" not in section
    assert '<a class="button" href="/login">Upload my files</a>' in section
    # The fallback link for browsers without popover, and the facts under the button.
    assert '<p class="demo-fallback"><a href="/login">Upload your files</a></p>' in section
    assert ('<p class="demo-fact">No sign-up needed: guest sites stay online for 1 hour, up to 3 sites. '
            "Add your email to keep them, still free.</p>") in section
    # Card 2 repeats the connect buttons: two "Add to Claude" in the section.
    assert section.count('href="/connect#claude"') == 2


def test_without_keep_the_fact_line_stops_at_the_limits():
    section = _section(_home(keep=False))
    assert '<p class="demo-fact">No sign-up needed: guest sites stay online for 1 hour, up to 3 sites.</p>' in section
    assert "keep them" not in section


def test_without_an_mcp_url_there_are_no_connect_buttons_and_no_card_two():
    section = _section(_home(mcp=False))
    assert "/connect" not in section and "client-btn" not in section and "Other MCP clients" not in section
    assert "I want my agent to build it" not in section
    assert "I have my website files" in section and 'popovertarget="start-choice"' in section


def test_without_free_keys_it_is_get_a_key_and_no_popup():
    section = _section(_home(trial=False))
    assert '<a class="ag-pill ag-pill-outline" href="/login">Get a key</a>' in section
    assert "popover" not in section and "guest sites" not in section and "I have my website files" not in section
    assert "Try it in your browser" not in section
    assert 'href="/connect#claude"' in section  # the connect buttons stay


# /connect -------------------------------------------------------------------------------


def test_connect_page_steps(mcp_api):
    r = mcp_api.get("/connect")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=300"
    text = r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert text.count("<h1") == 1 and "<h1>Connect AgenTack to your agent</h1>" in text
    assert '<section id="claude" class="card connect-card" aria-labelledby="claude-title">' in text
    for words in ("<strong>Plugins</strong>", "<strong>Add</strong>", "<strong>Add custom connector</strong>",
                  "<strong>Name</strong>", "<strong>MCP server URL</strong>", "<strong>Continue</strong>"):
        assert words in text
    assert f"<code>{MCP}</code>" in text
    assert "menu names can differ slightly on the web or in other versions" in text
    assert "Free accounts hold up to 3 sites.</p>" in text and "Contact us" not in text
    assert '<a href="/agents/docs#mcp">MCP setup in the API docs</a>' in text
    assert "<script>" not in text and " style=" not in text and offsite_references(text) == []
    assert "ChatGPT" not in text
    assert '<link rel="canonical" href="http://localhost:8000/connect">' in text


def test_connect_page_contact_link_and_sites_from_settings():
    page = connect_page(_facts(), 5, "help@example.org").decode()
    assert ('Free accounts hold up to 5 sites. <a href="mailto:help@example.org">Need more? Contact us.</a></p>'
            in page)


def test_connect_is_a_404_without_an_mcp_url(api):
    assert api.get("/connect").status_code == 404
    home = api.get("/").text
    assert "/connect" not in home and "client-btn" not in home
    assert "/connect" not in api.get("/sitemap.xml").text


def test_docs_and_sitemap_link_to_connect(mcp_api):
    assert '<a href="/connect#claude">steps to connect Claude</a>' in mcp_api.get("/agents/docs").text
    assert f"<loc>{API}/connect</loc>" in mcp_api.get("/sitemap.xml").text


# The Claude logo (app/ui/brand/clients/claude.svg, from Anthropic's press kit) ----------

CLAUDE_IMG = '<img src="/clients/claude.svg" alt="" width="20" height="20">Add to Claude</a>'


def test_the_claude_logo_is_served_as_a_safe_local_svg(api):
    r = api.get("/clients/claude.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    body = r.text
    assert body.startswith("<svg viewBox=") and 'width="' not in body.split(">", 1)[0]
    lowered = body.lower()
    assert "<script" not in lowered and 'href="http' not in lowered and "foreignobject" not in lowered
    assert not re.search(r"\son[a-z]+\s*=", lowered) and "<image" not in lowered and "@font" not in lowered
    assert len(r.content) < 4096


def test_the_real_logo_shows_on_the_home_page_and_connect(mcp_api):
    from app.ui import CLIENT_LOGOS

    assert CLIENT_LOGOS == {"claude": "/clients/claude.svg"}
    home = mcp_api.get("/").text
    assert home.count(CLAUDE_IMG) == 1  # no free keys in this app: no popup
    assert _home().count(CLAUDE_IMG) == 2  # free keys on: the section and the popup's second card
    assert offsite_references(home) == []
    connect = mcp_api.get("/connect").text
    assert ('<h2 id="claude-title" class="connect-app"><img src="/clients/claude.svg" alt="" width="28" '
            'height="28">Claude</h2>') in connect


def test_connect_heading_has_no_logo_without_the_file():
    page = connect_page(_facts(), 3, logos={}).decode()
    assert '<h2 id="claude-title" class="connect-app">Claude</h2>' in page

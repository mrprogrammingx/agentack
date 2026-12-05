"""The home page's "use your own agent" part (the chat demo, the connect buttons and the "Try
it in your browser" popup): the first screen without a build URL, the section right under
the prompt box with one (tests/test_build_page.py covers the box). And the /connect page
for people."""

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
from app.ui import HEADER_JS_URL, UI_CSS_BYTES
from app.ui.pages import DEFINITION, DEFINITION_NO_BUILD, DEMO_ASKS, DEMO_ORDER, DEMO_SLUG, ProductFacts, TrialInfo, api_home, connect_page

MCP = "https://mcp.example.com/mcp"
API = "http://localhost:8000"
SITES = "http://localhost:8001"
HEADLINE = '<h1 id="ag-title">Ask your agent for a site. Get a live link back.</h1>'
FORM_TAGS = {"input", "textarea", "select", "button", "form", "label"}


def _facts(trial: bool = True, mcp: bool = True, keep: bool = True) -> ProductFacts:
    return ProductFacts(
        API, SITES, 5 * 2**20, 2**20, 200, 10, ("html", "css"),
        trial=TrialInfo(trial_rules.TrialLimits(max_sites=3), 60, 5, keep) if trial else None,
        mcp_url=MCP if mcp else "",
    )


def _section(page: str) -> str:
    """The hero: from its <section> to the end of the demo that closes it."""
    return re.search(r'<section class="ag-hero".*?</figure>\n</section>\n', page, re.S).group(0)


def _main(section: str) -> str:
    """The hero's left column, without the popup."""
    main = section.split('<div class="hero-main">', 1)[1].split('<figure class="demo">', 1)[0]
    return main.split('<div id="start-choice"', 1)[0]


def _home(**kwargs) -> str:
    return api_home(_facts(**kwargs)).decode()


@pytest.fixture
def mcp_api(settings: config.Settings) -> Iterator[TestClient]:
    with TestClient(create_api(replace(settings, mcp_url=MCP)), base_url=API) as client:
        yield client


# The hero -------------------------------------------------------------------------------


@pytest.mark.parametrize("kwargs", [{}, {"trial": False}, {"mcp": False}, {"trial": False, "mcp": False}])
def test_the_hero_has_the_new_headline_and_the_only_h1(kwargs):
    page = _home(**kwargs)
    hero = _section(page)
    assert page.count("<h1") == 1 and HEADLINE in hero
    assert '<p class="eyebrow">Works today with your agent</p>' in hero
    # The answer-first line is the one definition, word for word (no build URL: no chat of ours).
    assert f'<p class="ag-sub">{DEFINITION_NO_BUILD}</p>' in hero
    # Nothing that doesn't work yet: no textarea, no disabled controls, no old builder copy.
    tags = parse_page(hero).tags
    assert not [t for t, _ in tags if t in {"textarea", "input", "form"}]
    assert not [a for t, a in tags if "disabled" in a or a.get("aria-disabled") == "true"]
    assert "Build something with your agent" not in page and "ag-box" not in page
    # The hero is the first section and the demo is its right column.
    assert page.index('class="ag-hero"') < page.index('class="how"')
    assert '<figure class="demo">' in hero


def test_on_a_phone_the_buttons_come_before_the_demo():
    hero = _section(_home())
    order = [hero.index(x) for x in ("<h1", 'class="ag-sub"', 'class="hero-cta"', 'class="demo-fact"',
                                      "Other MCP clients", '<figure class="demo">')]
    assert order == sorted(order)


def test_the_hero_buttons_with_everything_on():
    main = _main(_section(_home()))
    cta = re.search(r'<div class="hero-cta">\n(.*?)</div>', main, re.S).group(1)
    assert cta.startswith('<a class="ag-pill ag-pill-navy hero-btn" href="https://claude.ai/directory/agentack" target="_blank" rel="noopener">')
    assert 'Add to Claude<span class="new-tab" aria-hidden="true">↗</span><span class="visually-hidden"> (opens in a new tab)</span></a>' in cta
    assert ('<button type="button" class="ag-pill ag-pill-outline hero-btn" popovertarget="start-choice">'
            "Try it in your browser</button>") in cta
    assert ('<p class="demo-fact">No sign-up needed: guest sites stay online for 1 hour, up to 3 sites. '
            "Add your email to keep them, still free.</p>") in main
    assert '<p class="demo-fallback"><a href="/login">Upload your files</a></p>' in main
    assert ('<p class="hero-more"><a class="client-more" href="/connect#other-clients">Other MCP clients '
            '<span aria-hidden="true">→</span></a></p>') in main
    assert "ChatGPT" not in main and "official" not in main.lower() and "partner" not in main.lower()


def test_the_claude_logo_shows_only_when_its_file_is_there():
    from app.ui.pages import _ag_hero

    without = _ag_hero(_facts(), logos={})
    assert '<a class="ag-pill ag-pill-navy hero-btn" href="https://claude.ai/directory/agentack" target="_blank" rel="noopener">Add to Claude<span class="new-tab" aria-hidden="true">↗</span><span class="visually-hidden"> (opens in a new tab)</span></a>' in without
    with_logo = _ag_hero(_facts(), logos={"claude": "/clients/claude.svg"})
    assert ('<a class="ag-pill ag-pill-navy hero-btn" href="https://claude.ai/directory/agentack" target="_blank" rel="noopener"><img src="/clients/claude.svg" '
            'alt="" width="20" height="20">Add to Claude<span class="new-tab" aria-hidden="true">↗</span><span class="visually-hidden"> (opens in a new tab)</span></a>') in with_logo


@pytest.mark.parametrize("kwargs", [{}, {"trial": False}, {"mcp": False}, {"trial": False, "mcp": False}])
def test_no_script_no_style_and_nothing_offsite(kwargs):
    page = _home(**kwargs)
    # The only <script> tags are JSON-LD data blocks, which browsers never run, and the
    # header's sign-in state (/header.js, same origin).
    scripts = [a for t, a in parse_page(page).tags if t == "script"]
    assert scripts and all(a in ({"type": "application/ld+json"}, {"src": HEADER_JS_URL}) for a in scripts)
    assert scripts.count({"src": HEADER_JS_URL}) == 1
    assert " style=" not in page and "<style" not in page
    assert offsite_references(page) == []
    for part in (_section(page),):
        for tag, attrs in parse_page(part).tags:
            for name in ("href", "src"):
                if name in attrs:
                    # Same origin, except Add to Claude: AgenTack's listing in Claude's directory.
                    assert attrs[name].startswith("/") or attrs[name] == "https://claude.ai/directory/agentack", (tag, attrs)
    assert page.count("<h1") == 1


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
    # The popup's agent card repeats the connect buttons: two "Add to Claude" in the hero.
    assert section.count('href="https://claude.ai/directory/agentack" target="_blank" rel="noopener"') == 2


def test_without_keep_the_fact_line_stops_at_the_limits():
    section = _section(_home(keep=False))
    assert '<p class="demo-fact">No sign-up needed: guest sites stay online for 1 hour, up to 3 sites.</p>' in section
    assert "keep them" not in section


def test_without_an_mcp_url_there_is_no_add_to_claude_and_no_agent_card():
    page = _home(mcp=False)
    section = _section(page)
    assert "/connect" not in page and "Add to Claude" not in page and "Other MCP clients" not in page
    assert "I want my agent to build it" not in section
    # "Try it in your browser" is the main button then, and the popup keeps its first card.
    assert ('<div class="hero-cta">\n<button type="button" class="ag-pill ag-pill-navy hero-btn" '
            'popovertarget="start-choice">Try it in your browser</button>\n</div>') in section
    assert "I have my website files" in section


def test_without_free_keys_it_is_start_free_and_no_popup():
    section = _section(_home(trial=False))
    assert ('<a class="ag-pill ag-pill-outline hero-btn ag-out" href="/login">Start free</a>') in section
    assert "popover" not in section and "guest sites" not in section and "I have my website files" not in section
    assert "Try it in your browser" not in section and "demo-fallback" not in section
    assert 'href="https://claude.ai/directory/agentack"' in section  # Add to Claude stays


def test_with_neither_it_is_only_start_free():
    main = _main(_section(_home(trial=False, mcp=False)))
    cta = re.search(r'<div class="hero-cta">\n(.*?)</div>', main, re.S).group(1)
    assert cta == '<a class="ag-pill ag-pill-navy hero-btn ag-out" href="/login">Start free</a>\n'
    assert "demo-fact" not in main and "Other MCP clients" not in main


# No "Coming soon" ---------------------------------------------------------------------


@pytest.mark.parametrize("kwargs", [{}, {"trial": False}, {"mcp": False}])
def test_there_is_no_coming_soon_section(kwargs):
    page = _home(**kwargs)
    assert "Coming soon" not in page and "soon-band" not in page and "builder is coming soon" not in page
    # Right after the hosting section comes the FAQ.
    assert page.index('id="hosting-title"') < page.index('<section id="faq"')


def test_with_a_build_url_the_agent_part_is_the_section_under_the_prompt_box():
    from app.ui.pages import _ag_hero

    below = _ag_hero(replace(_facts(), build_url="https://build.example.com"), below=True)
    assert below.startswith('<section class="section agent-band" aria-labelledby="agent-title">\n')
    assert '<p class="eyebrow">Or use your own agent</p>' in below
    assert '<h2 id="agent-title">Ask your agent for a site. Get a live link back.</h2>' in below
    assert "<h1" not in below and "ag-glow" not in below
    # Everything else is kept: the definition, Add to Claude, the popup and the chat demo.
    assert f'<p class="ag-sub">{DEFINITION}</p>' in below
    assert 'href="https://claude.ai/directory/agentack"' in below and 'popovertarget="start-choice"' in below
    assert '<figure class="demo">' in below
    page = api_home(replace(_facts(), build_url="https://build.example.com")).decode()
    assert page.count("<h1") == 1 and page.count('id="start-choice"') == 1
    assert page.index('id="home-form"') < page.index('class="section agent-band"') < page.index('class="how"')


def test_the_old_builder_box_css_is_gone():
    css = UI_CSS_BYTES.decode()
    for selector in (".ag-box", ".ag-soon", ".ag-controls", ".ag-icon-btn", ".ag-mode", ".ag-send", ".ag-note",
                     ".demo-band", ".demo-start"):
        assert selector not in css, selector


# The chat demo --------------------------------------------------------------------------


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




# /connect -------------------------------------------------------------------------------


def test_connect_page_steps(mcp_api):
    r = mcp_api.get("/connect")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=300"
    text = r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert text.count("<h1") == 1 and "<h1>Connect your AI app to AgenTack</h1>" in text
    assert '<section id="claude" class="card connect-card" aria-labelledby="claude-title">' in text
    for words in ("<strong>Plugins</strong>", "<strong>Add</strong>", "<strong>Add custom connector</strong>",
                  "<strong>Name</strong>", "<strong>MCP server URL</strong>", "<strong>Continue</strong>"):
        assert words in text
    assert f"<code>{MCP}</code>" in text
    assert "menu names can differ slightly on the web or in other versions" in text
    assert 'Free accounts hold up to 3 sites. <a href="/pricing">Need more? See the plans.</a></p>' in text
    assert "Contact us" not in text
    assert '<a href="/agents/mcp">MCP server guide</a>' in text
    assert "<script>" not in text and " style=" not in text and offsite_references(text) == []
    # ChatGPT is named once, in the shared words (not tested yet, the ways that work), never with steps.
    assert text.count("ChatGPT’s own apps") == 1 and "AgenTack isn’t tested with ChatGPT’s own apps yet." in text
    assert "it isn’t in ChatGPT’s app directory" in text
    assert '<link rel="canonical" href="http://localhost:8000/connect">' in text


def test_connect_page_plans_link_and_sites_from_settings():
    page = connect_page(_facts(), 5, "help@example.org").decode()
    assert 'Free accounts hold up to 5 sites. <a href="/pricing">Need more? See the plans.</a></p>' in page


def test_connect_is_a_404_without_an_mcp_url(api):
    assert api.get("/connect").status_code == 404
    home = api.get("/").text
    assert "/connect" not in home and "client-btn" not in home
    assert "/connect" not in api.get("/sitemap.xml").text


def test_docs_and_sitemap_link_to_connect(mcp_api):
    assert '<a href="/connect#claude">steps to connect Claude</a>' in mcp_api.get("/agents/docs").text
    assert f"<loc>{API}/connect</loc>" in mcp_api.get("/sitemap.xml").text


# The Claude logo (app/ui/brand/clients/claude.svg, from Anthropic's press kit) ----------

CLAUDE_IMG = '<img src="/clients/claude.svg" alt="" width="20" height="20">Add to Claude<span class="new-tab" aria-hidden="true">↗</span><span class="visually-hidden"> (opens in a new tab)</span></a>'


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

    assert CLIENT_LOGOS == {name: f"/clients/{name}.svg" for name in ("claude", "chatgpt", "gemini", "cursor", "vscode")}
    home = mcp_api.get("/").text
    assert home.count(CLAUDE_IMG) == 1  # no free keys in this app: no popup
    assert _home().count(CLAUDE_IMG) == 2  # free keys on: the hero and the popup's second card
    assert offsite_references(home) == []
    connect = mcp_api.get("/connect").text
    assert ('<h2 id="claude-title" class="connect-app"><img src="/clients/claude.svg" alt="" width="28" '
            'height="28">Claude</h2>') in connect


def test_connect_heading_has_no_logo_without_the_file():
    page = connect_page(_facts(), 3, logos={}).decode()
    assert '<h2 id="claude-title" class="connect-app">Claude</h2>' in page
    assert '<h2 id="chatgpt-title" class="connect-app">ChatGPT</h2>' in page


def test_connect_claude_starts_with_the_directory(settings):
    from dataclasses import replace
    from fastapi.testclient import TestClient
    from app.api.main import create_app
    with TestClient(create_app(replace(settings, mcp_url="https://mcp.example.com/mcp")),
                    base_url="http://localhost:8000") as api:
        card = api.get("/connect").text.split('<section id="claude"', 1)[1].split("</section>", 1)[0]
        assert card.index('href="https://claude.ai/directory/agentack"') < card.index('claude-step-1')

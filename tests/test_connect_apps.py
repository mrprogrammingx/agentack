"""/connect's cards for more AI apps (ChatGPT, Gemini CLI, Cursor, VS Code): each linkable,
each with the MCP address and no key or token, the page still scriptless, the share card
drawn, and llms.txt and the FAQ naming the same apps."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from html import unescape

import pytest
from fastapi.testclient import TestClient
from helpers import offsite_references, parse_page
from test_trial_keys import clock, fake_turnstile, trial_settings  # noqa: F401 (fixtures)

from app.api.main import create_app as create_api
from app.ui.og import OG_DIR, og_card
from app.ui.pages import CONNECT_APPS, CONNECT_DESCRIPTION, CONNECT_TITLE, PAGE_UPDATED

API = "http://localhost:8000"
MCP = "https://mcp.example.com/mcp"
NEW = ("chatgpt", "gemini", "cursor", "vscode")


@pytest.fixture
def c(trial_settings, clock, fake_turnstile):
    with TestClient(create_api(replace(trial_settings, mcp_url=MCP), clock=clock, turnstile=fake_turnstile), base_url=API) as client:
        yield client


def section(page: str, anchor: str) -> str:
    return re.search(rf'<section id="{anchor}" class="card connect-card".*?</section>', page, re.S).group(0)


def test_each_new_app_has_its_own_card_with_the_address_and_no_secret(c):
    page = c.get("/connect").text
    order = [m for m in re.findall(r'<section id="([\w-]+)" class="card connect-card"', page)]
    assert order == ["claude", *NEW, "other-clients"]
    for anchor in NEW:
        card = section(page, anchor)
        assert f'aria-labelledby="{anchor}-title"' in card and f'<h2 id="{anchor}-title"' in card, anchor
        assert MCP in unescape(card), anchor
        words = unescape(re.sub(r"<[^>]+>", " ", card)).lower()
        assert not re.search(r"\bkeys?\b|token|bearer|authorization|ap_", words), anchor
        assert "make me a website about" in words, anchor
        for claim in ("supported", "official", "listed"):
            assert claim not in words, (anchor, claim)
    assert "isn’t in ChatGPT’s app directory" in section(page, "chatgpt")
    # The config snippets are valid JSON with the address (Gemini CLI: httpUrl; VS Code: type http).
    gemini = json.loads(unescape(re.search(r"<pre><code>(.*?)</code></pre>", section(page, "gemini"), re.S).group(1)))
    assert gemini == {"mcpServers": {"agentack": {"httpUrl": MCP}}}
    vscode = json.loads(unescape(re.search(r"<pre><code>(.*?)</code></pre>", section(page, "vscode"), re.S).group(1)))
    assert vscode == {"mcpServers": {"agentack": {"type": "http", "url": MCP}}}
    assert "any app that can add a remote MCP server by URL" in section(page, "other-clients")


def test_the_page_stays_scriptless_and_says_more_than_claude(c):
    r = c.get("/connect")
    page = r.text
    parts = parse_page(page)
    code = [a for a, _ in parts.scripts if a.get("type") != "application/ld+json"]
    assert len(code) == 1 and code[0]["src"].startswith("/header.js")
    assert all(not body.strip() for a, body in parts.scripts if a.get("src"))
    assert parts.styles == [] and " style=" not in page and offsite_references(page) == []
    assert "<h1>Connect your AI app to AgenTack</h1>" in page and page.count("<h1") == 1
    assert unescape(re.search(r"<title>(.*?)</title>", page).group(1)) == CONNECT_TITLE
    assert 50 <= len(CONNECT_TITLE) <= 60 and 140 <= len(CONNECT_DESCRIPTION) <= 160
    assert "Claude only" not in page and "ChatGPT" in CONNECT_TITLE
    howto = next(b for b in (json.loads(b) for a, b in parts.scripts if a.get("type") == "application/ld+json")
                 if b["@type"] == "HowTo")
    assert all(s["url"].endswith(tuple(f"#claude-step-{n}" for n in range(1, 6))) for s in howto["step"])
    assert PAGE_UPDATED["/connect"] == "2026-12-04"


def test_the_connect_card_exists():
    path, alt = og_card("/connect")
    assert (OG_DIR / path.rsplit("/", 1)[1]).is_file()
    assert alt.startswith("Connect your AI app to AgenTack")


def test_llms_and_the_faq_name_the_apps(c):
    people = c.get("/llms.txt").text.split("## For people", 1)[1].split("## For developers", 1)[0]
    for anchor, name in CONNECT_APPS:
        assert f"{name} ({API}/connect#{anchor})" in people, anchor
    home = c.get("/").text
    answer = home.split("<h3>Which AI agents can publish websites with AgenTack?</h3>\n<p>", 1)[1].split("</p>", 1)[0]
    for name in ("Claude", "ChatGPT", "Gemini CLI", "Cursor", "VS Code"):
        assert name in unescape(answer), name


def test_each_app_card_shows_its_logo_like_claude(c):
    page = c.get("/connect").text
    for anchor in ("claude", *NEW):
        heading = re.search(rf'<h2 id="{anchor}-title" class="connect-app">(.*?)</h2>', page).group(1)
        assert heading.startswith(f'<img src="/clients/{anchor}.svg" alt="" width="28" height="28">'), anchor
        r = c.get(f"/clients/{anchor}.svg")
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml"), anchor
        assert "<script" not in r.text and "href" not in r.text, anchor

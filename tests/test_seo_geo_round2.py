"""Search and AI-answer visibility, round 2: answer-first openings, the plans table for AI
assistants, the dated comparison on /publish-ai-website, one ChatGPT sentence everywhere,
HowTo and BreadcrumbList JSON-LD, a share image per page, links to /pricing, and the
/connect and /from-claude split."""

from __future__ import annotations

import json
import re
import struct
from dataclasses import replace
from html import unescape

import pytest
from fastapi.testclient import TestClient
from helpers import parse_page
from test_trial_keys import clock, fake_turnstile, trial_settings  # noqa: F401 (fixtures)

from app.api.main import create_app as create_api
from app.api.service import MAX_FILES, MAX_SITES_PER_KEY
from app.ui import site_domain
from app.ui.og import OG_CARDS, OG_DIR
from app.ui.pages import PAGE_UPDATED, SCALE_FILES, SCALE_SITES, chatgpt_words
from app.ui.seo import sitemap_paths

API = "http://localhost:8000"
APEX = "https://example.org"
MCP = "https://mcp.example.com/mcp"
BUILD = "https://build.example.com"
GUIDES = ("/personal-website", "/cv-portfolio", "/publish-ai-website")
APEX_GUIDES = ("/from-chatgpt", "/from-claude", "/from-gemini", "/from-grok", "/from-cursor", "/site-names")


@pytest.fixture
def app_client(trial_settings, clock, fake_turnstile):
    s = replace(trial_settings, mcp_url=MCP, build_url=BUILD, trial_key_ttl_minutes=90, trial_max_sites=4,
                trial_max_files=12)
    with TestClient(create_api(s, clock=clock, turnstile=fake_turnstile), base_url=API) as c:
        c.s = s
        yield c


def _apex(build: str = BUILD, mcp: str = MCP) -> dict[str, str]:
    from app.ui.pages import TrialInfo
    from app.trial_rules import TrialLimits

    c = site_domain.SiteDomainContext(
        apex=APEX, api=API, developers="https://sites.example.org", mcp_url=mcp, build_url=build,
        trial=TrialInfo(TrialLimits(), 60, 5, True),
    )
    return {path: body.decode() for path, body in site_domain.build(c).pages.items()}


def ld(page: str) -> list[dict]:
    return [json.loads(b) for a, b in parse_page(page).scripts if a.get("type") == "application/ld+json"]


def meta(page: str) -> dict[str, str]:
    out = {}
    for tag, attrs in parse_page(page).tags:
        if tag == "meta" and attrs.get("content") is not None:
            out[attrs.get("name") or attrs.get("property")] = unescape(attrs["content"])
    return out


def text(markup: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", "", markup)).split())


# 5. Answer-first openings


def test_each_guide_opens_with_an_answer(app_client):
    openings = {
        "/personal-website": "Yes: ask Claude or another AI agent to write your personal website",
        "/cv-portfolio": "Give your AI agent your CV and ask for a one-page portfolio site",
        "/publish-ai-website": "To put a web page an AI wrote online, it needs a host",
        "/ai-website-builder": "Yes. Describe the website you want",
        "/connect": "To publish websites from your AI app, add AgenTack by its address once",
    }
    for path, start in openings.items():
        sub = text(re.search(r'<p class="ag-sub">(.*?)</p>', app_client.get(path).text, re.S).group(1))
        assert sub.startswith(start), (path, sub)
    # Numbers from the settings, not fixed.
    for path in ("/personal-website", "/cv-portfolio"):
        assert "a free account keeps up to 4 sites" in text(app_client.get(path).text), path
    apex = _apex()
    for path in APEX_GUIDES:
        lead = text(re.search(r'<p class="sd-lead">(.*?)</p>', apex[path], re.S).group(1))
        assert lead.startswith(("To ", "A site's name")), (path, lead)


# 6. The plans table


def test_the_plans_table_follows_the_settings(app_client):
    full = app_client.get("/llms-full.txt").text
    table = full.split("## Plans\n\n", 1)[1].split("\n\n", 1)[0].splitlines()
    assert table[0] == "| Plan | Price monthly | Price yearly | Sites | Size per site | Files per site | File types | Expiry |"
    rows = {r.split(" | ")[0].strip("| "): [c.strip() for c in r.strip("|").split("|")] for r in table[2:]}
    assert list(rows) == ["Guest (no sign-up)", "Free", "Pro", "Scale"]
    assert rows["Guest (no sign-up)"][3:5] == ["4", "2 MB"] and rows["Guest (no sign-up)"][5] == "12"
    assert rows["Guest (no sign-up)"][7] == "Removed after 90 minutes"
    assert rows["Free"][1:6] == ["$0", "$0", "4", "2 MB", "12"] and rows["Free"][7] == "None"
    assert rows["Pro"][1:4] == ["$9 a month", "$84 a year ($7 a month)", str(MAX_SITES_PER_KEY)]
    assert rows["Pro"][5] == str(MAX_FILES)
    assert rows["Scale"][1:4] == ["$19 a month", "$180 a year ($15 a month)", str(SCALE_SITES)]
    assert rows["Scale"][5] == str(SCALE_FILES)
    assert "js" not in rows["Free"][6].split(", ") and "js" in rows["Pro"][6].split(", ")
    assert "the Plans table in" in app_client.get("/llms.txt").text


# 7. The comparison


def test_the_comparison_is_by_approach_dated_and_fair(app_client):
    page = app_client.get("/publish-ai-website").text
    table = page.split('<table class="compare">', 1)[1].split("</table>", 1)[0]
    heads = [text(h) for h in re.findall(r'<th scope="col">(.*?)</th>', table)]
    assert heads == ["Way", "What you need", "Time to a live link", "Cost to start", "Custom domain", "Good for"]
    ways = [text(w) for w in re.findall(r'<th scope="row">(.*?)</th>', table)]
    assert ways == [
        "Save the file and open it", "A chat app’s own share link", "A static host with a Git repository",
        "A drag-and-drop host", "AgenTack through your agent", "AgenTack’s builder",
    ]
    date = PAGE_UPDATED["/publish-ai-website"]
    assert f'Last checked <time datetime="{date}">{date}</time>' in page
    lowered = text(page).lower()
    assert " best " not in f" {lowered} " and "cheapest" not in lowered
    # Without a build URL, no builder row.
    with TestClient(create_api(replace(app_client.s, build_url="")), base_url=API) as plain:
        assert "AgenTack’s builder" not in plain.get("/publish-ai-website").text


# 8. ChatGPT


def test_chatgpt_is_described_the_same_way_everywhere(app_client):
    words = chatgpt_words(True)
    assert words.startswith("AgenTack isn’t tested with ChatGPT’s own apps yet.")
    for path in ("/", "/connect", "/publish-ai-website"):
        assert words in unescape(app_client.get(path).text), path
    assert words in app_client.get("/llms.txt").text
    apex = _apex()
    assert words in unescape(apex["/from-chatgpt"]) and words in unescape(apex["/"])
    for page in (*[app_client.get(p).text for p in ("/", "/connect", *GUIDES)], *apex.values()):
        assert "custom GPT" not in page and "developer mode" not in page


# 9. HowTo


def _howto_matches(page: str, url: str, anchor: str = "step") -> int:
    howto = next(b for b in ld(page) if b["@type"] == "HowTo")
    shown = [text(li) for li in re.findall(rf'<li id="{anchor}-\d+">(.*?)</li>', page, re.S)]
    assert shown and [s["text"] for s in howto["step"]] == shown == [s["name"] for s in howto["step"]]
    assert [s["url"] for s in howto["step"]] == [f"{url}#{anchor}-{n}" for n in range(1, len(shown) + 1)]
    return len(shown)


def test_howto_steps_are_the_visible_steps(app_client):
    for path in ("/personal-website", "/cv-portfolio", "/ai-website-builder"):
        assert _howto_matches(app_client.get(path).text, API + path) >= 3, path
    assert _howto_matches(app_client.get("/connect").text, API + "/connect", "claude-step") == 5
    apex = _apex()
    for path in ("/from-chatgpt", "/from-claude", "/from-gemini", "/from-grok", "/from-cursor", "/keep-your-site"):
        assert _howto_matches(apex[path], APEX + path) >= 3, path
    # A page without numbered steps has no HowTo.
    assert all(b["@type"] != "HowTo" for b in ld(app_client.get("/publish-ai-website").text))


# 10. Breadcrumbs


@pytest.mark.parametrize("path", [*GUIDES, "/ai-website-builder", "/pricing", "/security", "/about", "/connect"])
def test_the_guides_have_breadcrumbs(app_client, path):
    crumbs = [b for b in ld(app_client.get(path).text) if b["@type"] == "BreadcrumbList"]
    assert len(crumbs) == 1, path
    items = crumbs[0]["itemListElement"]
    assert [i["item"] for i in items] == [f"{API}/", f"{API}{path}"] and items[0]["name"] == "Home"
    assert items[1]["name"]


# 11. Share images


def _png_size(body: bytes) -> tuple[int, int]:
    assert body[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", body[16:24])


def test_every_card_is_drawn_small_and_the_right_size():
    for _key, name, title, line in OG_CARDS:
        path = OG_DIR / f"{name}.png"
        assert path.is_file(), f"{path.name} is missing: run uv run --with pillow python scripts/make_og_cards.py"
        body = path.read_bytes()
        assert _png_size(body) == (1200, 630) and len(body) < 150 * 1024, name
        assert title and line


def test_every_indexable_page_names_an_image_that_exists(app_client):
    pages = [(API + p, app_client.get(p).text) for p in sitemap_paths(connect=True, build=True)]
    pages += [(APEX + p, body) for p, body in _apex().items()]
    own = {key for key, *_ in OG_CARDS}
    for url, page in pages:
        m = meta(page)
        image = m["og:image"]
        assert m["twitter:image"] == image and m["og:image:width"] == "1200" and m["og:image:height"] == "630", url
        assert m["og:image:alt"] and m["twitter:image:alt"] == m["og:image:alt"], url
        assert image.startswith(API), url
        r = app_client.get(image.removeprefix(API))
        assert r.status_code == 200 and r.headers["content-type"] == "image/png", (url, image)
        key = url.removeprefix(API) if url.startswith(API) else "site:" + url.removeprefix(APEX)
        if key in own:
            assert "/og/" in image, url
            images = [b.get("image") for b in ld(page)]
            assert {"@type": "ImageObject", "url": image, "width": 1200, "height": 630} in images, url
    assert app_client.get("/og/no-such-card.png").status_code == 404


# 12. Links to /pricing


def test_pricing_is_linked_from_the_money_paths(app_client):
    home = app_client.get("/").text
    assert '<p class="hero-plans">Free to start · <a href="/pricing">see plans</a></p>' in home
    faq = home.split('<section id="faq"', 1)[1]
    cost = faq.split("<h3>How much does AgenTack cost?</h3>", 1)[1].split("</div>", 1)[0]
    assert '<a href="/pricing">See the plans and pricing</a>' in cost
    assert 'href="/pricing"' in app_client.get("/ai-website-builder").text
    for path in GUIDES:
        closing = app_client.get(path).text.split('<p class="guide-cta">', 1)[1].split("</p>", 1)[0]
        assert '<a href="/pricing">see the plans and pricing</a>' in closing, path
    apex = _apex()
    for path, page in apex.items():
        assert f'href="{API}/pricing"' in page, path
    for path in APEX_GUIDES:
        closing = re.search(r'<section class="sd-closing".*?</section>', apex[path], re.S).group(0)
        assert f'<a href="{API}/pricing">see the plans and pricing</a>' in closing, path
    assert "click here" not in home.lower()


# 13. /connect and /from-claude


def test_connect_and_from_claude_take_different_angles_and_link_each_other(app_client):
    connect = app_client.get("/connect").text
    claude = _apex()["/from-claude"]
    assert "<h1>Connect your AI app to AgenTack</h1>" in connect
    assert '<h1 id="sd-hero-title">Put what Claude made online</h1>' in claude
    assert meta(connect)["og:title"] != meta(claude)["og:title"]
    assert "Connect Your AI App" in meta(connect)["og:title"] and "Artifact" in meta(claude)["og:title"]
    assert f'href="{API}/connect#claude">Connect Claude to AgenTack</a>' in claude
    # /connect links back only when the bare sites domain exists (its apex).
    assert ("/from-claude" in connect) == bool(app_client.s.sites_domain)

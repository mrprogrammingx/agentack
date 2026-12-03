"""Search and AI-assistant visibility rules: every indexable page has its own title and
description of the right length, one h1 and a self canonical; the sitemap and noindex agree;
robots.txt names the AI crawlers; the JSON-LD has no rating or review markup; llms.txt speaks
to people and developers with the settings' limits; and "What is AgenTack?" has one answer."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import replace
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import asgi_get, parse_page
from test_trial_keys import clock, fake_turnstile, trial_settings  # noqa: F401 (fixtures)

from app.api.main import create_app as create_api
from app.sites.main import create_app as create_sites
from app.ui import HEADER_JS_URL
from app.ui.pages import DEFINITION, DEFINITION_DEVELOPERS, DEFINITION_NO_BUILD, PLANS
from app.ui.seo import AI_CRAWLERS, AI_TRAINING_CRAWLERS, PAGE_UPDATED, sitemap_paths

API = "http://localhost:8000"
SITES = "http://localhost:8001"
MCP = "https://mcp.example.com/mcp"
GITHUB = "https://github.com/example/agentack"
README = Path(__file__).resolve().parent.parent / "README.md"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
NOINDEX_PAGES = ("/login", "/dashboard", "/agents/login", "/agents/dashboard")
GUIDES = ("/personal-website", "/cv-portfolio", "/publish-ai-website")


@pytest.fixture
def full(trial_settings, clock, fake_turnstile):
    s = replace(trial_settings, mcp_url=MCP, github_url=GITHUB, trial_key_ttl_minutes=90, trial_max_sites=4)
    with TestClient(create_api(s, clock=clock, turnstile=fake_turnstile), base_url=API) as client:
        client.s = s
        yield client


@pytest.fixture
def full_settings_with_build(trial_settings, clock, fake_turnstile):
    """`full` with Build with AI turned on."""
    s = replace(trial_settings, mcp_url=MCP, github_url=GITHUB, build_url="https://build.example.com")
    with TestClient(create_api(s, clock=clock, turnstile=fake_turnstile), base_url=API) as client:
        client.s = s
        yield client


def meta(page: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for tag, attrs in parse_page(page).tags:
        if tag == "meta" and attrs.get("content") is not None and (attrs.get("name") or attrs.get("property")):
            out[attrs.get("name") or attrs.get("property")] = unescape(attrs["content"])
        if tag == "link" and attrs.get("rel") == "canonical":
            out["canonical"] = attrs["href"]
    out["title"] = unescape(re.search(r"<title>(.*?)</title>", page).group(1))
    return out


def json_ld(page: str) -> list[dict]:
    return [json.loads(body) for attrs, body in parse_page(page).scripts if attrs.get("type") == "application/ld+json"]


def sitemap(client) -> dict[str, str]:
    root = ET.fromstring(client.get("/sitemap.xml").content)
    return {u.find("s:loc", NS).text: u.find("s:lastmod", NS).text for u in root.findall("s:url", NS)}


# Every indexable page


def test_every_indexable_page_has_its_own_title_description_h1_and_canonical(full):
    titles, descriptions = set(), set()
    for path in sitemap_paths(connect=True):
        r = full.get(path)
        assert r.status_code == 200, path
        m = meta(r.text)
        assert 45 <= len(m["title"]) <= 60, (path, len(m["title"]), m["title"])
        assert 120 <= len(m["description"]) <= 160, (path, len(m["description"]), m["description"])
        assert m["canonical"] == API + path and m["og:url"] == API + path, path
        assert m["og:title"] == m["twitter:title"] == m["title"], path
        assert m["og:description"] == m["twitter:description"] == m["description"], path
        assert "robots" not in m and "x-robots-tag" not in r.headers, path
        assert r.text.count("<h1") == 1, path
        for tag, attrs in parse_page(r.text).tags:
            if tag == "img":
                assert "alt" in attrs, (path, attrs)
        titles.add(m["title"])
        descriptions.add(m["description"])
    sites_home = meta(asgi_get(create_sites(full.s), "/").body.decode())
    titles.add(sites_home["title"])
    descriptions.add(sites_home["description"])
    count = len(sitemap_paths(connect=True)) + 1
    assert len(titles) == count and len(descriptions) == count


def test_the_sitemap_and_noindex_agree(full, api):
    listed = sitemap(full)
    assert list(listed) == [API + path for path in sitemap_paths(connect=True)]
    for loc, lastmod in listed.items():
        path = loc.removeprefix(API)
        # lastmod is the page's own date, set by hand, never the time of the request.
        assert lastmod == PAGE_UPDATED[path] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", lastmod), loc
        r = full.get(path)
        assert "robots" not in meta(r.text) and "x-robots-tag" not in r.headers, loc
    for path in NOINDEX_PAGES:
        assert API + path not in listed
        assert 'name="robots" content="noindex"' in full.get(path).text, path
    # Without an MCP URL, /connect and /agents/mcp are 404 and left out.
    bare = sitemap(api)
    assert f"{API}/connect" not in bare and f"{API}/agents/mcp" not in bare
    assert api.get("/agents/mcp").status_code == 404 and api.get("/connect").status_code == 404
    for path in GUIDES:
        assert API + path in bare and api.get(path).status_code == 200


def test_robots_names_every_ai_crawler_and_keeps_users_sites_out_of_training(full):
    text = full.get("/robots.txt").text
    for bot in ("GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User",
                "PerplexityBot", "Google-Extended", "Applebot-Extended", "CCBot"):
        assert bot in AI_CRAWLERS and f"User-agent: {bot}\n" in text, bot
    for group in text.split("\n\n")[:2]:
        assert "Allow: /\n" in group + "\n" and "Disallow: /v1/" in group and "Disallow: /admin" in group
    assert "Disallow: /\n" not in text
    sites_robots = asgi_get(create_sites(full.s), "/robots.txt").body.decode()
    training = sites_robots.split("\n\n")[1]
    assert all(f"User-agent: {bot}\n" in training for bot in AI_TRAINING_CRAWLERS)
    assert "OAI-SearchBot" not in sites_robots and "Disallow: /s/" in training


def test_json_ld_parses_and_has_no_ratings_or_reviews(full):
    for path in (*sitemap_paths(connect=True), "/login"):
        page = full.get(path).text
        blocks = json_ld(page)
        raw = json.dumps(blocks)
        for banned in ("AggregateRating", "Review", "ratingValue", "reviewCount"):
            assert banned not in raw, (path, banned)
    home = json_ld(full.get("/").text)
    org = next(i for b in home for i in b.get("@graph", []) if i["@type"] == "Organization")
    assert org["sameAs"] == [GITHUB] and org["description"] == DEFINITION_NO_BUILD
    app = next(b for b in home if b.get("@type") == "SoftwareApplication")
    assert app["description"] == f"{DEFINITION_NO_BUILD} {DEFINITION_DEVELOPERS}"
    assert app["applicationCategory"] == "WebApplication" and app["isAccessibleForFree"] is True
    assert [(o["name"], o["price"]) for o in app["offers"]] == [(n, str(m)) for _k, n, m, _y in PLANS]


def test_no_sign_up_free_claims_without_free_keys(api):
    home = json_ld(api.get("/").text)
    app = next(b for b in home if b.get("@type") == "SoftwareApplication")
    # The Free plan is free with or without guests; the offers are the plans, never a guest trial.
    assert "guest" not in json.dumps(app["offers"]).lower() and "no sign-up" not in json.dumps(app).lower()
    assert "guest" not in meta(api.get("/").text)["description"]


# One definition everywhere


def test_what_is_agentack_has_one_answer_everywhere(full):
    # Without a build URL there is no chat of ours to name: the hosting definition.
    both = f"{DEFINITION_NO_BUILD} {DEFINITION_DEVELOPERS}"
    home = full.get("/").text
    assert f'<p class="ag-sub">{DEFINITION_NO_BUILD}</p>' in home and DEFINITION not in home
    assert "<h3>What is AgenTack?</h3>\n<p>" + both + "</p>" in home
    assert f"<p>{both}</p>" in full.get("/about").text
    assert full.get("/llms.txt").text.startswith(f"# AgenTack\n\n> {both}\n")
    # The README describes the whole product, Build with AI included.
    readme = " ".join(README.read_text(encoding="utf-8").split())
    assert f"{DEFINITION} {DEFINITION_DEVELOPERS}" in readme


def test_with_a_build_url_the_definition_names_our_chat_everywhere(full_settings_with_build):
    client = full_settings_with_build
    both = f"{DEFINITION} {DEFINITION_DEVELOPERS}"
    home = client.get("/").text
    assert f'<p class="ag-sub">{DEFINITION}</p>' in home
    blocks = json_ld(home)
    org = next(i for b in blocks for i in b.get("@graph", []) if i["@type"] == "Organization")
    app = next(b for b in blocks if b.get("@type") == "SoftwareApplication")
    assert org["description"] == DEFINITION and app["description"] == both
    llms = client.get("/llms.txt").text
    assert llms.splitlines()[2] == f"> {both}"
    # Build with AI: in the FAQ (and its JSON-LD) and in llms.txt, only with the build URL.
    faq = next(b for b in blocks if b.get("@type") == "FAQPage")
    answers = {q["name"]: q["acceptedAnswer"]["text"] for q in faq["mainEntity"]}
    assert answers["Can AgenTack make the website for me?"].startswith("Yes, with Build with AI: no agent of your own needed.")
    assert "<h3>Can AgenTack make the website for me?</h3>" in home
    assert f"- Build with AI: describe your site in our chat at {API}/build " in llms
    assert "about 5 to 10 minutes" in llms and f"[Build with AI]({API}/build)" in llms
    assert "Can AgenTack make the website for me?" in client.get("/llms-full.txt").text


def test_without_a_build_url_nothing_names_build_with_ai(full):
    home = full.get("/").text
    assert "Can AgenTack make the website for me?" not in home and "our chat" not in home
    for path in ("/llms.txt", "/llms-full.txt"):
        text = full.get(path).text
        assert "Build with AI" not in text and "/build" not in text and "our chat" not in text, path


def test_no_untested_chatgpt_claim(full):
    for path in ("/", "/connect", *GUIDES):
        text = full.get(path).text
        assert "custom GPT" not in text, path
    ways = full.get("/publish-ai-website").text
    assert "AgenTack isn’t tested with ChatGPT’s own apps yet." in ways


# llms.txt


def test_llms_txt_speaks_to_people_and_developers_with_the_settings_limits(full):
    text = full.get("/llms.txt").text
    people, developers = text.split("## For people\n", 1)[1].split("## For developers and agents\n", 1)
    assert f"{API}/connect" in people and f"{API}/login" in people
    assert "Guest sites stay online for 90 minutes, up to 4 sites." in people
    assert "Free accounts hold up to 4 sites." in people and "No custom domains yet." not in people
    assert f"- Plans: {API}/pricing. Pro and Scale cost more: Pro $9 a month and Scale $19 a month " in people
    assert "($7 and $15 a month paid yearly). Custom domains come with Scale." in people
    assert "key" not in people.lower()
    assert f"MCP server (Streamable HTTP): {MCP}" in developers and f"curl -X POST {API}/v1/sites" in developers
    for path in ("/agents/docs", "/agents/mcp", *GUIDES, "/about", "/privacy", "/terms"):
        assert f"]({API}{path})" in text, path
    full_text = full.get("/llms-full.txt").text
    assert full_text.startswith(text) and "### What is AgenTack?" in full_text


def test_llms_txt_without_mcp_or_free_keys_promises_neither(api):
    text = api.get("/llms.txt").text
    assert "/connect" not in text and "MCP" not in text and "guest" not in text.lower()
    assert text.startswith(f"# AgenTack\n\n> {DEFINITION_NO_BUILD} Developers and agents publish a static site with one HTTP request.\n")


# The new pages


@pytest.mark.parametrize("path", GUIDES)
def test_guides_link_past_the_free_sites_to_the_plans(full, path):
    page = full.get(path).text
    assert 'Free accounts hold up to 4 sites, with no time limit. <a href="/pricing">Need more? See the plans.</a>' in page


@pytest.mark.parametrize("path", GUIDES)
def test_guides_are_light_scriptless_answer_first_and_linked(full, path):
    page = full.get(path).text
    # The only script is the header's sign-in state (JSON-LD blocks are data, never run).
    code = page.count("<script") - page.count('<script type="application/ld+json">')
    assert '<body class="ag-home ag-app">' in page and code == 1 and f'<script src="{HEADER_JS_URL}"></script>' in page
    sub = re.search(r'<p class="ag-sub">(.*?)</p>', page).group(1)
    assert "AgenTack" in sub or "agent" in sub
    assert 'href="/connect#claude"' in page or path == "/publish-ai-website"
    assert '<footer class="site-footer">' in page
    # Linked from the home page and /connect, and to the other guides.
    assert f'href="{path}"' in full.get("/").text and f'href="{path}"' in full.get("/connect").text
    others = [g for g in GUIDES if g != path]
    assert all(f'href="{g}"' in page for g in others)


def test_guides_quote_the_free_limits_from_settings(full):
    for path in GUIDES:
        text = re.sub(r"<[^>]+>", "", full.get(path).text)
        assert "guest sites stay online for 90 minutes, up to 4 sites" in text, path
        assert "Free accounts hold up to 4 sites" in text, path


def test_guides_without_an_mcp_url_say_to_upload_instead(api):
    page = api.get("/personal-website").text
    assert "/connect" not in page and 'href="/login">dashboard</a>' in page


def test_the_mcp_page_is_for_developers(full):
    page = full.get("/agents/mcp").text
    assert "ag-home" not in page and "<script" not in page and page.count("<h1") == 1
    assert f"<code>{MCP}</code>" in page and "create_website" in page
    assert "up to 10 sites of up to 100 files" in page and "Free accounts: 4 sites" in page
    # Reached from the docs and from the home page's developer section only.
    assert 'href="/agents/mcp"' in full.get("/agents/docs").text
    home = full.get("/").text
    dev_zone = home.split('<div class="dev-zone" data-audience="developers">', 1)[1].split("</div>\n<section class=\"section soon-band\"", 1)[0]
    assert 'href="/agents/mcp"' in dev_zone

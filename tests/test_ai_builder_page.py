"""/ai-website-builder (only with a build URL), the home page's developer heading, and the
pages' "last changed" dates (the sitemap's lastmod and each page's dateModified)."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import replace
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import offsite_references, parse_page
from test_trial_keys import clock, fake_turnstile, trial_settings  # noqa: F401 (fixtures)

from app.api.main import create_app as create_api
from app.api.pages import PAGE_CSP, PUBLIC_PAGE_CACHE
from app.legal import ABOUT_PATH
from app.ui import site_domain
from app.ui.pages import (
    AI_BUILDER_PATH,
    BUILD_PATH,
    CONNECT_PATH,
    CV_PATH,
    MCP_PAGE_PATH,
    PERSONAL_PATH,
    PRICING_PATH,
    SECURITY_PATH,
    WAYS_PATH,
)
from app.ui.seo import PAGE_UPDATED, SITES_HOME_UPDATED, sites_sitemap_xml

API = "http://localhost:8000"
MCP = "https://mcp.example.com/mcp"
BUILD = "https://build.example.com"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
ROOT = Path(__file__).resolve().parent.parent

# Each page's "last changed" date. Bump this together with the page's copy: a date here
# that moves is a decision someone made, visible in review.
PAGE_DATES = {
    "/": "2026-12-04",
    CONNECT_PATH: "2026-12-04",
    MCP_PAGE_PATH: "2026-12-01",
    AI_BUILDER_PATH: "2026-12-04",
    PERSONAL_PATH: "2026-12-04",
    CV_PATH: "2026-12-04",
    WAYS_PATH: "2026-12-04",
    PRICING_PATH: "2026-12-04",
    SECURITY_PATH: "2026-12-02",
    ABOUT_PATH: "2026-12-04",
}
# The sites host's home page, and the bare sites domain's pages (its home, and every other one).
SITES_HOME_DATE = "2026-12-04"
APEX_HOME_DATE = "2026-12-04"
APEX_PAGES_DATE = "2026-12-04"


def test_every_page_date_is_the_one_listed_here():
    for path, date in PAGE_DATES.items():
        assert PAGE_UPDATED[path] == date, path
    assert SITES_HOME_UPDATED == SITES_HOME_DATE
    assert site_domain.HOME_UPDATED == APEX_HOME_DATE and site_domain.UPDATED == APEX_PAGES_DATE
    assert site_domain.updated("/") == APEX_HOME_DATE and site_domain.updated("/from-claude") == APEX_PAGES_DATE


def _client(s, clock, fake_turnstile, **change) -> TestClient:
    return TestClient(create_api(replace(s, **change), clock=clock, turnstile=fake_turnstile), base_url=API)


@pytest.fixture
def built(trial_settings, clock, fake_turnstile):
    with _client(trial_settings, clock, fake_turnstile, mcp_url=MCP, build_url=BUILD) as c:
        yield c


@pytest.fixture
def plain(trial_settings, clock, fake_turnstile):
    with _client(trial_settings, clock, fake_turnstile, mcp_url=MCP) as c:
        yield c


def sitemap(c) -> dict[str, str]:
    root = ET.fromstring(c.get("/sitemap.xml").content)
    return {u.find("s:loc", NS).text: u.find("s:lastmod", NS).text for u in root.findall("s:url", NS)}


def json_ld(page: str) -> list[dict]:
    return [json.loads(body) for attrs, body in parse_page(page).scripts if attrs.get("type") == "application/ld+json"]


# Item 1: the home page's developer section


def test_no_page_says_not_a_website_builder(built, plain):
    for c in (built, plain):
        home = c.get("/").text
        assert "not a website builder" not in home.lower()
        dev = home.split('<div class="dev-zone" data-audience="developers">', 1)[1].split("</div>\n<section id=\"faq\"", 1)[0]
        assert '<h2 id="hosting-title">A static site hosting API for agents</h2>' in dev
        hosting = dev.split('id="hosting-title"', 1)[1].split("</section>", 1)[0]
        assert "sandbox" in hosting and "stored as hashes" in hosting and "Pro accounts hold up to" in hosting
        assert "full key" not in hosting
        assert "full key" not in c.get("/llms-full.txt").text and "full account" not in c.get("/llms.txt").text
    for folder in ("app", "tests"):
        for path in (ROOT / folder).rglob("*.py"):
            if path.name != Path(__file__).name:
                assert "not a website builder" not in path.read_text().lower(), path


# Items 2 and 3: the dates


def test_the_sitemap_and_each_pages_date_agree(built):
    listed = sitemap(built)
    for path, date in PAGE_DATES.items():
        assert listed[API + path] == date, path
    for path in (PRICING_PATH, AI_BUILDER_PATH, SECURITY_PATH):
        page = json_ld(built.get(path).text)
        webpage = next(b for b in page if b["@type"] == "WebPage")
        assert webpage["dateModified"] == listed[API + path] == PAGE_DATES[path], path


def test_the_sites_hosts_dates():
    """The sites host's home (its sitemap) and the bare sites domain's pages (sitemap and
    dateModified) carry their own dates."""
    assert f"<lastmod>{SITES_HOME_DATE}</lastmod>" in sites_sitemap_xml("https://sites.example.org")
    pages = site_domain.build(
        site_domain.SiteDomainContext(apex="https://example.org", api=API, developers="https://sites.example.org")
    )
    lastmods = dict(re.findall(r"<loc>https://example.org(.*?)</loc><lastmod>(.*?)</lastmod>", pages.sitemap_xml))
    assert lastmods.pop("/") == APEX_HOME_DATE
    assert lastmods and set(lastmods.values()) == {APEX_PAGES_DATE}
    home = next(b for b in json_ld(pages.pages["/"].decode()) if "dateModified" in b)
    assert home["dateModified"] == APEX_HOME_DATE


# Item 4: /ai-website-builder


def test_the_page_exists_only_with_a_build_url(built, plain):
    r = built.get(AI_BUILDER_PATH)
    assert r.status_code == 200
    assert r.headers["cache-control"] == PUBLIC_PAGE_CACHE == "public, max-age=300"
    assert r.headers["content-security-policy"] == PAGE_CSP
    assert plain.get(AI_BUILDER_PATH).status_code == 404
    assert API + AI_BUILDER_PATH in sitemap(built)
    assert API + AI_BUILDER_PATH not in sitemap(plain)


def test_title_description_h1_and_the_start_button(built):
    page = built.get(AI_BUILDER_PATH).text
    title = unescape(re.search(r"<title>(.*?)</title>", page).group(1))
    description = unescape(re.search(r'<meta name="description" content="([^"]*)"', page).group(1))
    assert 50 <= len(title) <= 60, title
    assert 140 <= len(description) <= 160, description
    assert page.count("<h1") == 1
    hero = page.split('<section class="ag-app-hero">', 1)[1].split("</section>", 1)[0]
    assert f'<a class="ag-pill ag-pill-navy hero-btn" href="{BUILD_PATH}">Start building</a>' in hero
    assert "5 to 10 minutes" in hero
    for href in (BUILD_PATH, PRICING_PATH, PERSONAL_PATH, CV_PATH):
        assert f'href="{href}"' in page, href
    # The demo poster the home page already serves, with alt text.
    img = next(a for t, a in parse_page(page).tags if t == "img" and a.get("src") == "/agentack-demo-poster.jpg")
    assert img.get("alt")


def test_the_faq_json_ld_is_the_visible_faq_and_there_are_breadcrumbs(built):
    page = built.get(AI_BUILDER_PATH).text
    blocks = json_ld(page)
    assert [b["@type"] for b in blocks] == ["WebPage", "FAQPage", "HowTo", "BreadcrumbList"]
    faq = blocks[1]["mainEntity"]
    shown = page.split('<section id="questions"', 1)[1].split("</section>", 1)[0]
    visible = [(unescape(q), unescape(a)) for q, a in re.findall(r"<h3>(.*?)</h3>\n<p>(.*?)</p>", shown)]
    assert visible == [(e["name"], e["acceptedAnswer"]["text"]) for e in faq]
    assert 3 <= len(faq) <= 5
    crumbs = blocks[3]["itemListElement"]
    assert [c["item"] for c in crumbs] == [f"{API}/", f"{API}{AI_BUILDER_PATH}"]


def test_no_inline_script_or_style_and_nothing_off_site(built):
    page = built.get(AI_BUILDER_PATH).text
    parts = parse_page(page)
    assert parts.styles == []
    # JSON-LD is data, not script; the one script is /header.js.
    code = [(attrs, body) for attrs, body in parts.scripts if attrs.get("type") != "application/ld+json"]
    assert len(code) == 1 and code[0][0]["src"].startswith("/header.js") and not code[0][1].strip()
    assert not any("style" in attrs for _, attrs in parts.tags)
    assert offsite_references(page) == []


def test_links_to_the_page_only_with_a_build_url(built, plain):
    href = f'href="{AI_BUILDER_PATH}"'
    home = built.get("/").text
    assert href in home.split('<section id="faq"', 1)[0].split("</h1>", 1)[1].split("ag-demo", 1)[0]  # Build with AI
    faq = home.split('<section id="faq"', 1)[1]
    assert "<h3>Can AgenTack make the website for me?</h3>" in faq
    assert faq.split("Can AgenTack make the website for me?", 1)[1].split("</div>", 1)[0].count(href) == 1
    assert href in built.get(PRICING_PATH).text
    footer = built.get(PERSONAL_PATH).text.split('<footer class="site-footer">', 1)[1]
    assert f'<li><a {href}>AI website builder</a></li>' in footer.split('id="footer-tools"', 1)[0]
    for name in ("/llms.txt", "/llms-full.txt"):
        text = built.get(name).text
        people = text.split("## For people", 1)[1].split("## For developers", 1)[0]
        assert API + AI_BUILDER_PATH in people, name
    for path in ("/", PRICING_PATH, PERSONAL_PATH, CV_PATH, WAYS_PATH, "/login", "/llms.txt", "/llms-full.txt", "/sitemap.xml"):
        assert AI_BUILDER_PATH not in plain.get(path).text, path

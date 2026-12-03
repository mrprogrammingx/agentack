"""Search and AI visibility: head tags, JSON-LD, robots.txt, sitemap.xml, llms.txt,
canonical URLs and noindex. Every URL comes from the configured base URLs."""

from __future__ import annotations

import html
import json
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from helpers import SITE_MODES, asgi_get, create_site, parse_page, site_at
from test_trial_keys import (  # noqa: F401 (fixtures)
    clock,
    fake_turnstile,
    trial_api,
    trial_key,
    trial_settings,
)

from app.api.main import create_app as create_api
from app.legal import LEGAL_VERSION
from app.api.service import MAX_FILES, MAX_SITES_PER_KEY
from app.sites.main import create_app as create_sites
from app.sites.main import error_pages
from app.ui import OG_IMAGE_BYTES, Seo, render_page
from app.ui.pages import (
    ABOUT_DESCRIPTION,
    ABOUT_TITLE,
    DOCS_DESCRIPTION,
    DOCS_TITLE,
    DOCS_UPDATED,
    HOME_DESCRIPTION,
    HOME_DESCRIPTION_NO_BUILD,
    HOME_DESCRIPTION_NO_BUILD_NO_GUEST,
    HOME_DESCRIPTION_NO_GUEST,
    HOME_TITLE,
    PLANS,
    SITES_EXPIRED,
    SITES_HOME_DESCRIPTION,
    SITES_HOME_TITLE,
)

API = "http://localhost:8000"
SITES = "http://localhost:8001"


def head_meta(text: str) -> dict[str, str]:
    """name/property → content, plus "canonical" → href and "title" → <title>."""
    out: dict[str, str] = {}
    for tag, attrs in parse_page(text).tags:
        if tag == "meta" and attrs.get("content") is not None:
            key = attrs.get("name") or attrs.get("property")
            if key:
                out[key] = attrs["content"]
        if tag == "link" and attrs.get("rel") == "canonical":
            out["canonical"] = attrs["href"]
    out["title"] = re.search(r"<title>(.*?)</title>", text).group(1)
    return out


def json_ld(text: str) -> list[dict]:
    return [json.loads(body) for attrs, body in parse_page(text).scripts if attrs.get("type") == "application/ld+json"]


def ld_types(blocks: list[dict]) -> set[str]:
    types = set()
    for block in blocks:
        for item in block.get("@graph", [block]):
            types.add(item["@type"])
    return types


def visible_text(html: str) -> str:
    html = re.sub(r"<script.*?</script>", " ", html, flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


# Titles and descriptions


@pytest.mark.parametrize(
    ("title", "description"),
    [(HOME_TITLE, HOME_DESCRIPTION), (DOCS_TITLE, DOCS_DESCRIPTION), (SITES_HOME_TITLE, SITES_HOME_DESCRIPTION)],
)
def test_titles_and_descriptions_fit_search_results(title, description):
    assert len(title) <= 60 and len(description) <= 155


@pytest.mark.parametrize(
    "description",
    [HOME_DESCRIPTION, HOME_DESCRIPTION_NO_GUEST, HOME_DESCRIPTION_NO_BUILD, HOME_DESCRIPTION_NO_BUILD_NO_GUEST,
     SITES_HOME_DESCRIPTION, ABOUT_DESCRIPTION],
)
def test_every_new_description_is_140_to_160_characters(description):
    assert 140 <= len(description) <= 160, (len(description), description)


@pytest.mark.parametrize("title", [HOME_TITLE, SITES_HOME_TITLE, ABOUT_TITLE])
def test_every_new_title_is_50_to_60_characters(title):
    assert 50 <= len(title) <= 60, (len(title), title)


def test_home_descriptions_name_our_chat_only_for_the_build_variants():
    assert "our chat" in HOME_DESCRIPTION and "our chat" in HOME_DESCRIPTION_NO_GUEST
    assert "chat" not in HOME_DESCRIPTION_NO_BUILD and "chat" not in HOME_DESCRIPTION_NO_BUILD_NO_GUEST
    assert "guest" not in HOME_DESCRIPTION_NO_GUEST and "guest" not in HOME_DESCRIPTION_NO_BUILD_NO_GUEST


def test_titles_and_descriptions_are_unique():
    assert len({HOME_TITLE, DOCS_TITLE, SITES_HOME_TITLE}) == 3
    assert len({HOME_DESCRIPTION, DOCS_DESCRIPTION, SITES_HOME_DESCRIPTION}) == 3
    assert HOME_TITLE == "AgenTack: Get a Website Made and Put Online With AI"
    assert DOCS_TITLE == "AgenTack API: Publish a Static Site in One Request"


# Head tags


@pytest.mark.parametrize(
    ("path", "title", "description", "canonical"),
    # The api fixture has no free keys, so the home page says how to start without a guest.
    [("/", HOME_TITLE, HOME_DESCRIPTION_NO_BUILD_NO_GUEST, f"{API}/"), ("/agents/docs", DOCS_TITLE, DOCS_DESCRIPTION, f"{API}/agents/docs")],
)
def test_api_pages_have_full_head_tags(api, path, title, description, canonical):
    meta = head_meta(api.get(path).text)
    assert meta["title"] == title
    assert meta["description"] == description
    assert meta["canonical"] == canonical
    assert meta["og:title"] == meta["twitter:title"] == title
    assert meta["og:description"] == meta["twitter:description"] == description
    assert meta["og:url"] == canonical
    # The home page has its own card; the docs keep the shared one.
    own = {"/": f"{API}/og/home.png"}.get(path, f"{API}/og-image.png")
    assert meta["og:image"] == meta["twitter:image"] == own
    assert meta["og:site_name"] == "AgenTack"
    assert meta["twitter:card"] == "summary_large_image"
    assert "robots" not in meta


def test_head_urls_follow_the_configured_base_urls(settings):
    custom = replace(settings, api_base_url="https://api.example.test/", sites_base_url="https://pages.example.test")
    with TestClient(create_api(custom)) as api:
        meta = head_meta(api.get("/agents/docs").text)
    assert meta["canonical"] == "https://api.example.test/agents/docs"
    assert meta["og:image"] == "https://api.example.test/og-image.png"
    sites_meta = head_meta(asgi_get(create_sites(custom), "/").body.decode())
    assert sites_meta["canonical"] == "https://pages.example.test/"
    assert sites_meta["og:image"] == "https://api.example.test/og-image.png"


def test_sites_home_stays_out_of_search(sites):
    # Path mode: users' sites share the sites host under /s/, so its home page is noindex
    # (links still followed) with its own canonical, and the host has no sitemap. With sites on
    # their own subdomains it is indexed instead (test_site_addresses).
    meta = head_meta(asgi_get(sites.app, "/").body.decode())
    assert meta["robots"] == "noindex" and meta["canonical"] == f"{SITES}/"
    assert meta["title"] == SITES_HOME_TITLE and meta["description"] == SITES_HOME_DESCRIPTION
    assert meta["og:image"] == f"{API}/og-image.png"
    assert "Sitemap:" not in asgi_get(sites.app, "/robots.txt").body.decode()
    assert asgi_get(sites.app, "/sitemap.xml").status == 404


def test_dashboard_and_error_pages_stay_noindex(api):
    for path in ("/login", "/dashboard", "/agents/login", "/agents/dashboard"):
        meta = head_meta(api.get(path).text)
        assert meta["robots"] == "noindex" and "canonical" not in meta, path
    assert 'content="noindex"' in SITES_EXPIRED.decode()


def test_one_h1_per_page(api, sites):
    pages = ("/", "/agents/docs", "/login", "/dashboard", "/agents/dashboard")
    for text in [api.get(p).text for p in pages] + [asgi_get(sites.app, "/").body.decode()]:
        assert text.count("<h1") == 1
        assert '<html lang="en">' in text


def test_home_h1_and_lead_use_the_primary_keywords(api):
    text = api.get("/").text
    assert '<h1 id="ag-title">Ask your agent for a site. Get a live link back.</h1>' in text
    assert '<h2 id="api-title">Let AI agents publish websites via API</h2>' in text
    lead = re.search(r'<p class="hero-lead">(.*?)</p>', text).group(1)
    assert "static site hosting API for AI agents" in lead
    h2s = " ".join(re.findall(r"<h2[^>]*>(.*?)</h2>", text))
    for phrase in ("Let AI agents publish websites via API", "Publish a website via API", "Deploy HTML from Claude, coding agents", "MCP website publishing",
                   "A static site hosting API for agents"):
        assert phrase in h2s


def test_seo_values_are_escaped():
    seo = Seo('"><script>x</script>', "a & b", 'http://x/"><b>', "http://x/i.png",
              json_ld=({"@type": "Thing", "name": "</script><script>alert(1)</script>"},))
    page = render_page("ignored", "", "link", seo=seo)
    assert "<script>x" not in page and "<b>" not in page and "</script><script>alert" not in page
    assert json_ld(page) == [{"@type": "Thing", "name": "</script><script>alert(1)</script>"}]


# JSON-LD


def test_home_json_ld_parses_and_has_the_product_types(trial_api):
    blocks = json_ld(trial_api.get("/").text)
    assert ld_types(blocks) == {"WebSite", "Organization", "AboutPage", "SoftwareApplication", "FAQPage"}
    app = next(b for b in blocks if b.get("@type") == "SoftwareApplication")
    assert app["applicationCategory"] == "WebApplication"
    assert app["isAccessibleForFree"] is True
    assert [(o["name"], o["price"], o["url"]) for o in app["offers"]] == [
        (name, str(monthly), f"{API}/pricing") for _key, name, monthly, _yearly in PLANS
    ]
    org = next(i for b in blocks for i in b.get("@graph", []) if i["@type"] == "Organization")
    assert org["logo"] == f"{API}/apple-touch-icon.png"
    # The Organization's About page, linked by @id.
    about = next(i for b in blocks for i in b.get("@graph", []) if i["@type"] == "AboutPage")
    assert about["url"] == f"{API}/about" and about["about"] == {"@id": org["@id"]}


def test_home_offers_are_the_plans_with_or_without_free_keys(api, trial_api):
    # The same offers as /pricing's Product, from PLANS, and nothing about guests.
    pricing = next(b for b in json_ld(api.get("/pricing").text) if b.get("@type") == "Product")
    for client in (api, trial_api):
        app = next(b for b in json_ld(client.get("/").text) if b.get("@type") == "SoftwareApplication")
        assert app["offers"] == pricing["offers"] and app["isAccessibleForFree"] is True
        assert [(o["name"], o["price"]) for o in app["offers"]] == [("Free", "0"), ("Pro", "9"), ("Scale", "19")]
        assert [s["price"] for s in app["offers"][1]["priceSpecification"]] == ["9", "84"]
        assert "guest" not in json.dumps(app["offers"]).lower()


def test_faq_schema_matches_the_visible_faq(trial_api):
    text = trial_api.get("/").text
    faq = next(b for b in json_ld(text) if b.get("@type") == "FAQPage")
    questions = faq["mainEntity"]
    assert 11 <= len(questions) <= 12
    shown = visible_text(text)
    for q in questions:
        assert q["name"] in shown
        assert html.escape(q["acceptedAnswer"]["text"]) in text
    names = " ".join(q["name"] for q in questions).lower()
    for topic in ("what is agentack", "cost", "html", "change my site", "limits", "custom domain", "agents", "secure", "how long"):
        assert topic in names, topic


def test_faq_facts_come_from_the_enforced_limits(trial_api, trial_settings):
    answers = {q["name"]: q["acceptedAnswer"]["text"] for b in json_ld(trial_api.get("/").text)
               if b.get("@type") == "FAQPage" for q in b["mainEntity"]}
    limits = answers["What are the upload limits?"]
    assert f"{MAX_SITES_PER_KEY} sites" in limits and f"{MAX_FILES} files" in limits
    assert "5 MiB" in limits and "1 MiB" in limits
    assert f"{trial_settings.trial_max_sites} sites" in limits and "2 MB per site" in limits
    assert "1 hour" in answers["How long do published sites stay online?"]
    assert "their address then stops working" in answers["How long do published sites stay online?"]
    assert "noindex" in answers["Do published sites show up in search engines?"]


def test_docs_json_ld_is_a_tech_article_with_a_visible_date(api):
    text = api.get("/agents/docs").text
    (article,) = json_ld(text)
    assert article["@type"] == "TechArticle"
    assert article["dateModified"] == DOCS_UPDATED and article["url"] == f"{API}/agents/docs"
    assert f'<time datetime="{DOCS_UPDATED}">' in text
    assert "FAQPage" not in text  # no FAQ on the docs page, so no FAQ schema


# robots.txt, sitemap.xml, llms.txt


def test_robots_txt(api):
    r = api.get("/robots.txt")
    assert r.status_code == 200 and r.headers["content-type"] == "text/plain; charset=utf-8"
    text = r.text
    assert f"Sitemap: {API}/sitemap.xml" in text
    for bot in ("GPTBot", "ClaudeBot", "PerplexityBot", "Google-Extended"):
        assert f"User-agent: {bot}\n" in text
    groups = text.split("\n\n")
    for group in groups[:2]:
        group += "\n"
        assert "Allow: /\n" in group and "Disallow: /v1/\n" in group and "Disallow: /admin\n" in group
    assert "Disallow: /\n" not in text and "Disallow: /docs" not in text and "Disallow: /dashboard" not in text
    assert "Disallow: /agents" not in text


def test_sitemap_lists_only_public_product_pages(api):
    r = api.get("/sitemap.xml")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ET.fromstring(r.content)
    locs = [u.find("s:loc", ns).text for u in root.findall("s:url", ns)]
    assert locs == [
        f"{API}/", f"{API}/agents/docs", f"{API}/personal-website", f"{API}/cv-portfolio",
        f"{API}/publish-ai-website", f"{API}/pricing", f"{API}/security", f"{API}/about", f"{API}/privacy",
        f"{API}/terms",
    ]
    lastmods = {u.find("s:loc", ns).text: u.find("s:lastmod", ns).text for u in root.findall("s:url", ns)}
    assert lastmods[f"{API}/privacy"] == lastmods[f"{API}/terms"] == LEGAL_VERSION
    assert lastmods[f"{API}/agents/docs"] == DOCS_UPDATED
    for loc in locs:
        assert api.get(loc.removeprefix(API)).status_code == 200


def test_llms_txt(trial_api):
    text = trial_api.get("/llms.txt").text
    assert text.startswith("# AgenTack\n\n> ")
    assert f"curl -X POST {API}/v1/sites" in text and "Authorization: Bearer $AGENTACK_API_KEY" in text
    for endpoint in ("POST /v1/sites", "GET /v1/sites/{id}", "PUT /v1/sites/{id}", "DELETE /v1/sites/{id}"):
        assert endpoint in text
    assert f"{API}/agents/docs" in text and f"{SITES}/s/<slug>/" in text
    full = trial_api.get("/llms-full.txt")
    assert full.status_code == 200 and full.text.startswith(text)
    assert "| Files per site | 100 |" in full.text and "### Can I use a custom domain?" in full.text
    assert f"Last updated: {DOCS_UPDATED}" in full.text


def test_crawler_files_are_cacheable_and_keep_the_page_headers(api):
    for path in ("/robots.txt", "/sitemap.xml", "/llms.txt", "/llms-full.txt"):
        r = api.get(path)
        assert r.headers["cache-control"] == "public, max-age=3600"
        assert r.headers["x-content-type-options"] == "nosniff"
        head = api.head(path)
        assert head.status_code == 200 and head.content == b""


def test_og_image_is_a_1200_by_630_png(api):
    r = api.get("/og-image.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content == OG_IMAGE_BYTES and r.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", r.content[16:24]) == (1200, 630)


def test_sites_robots_txt_allows_crawling_so_x_robots_tag_is_seen(sites):
    r = asgi_get(sites.app, "/robots.txt")
    assert r.status == 200 and r.headers["content-type"].startswith("text/plain")
    text = r.body.decode()
    groups = text.split("\n\n")
    # Everyone may fetch everything, so search engines read each site's X-Robots-Tag ...
    assert groups[0].endswith("User-agent: *\nAllow: /") and "Disallow" not in groups[0]
    # ... but AI training crawlers, which ignore noindex, stay out of users' sites.
    for bot in ("GPTBot", "ClaudeBot", "CCBot", "Google-Extended", "Applebot-Extended"):
        assert f"User-agent: {bot}\n" in groups[1]
    assert groups[1].rstrip().endswith("Disallow: /s/") and "Disallow: /\n" not in text


# noindex for users' sites, 404 and 410


@SITE_MODES
def test_standard_sites_are_noindex_by_default_without_touching_the_html(api, sites, make_key):
    page = "<!doctype html><title>t</title><h1>mine</h1>"
    site = create_site(api, make_key(), **{"index.html": page, "a.css": "h1{}"})
    for path in ("", "a.css"):
        r = asgi_get(sites.app, f"{site['url']}{path}")
        assert r.status == 200 and r.headers["x-robots-tag"] == "noindex"
    assert asgi_get(sites.app, site["url"]).body == page.encode()
    etag = asgi_get(sites.app, site["url"]).headers["etag"]
    not_modified = asgi_get(sites.app, site["url"], headers={"If-None-Match": etag})
    assert not_modified.status == 304 and not_modified.headers["x-robots-tag"] == "noindex"


@SITE_MODES
def test_operators_can_let_standard_sites_be_indexed(api, settings, make_key):
    site = create_site(api, make_key(), **{"index.html": "<h1>x</h1>"})
    app = create_sites(replace(settings, index_user_sites=True))
    assert "x-robots-tag" not in asgi_get(app, site["url"]).headers


@SITE_MODES
def test_trial_sites_stay_noindex_nofollow(trial_api, trial_settings, clock):
    site = create_site(trial_api, trial_key(trial_api), **{"index.html": "<h1>x</h1>"})
    app = create_sites(replace(trial_settings, index_user_sites=True), clock=clock)
    assert asgi_get(app, site["url"]).headers["x-robots-tag"] == "noindex, nofollow"


@SITE_MODES
def test_expired_trial_site_is_410_and_unknown_is_404(trial_api, trial_settings, clock):
    site = create_site(trial_api, trial_key(trial_api), **{"index.html": "<h1>x</h1>"})
    app = create_sites(trial_settings, clock=clock)
    clock.advance(hours=2)
    r = asgi_get(app, site["url"])
    assert (r.status, r.body) == (410, error_pages(trial_settings).expired)
    assert asgi_get(app, site_at(trial_settings, "aaaaaaaaaaaaaaaa")).status == 404


def test_sites_home_opens_with_the_definition_and_points_people_to_the_product(sites):
    page = asgi_get(sites.app, "/").body.decode()
    assert '<p class="eyebrow">For developers and agents</p>' in page
    assert f'AgenTack hosts websites made with AI; to have one made for you, start at <a href="{API}/">{API}</a>.' in page

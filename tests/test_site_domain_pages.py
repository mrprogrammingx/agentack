"""The people's pages at the bare sites domain (app/ui/site_domain.py): served by the sites
server when that domain is neither the sites host nor the product, with their own sitemap,
robots.txt and llms.txt, while the sites host (the page for developers and agents) and users'
sites stay as they were."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from html import unescape

import pytest
from helpers import asgi_get, auth, site_payload
from starlette.testclient import TestClient
from test_trial_keys import (  # noqa: F401 (fixtures)
    clock,
    fake_turnstile,
    trial_settings,
)

from app.api.main import create_app as create_api
from app.names import NAME_MAX, NAME_MIN, RELEASE_DAYS, RENAMES_PER_DAY, RESERVED_LABELS
from app.sites.main import create_app as create_sites
from app.siteurl import sites_apex_url
from app.ui.pages import APEX_GUIDES, APEX_HOME, APEX_KEEP_PATH
from app.ui.site_domain import BODY_CLASS

PRODUCT = "https://app.example.org"
AGENTS = "https://agents.example.com"
DOMAIN = "example.com"
APEX = f"https://{DOMAIN}"
MCP = "https://mcp.example.org/mcp"
PATHS = [APEX_HOME, *(path for path, _ in APEX_GUIDES)]


@pytest.fixture
def split(trial_settings):
    """The production layout: the product on its own domain, the page for developers and
    agents on agents.<domain>, so the bare <domain> is free for the people's pages."""
    return replace(trial_settings, api_base_url=PRODUCT, sites_base_url=AGENTS, sites_domain=DOMAIN, mcp_url=MCP)


@pytest.fixture
def web(split, clock, fake_turnstile):
    with TestClient(create_api(split, clock=clock, turnstile=fake_turnstile), base_url=PRODUCT) as client:
        yield client


@pytest.fixture
def sites_app(split, clock, web):
    # web first: its startup creates the data dir.
    return create_sites(split, clock=clock)


@pytest.mark.parametrize(
    ("sites", "api", "domain", "apex"),
    [
        (AGENTS, PRODUCT, DOMAIN, APEX),
        ("https://sites.example.com", "https://example.com", DOMAIN, ""),  # the product is on the apex
        ("https://example.com", PRODUCT, DOMAIN, ""),  # the sites host is the apex
        (AGENTS, PRODUCT, "", ""),  # sites under /s/: no sites domain
        ("http://localhost:8001", "http://localhost:8000", "localhost:8001", ""),  # local dev
        (AGENTS, PRODUCT, "Example.COM", "https://example.com"),
    ],
)
def test_the_bare_domain_is_free_only_when_nothing_else_lives_there(sites, api, domain, apex):
    assert sites_apex_url(sites, api, domain) == apex


def test_agent_and_agents_are_reserved_site_names(web, make_key):
    # agents.<domain> is the sites host: a site with that name would be served there instead.
    assert {"agent", "agents"} <= RESERVED_LABELS
    key = make_key()
    for name in ("agent", "agents"):
        r = web.post("/v1/sites", headers=auth(key), json={**site_payload(), "name": name})
        assert r.status_code == 409, name


@pytest.mark.parametrize("path", PATHS)
def test_every_peoples_page_is_served_indexable_with_its_own_canonical(sites_app, path):
    r = asgi_get(sites_app, f"{APEX}{path}")
    assert r.status == 200 and r.headers["content-type"] == "text/html; charset=utf-8"
    page = r.body.decode()
    assert 'name="robots"' not in page and "x-robots-tag" not in r.headers
    assert f'<link rel="canonical" href="{APEX}{path}">' in page
    assert f'<body class="{BODY_CLASS}">' in page and page.count("<h1") == 1
    # The strict CSP: no inline script or style attribute, no image from anywhere else.
    assert "<script>" not in page and " style=" not in page and "<img" not in page.replace(
        '<img src="/agentack-logo.png"', ""
    )
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, flags=re.S):
        json.loads(block)
    # Its own strict CSP, never the sandbox, and no Turnstile (these pages have no form).
    csp = r.headers["content-security-policy"]
    assert "sandbox" not in csp and "sha256-" in csp and "challenges.cloudflare.com" not in csp
    assert r.headers["x-frame-options"] == "DENY"
    # Links go to the product, not to this host's /login or /dashboard.
    assert f'href="{PRODUCT}/login"' in page and 'href="/login"' not in page


def test_titles_and_descriptions_are_all_different(sites_app):
    titles, descriptions = set(), set()
    for path in PATHS:
        page = asgi_get(sites_app, f"{APEX}{path}").body.decode()
        titles.add(re.search(r"<title>(.*?)</title>", page).group(1))
        descriptions.add(re.search(r'<meta name="description" content="(.*?)">', page).group(1))
    assert len(titles) == len(descriptions) == len(PATHS)


def test_the_bare_domain_has_its_own_sitemap_robots_and_llms_txt(sites_app):
    sitemap = asgi_get(sites_app, f"{APEX}/sitemap.xml")
    assert sitemap.status == 200 and sitemap.headers["content-type"].startswith("application/xml")
    # trial_settings has free guest keys and "Keep my sites" on, so /keep-your-site is listed too.
    assert re.findall(r"<loc>(.*?)</loc>", sitemap.body.decode()) == [f"{APEX}{path}" for path in (*PATHS, APEX_KEEP_PATH)]
    robots = asgi_get(sites_app, f"{APEX}/robots.txt").body.decode()
    assert "User-agent: *\nAllow: /\n" in robots and robots.endswith(f"Sitemap: {APEX}/sitemap.xml\n")
    assert "Disallow" not in robots
    llms = asgi_get(sites_app, f"{APEX}/llms.txt")
    assert llms.status == 200 and llms.headers["content-type"] == "text/plain; charset=utf-8"
    assert all(f"({APEX}{path})" in llms.body.decode() for path in (*PATHS, APEX_KEEP_PATH))


def test_the_agents_host_keeps_the_page_for_developers_and_its_own_sitemap(sites_app):
    home = asgi_get(sites_app, f"{AGENTS}/")
    assert home.status == 200 and b"Static websites, published by AI agents" in home.body
    assert asgi_get(sites_app, f"{AGENTS}/guest").status == 200
    sitemap = asgi_get(sites_app, f"{AGENTS}/sitemap.xml").body.decode()
    assert re.findall(r"<loc>(.*?)</loc>", sitemap) == [f"{AGENTS}/"]
    assert asgi_get(sites_app, f"{AGENTS}/robots.txt").body.decode().endswith(f"Sitemap: {AGENTS}/sitemap.xml\n")
    assert asgi_get(sites_app, f"{AGENTS}/from-chatgpt").status == 404


def test_nothing_else_lives_at_the_bare_domain(web, sites_app, make_key):
    site = web.post("/v1/sites", headers=auth(make_key()), json=site_payload()).json()
    for path in (f"/s/{site['slug']}/", "/guest", "/home.js", "/x", "/index.html"):
        assert asgi_get(sites_app, f"{APEX}{path}").status == 404, path
    assert asgi_get(sites_app, f"{APEX}/", method="POST").status == 405
    assert asgi_get(sites_app, f"{APEX}/agentack-logo.png").status == 200
    # The site itself is still at its own address.
    assert asgi_get(sites_app, f"https://{site['slug']}.{DOMAIN}/").status == 200


def test_the_mcp_pages_show_the_setup_only_with_an_mcp_url(split, clock, web):
    # docker-compose.yml once passed AGENTACK_MCP_URL to the api only, and these pages fell
    # back silently; test_compose pins the setting, this pins what the pages do with it.
    with_mcp = create_sites(split, clock=clock)
    without = create_sites(replace(split, mcp_url=""), clock=clock)
    setup = {
        "/from-claude": "claude mcp add --transport http agentack " + MCP,
        "/from-gemini": "&quot;httpUrl&quot;: &quot;" + MCP + "&quot;",
        "/from-cursor": "&quot;url&quot;: &quot;" + MCP + "&quot;",
    }
    for path, snippet in setup.items():
        shown = asgi_get(with_mcp, f"{APEX}{path}").body.decode()
        fallback = asgi_get(without, f"{APEX}{path}").body.decode()
        assert snippet in shown and "one HTTPS request" not in shown, path
        assert MCP not in fallback and "one HTTPS request" in fallback, path


def test_each_domains_guides_link_to_the_others(web, sites_app):
    product_home = web.get("/").text
    for path, _ in APEX_GUIDES:
        assert f'href="{APEX}{path}"' in product_home, path
    apex_home = asgi_get(sites_app, f"{APEX}/").body.decode()
    assert f'href="{PRODUCT}/personal-website"' in apex_home


# The home page: a landing page for people whose AI made a web page


def _ld(page: str) -> list[dict]:
    return [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, flags=re.S)]


def _text(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_the_home_page_is_a_landing_page_with_two_calls_to_action(sites_app):
    page = asgi_get(sites_app, f"{APEX}/").body.decode()
    hero = re.search(r'<section class="sd-hero".*?</section>', page, re.S).group(0)
    assert "<h1" in hero and "Put it online" in hero
    # Start free and Sign in both go to the product's sign-in, which sends a signed-in
    # browser on to its dashboard: this host cannot know the state, so no "Open the
    # dashboard" for people who have none.
    assert f'class="sd-btn sd-btn-primary" href="{PRODUCT}/login" data-track="hero_start_click">Start free<' in hero
    assert f'<a class="sd-btn sd-btn-ghost" href="{PRODUCT}/login">Sign in</a>' in hero
    assert "Open the dashboard" not in hero
    # The example address is built from the settings.
    assert f"https://my-portfolio.{DOMAIN}/" in hero and "example.org" not in hero.split("sd-btn")[0]
    # Three numbered steps, a card per guide, what you get, and a closing call to action.
    assert page.count('<li class="sd-step">') == 3
    cards = re.search(r'<ul class="sd-cards sd-cards-guides">(.*?)</ul>', page, re.S).group(1)
    assert re.findall(r'<a href="([^"]+)">', cards) == [f"{APEX}{path}" for path, _ in APEX_GUIDES]
    assert all(line.strip() for line in re.findall(r"<p>(.*?)</p>", cards)) and cards.count("<p>") == len(APEX_GUIDES)
    assert 'id="what-you-get"' in page and "What it doesn't do" in page
    closing = re.search(r'<section class="sd-closing".*?</section>', page, re.S).group(0)
    assert f'href="{PRODUCT}/login"' in closing and "Open the dashboard" not in closing


def test_the_home_faq_is_visible_and_in_its_faqpage_json_ld(sites_app):
    page = asgi_get(sites_app, f"{APEX}/").body.decode()
    blocks = _ld(page)
    assert [b["@type"] for b in blocks] == ["WebPage", "FAQPage"]
    faq = blocks[1]["mainEntity"]
    assert 5 <= len(faq) <= 8
    shown = re.findall(r'<div class="sd-faq-item">\n<h3>(.*?)</h3>\n<p>(.*?)</p>', page)
    assert [(unescape(q), unescape(a)) for q, a in shown] == [(e["name"], e["acceptedAnswer"]["text"]) for e in faq]
    questions = [e["name"] for e in faq]
    assert "Is there free hosting for a website made with AI?" in questions
    assert "How do I put a website I made with ChatGPT online?" in questions
    assert not any(t in json.dumps(blocks) for t in ("Review", "AggregateRating", "ratingValue"))


def test_the_home_page_quotes_the_free_limits_from_settings(split, clock, web):
    custom = replace(split, trial_key_ttl_minutes=90, trial_max_sites=7, trial_max_files=11)
    page = _text(asgi_get(create_sites(custom, clock=clock), f"{APEX}/").body.decode())
    assert "stay online for 90 minutes" in page and "up to 7 sites" in page and "up to 11 files each" in page
    assert "1 hour" not in page and "3 sites" not in page


def test_without_free_keys_the_bare_domain_promises_nothing_free(split, clock, web):
    sites = create_sites(replace(split, turnstile_site_key=""), clock=clock)
    for path in PATHS:
        page = asgi_get(sites, f"{APEX}{path}").body.decode()
        title = re.search(r"<title>(.*?)</title>", page).group(1)
        assert "Free" not in title and "guest sites" not in page and "Free sites" not in page, path
    home = asgi_get(sites, f"{APEX}/").body.decode()
    assert "Hosting for AI-made websites" in home and "Free hosting" not in home and ">Sign in<" in home
    assert "There is no sign-up or checkout yet" in home


def test_the_home_page_is_not_a_copy_of_the_products_home_page(web, sites_app):
    product = web.get("/").text
    apex = asgi_get(sites_app, f"{APEX}/").body.decode()
    assert re.search(r"<title>(.*?)</title>", product).group(1) != re.search(r"<title>(.*?)</title>", apex).group(1)
    assert re.search(r"<h1[^>]*>(.*?)</h1>", product, re.S).group(1) != re.search(r"<h1[^>]*>(.*?)</h1>", apex, re.S).group(1)
    # No sentence of the apex's FAQ answers is lifted from the product's page.
    for block in _ld(apex):
        for entry in block.get("mainEntity", []):
            assert entry["acceptedAnswer"]["text"] not in product
    # The product's own pages keep their look: the landing-page layout is only here.
    assert "ag-sites" not in product and 'class="sd-' not in product


def test_the_guides_have_a_breadcrumb_and_keep_their_content(sites_app):
    for path, label in APEX_GUIDES:
        page = asgi_get(sites_app, f"{APEX}{path}").body.decode()
        crumbs = next(b for b in _ld(page) if b["@type"] == "BreadcrumbList")["itemListElement"]
        assert [(c["name"], c["item"]) for c in crumbs] == [("AgenTack Sites", f"{APEX}/"), (label, f"{APEX}{path}")]
        assert f'<li aria-current="page">{label}</li>' in page, path
        assert '<article class="legal guide sd-guide">' in page and 'class="sd-closing"' in page, path
        assert 'id="questions"' in page, path
        # Every guide still links to the others.
        others = [p for p, _ in APEX_GUIDES if p != path]
        assert all(f'href="{APEX}{p}"' in page for p in others), path


def test_the_site_names_guide_explains_renaming_from_the_constants(sites_app):
    page = _text(asgi_get(sites_app, f"{APEX}/site-names").body.decode())
    assert "can't be changed" not in page and "can’t be changed" not in page
    assert f"up to {RENAMES_PER_DAY} times in any 24 hours" in page
    assert f"For {RELEASE_DAYS} days, the old address sends visitors to the new one" in page
    assert f"{NAME_MIN} to {NAME_MAX} characters" in page and "Guest sites keep their random name" in page


def test_titles_fit_search_results(sites_app):
    for path in PATHS:
        page = asgi_get(sites_app, f"{APEX}{path}").body.decode()
        assert len(unescape(re.search(r"<title>(.*?)</title>", page).group(1))) <= 60, path



# /keep-your-site: only with free guest keys and "Keep my sites" on


def test_the_keep_page_quotes_the_settings_and_the_email_link_lifetime(split, clock, web):
    from app.api import email_login
    from app.trial_rules import EMAIL_LINK_MINUTES

    assert email_login.LINK_TTL.total_seconds() == EMAIL_LINK_MINUTES * 60
    custom = replace(split, trial_key_ttl_minutes=90, trial_max_sites=7, trial_max_files=11)
    r = asgi_get(create_sites(custom, clock=clock), f"{APEX}{APEX_KEEP_PATH}")
    assert r.status == 200 and "sandbox" not in r.headers["content-security-policy"]
    page = r.body.decode()
    text = _text(page)
    assert "stays online for 90 minutes" in text and "up to 7 sites, 11 files" in text
    assert f"within {EMAIL_LINK_MINUTES} minutes" in text and "1 hour" not in text
    assert f'<link rel="canonical" href="{APEX}{APEX_KEEP_PATH}">' in page and page.count("<h1") == 1
    assert f'href="{PRODUCT}/dashboard"' in page and f'href="{PRODUCT}/pricing"' in page
    blocks = _ld(page)
    assert [b["@type"] for b in blocks] == ["TechArticle", "FAQPage", "BreadcrumbList", "HowTo"]
    # Linked from the home page.
    assert f'href="{APEX}{APEX_KEEP_PATH}"' in asgi_get(create_sites(custom, clock=clock), f"{APEX}/").body.decode()


@pytest.mark.parametrize("change", [{"turnstile_site_key": ""}, {"keep_enabled": False}])
def test_without_guest_keys_or_keeping_there_is_no_keep_page(split, clock, web, change):
    sites = create_sites(replace(split, **change), clock=clock)
    assert asgi_get(sites, f"{APEX}{APEX_KEEP_PATH}").status == 404
    for crawler_file in ("/sitemap.xml", "/llms.txt"):
        assert APEX_KEEP_PATH not in asgi_get(sites, f"{APEX}{crawler_file}").body.decode(), crawler_file
    assert f'href="{APEX}{APEX_KEEP_PATH}"' not in asgi_get(sites, f"{APEX}/").body.decode()


def test_the_home_page_says_agentack_can_make_the_site_only_with_a_build_url(split, clock, web):
    plain = asgi_get(create_sites(split, clock=clock), f"{APEX}/").body.decode()
    assert f'<a href="{PRODUCT}/pricing">See the plans</a>, starting free.' in plain
    # The inlined ui.css names "/build" and "Build with AI" in comments: look for the link and the hero words.
    assert f'href="{PRODUCT}/build"' not in plain and "AgenTack can make it for you" not in plain and "or Build One" not in plain
    assert f'href="{PRODUCT}/ai-website-builder"' not in plain
    built = asgi_get(create_sites(replace(split, build_url="https://build.example.com"), clock=clock), f"{APEX}/").body.decode()
    title = re.search(r"<title>(.*?)</title>", built).group(1)
    description = re.search(r'<meta name="description" content="([^"]*)"', built).group(1)
    assert title == "Free Hosting for AI-Made Websites, or Build One · AgenTack" and len(title) <= 60
    assert "let AgenTack make it in a chat" in description and 140 <= len(description) <= 160
    assert (
        f'AgenTack can make it for you: describe it in <a href="{PRODUCT}/build">Build with AI</a> '
        f'(<a href="{PRODUCT}/ai-website-builder">how the AI website builder works</a>).'
    ) in built
    # The footer's guides name the page too, with a build URL only.
    assert f'<li><a href="{PRODUCT}/ai-website-builder">AI website builder</a></li>' in built
    assert f'<a href="{PRODUCT}/pricing">See the plans</a>' in built

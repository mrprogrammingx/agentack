"""The people's pages at the bare sites domain (app/ui/site_domain.py): served by the sites
server when that domain is neither the sites host nor the product, with their own sitemap,
robots.txt and llms.txt, while the sites host (the page for developers and agents) and users'
sites stay as they were."""

from __future__ import annotations

import json
import re
from dataclasses import replace

import pytest
from helpers import asgi_get, auth, site_payload
from starlette.testclient import TestClient
from test_trial_keys import (  # noqa: F401 (fixtures)
    clock,
    fake_turnstile,
    trial_settings,
)

from app.api.main import create_app as create_api
from app.names import RESERVED_LABELS
from app.sites.main import create_app as create_sites
from app.siteurl import sites_apex_url
from app.ui.pages import APEX_GUIDES, APEX_HOME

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
    assert 'class="ag-home ag-app"' in page and page.count("<h1") == 1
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
    assert re.findall(r"<loc>(.*?)</loc>", sitemap.body.decode()) == [f"{APEX}{path}" for path in PATHS]
    robots = asgi_get(sites_app, f"{APEX}/robots.txt").body.decode()
    assert "User-agent: *\nAllow: /\n" in robots and robots.endswith(f"Sitemap: {APEX}/sitemap.xml\n")
    assert "Disallow" not in robots
    llms = asgi_get(sites_app, f"{APEX}/llms.txt")
    assert llms.status == 200 and llms.headers["content-type"] == "text/plain; charset=utf-8"
    assert all(f"({APEX}{path})" in llms.body.decode() for path in PATHS)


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
    assert asgi_get(sites_app, f"{APEX}/agentack-logo.svg").status == 200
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

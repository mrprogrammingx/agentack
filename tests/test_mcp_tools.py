"""The hosted MCP server's eight tools (agentack-mcp): /agents/mcp lists each with one line,
and the docs, the home page's developer section, llms.txt and the README name them."""

from __future__ import annotations

import re
from dataclasses import replace
from html import unescape
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app as create_api
from app.ui.pages import MCP_PAGE_DESCRIPTION, MCP_PAGE_TITLE, PAGE_UPDATED, mcp_tools

API = "http://localhost:8000"
MCP = "https://mcp.example.com/mcp"
TOOLS = ("create_website", "update_website", "rename_website", "delete_website", "list_websites", "get_website",
         "check_site_name", "account_status")
README = Path(__file__).resolve().parent.parent / "README.md"


def test_the_mcp_page_lists_every_tool(settings):
    assert tuple(name for name, _ in mcp_tools()) == TOOLS
    with TestClient(create_api(replace(settings, mcp_url=MCP)), base_url=API) as api:
        page = api.get("/agents/mcp").text
        tools = page.split('<h2 id="tools-title">The tools</h2>', 1)[1].split("</section>", 1)[0]
        shown = re.findall(r"<li><code>(\w+)</code>: (.*?)</li>", tools)
        assert [name for name, _ in shown] == list(TOOLS)
        lines = dict((name, unescape(line)) for name, line in shown)
        assert "never their contents" in lines["get_website"] and "can’t be undone" in lines["delete_website"]
        assert "any file left out is removed" in lines["update_website"]
        assert 50 <= len(MCP_PAGE_TITLE) <= 60 and 140 <= len(MCP_PAGE_DESCRIPTION) <= 160
        assert PAGE_UPDATED["/agents/mcp"] == "2026-12-04"
        for path in ("/agents/mcp", "/agents/docs", "/", "/llms.txt", "/llms-full.txt"):
            text = api.get(path).text
            assert "one tool" not in text.lower(), path
        assert "eight tools" in api.get("/agents/docs").text and "eight tools" in api.get("/").text
        llms = api.get("/llms.txt").text
        assert all(f"`{name}`" in llms for name in TOOLS)
    readme = README.read_text(encoding="utf-8")
    assert "one tool" not in readme and all(f"`{name}`" in readme for name in TOOLS)


def test_the_mcp_page_links_the_glama_and_claude_listings(settings):
    with TestClient(create_api(replace(settings, mcp_url=MCP)), base_url=API) as api:
        page = api.get("/agents/mcp").text
        assert '<a href="https://glama.ai/mcp/connectors/io.github.mrprogrammingx/agentack-mcp" target="_blank" rel="noopener">AgenTack on Glama<span class="new-tab" aria-hidden="true">↗</span><span class="visually-hidden"> (opens in a new tab)</span></a>' in page
        assert '<a href="https://claude.ai/directory/agentack" target="_blank" rel="noopener">Claude directory<span class="new-tab" aria-hidden="true">↗</span><span class="visually-hidden"> (opens in a new tab)</span></a>' in page


def test_the_site_guide_is_on_the_mcp_page_and_in_llms_txt(settings):
    from app.ui.pages import site_guide

    with TestClient(create_api(replace(settings, mcp_url=MCP)), base_url=API) as api:
        page = unescape(api.get("/agents/mcp").text)
        llms = api.get("/llms.txt").text
    assert "Making a site that looks finished" in page and "## Making a site that looks finished" in llms
    for line in site_guide():
        assert line in page and f"- {line}" in llms
    assert any("AgenTack’s logo" in line for line in site_guide())

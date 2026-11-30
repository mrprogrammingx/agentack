"""AGENTACK_MCP_URL: the hosted MCP server on the home page, /docs, the FAQ and llms.txt."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import config
from app.api.main import create_app as create_api

MCP = "https://mcp.example.com/mcp"
COMMAND = f'claude mcp add --transport http agentack {MCP} --header "Authorization: Bearer ap_…"'


@pytest.fixture
def mcp_api(settings: config.Settings) -> Iterator[TestClient]:
    with TestClient(create_api(replace(settings, mcp_url=MCP)), base_url="http://localhost:8000") as client:
        yield client


def test_home_shows_the_url_and_the_claude_code_command(mcp_api):
    text = mcp_api.get("/").text
    assert f"<code>{MCP}</code>" in text
    assert "claude mcp add --transport http agentack" in text
    assert "&quot;Authorization: Bearer ap_…&quot;" in text  # HTML-escaped in the page
    # Other MCP apps: the people's steps on /connect, not the API reference.
    assert '<a href="/connect#other-clients">how to connect them</a>' in text


def test_docs_has_an_mcp_section(mcp_api):
    text = mcp_api.get("/agents/docs").text
    assert '<h2 id="mcp-title">MCP server</h2>' in text
    assert "create_website" in text
    # Cursor reads "url"; Gemini CLI reads "httpUrl". Each snippet names only its own client.
    assert "&quot;url&quot;: &quot;" + MCP in text
    assert "&quot;httpUrl&quot;: &quot;" + MCP in text
    assert "<p>Cursor (<code>~/.cursor/mcp.json</code>):</p>" in text
    assert "<p>Gemini CLI (<code>~/.gemini/settings.json</code>):</p>" in text
    assert "other clients that take a URL" not in text
    assert 'href="https://github.com/mrprogrammingx/agentack-mcp#connecting-to-a-hosted-server"' in text


def test_faq_and_llms_txt_name_the_url(mcp_api):
    assert f"through the AgenTack MCP server at {MCP}" in mcp_api.get("/").text
    llms = mcp_api.get("/llms.txt").text
    assert f"- MCP server (Streamable HTTP): {MCP}" in llms


def test_nothing_changes_without_the_setting(api):
    home, docs, llms = api.get("/").text, api.get("/agents/docs").text, api.get("/llms.txt").text
    assert "claude mcp add" not in home + docs
    assert "MCP server (Streamable HTTP)" not in llms
    assert '<h2 id="mcp-title">MCP server</h2>' not in docs
    assert "nothing extra to install" in home


def test_url_is_validated(monkeypatch):
    monkeypatch.setenv("AGENTACK_MCP_URL", 'javascript:alert(1)"')
    with pytest.raises(ValueError, match="AGENTACK_MCP_URL must be an http"):
        config.load_settings()


def test_command_text_is_exact():
    from app.ui.pages import mcp_add_command

    assert mcp_add_command(MCP) == COMMAND

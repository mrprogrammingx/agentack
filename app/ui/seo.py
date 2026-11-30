"""Crawler-facing text files for the API (product) host: robots.txt, sitemap.xml,
llms.txt and llms-full.txt. Built once at app creation from the configured base URLs and
the real limits; nothing here names a real host. Stdlib only.

The API host is the one canonical home: the sites host's "/" points its rel=canonical
here, and users' sites (on the sites host) are never listed.
"""

from __future__ import annotations

from xml.sax.saxutils import escape as xml_escape

from app.legal import ABOUT_PATH, LEGAL_VERSION, PRIVACY_PATH, TERMS_PATH
from app.ui.pages import CONNECT_PATH, DOCS_PATH, DOCS_UPDATED, HOME_DESCRIPTION, ProductFacts, _mib, duration_words, faq_items

# AI crawlers named explicitly, so a later "User-agent: *" tightening can't shut them out
# of the product pages by accident.
AI_CRAWLERS = ("GPTBot", "ClaudeBot", "PerplexityBot", "Google-Extended")
# Never useful in search: the JSON API and the admin page. /dashboard stays crawlable so
# crawlers can see its noindex.
DISALLOWED = ("/v1/", "/admin")


def robots_txt(api_base_url: str) -> str:
    api = api_base_url.rstrip("/")
    rules = "Allow: /\n" + "".join(f"Disallow: {path}\n" for path in DISALLOWED)
    ai = "".join(f"User-agent: {bot}\n" for bot in AI_CRAWLERS)
    return (
        "# AgenTack product pages. Users' sites live on the sites host.\n"
        f"User-agent: *\n{rules}\n"
        f"{ai}{rules}\n"
        f"Sitemap: {api}/sitemap.xml\n"
    )


# The sites host: crawlers may fetch everything, so they can read each response's
# X-Robots-Tag (a robots.txt Disallow would hide the noindex and let bare URLs be listed).
SITES_ROBOTS_TXT = "# Users' sites: indexing is decided per response by X-Robots-Tag.\nUser-agent: *\nAllow: /\n"


def sitemap_xml(api_base_url: str, connect: bool = False) -> str:
    """Public product pages only: never the dashboard, the API or users' sites. connect adds
    /connect, which exists only with an MCP URL. Privacy and Terms carry their own date
    (LEGAL_VERSION); the rest the docs' date."""
    api = api_base_url.rstrip("/")
    paths = [(p, DOCS_UPDATED) for p in ("/", DOCS_PATH) + ((CONNECT_PATH,) if connect else ())]
    paths += [(ABOUT_PATH, DOCS_UPDATED), (PRIVACY_PATH, LEGAL_VERSION), (TERMS_PATH, LEGAL_VERSION)]
    urls = "".join(
        f"<url><loc>{xml_escape(api + path)}</loc><lastmod>{lastmod}</lastmod></url>\n"
        for path, lastmod in paths
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}</urlset>\n"
    )


def _endpoints(facts: ProductFacts) -> str:
    rows = [
        ("POST", "/v1/sites", "publish a new site (201 Created)"),
        ("GET", "/v1/sites", "list your sites"),
        ("GET", "/v1/sites/{id}", "one site: status, URL, version and files"),
        ("PUT", "/v1/sites/{id}", "replace the whole site; the version goes up by one"),
        ("DELETE", "/v1/sites/{id}", "delete the site (204 No Content)"),
        ("GET", "/v1/account", "your key's kind, limits and usage, and how to get past the limits"),
    ]
    if facts.trial is not None:
        rows.append(("POST", "/v1/trial-keys", f"free key for {duration_words(facts.trial.ttl_minutes)[0]}"))
    return "".join(f"- `{m} {p}`: {what}\n" for m, p, what in rows)


def _curl(facts: ProductFacts) -> str:
    return (
        "```bash\n"
        f"curl -X POST {facts.api}/v1/sites \\\n"
        '  -H "Authorization: Bearer $AGENTACK_API_KEY" \\\n'
        '  -H "Content-Type: application/json" \\\n'
        "  -d '{\"files\":[{\"path\":\"index.html\",\"content\":\"<h1>Hello</h1>\"}]}'\n"
        "```\n"
        f"The JSON reply includes the live URL, `{facts.sites}/s/<slug>/`.\n"
    )


def llms_txt(facts: ProductFacts) -> str:
    """The llms.txt summary (https://llmstxt.org): what it is, key endpoints, one example."""
    return (
        "# AgenTack\n\n"
        f"> {HOME_DESCRIPTION}\n\n"
        "AgenTack is a static site hosting API for AI agents. An agent publishes a website by "
        "sending its files as JSON in one HTTP request and gets a live URL back.\n\n"
        f"- Base URL: {facts.api}\n"
        "- Auth: `Authorization: Bearer <API key>` (keys start with `ap_`)\n"
        f"- Sites are served at {facts.sites}/s/<slug>/\n"
        + (
            f"- MCP server (Streamable HTTP): {facts.mcp_url} with the same `Authorization: Bearer` key; "
            "one tool, `create_website`\n"
            if facts.mcp_url
            else ""
        )
        + "\n"
        "## Key endpoints\n\n" + _endpoints(facts) + "\n"
        "## Example\n\n" + _curl(facts) + "\n"
        "## Docs\n\n"
        f"- [API reference]({facts.api}{DOCS_PATH}): endpoints, upload format, limits\n"
        f"- [Home and FAQ]({facts.api}/): pricing, limits, security, site lifetime\n"
        f"- [Full text for LLMs]({facts.api}/llms-full.txt)\n"
    )


def llms_full_txt(facts: ProductFacts) -> str:
    """llms.txt plus the limits table and the FAQ, in one plain document."""
    limits = (
        "| Limit (full key) | Value |\n|---|---|\n"
        f"| Request body | {_mib(facts.max_body_bytes)} |\n"
        f"| One file (after base64 decoding) | {_mib(facts.max_file_bytes)} |\n"
        f"| Files per site | {facts.max_files} |\n"
        f"| Sites per key | {facts.max_sites_per_key} |\n"
    )
    faq = "".join(f"### {q}\n\n{a}\n\n" for q, a in faq_items(facts))
    return (
        llms_txt(facts)
        + "\n## Upload format\n\n"
        '`{"files": [{"path": "index.html", "content": "...", "encoding": "utf8"}]}`; binary files use '
        '`"encoding": "base64"`. Errors look like `{"error": {"code": "...", "message": "..."}}`.\n\n'
        "## Limits\n\n" + limits + "\n"
        "Allowed extensions: " + ", ".join(facts.extensions) + "\n\n"
        "## FAQ\n\n" + faq
        + f"Last updated: {DOCS_UPDATED}\n"
    )

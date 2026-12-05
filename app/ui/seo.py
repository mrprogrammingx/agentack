"""Crawler-facing text files for the API (product) host: robots.txt, sitemap.xml,
llms.txt and llms-full.txt. Built once at app creation from the configured base URLs and
the real limits; nothing here names a real host. Stdlib only.

The API host is the one host in search: the sites host's "/" is noindex, and users' sites
(on the sites host) are never listed. llms.txt opens with the one definition (pages.DEFINITION)
and speaks to people first, then to developers and agents.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from xml.sax.saxutils import escape as xml_escape

from app.legal import ABOUT_PATH, PRIVACY_PATH, TERMS_PATH
from app import trial_rules
from app.trial_rules import TrialLimits
from app.ui.pages import (
    MCP_TOOL_COUNT,
    mcp_tools,
    site_guide,
    CONNECT_APPS,
    PLANS,
    SCALE_FILES,
    SCALE_SITE_MIB,
    SCALE_SITES,
    _dollars,
    chatgpt_words,
    PAGE_UPDATED,
    AI_BUILDER_PATH,
    BUILD_PATH,
    CONNECT_PATH,
    CV_PATH,
    DOCS_PATH,
    DOCS_UPDATED,
    LOGIN_PATH,
    MCP_PAGE_PATH,
    PERSONAL_PATH,
    PRICING_PATH,
    SECURITY_PATH,
    SECURITY_TXT_PATH,
    WAYS_PATH,
    ProductFacts,
    _mib,
    _plural,
    definition,
    duration_words,
    faq_items,
    plans_words,
)

# AI crawlers named explicitly on the product host, all allowed, so a later "User-agent: *"
# tightening can't shut them out by accident. Search and on-request fetchers (needed to be
# cited): OAI-SearchBot, ChatGPT-User, Claude-SearchBot, Claude-User, PerplexityBot. Training
# crawlers (the product pages hold nothing private): GPTBot, ClaudeBot, Google-Extended,
# Applebot-Extended, CCBot.
AI_SEARCH_CRAWLERS = ("OAI-SearchBot", "ChatGPT-User", "Claude-SearchBot", "Claude-User", "PerplexityBot")
AI_TRAINING_CRAWLERS = ("GPTBot", "ClaudeBot", "Google-Extended", "Applebot-Extended", "CCBot")
AI_CRAWLERS = AI_SEARCH_CRAWLERS + AI_TRAINING_CRAWLERS

# PAGE_UPDATED (each page's lastmod) lives in pages.py, next to the pages; re-exported here.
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


# The sites host: search engines may fetch everything, so they can read each response's
# X-Robots-Tag (a robots.txt Disallow would hide the noindex and let bare URLs be listed).
# AI training crawlers don't act on noindex, so they are kept out of users' sites (/s/,
# which with sites on subdomains only redirects to them).
SITES_ROBOTS_TXT = (
    "# Users' sites: indexing is decided per response by X-Robots-Tag.\n"
    "User-agent: *\nAllow: /\n\n"
    "# AI training crawlers ignore noindex: keep users' sites out of training sets.\n"
    + "".join(f"User-agent: {bot}\n" for bot in AI_TRAINING_CRAWLERS)
    + "Disallow: /s/\n"
)
# When the sites home page last changed in substance: its sitemap lastmod.
SITES_HOME_UPDATED = "2026-12-04"


def sites_robots_txt(sites_base_url: str, indexed: bool) -> str:
    """The sites host's robots.txt. With its home page in search (sites on their own
    subdomains), it also names the host's own sitemap."""
    if not indexed:
        return SITES_ROBOTS_TXT
    return SITES_ROBOTS_TXT + f"\nSitemap: {sites_base_url.rstrip('/')}/sitemap.xml\n"


def sites_sitemap_xml(sites_base_url: str) -> str:
    """The sites host's one public page, its home page. Never /guest (noindex) and never
    users' sites: each lives on its own host and decides its own indexing."""
    home = xml_escape(f"{sites_base_url.rstrip('/')}/")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"<url><loc>{home}</loc><lastmod>{SITES_HOME_UPDATED}</lastmod></url>\n"
        "</urlset>\n"
    )


# A site on its own subdomain that has no robots.txt of its own gets this one: the same
# rules for the whole host. Search engines must be able to fetch every page to read its
# X-Robots-Tag (noindex for trial, kept and, unless AGENTACK_INDEX_USER_SITES is on, all
# sites); a "Disallow: /" would hide that noindex and let bare URLs be listed from links.
# Training crawlers ignore noindex, so they stay out. A site's own robots.txt replaces this.
SITE_ROBOTS_TXT = (
    "# A site published with AgenTack: indexing is decided per response by X-Robots-Tag.\n"
    "User-agent: *\nAllow: /\n\n"
    "# AI training crawlers ignore noindex: keep this site out of training sets.\n"
    + "".join(f"User-agent: {bot}\n" for bot in AI_TRAINING_CRAWLERS)
    + "Disallow: /\n"
)


def sitemap_paths(connect: bool = False, build: bool = False) -> tuple[str, ...]:
    """Every indexable page on the product host, in sitemap order. build adds
    /ai-website-builder, which exists only with a build URL."""
    mcp = (CONNECT_PATH, MCP_PAGE_PATH) if connect else ()
    builder = (AI_BUILDER_PATH,) if build else ()
    return (
        "/", DOCS_PATH, *mcp, *builder, PERSONAL_PATH, CV_PATH, WAYS_PATH, PRICING_PATH, SECURITY_PATH, ABOUT_PATH,
        PRIVACY_PATH, TERMS_PATH,
    )


def sitemap_xml(api_base_url: str, connect: bool = False, build: bool = False) -> str:
    """Public product pages only: never the dashboard, the API or users' sites. connect adds
    /connect and /agents/mcp, which exist only with an MCP URL; build adds /ai-website-builder,
    which exists only with a build URL. lastmod is PAGE_UPDATED."""
    api = api_base_url.rstrip("/")
    paths = sitemap_paths(connect, build)
    urls = "".join(
        f"<url><loc>{xml_escape(api + path)}</loc><lastmod>{PAGE_UPDATED[path]}</lastmod></url>\n"
        for path in paths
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
        ("PATCH", "/v1/sites/{id}", "rename the site; the old name redirects to the new one for 90 days"),
        ("GET", "/v1/names/{name}", "whether you can give a new site this name, with a suggestion if not"),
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
        f"The JSON reply includes the live URL, `{facts.site_address}`. Add `\"name\": \"my-portfolio\"` "
        "to choose the site's name (3-30 lowercase letters, digits and hyphens); without one, it is named "
        "after the page's `<title>`.\n"
    )


def _for_people(facts: ProductFacts) -> str:
    """How a person gets a site online, as this server is set up; every number from settings."""
    api, trial = facts.api, facts.trial
    lines = []
    if facts.build_url:
        lines.append(
            f"- Build with AI: describe your site in our chat at {api}{BUILD_PATH} and AgenTack writes and publishes "
            "it for you, no agent of your own needed. It takes about 5 to 10 minutes and ends with the live link. "
            f"How it works: {api}{AI_BUILDER_PATH}"
        )
    if facts.mcp_url:
        lines.append(
            f"- Connect your AI app once, then ask it for a site: {api}{CONNECT_PATH}. The agent replies with the "
            "live link. Steps for each app: "
            + ", ".join(f"{name} ({api}{CONNECT_PATH}#{anchor})" for anchor, name in CONNECT_APPS)
            + f", and any app that can add a remote MCP server by URL ({api}{CONNECT_PATH}#other-clients)."
        )
    if trial is not None:
        lines.append(
            f"- Or try it in the browser as a guest, no sign-up: {api}{LOGIN_PATH}. Guest sites stay online for "
            f"{duration_words(trial.ttl_minutes)[0]}, up to {_plural(trial.limits.max_sites, 'site')}."
            + (" Add your email to keep them, still free." if trial.keep_enabled else "")
        )
        lines.append(f"- Free accounts hold up to {_plural(trial.limits.max_sites, 'site')}.")
    lines.append(f"- Plans: {facts.api}{PRICING_PATH}. " + plans_words() + " Custom domains come with Scale.")
    lines.append(
        f"- Every site gets its own address, {facts.site_address}, and is marked noindex, so share the link."
    )
    lines.append("- ChatGPT: " + chatgpt_words(bool(facts.build_url)))
    plans = "Guest, Free, Pro, Scale" if trial is not None else "Free, Pro, Scale"
    lines.append(f"- Every plan side by side ({plans}): the Plans table in {api}/llms-full.txt")
    return "\n".join(lines) + "\n"


def llms_txt(facts: ProductFacts) -> str:
    """The llms.txt summary (https://llmstxt.org): the definition, then how people use it,
    then the developer essentials (endpoints, one example), then links."""
    return (
        "# AgenTack\n\n"
        f"> {definition(facts)}\n\n"
        "## For people\n\n" + _for_people(facts) + "\n"
        "## For developers and agents\n\n"
        f"- Base URL: {facts.api}\n"
        "- Auth: `Authorization: Bearer <API key>` (keys start with `ap_`)\n"
        f"- Sites are served at {facts.site_address}\n"
        + (
            f"- MCP server (Streamable HTTP): {facts.mcp_url} with the same `Authorization: Bearer` key; "
            f"{MCP_TOOL_COUNT} tools: " + ", ".join(f"`{name}`" for name, _ in mcp_tools()) + "\n"
            if facts.mcp_url
            else ""
        )
        + "\n"
        "## Making a site that looks finished\n\n" + "".join(f"- {line}\n" for line in site_guide()) + "\n"
        "## Key endpoints\n\n" + _endpoints(facts) + "\n"
        "## Example\n\n" + _curl(facts) + "\n"
        "## Docs\n\n"
        f"- [Home and FAQ]({facts.api}/): what it is, cost, limits, security, site lifetime\n"
        + (f"- [Connect your AI app]({facts.api}{CONNECT_PATH}): steps for Claude and other MCP apps\n" if facts.mcp_url else "")
        + (f"- [Build with AI]({facts.api}{BUILD_PATH}): describe your site in a chat and get it made and published\n" if facts.build_url else "")
        + (f"- [AI website builder]({facts.api}{AI_BUILDER_PATH}): how Build with AI works, what it costs, what it can't do yet\n" if facts.build_url else "")
        + f"- [Make a personal website with AI]({facts.api}{PERSONAL_PATH})\n"
        f"- [Turn your CV into a portfolio website]({facts.api}{CV_PATH})\n"
        f"- [Ways to put an AI-made website online]({facts.api}{WAYS_PATH})\n"
        f"- [Pricing]({facts.api}{PRICING_PATH}): the Free, Pro and Scale plans, and how to upgrade\n"
        f"- [Security]({facts.api}{SECURITY_PATH}): how sites are kept apart, and how to report one\n"
        f"- [API reference]({facts.api}{DOCS_PATH}): endpoints, upload format, limits\n"
        + (f"- [MCP server guide]({facts.api}{MCP_PAGE_PATH}): its tools, from create_website to delete_website\n" if facts.mcp_url else "")
        + f"- [About]({facts.api}{ABOUT_PATH}), [Privacy Policy]({facts.api}{PRIVACY_PATH}), "
        f"[Terms of Service]({facts.api}{TERMS_PATH})\n"
        f"- [Full text for LLMs]({facts.api}/llms-full.txt)\n"
    )


def plans_table(facts: ProductFacts) -> str:
    """The plans as one Markdown table for AI assistants: Guest (only with free guest keys)
    and Free from the trial settings, Pro from the API's limits, Scale from SCALE_*; the
    prices from PLANS, the same as /pricing."""
    lim = facts.trial.limits if facts.trial is not None else TrialLimits()
    prices = {key: (monthly, yearly) for key, _name, monthly, yearly in PLANS}
    static = ", ".join(trial_rules.extensions())
    full = ", ".join(facts.extensions)

    def price(key: str) -> tuple[str, str]:
        monthly, yearly = prices[key]
        if not monthly:
            return "$0", "$0"
        return f"{_dollars(monthly)} a month", f"{_dollars(yearly)} a year ({_dollars(yearly / 12)} a month)"

    rows = []
    if facts.trial is not None:
        rows.append((
            "Guest (no sign-up)", "$0", "$0", str(lim.max_sites), trial_rules.size_words(lim.max_site_bytes),
            str(lim.max_files), static, f"Removed after {duration_words(facts.trial.ttl_minutes)[0]}",
        ))
    rows += [
        ("Free", *price("free"), str(lim.max_sites), trial_rules.size_words(lim.max_site_bytes), str(lim.max_files),
         static, "None"),
        ("Pro", *price("pro"), str(facts.max_sites_per_key), _mib(facts.max_body_bytes), str(facts.max_files), full,
         "None"),
        ("Scale", *price("scale"), str(SCALE_SITES), f"{SCALE_SITE_MIB} MiB", str(SCALE_FILES), full, "None"),
    ]
    head = ("Plan", "Price monthly", "Price yearly", "Sites", "Size per site", "Files per site", "File types",
            "Expiry")
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def llms_full_txt(facts: ProductFacts) -> str:
    """llms.txt plus the limits table and the FAQ, in one plain document."""
    limits = (
        "| Limit (Pro account) | Value |\n|---|---|\n"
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
        "## Site names\n\n"
        'An optional `"name"` in the `POST /v1/sites` body names the site (the first part of its address): '
        "3 to 30 characters of lowercase letters, digits and hyphens, starting with a letter, ending with a "
        "letter or digit, no two hyphens in a row. Without one, the name comes from the page's `<title>` "
        "(or first `<h1>`), with `-2` to `-9` added if it's taken, or is a random one like `calm-river-4821`; "
        "free trial keys always get a random one. Reserved, offensive, impersonating and phishing-style "
        "names, and the names of sites deleted in the last 90 days, answer `409 name_unavailable`; a bad "
        "format answers `400 name_invalid`; a name from a free trial key, `403 name_not_allowed`. "
        "`GET /v1/names/{name}` checks one first. `PATCH /v1/sites/{id}` with `{\"name\": \"...\"}` "
        "renames a site under the same rules (not with a free trial key, at most 5 times a day); the old "
        "name redirects (301) to the new one for 90 days and only the renaming key can take it back.\n\n"
        "## Plans\n\n" + plans_table(facts) + "\n"
        f"Details and how to upgrade: {facts.api}{PRICING_PATH}. Custom domains come with Scale.\n\n"
        "## Limits\n\n" + limits + "\n"
        "Allowed extensions: " + ", ".join(facts.extensions) + "\n\n"
        "## FAQ\n\n" + faq
        + f"Last updated: {DOCS_UPDATED}\n"
    )


# security.txt (RFC 9116) on the product host. "Expires" is required and must be in the
# future: it is computed when the server starts, this many days ahead (under a year, as the
# RFC recommends), so a running server always serves a valid file and never a typed date.
SECURITY_TXT_DAYS = 364


def security_txt(api_base_url: str, abuse_email: str, now: datetime) -> str | None:
    """The file, or None without an abuse address (then there is no file at all)."""
    if not abuse_email:
        return None
    api = api_base_url.rstrip("/")
    expires = (now.astimezone(UTC) + timedelta(days=SECURITY_TXT_DAYS)).replace(microsecond=0)
    return (
        f"Contact: mailto:{abuse_email}\n"
        f"Expires: {expires.strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
        "Preferred-Languages: en\n"
        f"Canonical: {api}{SECURITY_TXT_PATH}\n"
        f"Policy: {api}{SECURITY_PATH}\n"
    )

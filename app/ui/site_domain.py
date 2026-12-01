"""The people's pages at the bare sites domain (README "Site addresses"): served by the sites
server when that domain is free for them (siteurl.sites_apex_url), in the light AgenTack look
and the layout of the product's own guides.

Each page answers one question the product's pages don't: where a site made with AI lives, and
how to get it there from one AI tool. So no page is a near-copy of another or of a product page
(search engines demote doorway pages). Everything a page says comes from the settings the
servers enforce, in the product pages' own words where they say the same thing; a tool AgenTack
hasn't been tested with is called untested.

Built once when the sites server starts; nothing here reads a request.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from html import escape
from urllib.parse import urlsplit

from app.legal import NO_LEGAL, Legal
from app.ui import NO_ANALYTICS, OG_IMAGE_PATH, Analytics, Seo, render_page
from app.ui.pages import (
    AGENTACK_FAVICON_LINKS,
    APEX_GUIDES,
    APEX_HOME,
    CONNECT_PATH,
    DASHBOARD_PATH,
    DOCS_PATH,
    LOGIN_PATH,
    MCP_PAGE_PATH,
    TrialInfo,
    _guest_fact,
    _hero_block,
    _prompt,
    _section,
    _ul,
    mcp_add_command,
    site_footer,
)

# When these pages last changed in substance: the sitemap's lastmod and the JSON-LD's
# dateModified. Bump it by hand when the copy changes.
UPDATED = "2026-12-01"
SITE_NAME = "AgenTack Sites"


@dataclass(frozen=True)
class SiteDomainContext:
    """What the pages say, from the sites server's settings."""

    apex: str  # https://<sites domain>, no trailing slash
    api: str  # the product, AGENTACK_API_BASE_URL, no trailing slash
    developers: str  # the sites host: the page for developers and agents, no trailing slash
    mcp_url: str = ""
    trial: TrialInfo | None = None  # None: free guest keys are off
    index_user_sites: bool = False
    legal: Legal = NO_LEGAL
    analytics: Analytics = NO_ANALYTICS

    @property
    def domain(self) -> str:
        return urlsplit(self.apex).netloc

    def example(self, name: str) -> str:
        return f"{urlsplit(self.apex).scheme}://{name}.{self.domain}/"


@dataclass(frozen=True)
class _Page:
    path: str
    title: str
    description: str
    h1: str
    sub: str  # trusted HTML, under the heading
    inner: str  # trusted HTML: everything dynamic in it is escaped where it is built
    faq: tuple[tuple[str, str], ...]  # plain text, escaped when written
    kind: str = "TechArticle"


# Shared copy


def _a(href: str, text: str) -> str:
    return f'<a href="{escape(href)}">{text}</a>'


def _dashboard_steps(c: SiteDomainContext, save: str) -> str:
    """The route that works from any AI tool: save the page, publish the folder."""
    naming = (
        "and give the site a name if you like (guest sites get a random one)"
        if c.trial is not None
        else "and give the site a name if you like"
    )
    steps = (
        save,
        "Put everything the page uses (images, a <code>style.css</code>) in the same folder, and keep the "
        "links between them relative, like <code>about.html</code> or <code>images/photo.jpg</code>.",
        f"Open the {_a(c.api + DASHBOARD_PATH, 'AgenTack dashboard')}, choose <strong>Publish a folder</strong>, "
        f"pick the folder, {naming}.",
        f"Your site is live at once, at an address like <code>{escape(c.example('my-site'))}</code>. Share the link.",
    )
    return '<ol class="guide-steps">\n' + "".join(f"<li>{step}</li>\n" for step in steps) + "</ol>\n"


def _limits(c: SiteDomainContext) -> str:
    items = [
        "Sites are static web pages: no server code and no database. Each runs in a sandbox, so a page "
        "can't use cookies, <code>localStorage</code> or <code>fetch()</code> of its own files.",
    ]
    if c.trial is not None:
        items.append(
            "Free sites are plain web pages: no JavaScript or forms. Ask your AI for HTML and CSS only, and use "
            "an email link instead of a form. A full account can use JavaScript too."
        )
    items.append("Your site is public: anyone with the link can see it. Leave out anything private.")
    return _ul(items)


def _key_note(c: SiteDomainContext) -> str:
    return f"<p>An AI that publishes for you needs an AgenTack key: {_a(c.api + LOGIN_PATH, 'start free')} to get one.</p>\n"


def _mcp_json(c: SiteDomainContext, url_key: str) -> str:
    return escape(
        json.dumps({"mcpServers": {"agentack": {url_key: c.mcp_url, "headers": {"Authorization": "Bearer ap_…"}}}})
    )


def _untested(tool: str, how: str) -> str:
    """tool as it reads mid-sentence ("the Gemini app"); its first letter is raised to start one."""
    return (
        f"<p>{tool[0].upper()}{tool[1:]} {how}, but AgenTack's MCP server hasn't been tested with {tool} yet. "
        "Until it is, saving the page and publishing it from the dashboard is the dependable way.</p>\n"
    )


def _guide_links(c: SiteDomainContext, skip: str = "") -> str:
    items = "".join(
        f"<li>{_a(c.apex + path, escape(label))}</li>\n" for path, label in APEX_GUIDES if path != skip
    )
    return f'<ul class="guide-list">\n{items}</ul>\n'


def _account_answer(c: SiteDomainContext) -> str:
    if c.trial is None:
        return "There is no sign-up or checkout yet: to get an account, contact us."
    return _guest_fact(c.trial)


def _search_answer(c: SiteDomainContext) -> str:
    if c.index_user_sites:
        return "Sites in full accounts can show up in search engines; guest and free sites are always marked noindex."
    return "Not by default: every site is marked noindex for search engines, so share the link yourself."


# The pages


def _home(c: SiteDomainContext) -> _Page:
    inner = (
        _section(
            "address",
            "Every site gets its own address",
            f"<p>Each site lives at <code>{escape(c.example('name'))}</code>. Choose the name yourself, or let "
            "AgenTack take it from the page's title. Because every site has its own address, links like "
            "<code>/style.css</code> work the way they do on any website. "
            f"{_a(c.apex + '/site-names', 'How site names work')}.</p>\n",
        )
        + _section(
            "ways",
            "Three ways to publish",
            _ul(
                (
                    "<strong>From the dashboard.</strong> Save what your AI wrote in a folder with an "
                    f"<code>index.html</code> and publish the folder from the {_a(c.api + DASHBOARD_PATH, 'dashboard')}. "
                    "Works with every AI tool.",
                    "<strong>Let your AI publish it.</strong> Connect AgenTack's MCP server and the AI gets one tool, "
                    "<code>create_website</code>, that puts the page online and returns its link.",
                    f"<strong>From code.</strong> One HTTPS request publishes a site; the {_a(c.api + DOCS_PATH, 'API docs')} "
                    "show it.",
                )
            )
            + (f"<p>{escape(_guest_fact(c.trial))}</p>\n" if c.trial is not None else ""),
        )
        + _section("tools", "Step by step, for your AI tool", _guide_links(c))
        + _section("good-to-know", "Good to know", _limits(c))
        + _section(
            "developers",
            "For developers and agents",
            f"<p>The API, the MCP server and every limit are on the {_a(c.developers + '/', 'page for developers and agents')} "
            f"and in the {_a(c.api + DOCS_PATH, 'API docs')}.</p>\n",
        )
    )
    faq = (
        ("Do I need an account?", _account_answer(c)),
        ("Can I use my own domain?", f"Not yet: every site lives at its own name under {c.domain}."),
        ("Will my site show up on Google?", _search_answer(c)),
        (
            "Which AI tools does it work with?",
            "All of them through the dashboard: save the page the AI wrote and publish the folder. Claude Code, "
            "Cursor and Gemini CLI can also publish directly through AgenTack's MCP server.",
        ),
    )
    return _Page(
        APEX_HOME,
        "Free Hosting for Websites Made With AI · AgenTack",
        "Your AI wrote the web page; AgenTack puts it online at its own address. Publish what ChatGPT, "
        "Claude, Gemini, Grok or Cursor made, from the dashboard or straight from the AI.",
        "A home for the websites your AI makes",
        "ChatGPT, Claude, Gemini and Grok can write a whole web page in seconds. Putting it online is the part "
        "they can't do on their own. AgenTack gives the page its own address, like "
        f"<code>{escape(c.example('my-portfolio'))}</code>, live the moment it's published.",
        inner,
        faq,
        kind="WebPage",
    )


def _chatgpt(c: SiteDomainContext) -> _Page:
    inner = (
        _section(
            "ask",
            "1. Ask for a page you can save",
            _prompt("Write my website as one complete index.html, with the CSS inside it and relative links only.")
            + "<p>One self-contained file is the easiest thing to publish. For more pages, ask for separate files "
            "that link to each other by name, like <code>about.html</code>.</p>\n",
        )
        + _section(
            "publish",
            "2. Save it and publish it",
            _dashboard_steps(c, "Copy the code ChatGPT wrote into a file named <code>index.html</code> in a new, empty folder."),
        )
        + _section(
            "direct",
            "Can ChatGPT publish it by itself?",
            _untested("ChatGPT", "can add custom MCP connectors in developer mode, signing in with OAuth") + _key_note(c),
        )
        + _section("good-to-know", "Good to know", _limits(c))
        + _section("more", "Other AI tools", _guide_links(c, skip="/from-chatgpt"))
    )
    faq = (
        (
            "Why doesn't ChatGPT's preview work for other people?",
            "The preview runs inside your ChatGPT session. Publishing the page gives it a public address anyone "
            "can open.",
        ),
        (
            "ChatGPT gave me several files. What do I do?",
            "Save them all in one folder, with the main page named index.html, and publish the folder. Links "
            "between the files keep working if they're relative.",
        ),
        ("Will my site show up on Google?", _search_answer(c)),
    )
    return _Page(
        "/from-chatgpt",
        "Publish a Website You Made With ChatGPT · AgenTack",
        "Turn the page ChatGPT wrote into a live website with its own address: what to ask for, how to save "
        "it, and how to publish it in a minute.",
        "Publish a website you made with ChatGPT",
        "ChatGPT can write a complete web page, and its preview shows how it looks, but the preview isn't a link "
        "anyone else can open. Here's how to give that page a real address.",
        inner,
        faq,
    )


def _claude(c: SiteDomainContext) -> _Page:
    if c.mcp_url:
        direct = (
            f"<p>In the Claude app, follow the {_a(c.api + CONNECT_PATH + '#claude', 'steps to connect AgenTack')}. "
            "In Claude Code, add the MCP server once:</p>\n"
            f"<pre><code>{escape(mcp_add_command(c.mcp_url))}</code></pre>\n"
            + _prompt("Publish this page as a website with AgenTack.")
            + "<p>Claude calls <code>create_website</code> and replies with the live link.</p>\n"
            + _key_note(c)
        )
    else:
        direct = f"<p>Claude Code can publish with one HTTPS request; the {_a(c.api + DOCS_PATH, 'API docs')} show it.</p>\n" + _key_note(c)
    inner = (
        _section("direct", "Let Claude publish it", direct)
        + _section(
            "artifact",
            "Or publish an artifact yourself",
            _dashboard_steps(c, "Open the artifact, copy its code, and save it as <code>index.html</code> in a new, empty folder."),
        )
        + _section("good-to-know", "Good to know", _limits(c))
        + _section("more", "Other AI tools", _guide_links(c, skip="/from-claude"))
    )
    faq = (
        ("Does Claude need anything installed?", "No. AgenTack's MCP server runs online; Claude connects to it by URL."),
        (
            "Can Claude update a site it published?",
            "Yes. A site can be replaced with a new version, keeping its address, or deleted.",
        ),
        ("Will my site show up on Google?", _search_answer(c)),
    )
    return _Page(
        "/from-claude",
        "Publish a Website From Claude · AgenTack",
        "Let Claude publish the page it wrote, through AgenTack's MCP server in the Claude app or Claude Code, "
        "or publish an artifact yourself from the dashboard.",
        "Publish a website from Claude",
        "Claude writes web pages as artifacts, and Claude Code writes whole sites into folders. Either way, "
        "AgenTack gives the result its own address.",
        inner,
        faq,
    )


def _gemini(c: SiteDomainContext) -> _Page:
    if c.mcp_url:
        cli = (
            "<p>Add AgenTack to <code>~/.gemini/settings.json</code>:</p>\n"
            f"<pre><code>{_mcp_json(c, 'httpUrl')}</code></pre>\n"
            "<p>Then ask Gemini CLI to publish the page: it calls <code>create_website</code> and returns the "
            "link.</p>\n" + _key_note(c)
        )
    else:
        cli = f"<p>Gemini CLI can publish with one HTTPS request; the {_a(c.api + DOCS_PATH, 'API docs')} show it.</p>\n" + _key_note(c)
    inner = (
        _section(
            "app",
            "From the Gemini app",
            _dashboard_steps(c, "Copy the code Gemini wrote and save it as <code>index.html</code> in a new, empty folder.")
            + _untested("the Gemini app", "can connect custom apps in some accounts"),
        )
        + _section("cli", "From Gemini CLI", cli)
        + _section("good-to-know", "Good to know", _limits(c))
        + _section("more", "Other AI tools", _guide_links(c, skip="/from-gemini"))
    )
    faq = (
        (
            "Gemini's page uses several files. Does that work?",
            "Yes: save them in one folder with the main page named index.html, and keep the links between them "
            "relative.",
        ),
        ("Will my site show up on Google?", _search_answer(c)),
    )
    return _Page(
        "/from-gemini",
        "Publish a Website You Made With Gemini · AgenTack",
        "Put the page Gemini wrote online: save it from the Gemini app and publish it from the dashboard, or let "
        "Gemini CLI publish it through AgenTack's MCP server.",
        "Publish a website you made with Gemini",
        "Gemini can write a web page in the chat or build one in its canvas. Here's how to put that page online "
        "with its own address.",
        inner,
        faq,
    )


def _grok(c: SiteDomainContext) -> _Page:
    inner = (
        _section(
            "ask",
            "1. Ask for a page you can save",
            _prompt("Write a complete one-page website as a single index.html, with the CSS inside it.")
            + "<p>Grok usually answers with the whole page in one code block: that block is your site.</p>\n",
        )
        + _section(
            "publish",
            "2. Save it and publish it",
            _dashboard_steps(c, "Copy the code Grok wrote and save it as <code>index.html</code> in a new, empty folder."),
        )
        + _section(
            "direct",
            "Can Grok publish it by itself?",
            _untested("Grok", "can add custom MCP connectors in its connector settings") + _key_note(c),
        )
        + _section("good-to-know", "Good to know", _limits(c))
        + _section("more", "Other AI tools", _guide_links(c, skip="/from-grok"))
    )
    faq = (
        (
            "My page looked fine in Grok but not online. Why?",
            "If it loads data with fetch() or saves to localStorage, those don't work on AgenTack: ask Grok for "
            "a version without them.",
        ),
        ("Will my site show up on Google?", _search_answer(c)),
    )
    return _Page(
        "/from-grok",
        "Publish a Website You Made With Grok · AgenTack",
        "Turn the web page Grok wrote into a live site with its own address: save the code, publish the folder "
        "from the AgenTack dashboard, and share the link.",
        "Publish a website you made with Grok",
        "Grok can write the HTML and CSS for a page in one answer. To turn that answer into a website people "
        "can visit, give it an address on AgenTack.",
        inner,
        faq,
    )


def _cursor(c: SiteDomainContext) -> _Page:
    if c.mcp_url:
        direct = (
            "<p>Add AgenTack to <code>~/.cursor/mcp.json</code>:</p>\n"
            f"<pre><code>{_mcp_json(c, 'url')}</code></pre>\n"
            + _prompt("Publish this folder as a website with AgenTack.")
            + "<p>Cursor's agent calls <code>create_website</code> with the folder's files and replies with the "
            "live link.</p>\n" + _key_note(c)
        )
    else:
        direct = (
            f"<p>Cursor's agent can publish with one HTTPS request from the terminal; the {_a(c.api + DOCS_PATH, 'API docs')} "
            "show it.</p>\n" + _key_note(c)
        )
    inner = (
        _section("direct", "Let Cursor's agent publish it", direct)
        + _section(
            "folder",
            "Or publish the folder yourself",
            _dashboard_steps(c, "Make sure the site's folder has an <code>index.html</code> at its top level."),
        )
        + _section("good-to-know", "Good to know", _limits(c))
        + _section(
            "developers",
            "More for developers",
            f"<p>The {_a(c.api + MCP_PAGE_PATH, 'MCP server guide')} and the {_a(c.api + DOCS_PATH, 'API docs')} "
            "cover other editors and every limit.</p>\n",
        )
        + _section("more", "Other AI tools", _guide_links(c, skip="/from-cursor"))
    )
    faq = (
        (
            "Does it work with a build step, like React or Vite?",
            "Publish the built output (usually the dist or build folder), with relative paths and classic script "
            "tags. It needs JavaScript, so it runs on a full account, not on a free site.",
        ),
        ("Will my site show up on Google?", _search_answer(c)),
    )
    return _Page(
        "/from-cursor",
        "Publish a Website From Cursor · AgenTack",
        "Let Cursor's agent publish the site it built through AgenTack's MCP server, or publish the folder "
        "yourself from the dashboard, and get a live link.",
        "Publish a website from Cursor",
        "Cursor builds sites in a folder on your computer. AgenTack puts that folder online, and Cursor's agent "
        "can do it without leaving the editor.",
        inner,
        faq,
    )


def _names(c: SiteDomainContext) -> _Page:
    guests = "<p>Guest sites always get a random name, like <code>calm-river-4821</code>.</p>\n" if c.trial is not None else ""
    inner = (
        _section(
            "rules",
            "The rules",
            _ul(
                (
                    "3 to 30 characters: lowercase letters, digits and hyphens.",
                    "It starts with a letter and ends with a letter or a digit.",
                    "No two hyphens in a row.",
                )
            )
            + "<p>Names that imitate a brand or a bank, look like a sign-in page, or are offensive can't be used, "
            "and neither can names kept for the service itself.</p>\n",
        )
        + _section(
            "default",
            "If you don't choose one",
            "<p>AgenTack names the site after the page's title (or its first heading): a page titled "
            "<em>US Developer Site</em> becomes <code>us-developer-site</code>. If that name is taken, it adds "
            "<code>-2</code>, <code>-3</code> and so on; if the title gives no usable name, the site gets a random "
            "readable one.</p>\n" + guests,
        )
        + _section(
            "deleted",
            "When a site is deleted",
            "<p>Its name stays reserved for 90 days, so nobody else can put a different site at an address people "
            "still have. The account that deleted it can use the name again.</p>\n",
        )
        + _section(
            "change",
            "Changing a name",
            "<p>A name can't be changed after publishing yet. To move a site to a new name, publish it again with "
            "that name and delete the old one.</p>\n",
        )
        + _section("more", "Publishing from your AI tool", _guide_links(c, skip="/site-names"))
    )
    faq = (
        (
            "Can two sites have the same name?",
            "No. Each name belongs to one site; the dashboard checks a name as you type and suggests another if "
            "it's taken.",
        ),
        ("Can I use capital letters or spaces?", "No: names are lowercase letters, digits and hyphens only."),
    )
    return _Page(
        "/site-names",
        "Choosing Your Website's Name and Address · AgenTack",
        f"How site names work on {c.domain}: the rules, what happens when you don't pick one, and how long a "
        "deleted site's name stays reserved.",
        "Choosing your website's name",
        f"A site's name is the first part of its address: <code>{escape(c.example('my-portfolio'))}</code> is "
        "named <code>my-portfolio</code>.",
        inner,
        faq,
    )


_BUILDERS = (_home, _chatgpt, _claude, _gemini, _grok, _cursor, _names)


# Rendering


def _json_ld(c: SiteDomainContext, page: _Page) -> tuple[dict, ...]:
    article = {
        "@context": "https://schema.org",
        "@type": page.kind,
        ("headline" if page.kind == "TechArticle" else "name"): page.h1,
        "description": page.description,
        "url": f"{c.apex}{page.path}",
        "inLanguage": "en",
        "dateModified": UPDATED,
        "isPartOf": {"@type": "WebSite", "name": SITE_NAME, "url": f"{c.apex}/"},
        "publisher": {"@type": "Organization", "name": "AgenTack", "url": f"{c.api}/"},
    }
    faq = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in page.faq],
    }
    return (article, faq)


def _header(c: SiteDomainContext) -> str:
    return (
        '<header class="ag-header">\n'
        f'<a class="ag-logo" href="{escape(c.apex)}/"><img src="/agentack-logo.svg" alt="AgenTack" width="124" height="36"></a>\n'
        '<div class="ag-cta">\n'
        f'<a class="ag-pill ag-pill-outline" href="{escape(c.api)}{DASHBOARD_PATH}" data-track="open_dashboard_click">Dashboard</a>\n'
        f'<a class="ag-pill ag-pill-navy" href="{escape(c.api)}{LOGIN_PATH}">Start free</a>\n'
        "</div>\n"
        "</header>\n"
    )


def _render(c: SiteDomainContext, page: _Page) -> bytes:
    faq_html = "".join(f"<h3>{escape(q)}</h3>\n<p>{escape(a)}</p>\n" for q, a in page.faq)
    body = (
        _hero_block(escape(page.h1), page.sub)
        + '<article class="legal guide">\n'
        + page.inner
        + _section("questions", "Questions", faq_html)
        + "</article>\n"
    )
    seo = Seo(page.title, page.description, f"{c.apex}{page.path}", f"{c.api}{OG_IMAGE_PATH}", json_ld=_json_ld(c, page))
    return render_page(
        page.h1,
        body,
        "inline",
        analytics=c.analytics,
        footer=site_footer(c.legal, base=c.api, apex=c.apex),
        seo=seo,
        header_html=_header(c),
        favicon_links=AGENTACK_FAVICON_LINKS,
        body_class="ag-home ag-app",
    ).encode("utf-8")


@dataclass(frozen=True)
class SiteDomainPages:
    """Everything the sites server answers at the bare sites domain."""

    pages: dict[str, bytes]
    robots_txt: str
    sitemap_xml: str
    llms_txt: str


def build(c: SiteDomainContext) -> SiteDomainPages:
    built = [builder(c) for builder in _BUILDERS]
    paths = [p.path for p in built]
    if len(set(paths)) != len(paths) or set(paths) != {APEX_HOME, *(p for p, _ in APEX_GUIDES)}:
        raise ValueError("the pages and APEX_GUIDES disagree")
    urls = "".join(f"<url><loc>{escape(c.apex + path)}</loc><lastmod>{UPDATED}</lastmod></url>\n" for path in paths)
    sitemap = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}</urlset>\n"
    )
    # Search engines and AI answer engines may read every page here: none of them is a user's site.
    robots = (
        f"# {c.domain}: guides for publishing what your AI made. Users' sites live on their own\n"
        "# subdomains, each with its own robots.txt.\n"
        f"User-agent: *\nAllow: /\n\nSitemap: {c.apex}/sitemap.xml\n"
    )
    guides = "".join(f"- [{p.h1}]({c.apex}{p.path}): {p.description}\n" for p in built)
    llms = (
        f"# {SITE_NAME} ({c.domain})\n\n"
        f"> Where websites made with AI tools live. Every site gets its own address, {c.example('<name>')}, "
        "published from the AgenTack dashboard, by an AI through AgenTack's MCP server, or with one HTTPS "
        "request.\n\n"
        f"## Guides\n\n{guides}\n"
        "## AgenTack itself\n\n"
        f"- [AgenTack]({c.api}/): the product, the dashboard and sign-in\n"
        f"- [API docs]({c.api}{DOCS_PATH}): the HTTP API, the MCP server and every limit\n"
        f"- [For developers and agents]({c.developers}/): publishing from code and agents\n"
        f"- [llms.txt]({c.api}/llms.txt): the product's own summary for language models\n"
    )
    return SiteDomainPages({p.path: _render(c, p) for p in built}, robots, sitemap, llms)

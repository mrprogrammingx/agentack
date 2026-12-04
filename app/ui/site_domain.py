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
from app.trial_rules import EMAIL_LINK_MINUTES, NOT_ALLOWED, size_words
from app.names import NAME_MAX, NAME_MIN, RELEASE_DAYS, RENAMES_PER_DAY
from app.ui import NO_ANALYTICS, Analytics, Seo, render_page
from app.ui.pages import (
    chatgpt_words,
    howto_ld,
    image_ld,
    page_image,
    steps_ol,
    AI_BUILDER_PATH,
    AGENTACK_FAVICON_LINKS,
    APEX_GUIDES,
    APEX_HOME,
    APEX_KEEP_PATH,
    BUILD_PATH,
    CONNECT_PATH,
    DASHBOARD_PATH,
    DOCS_PATH,
    ICON_FOLDER,
    ICON_KEY,
    ICON_PUBLISH,
    ICON_SERVE,
    ICON_UPDATE,
    LOGIN_PATH,
    MCP_PAGE_PATH,
    TrialInfo,
    _guest_fact,
    duration_words,
    PRICING_PATH,
    _plural,
    _prompt,
    _section,
    _ul,
    header_html,
    mcp_add_command,
    site_footer,
)

# When these pages last changed in substance: the sitemap's lastmod and the JSON-LD's
# dateModified. Bump it by hand when the copy changes. HOME_UPDATED is the home page's
# ("/"), UPDATED every other page's (the guides by AI tool and the site names page).
UPDATED = "2026-12-04"
HOME_UPDATED = "2026-12-04"


def updated(path: str) -> str:
    """The date a page here last changed in substance."""
    return HOME_UPDATED if path == APEX_HOME else UPDATED

SITE_NAME = "AgenTack Sites"
# The body class of every page here: the light AgenTack look (.ag-home, .ag-app) plus this
# domain's own landing-page layout (.ag-sites in ui.css), so the product's pages don't change.
BODY_CLASS = "ag-home ag-app ag-sites"


@dataclass(frozen=True)
class SiteDomainContext:
    """What the pages say, from the sites server's settings."""

    apex: str  # https://<sites domain>, no trailing slash
    api: str  # the product, AGENTACK_API_BASE_URL, no trailing slash
    developers: str  # the sites host: the page for developers and agents, no trailing slash
    mcp_url: str = ""
    build_url: str = ""  # AGENTACK_BUILD_URL: empty, no Build with AI words or links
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
    sub: str  # trusted HTML, under the heading (the guides; the home page builds its own hero)
    inner: str  # trusted HTML: everything dynamic in it is escaped where it is built. The home
    # page's is its whole body; a guide's goes in its article, under its hero.
    faq: tuple[tuple[str, str], ...]  # plain text, escaped when written
    kind: str = "TechArticle"
    # The page's numbered steps as shown (trusted markup, written with steps_ol(steps, "step")),
    # and the HowTo's name: the HowTo JSON-LD is built from this same tuple.
    howto: tuple[str, tuple[str, ...]] | None = None


# Shared copy


def _a(href: str, text: str) -> str:
    return f'<a href="{escape(href)}">{text}</a>'


def _dashboard_steps(c: SiteDomainContext, save: str) -> tuple[str, ...]:
    """The route that works from any AI tool: save the page, publish the folder. Trusted
    markup; the page shows them with steps_ol and its HowTo reads the same tuple."""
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
    return steps


def _limits(c: SiteDomainContext) -> str:
    items = [
        "Sites are static web pages: no server code and no database. Each runs in a sandbox, so a page "
        "can't use cookies, <code>localStorage</code> or <code>fetch()</code> of its own files.",
    ]
    if c.trial is not None:
        items.append(
            "Free sites are plain web pages: no JavaScript or forms. Ask your AI for HTML and CSS only, and use "
            "an email link instead of a form. A Pro account can use JavaScript too."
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
        return "Sites in paid accounts can show up in search engines; guest and free sites are always marked noindex."
    return "Not by default: every site is marked noindex for search engines, so share the link yourself."


# The pages


# The home page: a landing page for people whose AI made a web page and who want it online.
# It is about where AI-made sites live; the product's home page sells AgenTack itself.


def _guide_cards(c: SiteDomainContext) -> tuple[tuple[str, str, str], ...]:
    """(path, title, one line) for each guide, in APEX_GUIDES order. Each line says what that
    guide gets you, true for this server: the MCP route only when there is an MCP URL."""
    mcp = bool(c.mcp_url)
    lines = {
        "/from-chatgpt": "What to ask ChatGPT for, and how to turn its answer into a site with a link.",
        "/from-claude": (
            "Let Claude publish the page itself, or publish an artifact from the dashboard."
            if mcp
            else "Publish a Claude artifact or a Claude Code folder from the dashboard."
        ),
        "/from-gemini": (
            "From the Gemini app through the dashboard, or straight from Gemini CLI."
            if mcp
            else "Save what the Gemini app wrote and publish it from the dashboard."
        ),
        "/from-grok": "Grok writes the page in one code block: here is how that block becomes a website.",
        "/from-cursor": (
            "Let Cursor's agent publish the folder it built, without leaving the editor."
            if mcp
            else "Publish the folder Cursor built from the dashboard, or with one request."
        ),
        "/site-names": "The naming rules, what happens if you skip it, and how renaming works.",
    }
    titles = {
        "/from-chatgpt": "Made with ChatGPT",
        "/from-claude": "Made with Claude",
        "/from-gemini": "Made with Gemini",
        "/from-grok": "Made with Grok",
        "/from-cursor": "Built in Cursor",
        "/site-names": "Choosing a site name",
    }
    return tuple((path, titles[path], lines[path]) for path, _ in APEX_GUIDES)


def _buttons(c: SiteDomainContext, where: str) -> str:
    """This host cannot know whether the visitor is signed in on the API host (another
    site), so the pair reads right either way: Start free, and Sign in, which lands a
    signed-in browser on its dashboard (/login does that). Without free keys, Sign in alone."""
    login = f"{escape(c.api)}{LOGIN_PATH}"
    start = (
        f'<a class="sd-btn sd-btn-primary" href="{login}" data-track="{where}_start_click">Start free</a>\n'
        if c.trial is not None
        else ""
    )
    sign_in = "sd-btn-ghost" if c.trial is not None else "sd-btn-primary"
    return (
        '<div class="sd-actions">\n'
        + start
        + f'<a class="sd-btn {sign_in}" href="{login}">Sign in</a>\n'
        "</div>\n"
    )


def _address_card(c: SiteDomainContext) -> str:
    """A browser window drawn in CSS, its address bar showing an example address built from
    the settings. An illustration: aria-hidden, the address itself is said in the text."""
    return (
        '<div class="sd-window" aria-hidden="true">\n'
        '<div class="sd-window-bar"><span class="sd-dots"><i></i><i></i><i></i></span>'
        f'<span class="sd-url">{escape(c.example("my-portfolio"))}</span></div>\n'
        '<div class="sd-window-page">\n'
        '<span class="sd-line sd-line-title"></span><span class="sd-line"></span><span class="sd-line sd-line-short"></span>\n'
        '<span class="sd-tiles"><i></i><i></i><i></i></span>\n'
        "</div>\n"
        '<p class="sd-window-live"><span class="sd-live-dot"></span>Live</p>\n'
        "</div>\n"
    )


def _home_hero(c: SiteDomainContext) -> str:
    free = c.trial is not None
    eyebrow = "Free hosting for AI-made websites" if free else "Hosting for AI-made websites"
    sub = (
        "You asked ChatGPT, Claude, Gemini, Grok or Cursor for a website and it wrote one. AgenTack gives that "
        f"page its own address, like <strong>{escape(c.example('my-portfolio'))}</strong>, live the moment you "
        "publish it. No server to set up, nothing to install."
    )
    # What AgenTack is beyond hosting: it can make the site too (only with a build URL), and the plans.
    make = (
        f"No website yet? AgenTack can make it for you: describe it in {_a(c.api + BUILD_PATH, 'Build with AI')} "
        f"({_a(c.api + AI_BUILDER_PATH, 'how the AI website builder works')}). "
        if c.build_url
        else ""
    )
    more = f'<p class="sd-note">{make}{_a(c.api + PRICING_PATH, "See the plans")}, starting free.</p>\n'

    return (
        '<section class="sd-hero" aria-labelledby="sd-hero-title">\n'
        '<div class="sd-hero-text">\n'
        f'<p class="sd-eyebrow">{eyebrow}</p>\n'
        '<h1 id="sd-hero-title">Your AI made the website. Put it online in a minute.</h1>\n'
        f'<p class="sd-lead">{sub}</p>\n'
        + _buttons(c, "hero")
        + (f'<p class="sd-note">{escape(_guest_fact(c.trial))}</p>\n' if free else "")
        + more
        + "</div>\n"
        + _address_card(c)
        + "</section>\n"
    )


def _home_steps(c: SiteDomainContext) -> str:
    second = (
        f"Save it in a folder and publish the folder from the {_a(c.api + DASHBOARD_PATH, 'dashboard')}, or connect "
        "AgenTack's MCP server and let the AI publish it for you."
        if c.mcp_url
        else f"Save it in a folder and publish the folder from the {_a(c.api + DASHBOARD_PATH, 'dashboard')}, or "
        f"send it in one HTTPS request (the {_a(c.api + DOCS_PATH, 'API docs')} show how)."
    )
    steps = (
        ("Ask your AI for the page", "Ask for one complete <code>index.html</code> with the CSS inside it, or a few "
         "files that link to each other by name."),
        ("Publish it", second),
        ("Share the link", f"The site is live at once at its own address, like <code>{escape(c.example('my-site'))}</code>. "
         "Send it to anyone."),
    )
    items = "".join(
        f'<li class="sd-step"><span class="sd-step-n" aria-hidden="true">{n}</span>\n<h3>{title}</h3>\n<p>{text}</p>\n</li>\n'
        for n, (title, text) in enumerate(steps, 1)
    )
    return (
        '<section class="sd-section" id="how-it-works" aria-labelledby="how-it-works-title">\n'
        '<h2 id="how-it-works-title">How it works</h2>\n'
        '<p class="sd-section-lead">Three steps from an answer in a chat to a website people can visit.</p>\n'
        f'<ol class="sd-steps">\n{items}</ol>\n'
        "</section>\n"
    )


def _home_guides(c: SiteDomainContext) -> str:
    cards = "".join(
        f'<li class="sd-card sd-card-link">\n<h3><a href="{escape(c.apex + path)}">{escape(title)}</a></h3>\n'
        f"<p>{escape(line)}</p>\n</li>\n"
        for path, title, line in _guide_cards(c)
    )
    return (
        '<section class="sd-section" id="guides" aria-labelledby="guides-title">\n'
        '<h2 id="guides-title">Step by step, for the AI you used</h2>\n'
        '<p class="sd-section-lead">Each guide covers what to ask for, how to save the result and how to publish it.</p>\n'
        f'<ul class="sd-cards sd-cards-guides">\n{cards}</ul>\n'
        "</section>\n"
    )


def _home_benefits(c: SiteDomainContext) -> str:
    cards = [
        (ICON_SERVE, "Your own address for every site",
         f"Each site lives at <code>{escape(c.example('name'))}</code>, so links like <code>/style.css</code> "
         "work the way they do on any website."),
        (ICON_PUBLISH, "Live at once",
         "There is no build to wait for and no server to configure: the address works as soon as the site is published."),
    ]
    if c.trial is not None:
        t = c.trial
        cards.append(
            (ICON_KEY, "Free to try",
             f"Guest sites need no sign-up and stay online for {escape(duration_words(t.ttl_minutes)[0])}. A free account "
             f"keeps up to {escape(_plural(t.limits.max_sites, 'site'))}, of up to {escape(_plural(t.limits.max_files, 'file'))} "
             "each, with no time limit."
             + (f" {_a(c.apex + APEX_KEEP_PATH, 'How to keep a guest site')}." if keep_page(c) else ""))
        )
    cards.append(
        (ICON_UPDATE, "Replace it or rename it",
         "Upload a new version and the site keeps its address. Sites in an account can also be renamed: the old "
         f"address sends visitors to the new one for {RELEASE_DAYS} days.")
    )
    limits = ["Static sites only: HTML, CSS, images and other files. No server code and no database."]
    if c.trial is not None:
        limits.append(
            "Free sites are plain web pages: no JavaScript and no forms. "
            f"{_a(c.api + PRICING_PATH, 'A Pro account')} can use JavaScript."
        )
    limits.append(f"Every site lives under {escape(c.domain)}: your own domain isn't supported yet.")
    items = "".join(
        f'<li class="sd-card">\n<span class="sd-icon">{icon}</span>\n<h3>{title}</h3>\n<p>{text}</p>\n</li>\n'
        for icon, title, text in cards
    )
    items += (
        f'<li class="sd-card sd-card-limits">\n<span class="sd-icon">{ICON_FOLDER}</span>\n'
        f"<h3>What it doesn't do</h3>\n{_ul(limits)}</li>\n"
    )
    return (
        '<section class="sd-section" id="what-you-get" aria-labelledby="what-you-get-title">\n'
        '<h2 id="what-you-get-title">What you get</h2>\n'
        f'<ul class="sd-cards sd-cards-benefits">\n{items}</ul>\n'
        "</section>\n"
    )


def _home_faq(c: SiteDomainContext) -> tuple[tuple[str, str], ...]:
    if c.trial is not None:
        t = c.trial
        free = (
            "Yes. You can publish without signing up: guest sites stay online for "
            f"{duration_words(t.ttl_minutes)[0]}. A free account, made with just your email, keeps up to "
            f"{_plural(t.limits.max_sites, 'site')} online with no time limit. Free sites are plain HTML and CSS "
            "pages, without JavaScript or forms."
        )
    else:
        free = "There is no sign-up or checkout yet: to get an account, contact us."
    if c.mcp_url:
        direct = (
            "Claude Code, Cursor and Gemini CLI can publish directly through AgenTack's MCP server, and the Claude "
            "app through its connector. Grok can add MCP connectors too, but hasn't been tested with AgenTack yet: "
            "save the page and publish it from the dashboard. " + chatgpt_words(bool(c.build_url))
        )
    else:
        direct = (
            "An AI that can run commands, like Claude Code or Cursor's agent, can publish with one HTTPS request. "
            "Any other AI: save the page it wrote and publish it from the dashboard."
        )
    return (
        ("Is there free hosting for a website made with AI?", free),
        (
            "How do I put a website I made with ChatGPT online?",
            "Ask ChatGPT for the whole page as one index.html file, save it in an empty folder, and publish the "
            "folder from the AgenTack dashboard. The site gets its own address at once.",
        ),
        (
            "Do I need to know how to code?",
            "No. You save what the AI wrote as a file named index.html and choose its folder in the dashboard. "
            "There is no server to set up and nothing to install.",
        ),
        ("Can my AI publish the website by itself?", direct),
        (
            "Can I change my site after it's online?",
            "Yes. Publish a new version and the site keeps its address. Sites in an account can also be renamed, "
            f"up to {RENAMES_PER_DAY} times a day, and the old address redirects to the new one for {RELEASE_DAYS} days.",
        ),
        (
            "What kind of website can I host?",
            "Static websites: HTML, CSS, images and other files, one site per address. There is no server code or "
            "database, so shops, logins and forms that store data need another host.",
        ),
        ("Can I use my own domain?", f"Not yet: every site lives at its own name under {c.domain}."),
        ("Will my site show up on Google?", _search_answer(c)),
    )


def _faq_section(faq: tuple[tuple[str, str], ...], heading: str = "Questions") -> str:
    items = "".join(
        f'<div class="sd-faq-item">\n<h3>{escape(q)}</h3>\n<p>{escape(a)}</p>\n</div>\n' for q, a in faq
    )
    return (
        '<section class="sd-section sd-faq" id="questions" aria-labelledby="questions-title">\n'
        f'<h2 id="questions-title">{heading}</h2>\n{items}</section>\n'
    )


def _closing(c: SiteDomainContext, heading: str) -> str:
    return (
        '<section class="sd-closing" aria-labelledby="closing-title">\n'
        f'<h2 id="closing-title">{heading}</h2>\n'
        "<p>Publish it from the dashboard and share the link in a minute. Free to start: "
        f"{_a(c.api + PRICING_PATH, 'see the plans and pricing')}.</p>\n"
        + _buttons(c, "closing")
        + f'<p class="sd-closing-dev">Publishing from code or an agent? See the {_a(c.developers + "/", "page for developers and agents")} '
        f"and the {_a(c.api + DOCS_PATH, 'API docs')}.</p>\n"
        "</section>\n"
    )


def _home(c: SiteDomainContext) -> _Page:
    faq = _home_faq(c)
    body = (
        _home_hero(c)
        + _home_steps(c)
        + _home_guides(c)
        + _home_benefits(c)
        + _faq_section(faq, "Questions people ask")
        + _closing(c, "Your page is written. Give it an address.")
    )
    free = c.trial is not None
    if c.build_url:
        title = "Hosting for AI-Made Websites, or Build One · AgenTack"
        description = (
            "Put the website ChatGPT, Claude, Gemini, Grok or Cursor made online at its own address, or let "
            "AgenTack make it in a chat. "
        )
    else:
        title = "Hosting for Websites Made With AI · AgenTack"
        description = "Put the website ChatGPT, Claude, Gemini, Grok or Cursor made online at its own address. "
    return _Page(
        APEX_HOME,
        ("Free " + title) if free else title,
        description + ("Free to try, nothing to install." if free and c.build_url
                       else "Free to try, live at once, nothing to install." if free
                       else "Live at once, nothing to install."),
        "Your AI made the website. Put it online in a minute.",
        "",
        body,
        faq,
        kind="WebPage",
    )


def _chatgpt(c: SiteDomainContext) -> _Page:
    steps = _dashboard_steps(c, "Copy the code ChatGPT wrote into a file named <code>index.html</code> in a new, empty folder.")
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
            steps_ol(steps, "step"),
        )
        + _section("direct", "Can ChatGPT publish it by itself?", f"<p>{escape(chatgpt_words(bool(c.build_url)))}</p>\n")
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
        # The answer to "How do I put an HTML file from ChatGPT online?"
        "To put a page from ChatGPT online, save its HTML as <code>index.html</code> in an empty folder and publish "
        "the folder from the AgenTack dashboard: it is live at once at its own address, like "
        f"<code>{escape(c.example('my-site'))}</code>. ChatGPT's preview isn't a link anyone else can open.",
        inner,
        faq,
        howto=("Publish a website you made with ChatGPT", steps),
    )


def _claude(c: SiteDomainContext) -> _Page:
    """Claude already made it: put the artifact or the Claude Code folder online. The steps to
    add the connector (so Claude publishes by itself) are /connect's on the API host."""
    steps = _dashboard_steps(
        c, "Open the artifact, copy its code, and save it as <code>index.html</code> in a new, empty folder. From "
        "Claude Code, use the folder it wrote."
    )
    if c.mcp_url:
        direct = (
            f"<p>Want Claude to publish the next one itself? {_a(c.api + CONNECT_PATH + '#claude', 'Connect Claude to AgenTack')} "
            "once, and Claude replies with the live link. In Claude Code, add the MCP server once:</p>\n"
            f"<pre><code>{escape(mcp_add_command(c.mcp_url))}</code></pre>\n"
            + _key_note(c)
        )
    else:
        direct = f"<p>Claude Code can publish with one HTTPS request; the {_a(c.api + DOCS_PATH, 'API docs')} show it.</p>\n" + _key_note(c)
    inner = (
        _section("artifact", "Publish an artifact or a folder", steps_ol(steps, "step"))
        + _section("direct", "Or let Claude publish it", direct)
        + _section("good-to-know", "Good to know", _limits(c))
        + _section("more", "Other AI tools", _guide_links(c, skip="/from-claude"))
    )
    faq = (
        ("Do I need the connector to publish an artifact?", "No. Save the artifact's code as index.html and publish "
         "the folder from the dashboard. The connector is only for letting Claude publish by itself."),
        (
            "Can I update a site after publishing it?",
            "Yes. Publish a new version and it replaces the old one, keeping its address, or delete it.",
        ),
        ("Will my site show up on Google?", _search_answer(c)),
    )
    return _Page(
        "/from-claude",
        "Put a Claude Artifact Online With Its Own Link · AgenTack",
        "Already have an artifact from Claude or a folder from Claude Code? Save it, publish it from the "
        "AgenTack dashboard, and share the live link in a minute.",
        "Put what Claude made online",
        # The answer to "How do I put a Claude artifact online?"
        "To put an artifact Claude made online, copy its code into <code>index.html</code> in an empty folder and "
        "publish the folder from the AgenTack dashboard: it gets its own address at once. A Claude Code folder "
        "works the same way.",
        inner,
        faq,
        howto=("Put a Claude artifact online", steps),
    )


def _gemini(c: SiteDomainContext) -> _Page:
    steps = _dashboard_steps(c, "Copy the code Gemini wrote and save it as <code>index.html</code> in a new, empty folder.")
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
            steps_ol(steps, "step")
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
        # The answer to "How do I put a website from Gemini online?"
        "To put a page Gemini wrote online, save its code as <code>index.html</code> in an empty folder and "
        "publish the folder from the AgenTack dashboard: it gets its own address at once."
        + (" Gemini CLI can also publish it for you." if c.mcp_url else ""),
        inner,
        faq,
        howto=("Publish a website you made with Gemini", steps),
    )


def _grok(c: SiteDomainContext) -> _Page:
    steps = _dashboard_steps(c, "Copy the code Grok wrote and save it as <code>index.html</code> in a new, empty folder.")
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
            steps_ol(steps, "step"),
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
        # The answer to "How do I turn Grok's code into a website?"
        "To turn Grok's code block into a website, save it as <code>index.html</code> in an empty folder and "
        "publish the folder from the AgenTack dashboard: it is live at once at its own address.",
        inner,
        faq,
        howto=("Publish a website you made with Grok", steps),
    )


def _cursor(c: SiteDomainContext) -> _Page:
    steps = _dashboard_steps(c, "Make sure the site's folder has an <code>index.html</code> at its top level.")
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
            steps_ol(steps, "step"),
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
            "tags. It needs JavaScript, so it runs on a Pro account, not on a free site.",
        ),
        ("Will my site show up on Google?", _search_answer(c)),
    )
    return _Page(
        "/from-cursor",
        "Publish a Website From Cursor · AgenTack",
        "Let Cursor's agent publish the site it built through AgenTack's MCP server, or publish the folder "
        "yourself from the dashboard, and get a live link.",
        "Publish a website from Cursor",
        # The answer to "How do I publish a website from Cursor?"
        (
            "To publish a site from Cursor, add AgenTack's MCP server to Cursor once and ask its agent to publish "
            "the folder: it replies with the live link. You can also upload the folder in the AgenTack dashboard."
            if c.mcp_url
            else "To publish a site from Cursor, upload its folder in the AgenTack dashboard, or let Cursor's agent "
            "send it in one HTTPS request: either way you get a live link."
        ),
        inner,
        faq,
        howto=("Publish the folder Cursor built", steps),
    )


def _names(c: SiteDomainContext) -> _Page:
    guests = "<p>Guest sites always get a random name, like <code>calm-river-4821</code>.</p>\n" if c.trial is not None else ""
    inner = (
        _section(
            "rules",
            "The rules",
            _ul(
                (
                    f"{NAME_MIN} to {NAME_MAX} characters: lowercase letters, digits and hyphens.",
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
            f"<p>Its name stays reserved for {RELEASE_DAYS} days, so nobody else can put a different site at an address "
            "people still have. The account that deleted it can use the name again.</p>\n",
        )
        + _section(
            "change",
            "Changing a name",
            f"<p>Sites in an account can be renamed: choose <strong>Rename</strong> next to the site in the "
            f"{_a(c.api + DASHBOARD_PATH, 'dashboard')}, and the new name is checked as you type. A site can be renamed "
            f"up to {RENAMES_PER_DAY} times in any 24 hours.</p>\n"
            f"<p>For {RELEASE_DAYS} days, the old address sends visitors to the new one, path and all, and nobody else "
            "can take the old name. You can take it back in that time.</p>\n"
            + ("<p>Guest sites keep their random name.</p>\n" if c.trial is not None else ""),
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
        (
            "Do old links still work after I rename a site?",
            f"Yes, for {RELEASE_DAYS} days: every link to the old name redirects to the same page at the new name.",
        ),
    )
    return _Page(
        "/site-names",
        "Choosing Your Website's Name and Address · AgenTack",
        f"How site names work on {c.domain}: the rules, what happens when you don't pick one, how renaming "
        "works and how long an old name stays reserved.",
        "Choosing your website's name",
        # The answer to "How do I choose my website's name?"
        f"A site's name is the first part of its address: <code>{escape(c.example('my-portfolio'))}</code> is "
        f"named <code>my-portfolio</code>. Names are {NAME_MIN} to {NAME_MAX} lowercase letters, digits and "
        "hyphens; if you don't choose one, AgenTack names the site after the page's title.",
        inner,
        faq,
    )


def _keep(c: SiteDomainContext) -> _Page:
    """How to keep a guest site. Built only with free guest keys and "Keep my sites" on."""
    assert c.trial is not None
    t = c.trial
    lasting = duration_words(t.ttl_minutes)[0]
    not_allowed = ", ".join(NOT_ALLOWED[:-1]) + " or " + NOT_ALLOWED[-1]
    steps = (
        f"In the {_a(c.api + DASHBOARD_PATH, 'dashboard')} tab where you published with your guest key, choose "
        "<strong>Keep my sites</strong>. The button shows only while that tab has a guest key.",
        "Enter your email. AgenTack sends you a link.",
        f"Open the link in the same browser within {EMAIL_LINK_MINUTES} minutes and choose <strong>Keep my "
        "sites</strong>. The link works once.",
        "Your sites move into a free account under that email, and you're signed in to the dashboard. If the email "
        "already has an account, the sites join it.",
    )
    inner = (
        _section(
            "how",
            "How to keep it",
            steps_ol(steps, "step")
            + "<p>Do it before your guest time ends: once it has run out, the sites are removed and confirming the "
            "link changes nothing.</p>\n",
        )
        + _section(
            "changes",
            "What changes, and what doesn't",
            _ul(
                (
                    "The sites stay online with no time limit, and the small \u201cDemo site\u201d bar goes away.",
                    "Their addresses stay the same, and you can rename them in the dashboard.",
                    f"The free limits stay: up to {escape(_plural(t.limits.max_sites, 'site'))}, "
                    f"{escape(_plural(t.limits.max_files, 'file'))} and {escape(size_words(t.limits.max_site_bytes))} per site, "
                    f"and no {escape(not_allowed)}.",
                    "Free sites stay out of search engines, so share the link yourself.",
                    "Keeping costs nothing.",
                )
            ),
        )
        + _section(
            "more",
            "Need more than a free account?",
            f"<p>{_a(c.api + PRICING_PATH, 'See the plans and pricing')}: what Pro and Scale add, and how to upgrade.</p>\n",
        )
        + _section("guides", "Publishing from your AI tool", _guide_links(c))
    )
    faq = (
        (
            "How long does a guest site stay online?",
            f"{lasting[0].upper()}{lasting[1:]} from when you got your guest key. Keep it with your email before then "
            "and it stays online with no time limit.",
        ),
        ("Does keeping my site cost anything?", "No. Kept sites live in a free account."),
        (
            "The email link didn't work. Why?",
            f"It works once, for {EMAIL_LINK_MINUTES} minutes, in the browser where you asked for it. Ask for a new "
            "one from the dashboard if the guest time isn't up yet.",
        ),
        (
            "Can I keep sites I made with different guest keys?",
            "Yes, one key at a time: keep each one with the same email and its sites join the same account.",
        ),
    )
    return _Page(
        APEX_KEEP_PATH,
        "Keep Your Free Guest Website Online · AgenTack",
        f"Guest sites on AgenTack stay online for {lasting}. Add your email before then and they stay up for free, "
        "at the same address, with no time limit.",
        "Keep your guest site online",
        f"A guest site stays online for {escape(lasting)}. Add your email before then and it stays, free, at the "
        "same address.",
        inner,
        faq,
        howto=("Keep your guest site online", steps),
    )


_BUILDERS = (_home, _chatgpt, _claude, _gemini, _grok, _cursor, _names)


# Rendering


_CRUMBS = {**dict(APEX_GUIDES), APEX_KEEP_PATH: "Keep your site"}


def _json_ld(c: SiteDomainContext, page: _Page) -> tuple[dict, ...]:
    article = {
        "@context": "https://schema.org",
        "@type": page.kind,
        ("headline" if page.kind == "TechArticle" else "name"): page.h1,
        "description": page.description,
        "url": f"{c.apex}{page.path}",
        "inLanguage": "en",
        "dateModified": updated(page.path),
        "image": image_ld(page_image(c.api, "site:" + page.path)[0]),
        "isPartOf": {"@type": "WebSite", "name": SITE_NAME, "url": f"{c.apex}/"},
        "publisher": {"@type": "Organization", "name": "AgenTack", "url": f"{c.api}/"},
    }
    faq = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in page.faq],
    }
    if page.path == APEX_HOME:
        return (article, faq)
    crumbs = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": SITE_NAME, "item": f"{c.apex}/"},
            {"@type": "ListItem", "position": 2, "name": _CRUMBS[page.path], "item": f"{c.apex}{page.path}"},
        ],
    }
    if page.howto is None:
        return (article, faq, crumbs)
    name, steps = page.howto
    return (article, faq, crumbs, howto_ld(f"{c.apex}{page.path}", name, steps, "step"))


def _header(c: SiteDomainContext) -> str:
    apex = escape(c.apex)
    links = f'<a href="{apex}/#how-it-works">How it works</a>\n<a href="{apex}/#guides">Guides</a>\n'
    return header_html(f"{apex}/", links, f"{escape(c.api)}{DASHBOARD_PATH}", f"{escape(c.api)}{LOGIN_PATH}")


def _guide_hero(c: SiteDomainContext, page: _Page) -> str:
    return (
        '<section class="sd-hero sd-hero-guide" aria-labelledby="sd-hero-title">\n'
        '<div class="sd-hero-text">\n'
        '<nav class="sd-crumbs" aria-label="Breadcrumb"><ol>'
        f'<li><a href="{escape(c.apex)}/">{SITE_NAME}</a></li>'
        f'<li aria-current="page">{escape(_CRUMBS[page.path])}</li></ol></nav>\n'
        f'<h1 id="sd-hero-title">{escape(page.h1)}</h1>\n'
        f'<p class="sd-lead">{page.sub}</p>\n'
        "</div>\n"
        "</section>\n"
    )


def _render(c: SiteDomainContext, page: _Page) -> bytes:
    if page.path == APEX_HOME:
        body = page.inner
    else:
        body = (
            _guide_hero(c, page)
            + '<article class="legal guide sd-guide">\n'
            + page.inner
            + _faq_section(page.faq)
            + "</article>\n"
            + _closing(c, "Ready to put your page online?")
        )
    image, alt = page_image(c.api, "site:" + page.path)
    seo = Seo(page.title, page.description, f"{c.apex}{page.path}", image, json_ld=_json_ld(c, page), image_alt=alt)
    return render_page(
        page.h1,
        body,
        "inline",
        analytics=c.analytics,
        footer=site_footer(c.legal, base=c.api, apex=c.apex, build=bool(c.build_url)),
        seo=seo,
        header_html=_header(c),
        favicon_links=AGENTACK_FAVICON_LINKS,
        body_class=BODY_CLASS,
    ).encode("utf-8")


def keep_page(c: SiteDomainContext) -> bool:
    """/keep-your-site exists only with free guest keys and "Keep my sites" on."""
    return c.trial is not None and c.trial.keep_enabled


@dataclass(frozen=True)
class SiteDomainPages:
    """Everything the sites server answers at the bare sites domain."""

    pages: dict[str, bytes]
    robots_txt: str
    sitemap_xml: str
    llms_txt: str


def build(c: SiteDomainContext) -> SiteDomainPages:
    built = [builder(c) for builder in _BUILDERS]
    if keep_page(c):
        built.append(_keep(c))
    paths = [p.path for p in built]
    expected = {APEX_HOME, *(p for p, _ in APEX_GUIDES), *((APEX_KEEP_PATH,) if keep_page(c) else ())}
    if len(set(paths)) != len(paths) or set(paths) != expected:
        raise ValueError("the pages and APEX_GUIDES disagree")
    urls = "".join(f"<url><loc>{escape(c.apex + path)}</loc><lastmod>{updated(path)}</lastmod></url>\n" for path in paths)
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

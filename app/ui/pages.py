"""The HTML pages, built once as bytes. Stdlib only.

Error pages are static: they never contain anything from the request.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
import json
import re
from html import escape, unescape

from dataclasses import dataclass, replace

from app import trial_rules
from app.founder import PHOTO_SIZE, Founder, site_label
from app.siteurl import SLUG_PLACEHOLDER, site_url, sites_apex_url, sites_frame_source
from app.legal import ABOUT_PATH, LEGAL_VERSION, NO_LEGAL, PRIVACY_PATH, TERMS_PATH, Legal
from app.trial_rules import TrialLimits
from app.ui import (
    CLIENT_LOGOS,
    DEMO_POSTER_LARGE_PATH,
    DEMO_POSTER_PATH,
    DEMO_SECONDS,
    DEMO_VERTICAL_PATH,
    DEMO_VERTICAL_POSTER_PATH,
    DEMO_VIDEO_PATH,
    NO_ANALYTICS,
    OG_IMAGE_ALT,
    OG_IMAGE_PATH,
    OG_IMAGE_SIZE,
    Analytics,
    Seo,
    render_page,
)
from app.ui.og import og_card


# Small original line icons (24 x 24). Stroke and size come from .icon in ui.css.
def _icon(paths: str) -> str:
    return (
        '<svg class="icon" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" '
        f'focusable="false">{paths}</svg>'
    )


ICON_PUBLISH = _icon('<path d="M21 3 3.5 10.2l6.8 2.9L13 20z"/><path d="m10.3 13.1 4.4-4.4"/>')
ICON_SERVE = _icon('<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M7.5 13.5h5M7.5 16.5h9"/>')
ICON_UPDATE = _icon(
    '<path d="M19.5 10A7.5 7.5 0 0 0 6 6.7L4.5 8.5M4.5 4.5v4h4"/>'
    '<path d="M4.5 14A7.5 7.5 0 0 0 18 17.3l1.5-1.8M19.5 19.5v-4h-4"/>'
)


def _sparkle(x: int, y: int, kind: str) -> str:
    return f'<path class="art-{kind}" d="M{x} {y - 8}l2.5 5.5 5.5 2.5-5.5 2.5-2.5 5.5-2.5-5.5-5.5-2.5 5.5-2.5z"/>'


def _art(inner: str) -> str:
    return (
        '<svg class="art" viewBox="0 0 240 200" width="240" height="200" aria-hidden="true" '
        f'focusable="false">{inner}</svg>'
    )


# A lost page, looking around, with a question mark and a wandering trail.
_LOST_PAGE = _art(
    '<circle class="art-glow" cx="120" cy="96" r="78"/>'
    '<path class="art-trail" d="M30 168c14-26 40-30 46-54s-12-40 4-62"/>'
    '<ellipse class="art-shadow" cx="121" cy="184" rx="44" ry="6"/>'
    '<g class="float">'
    '<path class="art-paper" d="M90 46h44l26 26v86a8 8 0 0 1-8 8H90a8 8 0 0 1-8-8V54a8 8 0 0 1 8-8z"/>'
    '<path class="art-fold" d="M134 46v18a8 8 0 0 0 8 8h18z"/>'
    '<path class="art-line" d="M98 99l12-4M144 99l-12-4"/>'
    '<circle class="art-ink" cx="106" cy="110" r="4.5"/><circle class="art-ink" cx="136" cy="110" r="4.5"/>'
    '<ellipse class="art-line" cx="121" cy="134" rx="4" ry="5"/>'
    "</g>"
    '<path class="art-line" d="M184 58a11 11 0 1 1 15 10c-4 2-5 4-5 9"/><circle class="art-ink" cx="194" cy="88" r="3.2"/>'
    + _sparkle(56, 44, "warm")
    + '<circle class="art-cool" cx="198" cy="140" r="5"/><circle class="art-warm" cx="40" cy="104" r="3.5"/>'
)


def _paper_plane(trail: str) -> str:
    """A paper plane in flight; the trail behind it tells the story."""
    return _art(
        '<circle class="art-glow" cx="124" cy="92" r="76"/>'
        f'<path class="art-trail" d="{trail}"/>'
        '<ellipse class="art-shadow" cx="146" cy="182" rx="40" ry="6"/>'
        '<g class="float">'
        '<path class="art-paper" d="M204 52 86 98l46 14z"/>'
        '<path class="art-fold" d="M204 52l-72 60 16 38z"/>'
        "</g>"
        + _sparkle(206, 112, "warm")
        + '<circle class="art-cool" cx="58" cy="44" r="5"/><circle class="art-warm" cx="186" cy="30" r="3.5"/>'
    )


def _error_page(code: int, title: str, message: str, art: str, extra: str = "", home: str = "/") -> bytes:
    """home: where "Go to AgenTack home" and the header logo lead. "/" on the sites host; the
    sites home's absolute URL on a site's own host, where "/" is that site."""
    body = (
        '<div class="oops">\n'
        f'<div class="oops-art">{art}</div>\n'
        f'<p class="oops-code" aria-hidden="true">{code}</p>\n'
        f"<h1>{title}</h1>\n"
        f'<p class="oops-lead">{message}</p>\n'
        f"{extra}"
        f'<p><a class="button" href="{escape(home)}">Go to AgenTack home</a></p>\n'
        "</div>"
    )
    return render_page(title, body, "inline", noindex=True, home_href=home).encode("utf-8")


@dataclass(frozen=True)
class SitesErrorPages:
    """The sites server's four error pages, built once per server. Each is one static body,
    byte-identical whatever the cause or the host it is served on."""

    not_found: bytes
    expired: bytes
    method_not_allowed: bytes
    server_error: bytes


def sites_error_pages(home: str = "/", folder_example: str = "/s/your-site/docs/") -> SitesErrorPages:
    """Path mode (the defaults): the pages link home as "/". With sites on their own
    subdomains, home is the sites home's absolute URL and folder_example "/docs/"."""
    return SitesErrorPages(
        not_found=_error_page(
            404,
            "Page not found",
            "We looked everywhere, but this page isn’t here: it may have moved, or its site was removed.",
            _LOST_PAGE,
            '<p class="muted">Following a link to a folder? Folder links need a trailing slash, '
            f"like <code>{escape(folder_example)}</code>.</p>\n",
            home,
        ),
        # A purged trial site. Static like the other pages, and noindex: it says only that a
        # demo site was here, never which one.
        expired=_error_page(
            410,
            "This demo site has expired",
            "It was published with a free trial key, and demo sites are removed when their key expires.",
            _LOST_PAGE,
            '<p class="muted">Want your own? You can publish a site in 30 seconds from the AgenTack '
            "home page.</p>\n",
            home,
        ),
        method_not_allowed=_error_page(
            405,
            "Method not allowed",
            "This address is read-only: it answers GET and HEAD requests, the kind a browser sends to read a page.",
            _paper_plane("M12 164C44 164 40 122 66 120S84 112 90 104"),
            home=home,
        ),
        server_error=_error_page(
            500,
            "Something went wrong",
            "Something broke on our side, not yours; please try again in a moment.",
            _paper_plane("M10 172C40 172 60 152 58 130S30 102 32 122 64 138 90 104"),
            home=home,
        ),
    )


# Path mode's pages (AGENTACK_SITES_DOMAIN empty), also what the tests compare against.
_PATH_MODE_PAGES = sites_error_pages()
SITES_404 = _PATH_MODE_PAGES.not_found
SITES_EXPIRED = _PATH_MODE_PAGES.expired
SITES_405 = _PATH_MODE_PAGES.method_not_allowed
SITES_500 = _PATH_MODE_PAGES.server_error


def _terminal(api: str, address: str) -> str:
    """The publish command in a terminal card. ui.css types it out line by line (CSS only),
    then shows the result; without motion it is all there at once."""
    lines = (
        f'<span class="t-line t-cmd">curl -X POST {api}/v1/sites \\</span>',
        '<span class="t-line">  -H "Authorization: Bearer $AGENTACK_API_KEY" \\</span>',
        '<span class="t-line">  -H "Content-Type: application/json" \\</span>',
        # The JSON on two lines (still valid shell and JSON), so no line is much wider than
        # the Authorization one and the card fits beside the copy on wide screens.
        "<span class=\"t-line\">  -d '{\"files\":[{\"path\":\"index.html\",</span>",
        '<span class="t-line">       "content":"&lt;h1&gt;Hello&lt;/h1&gt;"}]}\'</span>',
        f'<span class="t-out"><span class="t-ok">✓ published</span> {address}</span>',
        '<span class="t-cmd t-wait"><span class="caret"></span></span>',
    )
    return (
        '<figure class="term">\n'
        '<div class="term-bar" aria-hidden="true"></div>\n'
        # tabindex: on phones the code scrolls sideways, so keyboards can reach and scroll it.
        '<pre tabindex="0" aria-label="The publish command"><code>' + "\n".join(lines) + "</code></pre>\n"
        '<figcaption><span class="term-scroll-hint">Swipe the code sideways to see every line.</span>'
        "The reply is JSON with the new site’s address; &lt;slug&gt; is its short random name.</figcaption>\n"
        "</figure>"
    )


def _hero(eyebrow: str, headline: str, sentence: str, actions: str, aside: str) -> str:
    return (
        '<section class="hero">\n'
        '<div class="hero-copy">\n'
        f'<p class="eyebrow">{eyebrow}</p>\n'
        f"<h1>{headline}</h1>\n"
        f'<p class="hero-lead">{sentence}</p>\n'
        f'<p class="hero-actions">{actions}</p>\n'
        "</div>\n"
        f"{aside}\n"
        "</section>\n"
    )


_STEPS = (
    (ICON_PUBLISH, "Publish", "Your agent sends the site’s files as JSON, with its API key."),
    (ICON_SERVE, "Serve", "The site is live at once, at its own web address."),
    (ICON_UPDATE, "Update", "Send new files any time. They replace the whole site, and its version goes up by one."),
)


# The people's home page says what the agent does, not how it authenticates.
_PEOPLE_FIRST_STEP = "Your agent sends the site’s files to AgenTack."


def _steps(people: bool = False) -> str:
    items = "\n".join(
        f'<li class="step"><span class="tile-icon">{icon}</span>\n<h3>{title}</h3>\n'
        f"<p>{_PEOPLE_FIRST_STEP if people and n == 0 else text}</p></li>"
        for n, (icon, title, text) in enumerate(_STEPS)
    )
    return (
        '<section class="how" aria-labelledby="how-title">\n'
        '<h2 id="how-title" class="eyebrow">How it works</h2>\n'
        f'<ol class="steps">\n{items}\n</ol>\n'
        "</section>\n"
    )


def duration_words(minutes: int) -> tuple[str, str]:
    """("1 hour", "1-hour") for 60; ("90 minutes", "90-minute") for 90."""
    if minutes % 60 == 0:
        n, unit = minutes // 60, "hour"
    else:
        n, unit = minutes, "minute"
    return f"{n} {unit}{'' if n == 1 else 's'}", f"{n}-{unit}"


@dataclass(frozen=True)
class TrialInfo:
    """Everything the pages say about free trial keys, from the same settings and constants
    the API enforces (app.trial_rules), so pages and server can't disagree."""

    limits: TrialLimits
    ttl_minutes: int
    keys_per_day: int
    keep_enabled: bool
    contact_email: str = ""

    @classmethod
    def from_settings(cls, settings) -> "TrialInfo":
        return cls(
            limits=trial_rules.limits_from(settings),
            ttl_minutes=settings.trial_key_ttl_minutes,
            keys_per_day=settings.trial_keys_per_ip_per_day,
            keep_enabled=settings.keep_enabled,
            contact_email=settings.contact_email or settings.abuse_email,
        )


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def trial_rules_html(info: TrialInfo, keep_href: str, heading: str = "h3") -> str:
    """The free trial's limits and rules (id="trial-rules", where trial upload errors link).
    Shared by the sites home page and the API page."""
    limits = info.limits
    lasting = duration_words(info.ttl_minutes)[0]
    chips = "".join(f"<li><code>.{escape(ext)}</code></li>" for ext in trial_rules.extensions())
    not_allowed = ", ".join(trial_rules.NOT_ALLOWED[:-1]) + " and " + trial_rules.NOT_ALLOWED[-1]
    if info.keep_enabled:
        keep = f'<a href="{escape(keep_href)}">Keep your site</a>'
    else:
        keep = "(coming soon)"
    contact = ""
    if info.contact_email:
        mail = escape(info.contact_email)
        contact = f'<p>Need JavaScript or forms? <a href="mailto:{mail}">Ask about a Pro account</a>.</p>\n'
    return (
        f'<div id="{trial_rules.RULES_ANCHOR}" class="trial-rules">\n'
        f"<{heading}>The free trial includes:</{heading}>\n"
        "<ul>\n"
        f"<li>Up to {_plural(limits.max_sites, 'site')}, {_plural(limits.max_files, 'file')} and "
        f"{trial_rules.size_words(limits.max_site_bytes)} per site "
        f"({trial_rules.size_words(limits.max_file_bytes)} per file)</li>\n"
        f'<li>File types: <ul class="chips chips-inline">{chips}</ul></li>\n'
        f"<li>A small \u201cDemo site\u201d bar on top; your site is removed after {lasting}</li>\n"
        "</ul>\n"
        f"<p><strong>Not allowed on trial sites:</strong> {not_allowed}. These rules keep the free "
        "service safe from scams.</p>\n"
        f"<p>Want to keep your site? Add your email before your key expires and it stays online. {keep}</p>\n"
        f"{contact}"
        f'<p class="hint">{_plural(info.keys_per_day, "free key")} per day.</p>\n'
        "</div>\n"
    )


def _trial_card(api: str, turnstile_site_key: str, trial_key_minutes: int, info: TrialInfo | None = None) -> str:
    """"Try it free": /home.js turns the button into a key. Without a Turnstile site key
    the card falls back to how operators make keys."""
    if not turnstile_site_key:
        return (
            '<section class="card" aria-labelledby="key-title">\n'
            '<h2 id="key-title">Get an API key</h2>\n'
            "<p>There is no sign-up. An operator creates keys on the server:</p>\n"
            "<pre><code>agentack create-key --name &lt;label&gt;</code></pre>\n"
            '<p class="hint">&lt;label&gt; is any name that helps you remember who the key is for.</p>\n'
            "</section>\n"
        )
    lasting, adjective = duration_words(trial_key_minutes)
    return (
        f'<section id="try" class="card trial" aria-labelledby="key-title" data-api="{api}" '
        f'data-sitekey="{escape(turnstile_site_key)}">\n'
        f'<span class="tile-icon">{ICON_KEY}</span>\n'
        '<h2 id="key-title">Try it free — no sign-up</h2>\n'
        f"<p>Get a key that works for {lasting}. Publish a site in 30 seconds.</p>\n"
        # This host cannot see a sign-in on the API host (another site), so it says so.
        f'<p class="hint" id="trial-signed-in">Already signed in to AgenTack? '
        f'<a href="{api}{DASHBOARD_PATH}">Go to your dashboard</a> instead.</p>\n'
        '<div id="trial-widget" class="trial-widget"></div>\n'
        f'<p id="trial-start"><button type="button" id="trial-button">Get a free {adjective} key</button></p>\n'
        '<noscript><p class="hint">The free key needs JavaScript.</p></noscript>\n'
        '<p id="trial-status" class="status" role="status" aria-live="polite"></p>\n'
        '<p id="trial-error" class="error" role="alert"></p>\n'
        '<div id="trial-result" class="trial-result" hidden>\n'
        '<label for="trial-key">Your key</label>\n'
        '<div class="copy-row">\n'
        '<input id="trial-key" data-clarity-mask="True" type="text" readonly autocomplete="off" autocapitalize="off" '
        'spellcheck="false" aria-describedby="trial-once">\n'
        '<button type="button" id="trial-copy-key" data-clarity-mask="True" class="secondary">Copy</button>\n'
        "</div>\n"
        '<p class="trial-timer"><span id="trial-countdown" role="timer"></span></p>\n'
        '<p id="trial-once" class="hint">This is the only time the key is shown. Copy it now.</p>\n'
        '<p class="trial-label" id="trial-curl-title">Publish a site with curl</p>\n'
        '<pre data-clarity-mask="True" aria-labelledby="trial-curl-title"><code id="trial-curl" data-clarity-mask="True"></code></pre>\n'
        '<p class="actions">'
        '<button type="button" id="trial-copy-curl" data-clarity-mask="True" class="secondary">Copy command</button>\n'
        '<a class="button" id="trial-dashboard" data-clarity-mask="True" data-track="open_dashboard_click" href="#" target="_blank" rel="noopener noreferrer">'
        "Open the dashboard</a></p>\n"
        "</div>\n"
        + (trial_rules_html(info, "#keep") if info else "")
        + "</section>\n"
    )


def _keep_card(api: str, abuse_email: str, trial_key_minutes: int = 60) -> str:
    """"Keep your site": how to keep a free key's sites. It happens in the dashboard, which
    emails a link to confirm the address; the button opens it (/home.js adds the key just
    made, in the URL fragment)."""
    if abuse_email:
        delete = f'To have it deleted, write to <a href="mailto:{escape(abuse_email)}">{escape(abuse_email)}</a>.'
    else:
        delete = "To have it deleted, contact the operator of this server."
    return (
        '<section id="keep" class="card keep section" aria-labelledby="keep-title">\n'
        '<h2 id="keep-title">Keep your site</h2>\n'
        f"<p>A free key and its sites disappear after {duration_words(trial_key_minutes)[0]}. To keep them, "
        "open the dashboard with your free key and click <strong>Keep my sites</strong>. We email you a "
        "link: open it to confirm your address, and your sites move to your account for good.</p>\n"
        f'<p id="keep-privacy" class="hint">We use your email only to sign you in and to contact you about '
        f"your sites. No spam, no newsletters. {delete}</p>\n"
        '<p class="hint">Kept sites keep the demo rules: no scripts, forms or redirects, and they '
        "stay out of search engines.</p>\n"
        f'<p><a class="button" id="keep-open" data-clarity-mask="True" href="{api}{AGENTS_DASHBOARD_PATH}">'
        "Open the dashboard</a></p>\n"
        "</section>\n"
    )


HOME_SCRIPT = "/home.js"


def sites_landing(
    api_base_url: str,
    sites_base_url: str,
    *,
    turnstile_site_key: str = "",
    trial_key_minutes: int = 60,
    abuse_email: str = "",
    trial_info: TrialInfo | None = None,
    analytics: Analytics = NO_ANALYTICS,
    legal: Legal = NO_LEGAL,
    sites_domain: str = "",
) -> bytes:
    """The sites server's home page. Built once at app creation. Its only script is
    /home.js, and only when trial keys are on (a Turnstile site key is set). Its footer
    links to the About, Terms and Privacy pages on the API host (absolute links)."""
    api = escape(api_base_url.rstrip("/"))
    address = escape(site_url(SLUG_PLACEHOLDER, sites_base_url, sites_domain))
    actions = (
        f'<a class="button" href="{api}{AGENTS_DASHBOARD_PATH}" data-track="open_dashboard_click">Open the dashboard</a>\n'
        f'<a class="button ghost" href="{api}{DOCS_PATH}" data-track="read_api_click">Read the API</a>'
    )
    if turnstile_site_key:
        actions = '<a class="button" href="#try">Try it free</a>\n' + actions.replace('"button"', '"button ghost"', 1)
    body = (
        _hero(
            "For developers and agents",
            "Static websites, published by AI agents.",
            # The definition's hosting half (this page can't know the build URL), then the
            # people's home for everything else.
            f'AgenTack hosts websites made with AI; to have one made for you, start at <a href="{api}/">{api}</a>. '
            "Here, agents publish static websites through a small HTTP API. Every site "
            f"lives at its own address: <code>{address}</code>.",
            actions,
            _terminal(api, address),
        )
        + _steps()
        + '<div class="duo">\n'
        + _trial_card(api, turnstile_site_key, trial_key_minutes, trial_info)
        + '<section class="card" aria-labelledby="manage-title">\n'
        '<h2 id="manage-title">Manage your sites</h2>\n'
        f'<p>Use the <a href="{api}{AGENTS_DASHBOARD_PATH}" data-track="open_dashboard_click">dashboard</a> to publish, update, open and delete your '
        "sites.</p>\n"
        '<p class="hint">You sign in there with your API key, and it stays in that browser tab only.</p>\n'
        "</section>\n"
        "</div>\n"
        + (_keep_card(api, abuse_email, trial_key_minutes) if turnstile_site_key and (trial_info is None or trial_info.keep_enabled) else "")
    )
    scripts = (HOME_SCRIPT,) if turnstile_site_key else ()
    base = api_base_url.rstrip("/")
    # With sites on their own subdomains (sites_domain set), this host carries only its own
    # pages, so this page is in search (the sites server lists it in the host's sitemap). In
    # path mode users' sites share the host under /s/, so it stays out: noindex (links still
    # followed). Either way it has its own canonical and the social tags for sharing.
    seo = Seo(SITES_HOME_TITLE, SITES_HOME_DESCRIPTION, f"{sites_base_url.rstrip('/')}/", f"{base}{OG_IMAGE_PATH}")
    return render_page(
        "Static websites, published by AI agents", body, "inline", scripts=scripts, analytics=analytics,
        footer=site_footer(legal, base=api_base_url), seo=seo, noindex=not sites_domain,
    ).encode("utf-8")


def _mib(n: int) -> str:
    return f"{n // (1024 * 1024)} MiB" if n % (1024 * 1024) == 0 else f"{n:,} bytes"


# Per-client configs for the hosted MCP server, kept in the agentack-mcp README.
MCP_CLIENTS_URL = "https://github.com/mrprogrammingx/agentack-mcp#connecting-to-a-hosted-server"


def mcp_add_command(mcp_url: str) -> str:
    """The one-line Claude Code command that adds the hosted MCP server (plain text)."""
    return f'claude mcp add --transport http agentack {mcp_url} --header "Authorization: Bearer ap_…"'


def _mcp_docs_section(mcp_url: str) -> str:
    """The /docs section for the hosted MCP server. Empty when no MCP URL is configured."""
    if not mcp_url:
        return ""
    mcp = escape(mcp_url)

    def config(url_key: str) -> str:
        # Gemini CLI names a Streamable HTTP server's URL "httpUrl"; Cursor names it "url".
        # Other clients differ again (VS Code: "servers" + "type": "http"), so each snippet is
        # labelled with the one client it is for.
        return escape(
            '{"mcpServers": {"agentack": {"' + url_key + '": "' + mcp_url + '", '
            '"headers": {"Authorization": "Bearer ap_…"}}}}'
        )

    return (
        '<section id="mcp" class="section" aria-labelledby="mcp-title">\n'
        '<h2 id="mcp-title">MCP server</h2>\n'
        f"<p>MCP clients can add AgenTack by URL: <code>{mcp}</code> (Streamable HTTP). It gives the "
        f"model {MCP_TOOL_COUNT} tools to publish, update, rename, list and delete sites and to check names and "
        "limits; <code>create_website</code> publishes with the same limits and errors as "
        "<code>POST /v1/sites</code>. Send your own API key in the <code>Authorization</code> header; "
        "the server keeps no key of its own.</p>\n"
        f'<p>Using the Claude app? Follow the <a href="{CONNECT_PATH}#claude">steps to connect Claude</a>. '
        f'The <a href="{MCP_PAGE_PATH}">MCP server guide</a> describes the server and each tool.</p>\n'
        "<p>Claude Code:</p>\n"
        f"<pre><code>{escape(mcp_add_command(mcp_url))}</code></pre>\n"
        "<p>Cursor (<code>~/.cursor/mcp.json</code>):</p>\n"
        f"<pre><code>{config('url')}</code></pre>\n"
        "<p>Gemini CLI (<code>~/.gemini/settings.json</code>):</p>\n"
        f"<pre><code>{config('httpUrl')}</code></pre>\n"
        "<p>Other clients name these fields differently (VS Code, for example, uses "
        '<code>servers</code> with <code>"type": "http"</code>): see the '
        f'<a href="{MCP_CLIENTS_URL}">agentack-mcp client list</a>.</p>\n'
        "</section>\n"
    )


def _names_docs_section(address: str) -> str:
    """Site names on /agents/docs (README "Site names"). address is escaped, with <slug>."""
    return (
        '<section id="names" class="section" aria-labelledby="names-title">\n'
        '<h2 id="names-title">Site names</h2>\n'
        f"<p>A site’s name is the first part of its address: <code>{address}</code>. To choose it, add "
        '<code>"name"</code> to the <code>POST /v1/sites</code> body, for example '
        '<code>{"name": "my-portfolio", "files": […]}</code>. A name is 3 to 30 characters: lowercase '
        "letters, digits and hyphens. It starts with a letter, ends with a letter or a digit, and has no two "
        "hyphens in a row.</p>\n"
        "<p>Without a name, the site is named after the page’s <code>&lt;title&gt;</code> (or its first "
        "<code>&lt;h1&gt;</code>), with <code>-2</code> to <code>-9</code> added if that name is taken, or "
        "else gets a random one such as <code>calm-river-4821</code>. Free trial keys always get a random "
        "one.</p>\n"
        "<p>Some names can’t be used: the names of services, offensive words, and words often used to "
        "imitate other companies or trick people (such as <code>login</code> or <code>bank</code>). When "
        "a site is deleted, its name stays unavailable to every other key for 90 days. Every such case "
        "answers <code>409 name_unavailable</code>; a name in the wrong format answers <code>400 "
        "name_invalid</code>, and a name from a free trial key <code>403 name_not_allowed</code>. "
        "<code>GET /v1/names/{name}</code> checks a name first and suggests another if it’s taken (at most "
        "30 checks a minute per key).</p>\n"
        "<p>To rename a site, send <code>PATCH /v1/sites/{id}</code> with "
        '<code>{"name": "new-name"}</code>: the same rules apply, and free trial keys can’t. The old '
        "name answers with a redirect (301) to the new one for 90 days, and only your key can take it "
        "back in that time. A site can be renamed 5 times a day.</p>\n"
        "</section>\n"
    )


def api_landing(
    api_base_url: str,
    sites_base_url: str,
    *,
    max_body_bytes: int,
    max_file_bytes: int,
    max_files: int,
    max_sites_per_key: int,
    extensions: Iterable[str],
    trial_key_minutes: int | None = None,
    trial_info: TrialInfo | None = None,
    analytics: Analytics = NO_ANALYTICS,
    mcp_url: str = "",
    legal: Legal = NO_LEGAL,
    sites_domain: str = "",
) -> bytes:
    """The API server's home page. Built once at app creation; no JavaScript, no inline styles."""
    api = escape(api_base_url.rstrip("/"))
    sites = escape(sites_base_url.rstrip("/"))
    address = escape(site_url(SLUG_PLACEHOLDER, sites_base_url, sites_domain))
    rows = [
        ("POST", "/v1/sites", "Publish a new site. Answers 201 Created."),
        ("GET", "/v1/sites", "List your sites."),
        ("GET", "/v1/sites/{id}", "One site: status, URL, version and files."),
        ("PUT", "/v1/sites/{id}", "Replace the whole site; the version goes up by one."),
        ("DELETE", "/v1/sites/{id}", "Delete the site. Answers 204 No Content."),
        ("PATCH", "/v1/sites/{id}", "Rename the site; the old name redirects to the new one for 90 days."),
        ("GET", "/v1/names/{name}", "Whether you can give a new site this name, with a suggestion if not."),
        ("GET", "/v1/account", "Your key's kind, limits and usage, and how to get past the limits."),
        ("GET", "/v1/healthz", "Health check: answers while the server is up. No key needed."),
    ]
    if trial_key_minutes is not None:
        lasting = duration_words(trial_key_minutes)[0]
        rows.insert(
            -1,
            ("POST", "/v1/trial-keys", f"Free key that works for {lasting}. Made by the sites home page; no key needed."),
        )
    table = "\n".join(
        f'<tr><td><code class="method method-{method.lower()}">{method}</code></td>'
        f"<td><code>{escape(path)}</code></td><td>{escape(what)}</td></tr>"
        for method, path, what in rows
    )
    limits = [
        (_mib(max_body_bytes), "per request body"),
        (_mib(max_file_bytes), "per file, after base64 decoding"),
        (str(max_files), "files per site"),
        (str(max_sites_per_key), "sites per key"),
    ]
    stats = "\n".join(
        f'<li class="stat"><span class="stat-value">{value}</span> <span class="stat-label">{label}</span></li>'
        for value, label in limits
    )
    chips = "\n".join(f"<li><code>{escape(ext)}</code></li>" for ext in extensions)
    body = (
        _hero(
            "Static site hosting API",
            "AgenTack API reference",
            "The AgenTack API publishes a static website from one JSON request: send your files over "
            "HTTP and get a live link back. Each site is served at its own address, "
            f"<code>{address}</code>. "
            f'<span class="hint">Last updated <time datetime="{DOCS_UPDATED}">{_long_date(DOCS_UPDATED)}</time>.</span>',
            f'<a class="button" href="{AGENTS_DASHBOARD_PATH}" data-track="open_dashboard_click">Open the dashboard</a>\n'
            '<a class="button ghost" href="#reference" data-track="read_api_click">Read the API</a>',
            _terminal(api, address),
        )
        + _steps()
        + '<section id="reference" class="section" aria-labelledby="auth-title">\n'
        '<h2 id="auth-title">Base URL and authentication</h2>\n'
        f"<p>Base URL: <code>{api}</code></p>\n"
        "<p>Send your key in the <code>Authorization</code> header of every request:</p>\n"
        "<pre><code>Authorization: Bearer ap_…</code></pre>\n"
        + (
            f'<p>No sign-up: get a free key that works for {duration_words(trial_key_minutes)[0]} on the '
            f'<a href="{sites}/#try">sites home page</a>. Longer-lived keys are made by an operator with '
            "<code>agentack create-key --name &lt;label&gt;</code>.</p>\n"
            if trial_key_minutes is not None
            else "<p>There is no sign-up: an operator creates keys with "
            "<code>agentack create-key --name &lt;label&gt;</code>.</p>\n"
        )
        + agree_line(legal)
        + "</section>\n"
        '<section class="section" aria-labelledby="endpoints-title">\n'
        '<h2 id="endpoints-title">Endpoints</h2>\n'
        "<p>Add these paths to the base URL. <code>{id}</code> is the site id you get back when you "
        "publish.</p>\n"
        '<div class="table-wrap"><table class="endpoints">\n'
        '<thead><tr><th scope="col">Method</th><th scope="col">Path</th><th scope="col">What it does</th></tr></thead>\n'
        f"<tbody>\n{table}\n</tbody>\n"
        "</table></div>\n"
        "<p>Upload bodies look like "
        '<code>{"files": [{"path": "index.html", "content": "…", "encoding": "utf8"}]}</code>; '
        'errors always look like <code>{"error": {"code": "…", "message": "…"}}</code>.</p>\n'
        "</section>\n"
        + _names_docs_section(address)
        + _mcp_docs_section(mcp_url)
        + '<section class="section" aria-labelledby="limits-title">\n'
        '<h2 id="limits-title">Limits for full keys</h2>\n'
        f'<ul class="stats">\n{stats}\n</ul>\n'
        "<p class=\"hint\">Images and other binary files travel as base64 text; the per-file limit "
        "counts their decoded size.</p>\n"
        '<p id="extensions-title"><strong>Allowed extensions</strong></p>\n'
        f'<ul class="chips" aria-labelledby="extensions-title">\n{chips}\n</ul>\n'
        "</section>\n"
        + (
            '<section class="section" aria-labelledby="trial-limits-title">\n'
            '<h2 id="trial-limits-title">Limits for free trial keys</h2>\n'
            + trial_rules_html(trial_info, f"{sites}/#keep")
            + "</section>\n"
            if trial_info is not None
            else ""
        )
        + '<section class="section card" aria-labelledby="dashboard-title">\n'
        '<h2 id="dashboard-title">Dashboard</h2>\n'
        "<p>Publish, update, open and delete your sites in the browser.</p>\n"
        f'<p class="actions"><a class="button" href="{AGENTS_DASHBOARD_PATH}" data-track="open_dashboard_click">Open the dashboard</a> '
        f'<a class="button secondary" href="{sites}/">Go to the sites server</a></p>\n'
        "</section>"
    )
    base = api_base_url.rstrip("/")
    seo = Seo(
        DOCS_TITLE,
        DOCS_DESCRIPTION,
        f"{base}{DOCS_PATH}",
        f"{base}{OG_IMAGE_PATH}",
        json_ld=(docs_json_ld(base),),
        og_type="article",
    )
    return render_page("API", body, "link", analytics=analytics, footer=site_footer(legal), seo=seo).encode("utf-8")


ICON_KEY = _icon('<circle cx="8" cy="15" r="4.5"/><path d="m11.2 11.8 8.3-8.3M16.5 6.5 19 9M14 9l2 2"/>')
ICON_FOLDER = _icon(
    '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5h3.6l2 2.5h7.4A2.5 2.5 0 0 1 21 10v7.5a2.5 2.5 0 0 1-2.5 2.5h-13'
    'A2.5 2.5 0 0 1 3 17.5z"/><path d="M12 16.5v-5M9.5 14 12 11.5 14.5 14"/>'
)

# The empty state: a seedling in a pot, waiting for a first site.
_SEEDLING = (
    '<svg class="art" viewBox="0 0 120 100" width="120" height="100" aria-hidden="true" focusable="false">'
    '<ellipse class="art-shadow" cx="60" cy="92" rx="30" ry="4"/>'
    '<path class="art-paper" d="M39 62h42l-5 26H44z"/>'
    '<path class="art-fold" d="M34 52h52v10H34z"/>'
    '<path class="art-line" d="M60 52V32"/>'
    '<path class="art-cool" d="M60 40c-11 0-18-7-18-16 10 0 18 6 18 16zM60 32c0-11 7-18 18-18 0 10-7 18-18 18z"/>'
    + _sparkle(92, 26, "warm")
    + "</svg>"
)


def _guest_start(
    guest_url: str, trial_minutes: int, trial_max_sites: int, keep_enabled: bool, legal: Legal = NO_LEGAL,
    build: bool = False,
) -> str:
    """The "Try as a guest" part of the sign-in card. The bot check runs on the sites
    server's light /guest page (only that origin loads Turnstile); it makes the free key and
    hands it back here in the URL fragment, so this origin never loads a third-party script.
    A guest makes no account, so there is no box to tick: one line under the button says
    that continuing means agreeing."""
    keep = " Add your email to keep them, still free." if keep_enabled else ""
    return (
        f'<a class="button guest-button" id="{"build-guest" if build else "guest"}" href="{escape(guest_url)}">'
        "Try as a guest</a>\n"
        f'<p class="hint guest-terms">Trying as a guest means you agree to the <a href="{TERMS_PATH}">Terms</a> and '
        f'<a href="{escape(legal.privacy_href)}">Privacy Policy</a>.</p>\n'
        f'<p class="hint guest-note">Guest sites stay online for {duration_words(trial_minutes)[0]}, up to '
        f"{_plural(trial_max_sites, 'site')}.{keep}</p>\n"
        + ('<p class="hint guest-note build-guest-limits">Guests can use the builder too: '
           "each build becomes one of your guest sites.</p>\n" if build else "")
    )


# Where the "Keep this site" link on a guest site's bar lands (/dashboard#keep-help). A
# guest's key lives only in the tab it was made in, and sites open in a new tab, so a new
# tab arrives signed out: this says where the Keep button is.
_KEEP_HELP = (
    '<p class="hint keep-help" id="keep-help">Made a site as a guest? To keep it, go back to the tab '
    "where you made it and choose <strong>Keep my sites</strong> before your guest time ends."
    '<span data-audience="developers"> Made it with an API key? Sign in under <strong>For developers</strong> '
    "below, then choose <strong>Keep my sites</strong>.</span></p>\n"
)


_KEY_FORM_FIELDS = (
    '<label for="api-key">API key</label>\n'
    f'<span class="soft-field">{ICON_KEY}'
    '<input id="api-key" data-clarity-mask="True" type="password" autocomplete="off" autocapitalize="off" '
    'spellcheck="false" aria-describedby="key-note"></span>\n'
    '<div class="check-row">\n'
    '<input id="remember" type="checkbox" checked aria-describedby="key-note">\n'
    '<label for="remember">Keep this key in this tab until I close it</label>\n'
    "</div>\n"
    '<p class="hint" id="key-note">You stay signed in when you reload, until you close this tab. '
    "On a shared computer, untick the box: the key then lives only in this page’s memory.</p>\n"
    '<button type="submit">Sign in</button>\n'
)


def terms_checkbox(prefix: str, legal: Legal = NO_LEGAL) -> str:
    """The required "I agree" box on the forms that make an account (email sign-in, Keep my
    sites), with its own message line. dashboard.js won't send the form unticked, and the
    server refuses it too (accepted_terms). Both links open in a new tab, so the form keeps
    what was typed."""
    new_tab = 'target="_blank" rel="noopener"'
    return (
        '<div class="check-row terms-row">\n'
        f'<input id="{prefix}-terms" type="checkbox" required aria-describedby="{prefix}-terms-error">\n'
        f'<label for="{prefix}-terms">I agree to the <a href="{TERMS_PATH}" {new_tab}>Terms of Service</a> '
        f'and <a href="{escape(legal.privacy_href)}" {new_tab}>Privacy Policy</a></label>\n'
        "</div>\n"
        f'<p id="{prefix}-terms-error" class="error terms-error" role="alert"></p>\n'
    )


def _keep_dialog(legal: Legal = NO_LEGAL) -> str:
    return (
        '<dialog id="keep-dialog" class="keep-dialog" aria-labelledby="keep-dialog-title">\n'
        '<form id="keep-form" data-clarity-mask="True" novalidate>\n'
        '<h2 id="keep-dialog-title">Keep your sites</h2>\n'
        "<p>Enter your email. We'll send you a link: open it in this browser to confirm, and your "
        "sites move to your account. Confirm before your guest time runs out.</p>\n"
        '<label for="keep-email">Your email</label>\n'
        '<input id="keep-email" data-clarity-mask="True" type="email" autocomplete="email" maxlength="254" required>\n'
        + terms_checkbox("keep", legal)
        + '<p id="keep-dialog-status" class="status" role="status" aria-live="polite"></p>\n'
        '<p id="keep-dialog-error" class="error" role="alert"></p>\n'
        '<div class="dialog-actions">\n'
        '<button type="submit" id="keep-send">Send the link</button>\n'
        '<button type="button" id="keep-cancel" class="secondary">Close</button>\n'
        "</div>\n"
        "</form>\n"
        "</dialog>\n"
    )


def _agents_signin(legal: Legal = NO_LEGAL) -> str:
    """The agent sign-in: paste an API key, nothing else. The URL follows the state:
    /agents/login while signed out, /agents/dashboard once signed in (dashboard.js)."""
    return (
        f'<section id="signin" aria-labelledby="signin-title" data-login-path="{AGENTS_LOGIN_PATH}" '
        f'data-dashboard-path="{AGENTS_DASHBOARD_PATH}">\n'
        '<form id="signin-form" data-clarity-mask="True" class="card signin-card" novalidate>\n'
        f'<span class="tile-icon">{ICON_KEY}</span>\n'
        '<h2 id="signin-title">Sign in</h2>\n'
        "<p>Welcome! Paste your API key. It starts with <code>ap_</code>.</p>\n"
        + _KEY_FORM_FIELDS
        + "</form>\n"
        + agree_line(legal)
        + "</section>\n"
    )


# The human pages: /login while signed out, /dashboard once signed in (one page, like the
# agent pages; dashboard.js keeps the address in step).
LOGIN_PATH = "/login"
DASHBOARD_PATH = "/dashboard"
# The dashboard's Keep flow for a guest: signed in there, its note points at Keep my sites.
KEEP_HELP_PATH = f"{DASHBOARD_PATH}#keep-help"
# Build with AI (README "Build with AI"): only with AGENTACK_BUILD_URL.
BUILD_PATH = "/build"
# The plans and prices (pricing_page), linked from the home page, the guides and both hosts.
PRICING_PATH = "/pricing"
# Build with AI explained for search (the app itself, /build, is noindex): only with a build URL.
AI_BUILDER_PATH = "/ai-website-builder"
BUILD_SCRIPT = "/build.js"
# The QR code encoder for the live site's card on /build (no CDN, no QR service).
QR_SCRIPT = "/qr.js"
# The build service accepts messages of up to 4000 characters.
BUILD_MAX_CHARS = 4000
# Photos with a message (agentack-agents docs/API.md "POST /v1/build"): at most 3, PNG, JPEG
# or WebP. The request body may be 8 MiB with the photos in base64 (4 bytes for every 3), so
# the page lets them add up to 6,000,000 bytes, which leaves room for the message.
BUILD_MAX_PHOTOS = 3
BUILD_MAX_PHOTO_BYTES = 6_000_000
# The draft preview frame's sandbox, exactly as the build service asks (never
# allow-same-origin: the draft's scripts must not reach the frame's origin).
BUILD_FRAME_SANDBOX = "allow-scripts allow-forms allow-popups"
# The home page's prompt box (/compose.js) hands its text to /build in sessionStorage under
# this name and its photos in IndexedDB (database, store); /build reads both once and
# deletes them. Never in an address: no typed text in URLs or server logs.
BUILD_HANDOFF_KEY = "agentack.build.handoff"
BUILD_HANDOFF_DB = "agentack-handoff"
COMPOSE_SCRIPT = "/compose.js"
BUILD_EXAMPLE = "A page for my bakery with the menu and opening hours"

# Icons for the prompt box: inline SVG, stroked in currentColor (ui.css .icon), no icon font
# or CDN. "image-plus" is drawn in the Lucide style.
_ICON_PLUS = (
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 5v14M5 12h14"/></svg>'
)
_ICON_IMAGE_PLUS = (
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<path d="M16 5h6M19 2v6"/><path d="M21 11.5V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7.5"/>'
    '<path d="m21 15-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/><circle cx="9" cy="9" r="2"/></svg>'
)
# A QR code, drawn in the Lucide style ("qr-code").
_ICON_QR = (
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<rect x="3" y="3" width="5" height="5" rx="1"/><rect x="16" y="3" width="5" height="5" rx="1"/>'
    '<rect x="3" y="16" width="5" height="5" rx="1"/><path d="M21 16h-3a2 2 0 0 0-2 2v3M21 21v.01M12 7v3a2 2 0 0 1-2 2H7'
    'M3 12h.01M12 3h.01M12 16v.01M16 12h1M21 12v.01M12 21v-1"/></svg>'
)
_ICON_SEND = (
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 19V5M6 11l6-6 6 6"/></svg>'
)


def composer(prefix: str, label: str, *, icon: str = _ICON_IMAGE_PLUS, form_attrs: str = "", rows: int = 2) -> str:
    """The prompt box on the home page and /build: one rounded card with the photo chips, the
    text, a photo button bottom left and a round send arrow bottom right. The file input is
    visually hidden; the button opens it (build.js, compose.js). method="post" and the
    pages' form-action 'none' mean the text can never end up in an address."""
    photos = f"{BUILD_MAX_PHOTO_BYTES // 1_000_000} MB"
    hint = f"Add photos or a logo: PNG, JPG or WebP, up to {BUILD_MAX_PHOTOS} and {photos} in all"
    return (
        f'<form id="{prefix}-form" class="composer" method="post" novalidate{form_attrs}>\n'
        f'<label class="visually-hidden" for="{prefix}-message">{escape(label)}</label>\n'
        f'<ul id="{prefix}-photos" class="composer-chips" aria-label="Photos to send"></ul>\n'
        f'<textarea id="{prefix}-message" data-clarity-mask="True" rows="{rows}" maxlength="{BUILD_MAX_CHARS}" '
        f'placeholder="{escape(BUILD_EXAMPLE, quote=True)}" enterkeyhint="send" required></textarea>\n'
        '<div class="composer-bar">\n'
        f'<input type="file" id="{prefix}-photo-input" class="visually-hidden" accept="image/png,image/jpeg,image/webp" '
        'multiple tabindex="-1" aria-hidden="true">\n'
        f'<button type="button" id="{prefix}-photo-add" class="composer-icon" aria-label="Add photos" '
        f'title="{escape(hint, quote=True)}">{icon}</button>\n'
        f'<button type="submit" id="{prefix}-send" class="composer-send" aria-label="Send">{_ICON_SEND}</button>\n'
        "</div>\n"
        "</form>\n"
        f'<p id="{prefix}-photo-error" class="error composer-error" role="alert"></p>\n'
    )


def _email_signin(legal: Legal = NO_LEGAL) -> str:
    """"Continue with email": signing in by email makes the account the first time, so the
    form has the required "I agree" box."""
    return (
        f'<button type="button" class="secondary email-button" id="email-start">{ICON_MAIL}Continue with email</button>\n'
        '<form id="email-form" class="email-form" data-clarity-mask="True" hidden novalidate>\n'
        '<label for="email">Your email</label>\n'
        f'<span class="soft-field">{ICON_MAIL}'
        '<input id="email" data-clarity-mask="True" type="email" autocomplete="email" maxlength="254" required '
        'aria-describedby="email-note" placeholder="you@example.com"></span>\n'
        + terms_checkbox("email", legal)
        + '<button type="submit" id="email-submit">Email me a sign-in link</button>\n'
        '<p class="hint" id="email-note">No password: we email you a link that works once, for 15 minutes, '
        "in this browser.</p>\n"
        "</form>\n"
        # Shown in place of the form once the link is sent, where the person is looking.
        '<div id="email-sent" class="email-sent" role="status" tabindex="-1" hidden>\n'
        f'<span class="email-sent-mark" aria-hidden="true">{ICON_CHECK}</span>\n'
        '<h3 class="email-sent-title">Check your email</h3>\n'
        '<p>We sent a sign-in link to <strong id="email-sent-to" data-clarity-mask="True"></strong>.</p>\n'
        "<p>Open it in this browser: it works once, for 15 minutes.</p>\n"
        '<p class="hint">No email after a minute? Check your spam folder, or send it again.</p>\n'
        '<button type="button" class="link-button" id="email-again">Use a different email</button>\n'
        "</div>\n"
    )
_EMAIL_SOON = (
    '<button type="button" class="secondary email-button" disabled aria-disabled="true">'
    'Continue with email <span class="soon-pill">Coming soon</span></button>\n'
)


# The sign-in card's icons and its brand tile (the app icon, served by both hosts).
ICON_CHECK = _icon('<path d="m5 12.5 4.5 4.5L19 7.5"/>')
ICON_MAIL = _icon('<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="m4 7.5 8 5.5 8-5.5"/>')
_SIGNIN_MARK = (
    '<span class="signin-mark" aria-hidden="true">'
    '<img src="/agentack-icon-192.png" alt="" width="44" height="44"></span>\n'
)
SIGNIN_LEAD = "Try it as a guest in one click, or sign in to keep your sites."


def signin_card(
    title_id: str,
    guest_url: str,
    trial_minutes: int,
    trial_max_sites: int,
    keep_enabled: bool,
    *,
    email: str,
    key: str,
    lead: str = SIGNIN_LEAD,
    extra: str = "",
    legal: Legal = NO_LEGAL,
    build: bool = False,
) -> str:
    """The people's sign-in card, one component on /login and /build (ui.css .signin-stage):
    the AgenTack tile, "Welcome to AgenTack" and one line, "Try as a guest" as the one strong
    button (with its terms and time line), a dotted "or", then the other ways in as equal
    buttons: "Continue with email" and the developers' API key disclosure. email and key
    are their markup (the live forms on /login, links back through /login on /build)."""
    guest = _guest_start(guest_url, trial_minutes, trial_max_sites, keep_enabled, legal, build) if guest_url else ""
    return (
        '<div class="signin-stage">\n'
        '<div class="card signin-card">\n'
        + _SIGNIN_MARK
        + f'<h2 id="{title_id}">Welcome to AgenTack</h2>\n'
        f'<p class="signin-lead">{lead}</p>\n'
        + guest
        + ('<p class="signin-or"><span>or</span></p>\n' if guest else "")
        + '<div class="signin-options">\n'
        + email
        + key
        + "</div>\n"
        + extra
        + "</div>\n"
        "</div>\n"
    )


def _build_signin(facts: "ProductFacts", guest_url: str, email_login: bool, keep_enabled: bool, hidden: str) -> str:
    """/build's sign-in: the same card as /login. Guest goes through the sites' /guest page
    and email or an API key through /login, each with ?next=build so the sign-in comes back
    here, where the request typed on the home page still waits in this tab (build.js)."""
    trial = facts.trial
    minutes = trial.ttl_minutes if trial else 60
    max_sites = trial.limits.max_sites if trial else 3
    back = f"{LOGIN_PATH}?next=build"
    email = (
        f'<a class="button secondary email-button" href="{back}#email">{ICON_MAIL}Continue with email</a>\n'
        if email_login
        else _EMAIL_SOON
    )
    key = (
        f'<details class="key-signin" {DEVELOPERS}>\n'
        "<summary>For developers: API key</summary>\n"
        "<p>Paste your key on the sign-in page; you come straight back here.</p>\n"
        f'<a class="button secondary" href="{back}#key-signin">{ICON_KEY}Sign in with an API key</a>\n'
        "</details>\n"
    )
    if not guest_url and not email_login:
        email = f'<a class="button guest-button" href="{back}">Sign in</a>\n'
    return (
        f'<div id="build-signin" class="signin-host"{hidden}>\n'
        + signin_card(
            "build-signin-title",
            f"{guest_url}?next=build" if guest_url else "",
            minutes,
            max_sites,
            keep_enabled,
            email=email,
            key=key,
            lead="Try the builder as a guest, or sign in to keep what you build.",
            # Shown by build.js when the home page handed over a request that waits for sign-in.
            extra='<p id="build-signin-note" class="hint" hidden>Your request is kept in this tab: sign in, '
            "and you come back here and it starts.</p>\n",
            legal=facts.legal,
            build=True,
        )
        + "</div>\n"
    )


def _human_signin(
    guest_url: str,
    trial_minutes: int,
    trial_max_sites: int,
    keep_enabled: bool,
    email_login: bool = False,
    contact_email: str = "",
    legal: Legal = NO_LEGAL,
) -> str:
    """The sign-in for people (/login): "Try as a guest" first (with free keys on), then
    "Continue with email" (live with email_login, else shown as coming soon), and the API
    key form folded away. Without free keys the key form is open. data-session-login tells
    dashboard.js to look for an email sign-in session on load."""
    key_form = (
        (f'<details id="key-signin" class="key-signin" {DEVELOPERS}>\n' if guest_url
         else f'<details id="key-signin" class="key-signin" {DEVELOPERS} open>\n')
        + "<summary>For developers: API key</summary>\n"
        '<form id="signin-form" data-clarity-mask="True" novalidate>\n'
        "<p>Paste your API key. It starts with <code>ap_</code>.</p>\n"
        + _KEY_FORM_FIELDS
        + "</form>\n"
        "</details>\n"
    )
    return (
        f'<section id="signin" aria-labelledby="signin-title" data-login-path="{LOGIN_PATH}" '
        f'data-dashboard-path="{DASHBOARD_PATH}" data-words="people"'
        + (' data-session-login="on"' if email_login else "")
        # Whom the plan line's "Need more sites? Contact us" names (dashboard.js).
        + (f' data-contact="{escape(contact_email, quote=True)}"' if contact_email else "")
        + ">\n"
        + signin_card(
            "signin-title",
            guest_url,
            trial_minutes,
            trial_max_sites,
            keep_enabled,
            email=_email_signin(legal) if email_login else _EMAIL_SOON,
            # API-key sign-in is for developers (and agents' trial keys): marked and labelled so.
            key=key_form,
            extra=_KEEP_HELP if guest_url and keep_enabled else "",
            legal=legal,
        )
        + "</section>\n"
    )



def signed_in_start(page: bytes) -> bytes:
    """The people's dashboard as it should first look to a browser that sends an email
    sign-in session cookie: the sites section with "Loading your sites…" instead of the
    sign-in card (and the Dashboard heading and title), so a reload doesn't flash the sign-in. Whether the session is still alive
    is for dashboard.js to find out: on a 401 it shows the sign-in as usual."""
    swaps = (
        (b'<section id="signin" aria-labelledby="signin-title"', b'<section id="signin" hidden aria-labelledby="signin-title"'),
        (b'<section id="sites" data-clarity-mask="True" aria-labelledby="sites-title" hidden>',
         b'<section id="sites" data-clarity-mask="True" aria-labelledby="sites-title">'),
        (_dash_hero(False, signed_in=False).encode(), _dash_hero(False, signed_in=True).encode()),
        ("<title>Sign in · AgenTack</title>".encode(), "<title>Dashboard · AgenTack</title>".encode()),
        (b'<p id="status" data-clarity-mask="True" class="status" role="status" aria-live="polite"></p>',
         '<p id="status" data-clarity-mask="True" class="status" role="status" aria-live="polite">Loading your sites…</p>'.encode()),
    )
    for old, new in swaps:
        if page.count(old) != 1:
            raise ValueError(f"dashboard page changed shape: {old!r}")
        page = page.replace(old, new)
    return page

def _dash_hero(agents: bool, signed_in: bool) -> str:
    """The page's one <h1>, which follows the state (dashboard.js keeps it in step). Signed
    out the sign-in card is the page and carries the visible title, so the <h1> says "Sign
    in to AgenTack" for screen readers only and its line is hidden; signed in it is the
    visible "Dashboard" with its line. One heading, never two titles on screen."""
    if agents:
        lead = "Publish, update, open and delete the sites your API key owns."
        return (
            f'<section id="dash-hero" class="hero hero-compact"{"" if signed_in else " data-signed-out"}>\n'
            '<div class="hero-copy">\n'
            f'<p class="eyebrow" data-signed-in-only{"" if signed_in else " hidden"}>Your sites</p>\n'
            + ('<h1 id="dash-title">Dashboard</h1>\n' if signed_in
               else '<h1 id="dash-title" class="visually-hidden">Sign in to AgenTack</h1>\n')
            + f'<p class="hero-lead" data-signed-in-only{"" if signed_in else " hidden"}>{lead}</p>\n'
            "</div>\n"
            "</section>\n"
        )
    lead = "Publish, update and share the sites you and your agents make."
    return (
        f'<section id="dash-hero" class="ag-app-hero"{"" if signed_in else " data-signed-out"}>\n'
        + ('<h1 id="dash-title">Dashboard</h1>\n' if signed_in
           else '<h1 id="dash-title" class="visually-hidden">Sign in to AgenTack</h1>\n')
        + f'<p class="ag-sub" data-signed-in-only{"" if signed_in else " hidden"}>{lead}</p>\n'
        "</section>\n"
    )


def dashboard_page(
    sites_base_url: str = "",
    keep_enabled: bool = True,
    analytics: Analytics = NO_ANALYTICS,
    *,
    agents: bool = False,
    guest_url: str = "",
    trial_minutes: int = 60,
    trial_max_sites: int = 3,
    header_html: str | None = None,
    email_login: bool = False,
    contact_email: str = "",
    legal: Legal = NO_LEGAL,
    sites_domain: str = "",
    build: bool = False,
) -> bytes:
    """The dashboard shell. All behaviour is in /dashboard.js; nothing inline. agents=True is
    the agent dashboard (/agents/login and /agents/dashboard): API key sign-in only. Otherwise
    the human one (/login and /dashboard), in the light AgenTack style with the product
    header (header_html): with a guest_url (free keys on) it leads with "Try as a guest" and
    folds the API key form away. build: a "Build with AI" card linking to /build (only
    with AGENTACK_BUILD_URL)."""
    signin = (
        _agents_signin(legal)
        if agents
        else _human_signin(guest_url, trial_minutes, trial_max_sites, keep_enabled, email_login, contact_email, legal)
    )
    hero = _dash_hero(agents, signed_in=False)
    body = (
        hero
        + '<noscript><p class="error">The dashboard needs JavaScript. You can still use the API '
        'directly; see the <a href="/">API home page</a>.</p></noscript>\n'
        + signin
        + '<p id="status" data-clarity-mask="True" class="status" role="status" aria-live="polite"></p>\n'
        '<p id="status-quiet" class="visually-hidden" role="status" aria-live="polite"></p>\n'
        '<p id="error" data-clarity-mask="True" class="error" role="alert"></p>\n'
        '<section id="sites" data-clarity-mask="True" aria-labelledby="sites-title" hidden>\n'
        '<div class="toolbar">\n'
        '<h2 id="sites-title" tabindex="-1">Your sites</h2>\n'
        '<button type="button" id="refresh" class="secondary">Refresh</button>\n'
        '<button type="button" id="sign-out" class="secondary">Sign out</button>\n'
        "</div>\n"
        # The key's kind, usage against its limits and how to lift them (from /v1/account).
        '<p id="plan" data-clarity-mask="True" class="status" hidden></p>\n'
        # A free trial key's live countdown, like the one on the sites home page.
        '<p id="expiry" class="trial-timer" role="timer" hidden></p>\n'
        # Shown only for a free trial key: "Keep my sites" opens the popup below, which emails
        # a link to confirm the address (POST /auth/keep).
        + (
            '<p id="keep-row" data-clarity-mask="True" class="status" hidden>'
            + ("Keep these sites after the free key expires. " if agents else "Keep these sites after your guest time ends. ")
            + '<button type="button" id="keep-sites">Keep my sites</button></p>\n'
            + _keep_dialog(legal)
            if keep_enabled
            else ""
        )
        + (
            '<div id="build-card" class="publish-card">\n'
            "<h3>Build with AI</h3>\n"
            '<p class="hint">Describe the site you want; the builder makes it and publishes it here, '
            "in about 5 to 10 minutes.</p>\n"
            f'<p><a class="button" href="{BUILD_PATH}">Build with AI</a></p>\n'
            "</div>\n"
            if build
            else ""
        )
        # data-address: every site's address with "<slug>" in it; the script shows the
        # address for the name being typed (README "Site names").
        + f'<div id="publish" class="publish-card" data-address="{escape(site_url(SLUG_PLACEHOLDER, sites_base_url, sites_domain))}">\n'
        f'<span class="tile-icon">{ICON_FOLDER}</span>\n'
        "<h3>Publish a folder</h3>\n"
        '<p class="hint">Pick a folder on your computer and it becomes a new site. It needs an '
        "<code>index.html</code> at its top level; hidden files and files with other extensions are "
        "skipped.</p>\n"
        '<label for="publish-folder">Choose a folder</label>\n'
        '<input id="publish-folder" type="file" webkitdirectory multiple>\n'
        '<div id="publish-summary"></div>\n'
        # Shown once /v1/account says this key may choose a name (never for a guest key).
        '<div id="publish-name-row" class="name-row" hidden>\n'
        '<label for="publish-name">Site name</label>\n'
        '<input id="publish-name" type="text" placeholder="us-developer-site" maxlength="30" '
        'autocomplete="off" autocapitalize="none" spellcheck="false" '
        'aria-describedby="publish-address publish-name-check">\n'
        '<p id="publish-address" data-clarity-mask="True" class="hint"></p>\n'
        '<p id="publish-name-check" data-clarity-mask="True" class="status" role="status" aria-live="polite"></p>\n'
        "</div>\n"
        '<button type="button" id="publish-button" disabled>Publish</button>\n'
        '<p id="publish-result" data-clarity-mask="True" class="status"></p>\n'
        "</div>\n"
        f'<p id="empty" class="empty" hidden>{_SEEDLING}<strong>No sites yet.</strong> '
        + (
            "<span>Publish a folder above, or send <code>POST /v1/sites</code>; the "
            '<a href="/">API home page</a> shows how.</span></p>\n'
            if agents
            else "<span>Publish a folder above, or ask your agent for a site; the "
            '<a href="/">home page</a> shows how.</span></p>\n'
        )
        + '<ul id="site-list" data-clarity-mask="True" class="site-list" aria-labelledby="sites-title"></ul>\n'
        "</section>"
    )
    if agents:
        return render_page(
            "Sign in", body, "link", noindex=True, scripts=("/dashboard.js",), analytics=analytics, ga_only=True,
            footer=site_footer(legal),
        ).encode("utf-8")
    return render_page(
        "Sign in", body, "link", noindex=True, scripts=("/dashboard.js",), analytics=analytics, ga_only=True,
        # ag-dash: the header's Dashboard and Start free would only lead back to this page.
        header_html=header_html, favicon_links=AGENTACK_FAVICON_LINKS, body_class="ag-home ag-app ag-dash",
        footer=site_footer(legal),
    ).encode("utf-8")


def build_page(
    facts: "ProductFacts",
    header_html: str,
    signed_in: bool = False,
    *,
    guest_url: str = "",
    email_login: bool = False,
    keep_enabled: bool = False,
) -> bytes:
    """/build: the chat on the left (its messages, the live progress feed, question cards,
    the summary, the text box and photos) and the preview on the right; stacked on phones,
    the preview below and collapsible. All behaviour is in /build.js (nothing inline); it
    reads the build service's address from data-build-url and the sites' frame source from
    data-sites-frame. Signed out, the sign-in card shows first. signed_in (the browser sent
    a session cookie) starts on the chat instead, so a reload doesn't flash the sign-in;
    build.js shows the card again if the session turns out to be dead. No analytics: people
    type their requests here."""
    legal = facts.legal
    chat_hidden, signin_hidden = ("", " hidden") if signed_in else (" hidden", "")
    sites_frame = sites_frame_source(facts.sites_base_url, facts.sites_domain)
    privacy = escape(legal.privacy_href)
    body = (
        '<noscript><p class="error">Build with AI needs JavaScript.</p></noscript>\n'
        f'<section id="build" class="build-app" data-build-url="{escape(facts.build_url, quote=True)}" '
        f'data-sites-frame="{escape(sites_frame, quote=True)}" '
        f'data-login-path="{LOGIN_PATH}" data-max-chars="{BUILD_MAX_CHARS}" '
        f'data-max-photos="{BUILD_MAX_PHOTOS}" data-max-photo-bytes="{BUILD_MAX_PHOTO_BYTES}" aria-labelledby="build-title">\n'
        # The top bar: the title, the account's limits as a small pill, New chat.
        '<div class="build-top">\n'
        '<h1 id="build-title" class="build-title">Build with AI</h1>\n'
        '<p id="build-limits" data-clarity-mask="True" class="build-pill" hidden></p>\n'
        '<button type="button" id="build-new" class="build-ghost" hidden>New chat</button>\n'
        "</div>\n"
        + _build_signin(facts, guest_url, email_login, keep_enabled, signin_hidden)
        + 
        f'<div id="build-chat" class="build-studio"{chat_hidden}>\n'
        # The left column: the chat and, docked at its foot, the prompt box.
        '<div class="build-main">\n'
        # Phones: one column at a time, chat or preview (build.js shows it once there is a preview).
        '<div class="build-views" role="group" aria-label="Show" hidden id="build-views">\n'
        '<button type="button" id="build-view-chat" aria-pressed="true">Chat</button>\n'
        '<button type="button" id="build-view-preview" aria-pressed="false">Preview</button>\n'
        "</div>\n"
        '<div id="build-scroll" class="build-scroll">\n'
        '<div class="build-welcome">\n'
        '<p class="build-welcome-title">What should your site be?</p>\n'
        "<p>Describe it in a sentence or two, add photos if you like, and watch it take shape.</p>\n"
        "</div>\n"
        # The chat: messages, one short line per progress event, question cards and the summary.
        '<ol id="build-log" data-clarity-mask="True" class="build-log" aria-label="Chat" aria-live="polite"></ol>\n'
        # The live site's card: its QR code, address, Download and Copy link (build.js).
        '<section id="build-site" class="build-site-card" aria-label="Your site is live" hidden></section>\n'
        '<p id="build-status" class="build-status" role="status" aria-live="polite">'
        + ("Loading…" if signed_in else "")
        + "</p>\n"
        '<p id="build-error" class="error" role="alert"></p>\n'
        # The account's earlier builds (GET /v1/chats on the build service), filled by build.js.
        '<section id="build-history" class="build-history" aria-labelledby="build-history-title" hidden>\n'
        '<h2 id="build-history-title">Your builds</h2>\n'
        '<ul id="build-chats" data-clarity-mask="True" class="build-chats"></ul>\n'
        '<button type="button" id="build-more" class="build-ghost" hidden>Show more</button>\n'
        "</section>\n"
        "</div>\n"
        '<div class="build-dock">\n'
        + composer("build", "What should your site be?")
        + '<p class="composer-note">A build takes 5 to 10 minutes; you can leave and come back. Ask for changes in '
        "the same chat. Photos lose their metadata and become part of your public site. Never type personal or "
        f'secret information (<a href="{privacy}#builder">Privacy Policy</a>).</p>\n'
        "</div>\n"
        "</div>\n"
        # The preview: a draft from the build service, or the live site once published.
        '<section id="build-preview" class="build-preview" aria-label="Preview" hidden>\n'
        '<div class="build-preview-bar">\n'
        '<span class="build-dots" aria-hidden="true"><i></i><i></i><i></i></span>\n'
        # The address: the live site's host and version, or "Draft" and the round; never a
        # draft's link (it holds a preview token).
        '<p id="build-address" class="build-address"></p>\n'
        '<label for="build-page" class="visually-hidden">Page</label>\n'
        '<select id="build-page" class="build-page" disabled></select>\n'
        '<div class="build-widths" role="group" aria-label="Preview width">\n'
        '<button type="button" id="build-width-desktop" aria-pressed="true" title="Desktop width">'
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="2" y="4" width="20" height="13" rx="2"/>'
        '<path d="M8 21h8M12 17v4"/></svg><span class="visually-hidden">Desktop</span></button>\n'
        '<button type="button" id="build-width-phone" aria-pressed="false" title="Phone width">'
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="6" y="2" width="12" height="20" rx="2"/>'
        '<path d="M11 18h2"/></svg><span class="visually-hidden">Phone</span></button>\n'
        "</div>\n"
        '<button type="button" id="build-reload" class="build-icon-btn" title="Reload the preview">'
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/>'
        '<path d="M21 3v5h-5"/></svg><span class="visually-hidden">Reload</span></button>\n'
        '<button type="button" id="build-qr" class="build-icon-btn" title="QR code" aria-expanded="false" '
        f'aria-controls="build-qr-pop" hidden>{_ICON_QR}<span class="visually-hidden">QR code</span></button>\n'
        '<a id="build-open" class="build-open" target="_blank" rel="noopener noreferrer" hidden>Open site</a>\n'
        "</div>\n"
        '<div id="build-qr-pop" class="build-qr-pop" role="dialog" aria-label="QR code for your site" hidden></div>\n'
        '<div id="build-frame-box" class="build-frame-box">\n'
        f'<iframe id="build-frame" title="Preview of your site" sandbox="{BUILD_FRAME_SANDBOX}" '
        'referrerpolicy="no-referrer" hidden></iframe>\n'
        # What the preview shows, in words: read out always, seen only when there is no frame.
        '<p id="build-preview-note" class="build-preview-note" aria-live="polite"></p>\n'
        "</div>\n"
        "</section>\n"
        "</div>\n"
        "</section>"
    )
    return render_page(
        "Build with AI", body, "link", noindex=True, scripts=(QR_SCRIPT, BUILD_SCRIPT), header_html=header_html,
        favicon_links=AGENTACK_FAVICON_LINKS, body_class="ag-home ag-app ag-build", footer=site_footer(legal, build=True),
    ).encode("utf-8")


# --- Search and AI visibility: titles, the product home page, the FAQ and JSON-LD ---------

# The date the docs last changed in substance; shown on /docs, in llms-full.txt and as the
# docs' sitemap lastmod. Bump it when the API reference or the FAQ changes.
DOCS_UPDATED = "2026-12-04"
DOCS_PATH = "/agents/docs"
# The agent dashboard (dark, API key sign-in). The human dashboard stays at /dashboard.
AGENTS_LOGIN_PATH = "/agents/login"
AGENTS_DASHBOARD_PATH = "/agents/dashboard"

# The one answer to "What is AgenTack?", word for word on the home page, /about, llms.txt,
# the JSON-LD and the README: the first sentence for people, the second for developers.
# Without a build URL there is no chat of ours to describe a site in (people_definition).
DEFINITION = (
    "AgenTack makes and hosts websites with AI: describe your site in our chat, or ask your "
    "own AI agent, and get a live link."
)
DEFINITION_NO_BUILD = "AgenTack hosts websites made with AI: ask your AI agent for a site and get a live link."
DEFINITION_DEVELOPERS = (
    "Developers and agents publish a static site with one HTTP request or the create_website MCP tool."
)


def people_definition(facts: "ProductFacts") -> str:
    """The first sentence: our chat is named only when there is a build URL."""
    return DEFINITION if facts.build_url else DEFINITION_NO_BUILD


def definition(facts: "ProductFacts") -> str:
    """The two-sentence definition; the MCP tool is named only when there is an MCP URL."""
    developers = (
        DEFINITION_DEVELOPERS
        if facts.mcp_url
        else "Developers and agents publish a static site with one HTTP request."
    )
    return f"{people_definition(facts)} {developers}"


# Titles about 50-60 characters, descriptions about 140-160 (tests/test_seo_geo.py). Each
# indexable page targets one search cluster (deploy/local/seo-plan.md), so no two compete.
HOME_TITLE = "AgenTack: Get a Website Made and Put Online With AI"
# One per setting: "our chat" only with a build URL, the guest only with free keys.
HOME_DESCRIPTION = (
    "Get a website made with AI and put online with a live link: describe it in our chat or ask "
    "your own AI agent. Free to try as a guest, no sign-up needed."
)
HOME_DESCRIPTION_NO_GUEST = (
    "Get a website made with AI and put online with a live link: describe it in our chat or ask "
    "your own AI agent. Start free, with paid plans for more."
)
HOME_DESCRIPTION_NO_BUILD = (
    "Get a website made by your AI agent and put online with a live link: ask Claude or another "
    "agent for a site. Free to try as a guest, no sign-up needed."
)
HOME_DESCRIPTION_NO_BUILD_NO_GUEST = (
    "Get a website made by your AI agent and put online with a live link: ask Claude or another "
    "agent for a site. Start free, with paid plans for more."
)


def home_description(facts: "ProductFacts") -> str:
    if facts.build_url:
        return HOME_DESCRIPTION if facts.trial is not None else HOME_DESCRIPTION_NO_GUEST
    return HOME_DESCRIPTION_NO_BUILD if facts.trial is not None else HOME_DESCRIPTION_NO_BUILD_NO_GUEST


DOCS_TITLE = "AgenTack API: Publish a Static Site in One Request"
DOCS_DESCRIPTION = (
    "AgenTack API and MCP reference for developers and agents: publish a static site with one "
    "JSON request or the create_website tool. Auth, limits, curl."
)
# /connect owns "add AgenTack to your AI app" (the connector steps, one card per app); the
# sites domain's /from-claude owns "put what Claude already made online". Each links to the other.
CONNECT_TITLE = "Connect Your AI App to AgenTack: Claude, ChatGPT and More"
CONNECT_DESCRIPTION = (
    "Add AgenTack to Claude, ChatGPT, Gemini CLI, Cursor or VS Code by its MCP address and sign "
    "in with your email. Then ask for a website and get a live link."
)
CONNECT_H1 = "Connect your AI app to AgenTack"
# The app cards on /connect, in page order: (anchor, name). llms.txt and the FAQ list the same.
CONNECT_APPS = (
    ("claude", "Claude"),
    ("chatgpt", "ChatGPT"),
    ("gemini", "Gemini CLI"),
    ("cursor", "Cursor"),
    ("vscode", "VS Code (GitHub Copilot)"),
)
SITES_HOME_TITLE = "Try AgenTack Free: Publish a Site From Your AI Agent"
SITES_HOME_DESCRIPTION = (
    "AgenTack hosts websites made with AI. For developers: get a free trial key with no sign-up "
    "and publish a static site from your agent with one curl command."
)


def _long_date(iso: str) -> str:
    """"2026-11-28" → "28 November 2026"."""
    year, month, day = (int(part) for part in iso.split("-"))
    months = ("January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December")
    return f"{day} {months[month - 1]} {year}"


@dataclass(frozen=True)
class ProductFacts:
    """What the home page, the FAQ and llms.txt say, taken from the same constants and
    settings the servers enforce, so the copy can't drift from the code."""

    api_base_url: str
    sites_base_url: str
    max_body_bytes: int
    max_file_bytes: int
    max_files: int
    max_sites_per_key: int
    extensions: tuple[str, ...]
    trial: TrialInfo | None = None
    index_user_sites: bool = False
    mcp_url: str = ""
    github_url: str = ""
    # Who runs AgenTack (the About, Privacy and Terms pages, the footer).
    legal: Legal = NO_LEGAL
    # "Meet the founder" on /about and the Organization's founder (AGENTACK_FOUNDER_*).
    founder: Founder | None = None
    # AGENTACK_SITES_DOMAIN: where sites live (app/siteurl.py). Empty: <sites>/s/<slug>/.
    sites_domain: str = ""
    # AGENTACK_BUILD_URL and AGENTACK_BUILD_PROVIDERS (README "Build with AI"). Empty
    # build_url: no /build page, no link to it, nothing about it on /privacy.
    build_url: str = ""
    build_providers: str = ""

    @property
    def api(self) -> str:
        return self.api_base_url.rstrip("/")

    @property
    def sites(self) -> str:
        return self.sites_base_url.rstrip("/")

    @property
    def apex(self) -> str:
        """The bare sites domain's own pages (siteurl.sites_apex_url), or "" if it has none."""
        return sites_apex_url(self.sites_base_url, self.api_base_url, self.sites_domain)

    def site_url(self, slug: str) -> str:
        return site_url(slug, self.sites_base_url, self.sites_domain)

    @property
    def site_address(self) -> str:
        """Every site's address, with "<slug>" in it (plain text: escape it for HTML)."""
        return self.site_url(SLUG_PLACEHOLDER)


def plans_words() -> str:
    """The paid plans in one sentence, from PLANS (the /pricing cards): the FAQ, llms.txt."""
    paid = [p for p in PLANS if p[2]]
    monthly = " and ".join(f"{name} {_dollars(month)} a month" for _, name, month, _ in paid)
    yearly = " and ".join(_dollars(year / 12) for *_, year in paid)
    return f"Pro and Scale cost more: {monthly} ({yearly} a month paid yearly)."


def faq_items(facts: ProductFacts) -> list[tuple[str, str]]:
    """(question, plain-text answer) pairs. The same text is shown on the home page and
    written into its FAQPage JSON-LD, as Google requires."""
    trial = facts.trial
    if trial is not None:
        lasting = duration_words(trial.ttl_minutes)[0]
        sites = _plural(trial.limits.max_sites, "site")
        cost = (
            f"Trying it is free with no sign-up: guest sites stay online for {lasting}, up to {sites}."
            + (" Add your email to keep them, still free." if trial.keep_enabled else "")
            + f" Free accounts hold up to {sites}, free forever. "
            + plans_words()
            + " There is no online checkout yet: choose a plan on the pricing page and we switch your account."
        )
    else:
        cost = (
            "The Free plan is free forever: sign up with your email. "
            + plans_words()
            + " There is no online checkout yet: choose a plan on the pricing page and we switch your account."
        )
    # People read these on the home page (and search engines in its FAQ JSON-LD), so they
    # say account, guest and upload, never key, PUT, Bearer or endpoint; the API reference
    # (For developers) has the technical version.
    limits = (
        f"Pro accounts hold up to {facts.max_sites_per_key} sites of up to {facts.max_files} files each, "
        f"and Scale accounts up to {SCALE_SITES} sites of up to {SCALE_FILES} files. "
        f"One upload can be {_mib(facts.max_body_bytes)}, and one file {_mib(facts.max_file_bytes)}."
    )
    if trial is not None:
        t = trial.limits
        limits += (
            f" Guests and free accounts get {_plural(t.max_sites, 'site')}, {_plural(t.max_files, 'file')} and "
            f"{trial_rules.size_words(t.max_site_bytes)} per site ({trial_rules.size_words(t.max_file_bytes)} per file)."
        )
    lifetime = "Sites in an account stay online until you delete them; publishing an update replaces the whole site."
    if trial is not None:
        lifetime += (
            f" Guest sites are removed {duration_words(trial.ttl_minutes)[0]} after you start as a guest"
            + (" unless you keep them" if trial.keep_enabled else "")
            + ", and their address then stops working."
        )
    security = (
        "AgenTack keeps no passwords, and sign-in links are stored only as hashes. Every site runs in its "
        "own sandbox, so a page you publish can't read AgenTack or anyone else's site."
    )
    if trial is not None:
        not_allowed = ", ".join(trial_rules.NOT_ALLOWED[:-1]) + " and " + trial_rules.NOT_ALLOWED[-1]
        security += f" Guest sites and free accounts also block {not_allowed}."
    if facts.index_user_sites:
        search = (
            "Sites in full accounts can show up in search engines. Guest sites and free accounts' sites never "
            "do: they are always marked noindex."
        )
    else:
        search = (
            "No. Every site is marked noindex for search engines, so they don't list people's sites under "
            "AgenTack. The HTML you upload is never changed for this."
        )
    claude = (
        [
            (
                "How do I publish a website from Claude?",
                "Add AgenTack to Claude once as a custom connector; the steps are on the Connect page. Sign in "
                "with your email, then ask Claude for a site and to publish it with AgenTack. Claude replies "
                "with the live link.",
            )
        ]
        if facts.mcp_url
        else []
    )
    build = (
        [
            (
                "Can AgenTack make the website for me?",
                "Yes, with Build with AI: no agent of your own needed. Describe your site in the chat on the "
                "Build with AI page; it asks a few questions, then writes and publishes the site and gives you "
                "the live link. A build takes about 5 to 10 minutes, and you can ask for changes after.",
            )
        ]
        if facts.build_url
        else []
    )
    return [
        ("What is AgenTack?", definition(facts)),
        *build,
        *claude,
        ("How much does AgenTack cost?", cost),
        (
            "Do I need to know HTML?",
            "No. Your agent writes the page and AgenTack publishes it. If you already have the files, you can "
            "upload the folder in the dashboard instead; it needs an index.html at its top level.",
        ),
        (
            "Can I change my site later?",
            "Yes. In the dashboard you can replace a site's files and it keeps its address. Asking your agent "
            "again publishes a new site with a new link, and you can delete the old one in the dashboard.",
        ),
        ("What are the upload limits?", limits),
        (
            "Which AI agents can publish websites with AgenTack?",
            (
                "Claude, ChatGPT on the web, Gemini CLI, Cursor, VS Code with GitHub Copilot and other apps that can "
                f"add a remote MCP server, through the AgenTack MCP server at {facts.mcp_url} (the Connect page has "
                "the steps for each); "
                if facts.mcp_url
                else "Apps that can add an MCP server or connector; "
            )
            + "coding agents such as Claude Code and Cursor; and any app or script that can send a web request. "
            + chatgpt_words(bool(facts.build_url)),
        ),
        (
            "Can I use a custom domain?",
            "Yes, with the Scale plan. On every plan, each site also gets its own address on "
            f"{facts.sites}, with a name chosen when you publish.",
        ),
        ("Is it secure?", security),
        ("How long do published sites stay online?", lifetime),
        (
            "What files can I publish?",
            "Web pages and their files only, with these extensions: " + ", ".join(facts.extensions) + ". "
            "Nothing runs on the server; HTML, CSS, images and (in full accounts) JavaScript run in the "
            "visitor's browser.",
        ),
        ("Do published sites show up in search engines?", search),
    ]


def _org(api: str) -> dict:
    return {"@type": "Organization", "@id": f"{api}/#organization", "name": "AgenTack", "url": f"{api}/"}


def founder_json_ld(api: str, founder: Founder) -> dict:
    """The founder as a schema.org Person, from the settings only: no invented claims."""
    person: dict = {"@type": "Person", "@id": f"{api}{ABOUT_PATH}#founder", "name": founder.name}
    if founder.role:
        person["jobTitle"] = founder.role
    if founder.photo is not None:
        person["image"] = f"{api}{founder.photo.url}"
    if founder.links:
        person["sameAs"] = list(founder.links)
    person["url"] = f"{api}{ABOUT_PATH}#founder"
    return person


def _org_full(facts: ProductFacts) -> dict:
    """The Organization with its logo and the one definition, its GitHub repository
    (sameAs) when set, and its founder when the settings name one."""
    api = facts.api
    org = {**_org(api), "logo": f"{api}/apple-touch-icon.png", "description": people_definition(facts)}
    if facts.github_url:
        org["sameAs"] = [facts.github_url]
    if facts.founder is not None:
        org["founder"] = founder_json_ld(api, facts.founder)
    return org


def about_json_ld(facts: ProductFacts) -> dict:
    """/about: the AboutPage about the Organization (with its founder when set)."""
    api = facts.api
    org = _org_full(facts)
    return {
        "@context": "https://schema.org",
        "@graph": [
            org,
            {"@type": "AboutPage", "@id": f"{api}{ABOUT_PATH}#webpage", "url": f"{api}{ABOUT_PATH}",
             "name": ABOUT_TITLE, "about": {"@id": org["@id"]}, "isPartOf": {"@id": f"{api}/#website"}},
        ],
    }


def home_json_ld(facts: ProductFacts) -> tuple[dict, ...]:
    """WebSite + Organization, SoftwareApplication (with the Free, Pro and Scale
    offers from PLANS) and FAQPage for the visible FAQ."""
    api = facts.api
    org = _org_full(facts)
    app_ld: dict = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": "AgenTack",
        "applicationCategory": "WebApplication",
        "operatingSystem": "Any",
        "url": f"{api}/",
        "description": definition(facts),
        "image": image_ld(page_image(api, "/")[0]),
        "publisher": {"@id": org["@id"]},
    }
    # The plans, the same offers as /pricing's Product. Free is free with or without guests.
    app_ld["isAccessibleForFree"] = True
    app_ld["offers"] = [plan_offer(api, name, m, y) for _key, name, m, y in PLANS]
    return (
        {
            "@context": "https://schema.org",
            "@graph": [
                {"@type": "WebSite", "@id": f"{api}/#website", "name": "AgenTack", "url": f"{api}/",
                 "publisher": {"@id": org["@id"]}},
                org,
                {"@type": "AboutPage", "@id": f"{api}{ABOUT_PATH}#webpage", "url": f"{api}{ABOUT_PATH}",
                 "name": ABOUT_TITLE, "about": {"@id": org["@id"]}, "isPartOf": {"@id": f"{api}/#website"}},
            ],
        },
        app_ld,
        {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in faq_items(facts)
            ],
        },
    )


def docs_json_ld(api: str) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "TechArticle",
        "headline": DOCS_TITLE,
        "description": DOCS_DESCRIPTION,
        "url": f"{api}{DOCS_PATH}",
        "image": f"{api}{OG_IMAGE_PATH}",
        "dateModified": DOCS_UPDATED,
        "proficiencyLevel": "Beginner",
        "author": _org(api),
        "publisher": _org(api),
    }


# A link under one FAQ answer (the answer's text stays the JSON-LD's, word for word).
_FAQ_MORE = {
    "Can AgenTack make the website for me?": (AI_BUILDER_PATH, "How the AI website builder works"),
    "How much does AgenTack cost?": (PRICING_PATH, "See the plans and pricing"),
}


def _faq_html(facts: ProductFacts) -> str:
    def more(q: str) -> str:
        if q not in _FAQ_MORE:
            return ""
        href, text = _FAQ_MORE[q]
        return f'<p><a href="{href}">{escape(text)}</a></p>\n'

    items = "\n".join(
        f'<div class="faq-item">\n<h3>{escape(q)}</h3>\n<p>{escape(a)}</p>\n{more(q)}</div>' for q, a in faq_items(facts)
    )
    return (
        '<section id="faq" class="section faq" aria-labelledby="faq-title">\n'
        '<h2 id="faq-title">Frequently asked questions</h2>\n'
        f"{items}\n"
        "</section>\n"
    )


AGENTACK_FAVICON_LINKS = (
    '<link rel="icon" href="/agentack-favicon.svg" type="image/svg+xml">',
    '<link rel="icon" href="/agentack-icon-192.png" sizes="192x192" type="image/png">',
    '<link rel="apple-touch-icon" href="/agentack-apple-touch-icon.png">',
)


_ICON_MENU = _icon('<path d="M4 7h16M4 12h16M4 17h16"/>')


def header_html(home: str, links: str, dashboard: str, login: str, keep: str = "") -> str:
    """The AgenTack header (people's pages on both hosts). links is the nav's <a> lines.
    Wide screens: logo, the links and the sign-in buttons in one row. Under 48rem (ui.css)
    the row would not fit, so the logo stays on the left with the navy pill and a Menu
    disclosure on the right; the menu holds the links and the outline pill's link. A
    <details>, so it opens with no script. Only one of the two navs shows at a time
    (display: none), so a screen reader never meets the links twice.

    The sign-in buttons for every state are all here; the HTML is the same for everyone (it
    is cached) and signed out by default: Sign in and Start free (ag-out). header.js marks
    <html data-ag-signed> when this browser is signed in, and ui.css then shows Dashboard
    (ag-in) instead, plus Keep my sites (ag-guest, only with keep) for a guest. keep is the
    dashboard's Keep flow; empty on the sites host, which never knows the state."""
    dash = f'href="{dashboard}" data-track="open_dashboard_click">Dashboard</a>\n'
    sign_in = f'href="{login}">Sign in</a>\n'
    keep_in = f'href="{keep}">Keep my sites</a>\n' if keep else ""
    nav = f'<nav class="ag-nav" aria-label="Main">\n{links}</nav>\n' if links else ""
    return (
        '<header class="ag-header">\n'
        f'<a class="ag-logo" href="{home}"><img src="/agentack-logo.png" alt="AgenTack" width="126" height="36"></a>\n'
        + nav
        + '<div class="ag-cta">\n'
        f'<a class="ag-pill ag-pill-outline ag-auth ag-out" {sign_in}'
        f'<a class="ag-pill ag-pill-navy ag-auth ag-out" href="{login}">Start free</a>\n'
        + (f'<a class="ag-pill ag-pill-outline ag-auth ag-guest" {keep_in}' if keep else "")
        + f'<a class="ag-pill ag-pill-navy ag-auth ag-in" {dash}'
        "</div>\n"
        '<details class="ag-menu">\n'
        f'<summary class="ag-menu-button">{_ICON_MENU}<span class="ag-menu-label">Menu</span></summary>\n'
        '<nav class="ag-menu-panel" aria-label="Menu">\n'
        f'{links}<a class="ag-auth ag-out" {sign_in}'
        + (f'<a class="ag-auth ag-guest" {keep_in}' if keep else "")
        + "</nav>\n"
        "</details>\n"
        "</header>\n"
    )


def ag_header(facts: ProductFacts) -> str:
    """The header on the people's pages. Only people's pages here: Connect (when there is an
    MCP URL, so /connect exists), Build with AI (when there is a build URL, so /build
    exists), Dashboard and Start free; the agent pages are reached
    from the sections marked "For developers"."""
    links = f'<a href="{CONNECT_PATH}">Connect</a>\n' if facts.mcp_url else ""
    links += f'<a href="{BUILD_PATH}">Build with AI</a>\n' if facts.build_url else ""
    if facts.github_url:
        links += f'<a href="{escape(facts.github_url)}" rel="noopener">GitHub</a>\n'
    keep = KEEP_HELP_PATH if facts.trial is not None and facts.trial.keep_enabled else ""
    return header_html("/", links, DASHBOARD_PATH, LOGIN_PATH, keep)


CONNECT_PATH = "/connect"
# Marks the parts of a people's page written for developers: the only places a people's page
# may link to the agent pages (/agents/...). tests/test_people_links.py checks this.
DEVELOPERS = 'data-audience="developers"'
# Steps for MCP apps without their own section on /connect yet.
OTHER_CLIENTS = f"{CONNECT_PATH}#other-clients"
# The example site in the home page demo: the README's example slug, never a real site.
DEMO_SLUG = "k3vq7m2xw4tpa5re"
# The requests the home page demo plays, in this order, one per 7 s round, then again:
# the personal site comes back between the others, so it shows twice as often. Each one
# names AgenTack on purpose: with a plain "publish it", Claude uses its own Artifacts.
# Three short lines each, so they fit a 320 px phone; then the preview card's title and
# button. ui.css plays the order (demo-show-1/2/3); keep the two in step.
DEMO_ASKS = (
    (("Make a personal website", "from what you know about me", "and publish it with AgenTack."), "Hi, I'm Sam", "Get in touch"),
    (("Turn my CV into", "a portfolio site", "and publish it with AgenTack."), "Portfolio", "Download CV"),
    (("Make a page for", "my birthday party", "and publish it with AgenTack."), "Birthday party", "RSVP"),
)
DEMO_ORDER = (1, 2, 1, 3)


def _client_buttons(logos: dict[str, str]) -> str:
    """"Add to Claude" (with the app's logo when app/ui/brand/clients/ has it) and the link
    for every other MCP client."""
    logo = logos.get("claude")
    img = f'<img src="{escape(logo)}" alt="" width="20" height="20">' if logo else ""
    return (
        '<div class="clients">\n'
        f'<a class="client-btn" href="{CLAUDE_DIRECTORY_URL}"{NEW_TAB}>{img}Add to Claude{NEW_TAB_MARK}</a>\n'
        f'<a class="client-more" href="{OTHER_CLIENTS}">Other MCP clients <span aria-hidden="true">→</span></a>\n'
        "</div>\n"
    )


def _guest_fact(trial: TrialInfo) -> str:
    # The hour is the guest trial's, not AgenTack's: say what lasts an hour (the guest sites)
    # and that keeping them is free too, so it never reads as "free for only an hour".
    return (
        f"No sign-up needed: guest sites stay online for {duration_words(trial.ttl_minutes)[0]}, up to "
        f"{_plural(trial.limits.max_sites, 'site')}." + (" Add your email to keep them, still free." if trial.keep_enabled else "")
    )


def _start_popover(facts: ProductFacts, logos: dict[str, str]) -> str:
    """The popup behind "Try it in your browser" (the popover attribute: no script; Esc and a
    click outside close it). Only with free keys; the agent card only with an MCP URL."""
    trial = facts.trial
    if trial is None:
        return ""
    agent_card = (
        '<div class="start-card">\n'
        "<h4>I want my agent to build it</h4>\n"
        "<p>Connect AgenTack to Claude or another MCP client, then ask for a site.</p>\n"
        + _client_buttons(logos)
        + "</div>\n"
        if facts.mcp_url
        else ""
    )
    return (
        '<div id="start-choice" popover class="start-choice" aria-labelledby="start-choice-title">\n'
        '<div class="start-head">\n'
        '<h3 id="start-choice-title">How do you want to start?</h3>\n'
        '<button type="button" class="start-close" popovertarget="start-choice" popovertargetaction="hide" '
        'aria-label="Close"><span aria-hidden="true">×</span></button>\n'
        "</div>\n"
        "<p>Both are free to try. Pick the one that fits.</p>\n"
        '<div class="start-cards">\n'
        '<div class="start-card">\n'
        "<h4>I have my website files</h4>\n"
        f"<p>Pick a folder with an <code>index.html</code>. {escape(_guest_fact(trial))}</p>\n"
        f'<a class="button" href="{LOGIN_PATH}">Upload my files</a>\n'
        "</div>\n"
        + agent_card
        + "</div>\n"
        "</div>\n"
    )


def _demo(demo_url: str) -> str:
    """A chat that asks for a site and gets its live link: HTML and CSS only (ui.css plays
    it, 7 s a round, a different request each round in DEMO_ORDER). Hidden from screen
    readers; the caption says it in words. With reduced motion it is the first request's
    finished last frame, still."""
    shown = escape(demo_url.split("://", 1)[-1])

    def swap(parts: list[str], tag: str = "span") -> str:
        # All variants share one grid cell; ui.css shows one at a time (the first one alone
        # with reduced motion), so the box never jumps in size.
        return "".join(f'<{tag} class="demo-v demo-v{n}">{part}</{tag}>' for n, part in enumerate(parts, 1))

    asks = swap(["".join(f'<span class="demo-line">{escape(line)}</span>' for line in lines) for lines, _, _ in DEMO_ASKS])
    titles = swap([escape(title) for _, title, _ in DEMO_ASKS])
    buttons = swap([escape(button) for _, _, button in DEMO_ASKS])
    return (
        '<figure class="demo">\n'
        '<div class="demo-chat" aria-hidden="true">\n'
        f'<div class="demo-msg demo-you"><span class="demo-who">You</span><p class="demo-bubble demo-swap">{asks}</p></div>\n'
        '<div class="demo-msg demo-agent"><span class="demo-who">Your agent</span>\n'
        '<div class="demo-bubble">\n'
        '<p class="demo-reply">Publishing with AgenTack…</p>\n'
        '<p class="demo-tool"><img src="/agentack-favicon.svg" alt="" width="14" height="14">create_website</p>\n'
        f'<p class="demo-link"><span class="demo-ok">✓</span> <span class="demo-url">{shown}</span></p>\n'
        "</div>\n"
        "</div>\n"
        '<div class="demo-preview">\n'
        '<span class="demo-preview-bar"></span>\n'
        f'<p class="demo-preview-title demo-swap">{titles}</p>\n'
        '<span class="demo-preview-text"></span><span class="demo-preview-text demo-short"></span>\n'
        f'<span class="demo-preview-btn demo-swap">{buttons}</span>\n'
        "</div>\n"
        "</div>\n"
        "<figcaption>Examples: you ask for a personal website, a portfolio from your CV or a "
        "birthday party page, your agent publishes it with the <code>create_website</code> tool, "
        "and the reply is its live link.</figcaption>\n"
        "</figure>\n"
    )


def _ag_hero(facts: ProductFacts, logos: dict[str, str] | None = None, below: bool = False) -> str:
    """Using your own agent: the headline and the ways to start on the left (first on a
    phone, so the buttons show without scrolling), the chat demo on the right. "Add to
    Claude" needs an MCP URL; "Try it in your browser" and its popup need free keys, else
    it is "Start free". Without a build URL it is the first screen (the h1, over the soft
    CSS glow); with one, below=True makes it the section under the prompt box, "Or use your
    own agent", with an h2."""
    logos = CLIENT_LOGOS if logos is None else logos
    trial, mcp = facts.trial, bool(facts.mcp_url)
    # The first button is the dark one: Add to Claude when there is an MCP URL.
    second = "ag-pill-outline" if mcp else "ag-pill-navy"
    buttons = ""
    if mcp:
        logo = logos.get("claude")
        img = f'<img src="{escape(logo)}" alt="" width="20" height="20">' if logo else ""
        buttons += f'<a class="ag-pill ag-pill-navy hero-btn" href="{CLAUDE_DIRECTORY_URL}"{NEW_TAB}>{img}Add to Claude{NEW_TAB_MARK}</a>\n'
    if trial is not None:
        buttons += (
            f'<button type="button" class="ag-pill {second} hero-btn" popovertarget="start-choice">'
            "Try it in your browser</button>\n"
        )
    else:
        # ag-out: hidden once header.js finds a sign-in, like the header's Start free.
        buttons += f'<a class="ag-pill {second} hero-btn ag-out" href="{LOGIN_PATH}">Start free</a>\n'
    fact = (
        f'<p class="demo-fact">{escape(_guest_fact(trial))}</p>\n'
        # Browsers without popover get a plain link instead of the popup.
        f'<p class="demo-fallback"><a href="{LOGIN_PATH}">Upload your files</a></p>\n'
        if trial is not None
        else ""
    )
    more = (
        f'<p class="hero-more"><a class="client-more" href="{OTHER_CLIENTS}">Other MCP clients '
        '<span aria-hidden="true">→</span></a></p>\n'
        if mcp
        else ""
    )
    if below:
        opening = (
            '<section class="section agent-band" aria-labelledby="agent-title">\n'
            '<div class="hero-main">\n'
            '<p class="eyebrow">Or use your own agent</p>\n'
            f'<h2 id="agent-title">{AGENT_HEADLINE}</h2>\n'
        )
    else:
        opening = (
            '<section class="ag-hero" aria-labelledby="ag-title">\n'
            '<div class="ag-glow" aria-hidden="true"></div>\n'
            '<div class="hero-main">\n'
            '<p class="eyebrow">Works today with your agent</p>\n'
            f'<h1 id="ag-title">{AGENT_HEADLINE}</h1>\n'
        )
    return (
        opening
        + f'<p class="ag-sub">{escape(people_definition(facts))}</p>\n'
        f'<div class="hero-cta">\n{buttons}</div>\n'
        + HERO_PLANS
        + fact
        + more
        + _start_popover(facts, logos)
        + "</div>\n"
        + _demo(facts.site_url(DEMO_SLUG))
        + "</section>\n"
    )


AGENT_HEADLINE = "Ask your agent for a site. Get a live link back."
# Under the home page's buttons: the way to /pricing.
HERO_PLANS = f'<p class="hero-plans">Free to start · <a href="{PRICING_PATH}">see plans</a></p>\n'
BUILD_HEADLINE = "Build a website by describing it"


def _build_hero(facts: ProductFacts) -> str:
    """The first screen with a build URL: the headline over the soft CSS glow and the prompt
    box. /compose.js hands what is typed (and the photos) to /build, which starts the build;
    never through the address. Without JavaScript, a link to /build instead."""
    return (
        '<section class="ag-hero ag-hero-build" aria-labelledby="ag-title">\n'
        '<div class="ag-glow" aria-hidden="true"></div>\n'
        f'<h1 id="ag-title">{BUILD_HEADLINE}</h1>\n'
        "<p class=\"ag-sub\">Tell AgenTack what you need. Its builder writes the site, checks it and publishes it, "
        "and you get a live link.</p>\n"
        + composer(
            "home", "Describe the website to build", icon=_ICON_PLUS, rows=3,
            form_attrs=(
                f' data-max-chars="{BUILD_MAX_CHARS}" '
                f'data-max-photos="{BUILD_MAX_PHOTOS}" data-max-photo-bytes="{BUILD_MAX_PHOTO_BYTES}"'
            ),
        )
        + '<p class="composer-note">A build takes about 5 to 10 minutes. Never type personal or secret information '
        f'(<a href="{escape(facts.legal.privacy_href)}#builder">Privacy Policy</a>). '
        f'<a href="{AI_BUILDER_PATH}">How the AI website builder works</a>.</p>\n'
        + HERO_PLANS
        + f'<noscript><p class="composer-note"><a href="{BUILD_PATH}">Open Build with AI</a></p></noscript>\n'
        "</section>\n"
    )


# The screens that get the vertical demo video; ui.css uses the same width for its poster.
DEMO_NARROW = "(max-width: 40rem)"
# A transparent 1 x 1 GIF (img-src allows data:): the demo video's poster, so the <picture>
# under it shows.
CLEAR_POSTER = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"


def _demo_video() -> str:
    """Under the prompt box: the demo video, a walk through Build with AI (a bakery site asked
    for, built, put live and changed). It never plays by itself, so it never surprises anyone
    with sound: the browser's own controls start it, with music and a voice. preload="none"
    keeps the 10 MB off the page load. No script, so the page's CSP stays as it is (media-src
    'self').

    Phones (up to 40rem) get the vertical cut, where the builder's text is big enough to
    read; the wide source is the fallback. A video has only one poster attribute, so the
    poster is a <picture> under the video instead: each screen downloads only its own. The
    video's own poster is a clear pixel (CLEAR_POSTER), since without one browsers paint
    the video black until it plays, over the picture."""
    return (
        '<section class="ag-demo" aria-labelledby="ag-demo-title">\n'
        f'<p class="eyebrow">See it in {DEMO_SECONDS} seconds</p>\n'
        '<h2 id="ag-demo-title">From a sentence to a live site</h2>\n'
        '<div class="ag-demo-frame">\n'
        '<picture class="ag-demo-poster">'
        f'<source srcset="{DEMO_VERTICAL_POSTER_PATH}" media="{DEMO_NARROW}" width="720" height="1280">'
        f'<img src="{DEMO_POSTER_PATH}" srcset="{DEMO_POSTER_PATH} 1152w, {DEMO_POSTER_LARGE_PATH} 1920w" '
        'sizes="(max-width: 40rem) 100vw, min(64rem, 95vw)" '
        'alt="" width="1152" height="648" loading="lazy" decoding="async">'
        "</picture>\n"
        '<video class="ag-demo-video" controls preload="none" playsinline width="1920" height="1080" '
        f'poster="{CLEAR_POSTER}" aria-describedby="ag-demo-text">\n'
        f'<source src="{DEMO_VERTICAL_PATH}" type="video/mp4" media="{DEMO_NARROW}">\n'
        f'<source src="{DEMO_VIDEO_PATH}" type="video/mp4">\n'
        f'<a href="{DEMO_VIDEO_PATH}">Watch the demo video</a>\n'
        "</video>\n"
        "</div>\n"
        '<p id="ag-demo-text" class="ag-demo-text">Someone asks for a website for their bakery. The builder asks '
        "three questions, plans, writes and checks the site, and publishes it with its own address and a QR "
        "code. Then one more message turns it blue. With music.</p>\n"
        "</section>\n"
    )


def api_home(facts: ProductFacts, analytics: Analytics = NO_ANALYTICS) -> bytes:
    """The product home page on the API host: the one canonical home for search. No inline
    script or styles (the API pages' CSP). With a build URL the first screen is the prompt
    box (its only script, /compose.js) and using your own agent comes right under it;
    without one, using your own agent is the first screen."""
    api, address = escape(facts.api), escape(facts.site_address)
    docs = DOCS_PATH
    # For developers only: the people start in the hero, so no "Try it free" here.
    actions = (
        f'<a class="button" href="{docs}" data-track="read_api_click">Read the API docs</a>\n'
        f'<a class="button ghost" href="{AGENTS_DASHBOARD_PATH}" data-track="open_dashboard_click">Agent dashboard</a>'
    )
    exts = ", ".join(f"<code>{escape(e)}</code>" for e in facts.extensions)
    hero = _build_hero(facts) + _demo_video() + _ag_hero(facts, below=True) if facts.build_url else _ag_hero(facts)
    body = (
        hero
        + _steps(people=True)
        + _guides_section()
        # Everything from here to the hosting section is for developers, and the only part of
        # the people's home page that links to the agent pages (/agents/...).
        + f'<div class="dev-zone" {DEVELOPERS}>\n'
        '<section class="section ag-example" aria-labelledby="api-title">\n'
        '<div class="ag-example-copy">\n'
        '<p class="eyebrow">For developers</p>\n'
        '<h2 id="api-title">Let AI agents publish websites via API</h2>\n'
        '<p class="hero-lead">Developers and agents publish a static site with one HTTP request: send HTML, CSS and '
        "images as JSON and get a live URL back. A static site hosting API for AI agents, with no build step, no Git "
        "and no clicks.</p>\n"
        f'<p class="hero-actions">{actions}</p>\n'
        "</div>\n"
        + _terminal(api, address)
        + "\n</section>\n"
        '<section class="section" aria-labelledby="one-request-title">\n'
        '<h2 id="one-request-title">Publish a website via API in one request</h2>\n'
        "<p>Send <code>POST /v1/sites</code> with a list of files and your API key. The reply carries the "
        f"site's address, <code>{address}</code>, and it is live at once. Send "
        "<code>PUT</code> to replace the site and <code>DELETE</code> to remove it. "
        f'The <a href="{docs}">API reference</a> has every endpoint and limit.</p>\n'
        "</section>\n"
        '<section class="section" aria-labelledby="agents-title">\n'
        '<h2 id="agents-title">Deploy HTML from Claude, coding agents and scripts</h2>\n'
        "<p>Anything that can make an HTTPS request can publish: Claude Code, Cursor and other coding agents, "
        "chat apps with an HTTP tool, and plain scripts. Give the agent the curl command above and an API key, "
        "and it can deploy the page it just wrote.</p>\n"
        "</section>\n"
        '<section class="section" aria-labelledby="mcp-title">\n'
        '<h2 id="mcp-title">MCP website publishing</h2>\n'
        + (
            f"<p>Add the AgenTack MCP server to your MCP client by URL, <code>{escape(facts.mcp_url)}</code>, "
            f"with your API key as a Bearer header. The model gets {MCP_TOOL_COUNT} tools, from "
            "<code>create_website</code> to <code>delete_website</code>, and nothing to install. In Claude Code:</p>\n"
            f"<pre><code>{escape(mcp_add_command(facts.mcp_url))}</code></pre>\n"
            f'<p>Other MCP apps: see <a href="{OTHER_CLIENTS}">how to connect them</a>. The '
            f'<a href="{MCP_PAGE_PATH}">MCP server guide</a> has every tool and every client\'s setup. MCP clients '
            "can also publish through the HTTP or fetch tool they already have.</p>\n"
            if facts.mcp_url
            else "<p>MCP clients publish through the HTTP or fetch tool they already have: it is the same "
            "single request, so there is nothing extra to install.</p>\n"
        )
        + "</section>\n"
        '<section class="section" aria-labelledby="hosting-title">\n'
        '<h2 id="hosting-title">A static site hosting API for agents</h2>\n'
        f"<p>The API serves static files only ({exts}). Every site runs in a sandbox, API keys are stored as "
        f"hashes, and Pro accounts hold up to {facts.max_sites_per_key} sites of up to {facts.max_files} files each.</p>\n"
        "</section>\n"
        "</div>\n"
        + _faq_html(facts)
    )
    seo = Seo(
        HOME_TITLE,
        home_description(facts),
        f"{facts.api}/",
        page_image(facts.api, "/")[0],
        json_ld=home_json_ld(facts),
        image_alt=page_image(facts.api, "/")[1],
    )
    return render_page(
        "Home", body, "link", analytics=analytics, footer=site_footer(facts.legal, apex=facts.apex, build=bool(facts.build_url)), seo=seo,
        header_html=ag_header(facts), favicon_links=AGENTACK_FAVICON_LINKS, body_class="ag-home",
        scripts=(COMPOSE_SCRIPT,) if facts.build_url else (),
    ).encode("utf-8")


def _snippet(config: dict) -> str:
    return f"<pre><code>{escape(json.dumps(config, indent=2))}</code></pre>\n"


def _then_ask() -> str:
    return "Then ask: “Make me a website about my running club and publish it with AgenTack.”"


def _connect_more_apps(facts: ProductFacts, logos: dict[str, str]) -> str:
    """/connect's cards after Claude's: ChatGPT, Gemini CLI, Cursor and VS Code, each one you
    add yourself by the MCP address, signing in with your email (OAuth, no key in any config).
    Each step follows that app's own docs; where they couldn't be checked, the step says it
    generally. Nothing here says an app is supported, official or listed."""
    mcp = facts.mcp_url
    code = f"<code>{escape(mcp)}</code>"
    sign_in = "When AgenTack’s sign-in opens, enter your email, open the link we send, and click <strong>Sign in</strong>."

    def card(anchor: str, name: str, intro: str, steps: tuple[str, ...], after: str = "") -> str:
        # The app's mark beside its name, like Claude's (decorative: the name says it).
        img = f'<img src="{escape(logos[anchor])}" alt="" width="28" height="28">' if anchor in logos else ""
        return (
            f'<section id="{anchor}" class="card connect-card" aria-labelledby="{anchor}-title">\n'
            f'<h2 id="{anchor}-title" class="connect-app">{img}{escape(name)}</h2>\n'
            f'<p class="hint">{intro}</p>\n'
            + steps_ol(steps, f"{anchor}-step", "connect-steps")
            + after
            + "</section>\n"
        )

    chatgpt = card(
        "chatgpt", "ChatGPT",
        "You add AgenTack to ChatGPT yourself: it isn’t in ChatGPT’s app directory. Custom MCP servers work in "
        "ChatGPT on the web, on some paid plans (OpenAI’s help lists which).",
        (
            "On chatgpt.com, open <strong>Plugins</strong>, choose the plus button, then <strong>Add custom MCP "
            "server</strong>.",
            f"<strong>Name</strong>: AgenTack. <strong>Server URL</strong>: {code}. Authentication: OAuth.",
            f"Accept the warning and create it. {sign_in}",
            "In a new chat, type <strong>@</strong> and choose AgenTack. " + _then_ask(),
        ),
        f'<p class="hint">{escape(chatgpt_words(bool(facts.build_url)))}</p>\n',
    )
    gemini = card(
        "gemini", "Gemini CLI",
        "We haven’t found a way to add a custom MCP server in the Gemini app, so these steps are for Gemini CLI.",
        (
            "Add this to <code>~/.gemini/settings.json</code> (or <code>.gemini/settings.json</code> in a project):"
            + _snippet({"mcpServers": {"agentack": {"httpUrl": mcp}}}),
            f"In Gemini CLI, run <code>/mcp auth agentack</code>. {sign_in}",
            _then_ask(),
        ),
    )
    cursor = card(
        "cursor", "Cursor",
        "Cursor can add MCP servers in its settings.",
        (
            f"In Cursor’s MCP settings, add a server named AgenTack with this URL: {code}",
            f"Choose to connect or sign in when Cursor offers it. {sign_in}",
            "Then ask in the agent chat: “Make me a website about my running club and publish it with AgenTack.”",
        ),
    )
    vscode = card(
        "vscode", "VS Code (GitHub Copilot)",
        "VS Code can add MCP servers for Copilot from a file in your workspace.",
        (
            "Add this to <code>.mcp.json</code> at the root of your workspace:"
            + _snippet({"mcpServers": {"agentack": {"type": "http", "url": mcp}}}),
            f"Start the server, and choose <strong>Authenticate</strong> when VS Code offers it. {sign_in}",
            "Then ask in Copilot chat: “Make me a website about my running club and publish it with AgenTack.”",
        ),
        '<p class="hint">Older setups use <code>.vscode/mcp.json</code>, where the list is called '
        "<code>servers</code> instead of <code>mcpServers</code>.</p>\n",
    )
    return chatgpt + gemini + cursor + vscode


def connect_page(
    facts: ProductFacts,
    account_max_sites: int,
    contact_email: str = "",
    analytics: Analytics = NO_ANALYTICS,
    logos: dict[str, str] | None = None,
) -> bytes:
    """/connect: how people add AgenTack to their AI app, one section per app (#claude). Only
    built when an MCP URL is set. Chat apps sign in with an email link (OAuth on the hosted
    MCP server), which gives the email a free account with the trial limits, so the sites
    count is TRIAL_MAX_SITES. No script, no inline style."""
    mcp = escape(facts.mcp_url)
    logos = CLIENT_LOGOS if logos is None else logos
    claude_img = f'<img src="{escape(logos["claude"])}" alt="" width="28" height="28">' if "claude" in logos else ""
    # Past the free sites: the plans (contact_email stays for the callers; /pricing names it).
    contact = f' <a href="{PRICING_PATH}">Need more? See the plans.</a>'
    example = "Make a one-page site for my running club and publish it with AgenTack."
    steps = (
        "In the sidebar, click <strong>Plugins</strong>.",
        "Click <strong>Add</strong> (top right), then <strong>Add custom connector</strong>.",
        f"<strong>Name</strong>: AgenTack. <strong>MCP server URL</strong>: <code>{mcp}</code>",
        "Click <strong>Continue</strong>. Claude opens AgenTack’s sign-in: enter your email, open the "
        "link we send, and click <strong>Sign in</strong>.",
        f"Back in Claude, ask for a site, for example: “{escape(example)}”",
    )
    # The other angle, on the sites domain: Claude already made it, put it online.
    made = (
        f'<p class="hint">Already have an artifact or a folder Claude made? '
        f'<a href="{escape(facts.apex)}/from-claude">Put what Claude made online</a> without the connector.</p>\n'
        if facts.apex
        else ""
    )
    body = (
        '<section class="ag-app-hero">\n'
        f"<h1>{CONNECT_H1}</h1>\n"
        # The answer to "How do I publish a website from my AI app?"
        '<p class="ag-sub">To publish websites from your AI app, add AgenTack by its address once and sign in '
        "with your email. Then ask for a site: your app writes the page, AgenTack publishes it, and you get a "
        "live link. Below: Claude, ChatGPT, Gemini CLI, Cursor and VS Code.</p>\n"
        "</section>\n"
        '<section id="claude" class="card connect-card" aria-labelledby="claude-title">\n'
        f'<h2 id="claude-title" class="connect-app">{claude_img}Claude</h2>\n'
        f'<p class="connect-directory">The quickest way: open <a href="{CLAUDE_DIRECTORY_URL}"{NEW_TAB}>AgenTack in '
        f"Claude’s directory{NEW_TAB_MARK}</a>, click <strong>Connect</strong> and sign in with your email.</p>\n"
        "<p>Or add it yourself as a custom connector:</p>\n"
        '<p class="hint">These are the steps in the Claude app; menu names can differ slightly on the web '
        "or in other versions.</p>\n"
        + steps_ol(steps, "claude-step", "connect-steps")
        + made
        + f'<p class="hint">Free accounts hold up to {_plural(account_max_sites, "site")}.{contact}</p>\n'
        "</section>\n"
        + _connect_more_apps(facts, logos)
        + '<section id="other-clients" class="card connect-card" aria-labelledby="other-clients-title">\n'
        '<h2 id="other-clients-title">Other MCP apps</h2>\n'
        "<p>You can add AgenTack to any app that can add a remote MCP server by URL. This is the address:</p>\n"
        f'<p class="connect-url"><code>{mcp}</code></p>\n'
        '<ol class="connect-steps">\n'
        "<li>In your app’s settings, add a custom MCP server or connector with this URL.</li>\n"
        "<li>When it asks you to sign in, use your email: open the link we send and click "
        "<strong>Sign in</strong>.</li>\n"
        "<li>Ask for a site, and say to publish it with AgenTack.</li>\n"
        "</ol>\n"
        '<p class="hint">Menu names change from version to version: if one differs, look for the app’s connector '
        "or MCP settings.</p>\n"
        f'<p class="hint" {DEVELOPERS}>For developers: <a href="{DOCS_PATH}#mcp">API docs</a></p>\n'
        "</section>\n"
        '<section class="connect-ideas" aria-labelledby="ideas-title">\n'
        '<h2 id="ideas-title">What to ask for</h2>\n'
        + _guide_links()
        + "</section>\n"
        f'<p class="connect-dev" {DEVELOPERS}>For developers: Claude Code and other developer tools connect with an '
        f'API key instead. See the <a href="{MCP_PAGE_PATH}">MCP server guide</a>.</p>\n'
    )
    url = f"{facts.api}{CONNECT_PATH}"
    image, alt = page_image(facts.api, CONNECT_PATH)
    json_ld = (
        webpage_ld(facts, CONNECT_PATH, CONNECT_H1, CONNECT_DESCRIPTION),
        breadcrumbs_ld(f"{facts.api}/", url, "Connect your AI app"),
        # The HowTo stays the Claude card's steps (the page's first numbered list), named so.
        howto_ld(url, "Connect Claude to AgenTack", steps, "claude-step"),
    )
    seo = Seo(CONNECT_TITLE, CONNECT_DESCRIPTION, url, image, json_ld=json_ld, image_alt=alt)
    return render_page(
        "Connect", body, "link", analytics=analytics, footer=site_footer(facts.legal, apex=facts.apex, build=bool(facts.build_url)), seo=seo,
        header_html=ag_header(facts), favicon_links=AGENTACK_FAVICON_LINKS, body_class="ag-home ag-app",
    ).encode("utf-8")


# --- About, Privacy, Terms and the footer -------------------------------------------------

ABOUT_TITLE = "About AgenTack: Why We Make and Host Websites With AI"
ABOUT_DESCRIPTION = (
    "AgenTack makes and hosts websites with AI and gives you the link. Why it exists, who runs "
    "it, and how sandboxing and privacy keep your sites safe."
)
PRIVACY_TITLE = "AgenTack Privacy Policy: What We Collect and Why"
PRIVACY_DESCRIPTION = (
    "What AgenTack collects, why, which services process it, how long it is kept, and how to "
    "ask for a copy, a correction or deletion of your data."
)
TERMS_TITLE = "AgenTack Terms of Service: Accounts, Content and Limits"
TERMS_DESCRIPTION = (
    "The rules for using AgenTack in plain words: who may use it, your content, acceptable "
    "use, the free plan's limits, and what we can and can't promise."
)


def site_footer(
    legal: Legal = NO_LEGAL, base: str = "", year: int | None = None, apex: str = "", build: bool = False
) -> str:
    """The one footer on AgenTack's own pages (never on users' sites): labeled groups of links,
    side by side on wide screens and stacked on phones. "Guides" (the people's how-to pages,
    linked from every page so visitors and search engines find them); "Publish from your AI
    tool" (the guides at the bare sites domain, only with an apex, so each domain's pages link
    to the other's); "AgenTack" (Pricing, Security, About, Terms, Privacy, Contact with
    an email, For developers); then the copyright line. base makes the links absolute (the sites home page
    links to the API host). Privacy always goes to AgenTack's own /privacy. build (a build URL is
    set) adds the AI website builder page to the guides."""
    b = escape(base.rstrip("/"))
    a = escape(apex.rstrip("/"))
    guides = ((AI_BUILDER_PATH, "AI website builder"), *FOOTER_GUIDES) if build else FOOTER_GUIDES
    groups = [("guides", "Guides", [f'<a href="{b}{path}">{escape(label)}</a>' for path, label in guides])]
    if apex:
        groups.append(
            ("tools", "Publish from your AI tool", [f'<a href="{a}{path}">{escape(label)}</a>' for path, label in APEX_GUIDES])
        )
    items = [
        f'<a href="{b}{PRICING_PATH}">Pricing</a>',
        f'<a href="{b}{SECURITY_PATH}">Security</a>',
        f'<a href="{b}{ABOUT_PATH}">About</a>',
        f'<a href="{b}{TERMS_PATH}">Terms</a>',
        f'<a href="{b + PRIVACY_PATH}">Privacy</a>',
    ]
    if legal.contact_email:
        items.append(f'<a href="mailto:{escape(legal.contact_email)}">Contact</a>')
    items.append(f'<a href="{b}{DOCS_PATH}" {DEVELOPERS}>For developers</a>')
    groups.append(("about", "AgenTack", items))
    owner = f" · {escape(legal.operator_name)}" if legal.operator_name else ""
    navs = "".join(
        f'<nav class="footer-group" aria-labelledby="footer-{key}">\n'
        f'<p class="footer-label" id="footer-{key}">{escape(label)}</p>\n'
        '<ul class="footer-links">\n' + "".join(f"<li>{link}</li>\n" for link in links) + "</ul>\n</nav>\n"
        for key, label, links in groups
    )
    return (
        '<footer class="site-footer">\n'
        f'<div class="footer-groups">\n{navs}</div>\n'
        f'<p class="footer-copy">© {year or date.today().year} AgenTack{owner}</p>\n'
        "</footer>\n"
    )


def agree_line(legal: Legal = NO_LEGAL) -> str:
    """The agent pages' one line about the Terms (API keys and MCP have no box to tick)."""
    return (
        f'<p class="hint agree-line">Using AgenTack means you agree to the <a href="{TERMS_PATH}">Terms</a> and '
        f'<a href="{escape(legal.privacy_href)}">Privacy Policy</a>.</p>\n'
    )


@dataclass(frozen=True)
class DataFacts:
    """The numbers the Privacy Policy quotes, taken from the code that enforces them
    (app.api.email_login, app.api.purge, docker-compose logging) by app.api.main."""

    link_minutes: int = 15
    link_records_hours: int = 24
    browser_cookie: str = "__Host-agentack_signin"
    browser_cookie_minutes: int = 60
    session_cookie: str = "__Host-agentack_session"
    session_days: int = 30
    expired_notice_days: int = 30
    purge_minutes: int = 5
    guest_ip_hash_days: int = 2
    ga: bool = False
    clarity: bool = False


def _legal_page(facts: ProductFacts, title: str, seo: Seo, body: str) -> bytes:
    """A people's page with no script at all: the light header, the text, the footer."""
    return render_page(
        title, body, "link", seo=seo, footer=site_footer(facts.legal, apex=facts.apex, build=bool(facts.build_url)),
        header_html=ag_header(facts), favicon_links=AGENTACK_FAVICON_LINKS, body_class="ag-home ag-app",
    ).encode("utf-8")


def app_not_found_page(facts: ProductFacts) -> bytes:
    """The product host's 404 for a browser (app.api.errors serves it; API clients still get
    JSON): the people's header and footer, the lost-page illustration, two ways on. noindex,
    no script, one static body whatever the path."""
    build = f' <a class="button ghost" href="{BUILD_PATH}">Build a website</a>' if facts.build_url else ""
    body = (
        '<div class="oops">\n'
        f'<div class="oops-art">{_LOST_PAGE}</div>\n'
        '<p class="oops-code" aria-hidden="true">404</p>\n'
        "<h1>Page not found</h1>\n"
        '<p class="oops-lead">This page isn’t here: the link may be mistyped, or the page has moved.</p>\n'
        f'<p class="oops-actions"><a class="button" href="/">Go to AgenTack home</a>{build}</p>\n'
        "</div>"
    )
    return render_page(
        "Page not found", body, "link", noindex=True, footer=site_footer(facts.legal, apex=facts.apex, build=bool(facts.build_url)),
        header_html=ag_header(facts), favicon_links=AGENTACK_FAVICON_LINKS, body_class="ag-home ag-app",
    ).encode("utf-8")


def page_image(api: str, key: str) -> tuple[str, str]:
    """(absolute URL, alt text) of a page's share image: its own card (app/ui/og.py) or the
    shared one. key: a path on the API host, or "site:" and a path on the bare sites domain."""
    card = og_card(key)
    return (f"{api}{card[0]}", card[1]) if card is not None else (f"{api}{OG_IMAGE_PATH}", OG_IMAGE_ALT)


def image_ld(url: str) -> dict:
    """The share image as JSON-LD, with its size (every card is OG_IMAGE_SIZE)."""
    width, height = OG_IMAGE_SIZE
    return {"@type": "ImageObject", "url": url, "width": width, "height": height}


def breadcrumbs_ld(home: str, url: str, name: str, home_name: str = "Home") -> dict:
    """A two-level BreadcrumbList: the home page, then this page."""
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": home_name, "item": home},
            {"@type": "ListItem", "position": 2, "name": name, "item": url},
        ],
    }


def plain_text(markup: str) -> str:
    """Trusted markup as the words a reader sees: tags dropped, entities decoded."""
    return " ".join(unescape(re.sub(r"<[^>]+>", "", markup)).split())


def steps_ol(steps: Iterable[str], anchor: str, cls: str = "guide-steps") -> str:
    """Numbered steps (trusted markup), each with its own anchor (#anchor-1, #anchor-2…), so
    HowTo JSON-LD (howto_ld) can point at each one. The same list feeds both."""
    items = "".join(f'<li id="{anchor}-{n}">{step}</li>\n' for n, step in enumerate(steps, 1))
    return f'<ol class="{cls}">\n{items}</ol>\n'


def howto_ld(url: str, name: str, steps: Iterable[str], anchor: str) -> dict:
    """HowTo JSON-LD built from the very list steps_ol shows, so the two can't drift."""
    return {
        "@context": "https://schema.org",
        "@type": "HowTo",
        "name": name,
        "step": [
            {"@type": "HowToStep", "position": n, "name": plain_text(step), "text": plain_text(step), "url": f"{url}#{anchor}-{n}"}
            for n, step in enumerate(steps, 1)
        ],
    }


def webpage_ld(facts: ProductFacts, path: str, name: str, description: str) -> dict:
    """The page itself: its date (PAGE_UPDATED) and its share image."""
    return {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "name": name,
        "description": description,
        "url": f"{facts.api}{path}",
        "inLanguage": "en",
        "dateModified": PAGE_UPDATED[path],
        "image": image_ld(page_image(facts.api, path)[0]),
        "publisher": _org(facts.api),
    }


def _seo(facts: ProductFacts, title: str, description: str, path: str, json_ld: tuple[dict, ...] = ()) -> Seo:
    image, alt = page_image(facts.api, path)
    return Seo(title, description, f"{facts.api}{path}", image, json_ld=json_ld, og_type="article", image_alt=alt)


def _mailto(email: str) -> str:
    mail = escape(email)
    return f'<a href="mailto:{mail}">{mail}</a>'


def _runner(legal: Legal) -> str:
    """"AgenTack is run by X, based in Y" (escaped), or "AgenTack is run by its operator"."""
    who = escape(legal.operator_name) if legal.operator_name else "its operator"
    where = f", based in {escape(legal.operator_country)}" if legal.operator_country else ""
    return f"AgenTack is run by {who}{where}"


def _contact_sentence(legal: Legal, lead: str = "Contact") -> str:
    if legal.contact_email:
        return f"{lead}: {_mailto(legal.contact_email)}."
    return f"{lead}: use the address on the AgenTack home page."


def _updated() -> str:
    return f'<p class="hint legal-updated">Last updated <time datetime="{LEGAL_VERSION}">{_long_date(LEGAL_VERSION)}</time></p>\n'


def _unclear_note(legal: Legal) -> str:
    contact = (
        f'<a href="mailto:{escape(legal.contact_email)}">contact us</a>' if legal.contact_email else "contact us"
    )
    return f'<p class="legal-note">This page describes how AgenTack works today. If anything here is unclear, {contact}.</p>\n'


def _hero_block(heading: str, sub: str) -> str:
    return f'<section class="ag-app-hero">\n<h1>{heading}</h1>\n<p class="ag-sub">{sub}</p>\n</section>\n'


def _section(anchor: str, heading: str, inner: str) -> str:
    return f'<section id="{anchor}" aria-labelledby="{anchor}-title">\n<h2 id="{anchor}-title">{heading}</h2>\n{inner}</section>\n'


def _ul(items: Iterable[str]) -> str:
    return "<ul>\n" + "".join(f"<li>{item}</li>\n" for item in items) + "</ul>\n"


def _founder_section(founder: Founder, legal: Legal) -> str:
    """"Meet the founder": photo (when there is one), name, role, bio, links and a personal
    contact line. Everything is escaped; the photo's size is fixed, so nothing shifts."""
    photo = ""
    if founder.photo is not None:
        photo = (
            f'<img class="founder-photo" src="{escape(founder.photo.url)}" width="{PHOTO_SIZE}" '
            f'height="{PHOTO_SIZE}" alt="{escape(founder.alt)}" loading="lazy" decoding="async">\n'
        )
    text = f'<p class="founder-name">{escape(founder.name)}</p>\n'
    if founder.role:
        text += f'<p class="founder-role">{escape(founder.role)}</p>\n'
    text += "".join(f"<p>{escape(paragraph)}</p>\n" for paragraph in founder.bio)
    if founder.links:
        text += (
            '<ul class="founder-links">\n'
            + "".join(
                f'<li><a href="{escape(link)}" rel="me noopener" target="_blank">{escape(site_label(link))}</a></li>\n'
                for link in founder.links
            )
            + "</ul>\n"
        )
    if legal.contact_email:
        text += f'<p class="founder-contact">Questions or ideas? Email me at {_mailto(legal.contact_email)}.</p>\n'
    if legal.operator_name or legal.operator_country:
        text += f'<p class="hint">{_runner(legal)}.</p>\n'
    inner = f'<div class="founder">\n{photo}<div class="founder-text">\n{text}</div>\n</div>\n'
    return _section("founder", "Meet the founder", inner)


def about_page(facts: ProductFacts) -> bytes:
    """/about: what AgenTack is, why, who runs it and how it works. Facts only: no numbers,
    customers or quotes that the code can't back. No script."""
    legal, founder = facts.legal, facts.founder
    if founder is None:
        who = f"<p>{_runner(legal)}.</p>\n"
        if legal.contact_email:
            who += f"<p>Questions, ideas or problems? Email {_mailto(legal.contact_email)}.</p>\n"
        who_section = _section("who", "Who runs it", who)
    else:
        who_section = _founder_section(founder, legal)
    body = (
        _hero_block(
            "About AgenTack",
            "AgenTack makes the page with you or takes it from your agent, puts it online, and you get the link."
            if facts.build_url
            else "Your agent writes the page, AgenTack puts it online, and you get the link.",
        )
        + '<article class="legal">\n'
        + _section(
            "what",
            "What AgenTack is",
            f"<p>{escape(definition(facts))}</p>\n"
            + (
                f'<p>No agent of your own? Describe your site in <a href="{BUILD_PATH}">Build with AI</a>, our chat: '
                "it asks a few questions, then writes and publishes the site for you.</p>\n"
                if facts.build_url
                else ""
            )
            + "<p>Ask Claude or another agent for a site, and it sends the pages to AgenTack. Your site is live at "
            "once, at its own address, and you get the link to share. You can also upload a folder of web pages "
            "yourself.</p>\n",
        )
        + _section(
            "why",
            "Why it exists",
            "<p>Agents can write a good web page in seconds, but putting it online still means accounts, "
            "build steps and settings. AgenTack makes that last step as simple as asking, so anyone with an "
            "agent can share what it made.</p>\n",
        )
        + who_section
        + _section(
            "how",
            "How AgenTack works",
            _ul(
                (
                    "Every site runs in its own sandbox, so a page can’t read AgenTack or anyone else’s site.",
                    "Sign-in links and keys are stored only as hashes, never as they are.",
                    "There are no ads, and visitor data isn’t sold.",
                    "Analytics run only on AgenTack’s own pages, never on the sites people publish.",
                )
            ),
        )
        + _section("status", "Status", "<p>AgenTack is new and in active development.</p>\n")
        + f'<p class="legal-links">Read the <a href="{escape(legal.privacy_href)}">Privacy Policy</a> and the '
        f'<a href="{TERMS_PATH}">Terms of Service</a>.</p>\n'
        + "</article>\n"
    )
    description = ABOUT_DESCRIPTION
    if founder is not None and len(founder.name) <= 40:
        description = (
            f"What AgenTack is, why it exists and who runs it: meet its founder, {founder.name}. Your agent "
            "writes the page, AgenTack puts it online."
        )
    crumbs = breadcrumbs_ld(f"{facts.api}/", f"{facts.api}{ABOUT_PATH}", "About")
    seo = _seo(facts, ABOUT_TITLE, description, ABOUT_PATH, (crumbs,))
    if founder is not None:
        # Only with a founder: the AboutPage about the Organization and its founder.
        seo = replace(seo, json_ld=(about_json_ld(facts), crumbs))
    return _legal_page(facts, "About", seo, body)


def privacy_page(facts: ProductFacts, data: DataFacts) -> bytes:
    """/privacy: every statement follows the code (and the settings) as it is today."""
    legal, trial = facts.legal, facts.trial
    guest_time = duration_words(trial.ttl_minutes)[0] if trial else None
    responsible = f"<p>{_runner(legal)}, who is responsible for the personal data described here.</p>\n"
    if legal.operator_address:
        responsible += f"<p>Postal address: {escape(legal.operator_address)}</p>\n"
    responsible += f"<p>{_contact_sentence(legal, 'Contact for privacy questions')}</p>\n"

    analytics_pages = "the home page, Connect, the API docs and the sites home page"
    if data.ga:
        analytics = [
            f"<strong>Analytics, on AgenTack’s own pages only</strong> ({analytics_pages}). Google Analytics 4 "
            "counts page views and a few fixed events, such as a click on “Open the dashboard”. It sets "
            "cookies. We never send it keys, email addresses or site addresses.",
        ]
        if data.clarity:
            analytics.append(
                "On the same pages, Microsoft Clarity records how the pages are used: clicks, scrolling and "
                "session recordings. It sets cookies. Form fields, keys, email addresses and site lists are "
                "masked, so they are not recorded."
            )
        analytics.append(
            "The dashboards get Google Analytics page views only"
            + (", never Clarity." if data.clarity else ".")
            + " This page, the Terms and About, "
            + ("Build with AI, " if facts.build_url else "")
            + "and the sign-in confirmation pages have no analytics."
        )
        analytics.append("The sites people publish never get analytics from AgenTack.")
    else:
        analytics = ["<strong>No analytics.</strong> AgenTack’s pages run no analytics, and neither do the sites people publish."]

    collected = [
        "<strong>Your email address</strong>, when you sign in with email or keep your guest sites. We use it "
        f"to send you sign-in links (each works once, for {data.link_minutes} minutes) and to contact you about "
        "your sites. No newsletters, no marketing. AgenTack’s administrators can see your email address in a "
        "protected admin area, to manage your account and help with your sites.",
        "<strong>IP addresses, salted and hashed.</strong> We never store your IP address as it is. To limit "
        "sign-in emails and free guest accounts per visitor, and to protect AgenTack from abuse, we store a "
        "one-way hash of it made with a secret only our server knows.",
        f"<strong>The session cookie</strong> <code>{escape(data.session_cookie)}</code>: it keeps you signed in "
        f"after you sign in with email. It lasts {_plural(data.session_days, 'day')} and is renewed while you use "
        "AgenTack; signing out ends it.",
        f"<strong>The sign-in cookie</strong> <code>{escape(data.browser_cookie)}</code>: set when you ask for a "
        "sign-in link, so the link works only in the browser that asked for it. It lasts "
        f"{duration_words(data.browser_cookie_minutes)[0]} and is used only by the sign-in pages.",
        "<strong>Your sites</strong>: the files you or your agent upload, each site’s address (a short random "
        "name), when it was published and updated, and how many times.",
        "<strong>Guest and API keys</strong>: random codes stored only as hashes, with their kind, expiry and "
        "counts of publishes and updates. A guest or API key you use in the browser stays only in that tab and "
        "is gone when you close it."
        + (
            " If you connect an AI app through AgenTack’s MCP server, that server keeps your account’s key so the "
            "app can publish for you."
            if facts.mcp_url
            else ""
        ),
        "<strong>Your agreement</strong> to the Terms and this policy: which version you agreed to, and when.",
        *analytics,
    ]
    if facts.build_url:
        collected.append(
            "<strong>Build tokens</strong>: when you use Build with AI, your browser gets a short-lived code "
            "that lets the builder publish to your account for an hour. We store it only as a hash and delete "
            "it once it has expired."
        )

    processors = [
        "<strong>Cloudflare</strong>: delivers all traffic to AgenTack, and runs the Turnstile bot check behind "
        "“Try as a guest” (it sees your IP address and browser details for that check).",
        "<strong>Resend</strong>: sends the sign-in and keep emails (it receives your email address and the link).",
    ]
    if data.ga:
        processors.append("<strong>Google</strong>: Google Analytics, as described above.")
    if data.clarity:
        processors.append("<strong>Microsoft</strong>: Microsoft Clarity, as described above.")
    if facts.build_url:
        processors.append(_builder_processor(facts))
    processors.append("<strong>Our hosting provider</strong>: the servers that store and serve AgenTack and your sites.")

    keep_words = " unless you keep them" if trial is None or trial.keep_enabled else ""
    retention = [
        (
            f"<strong>Guest sites</strong>: removed {guest_time} after the guest account is made{keep_words}. "
            if guest_time
            else f"<strong>Guest sites</strong>: removed when the guest time ends{keep_words}. "
        )
        + f"The cleanup runs about every {_plural(data.purge_minutes, 'minute')}. For "
        f"{_plural(data.expired_notice_days, 'day')} the address then says the site has expired, without "
        "any of its content.",
        f"<strong>Sign-in links</strong>: they work for {data.link_minutes} minutes, once. When a link is used its "
        "email address is removed from the link record, and link records (with their hashed IP address) are "
        f"deleted after about {_plural(data.link_records_hours // 24, 'day') if data.link_records_hours % 24 == 0 else _plural(data.link_records_hours, 'hour')}.",
        f"<strong>Sessions</strong>: {_plural(data.session_days, 'day')} from their last use, or until you sign out.",
        "<strong>Guest accounts</strong>: the hashed IP address that made a guest account is used only to limit "
        "how many guest accounts one visitor can make in a day, and is deleted "
        f"{_plural(data.guest_ip_hash_days, 'day')} after the account is made. The rest of the record (its "
        "hashed key and its counts, with no IP address) stays after its sites are removed.",
        "<strong>Accounts and their sites</strong>: until you delete your sites, or ask us to delete your account. "
        "Deleting a site in the dashboard removes its files at once.",
        "<strong>Server logs</strong>: short technical logs of requests (the time, the address requested, the "
        "response and the connecting network address) for security and troubleshooting, overwritten "
        "automatically once they reach a fixed size. The address is logged without its query string, so they "
        "never contain email addresses or sign-in links.",
    ]
    if data.ga:
        retention.append("<strong>Analytics</strong>: kept by Google" + (" and Microsoft" if data.clarity else "")
                         + " according to their own retention settings.")

    index = (
        "Sites in full accounts can show up in search engines; guest and free sites are always marked noindex."
        if facts.index_user_sites
        else "Every site is marked noindex, so search engines don’t list it."
    )
    ask = f"email {_mailto(legal.contact_email)}" if legal.contact_email else "contact us"
    body = (
        _hero_block("Privacy Policy", "What AgenTack collects, why, and what you can ask for.")
        + '<article class="legal">\n'
        + _unclear_note(legal)
        + _updated()
        + _section("responsible", "Who is responsible", responsible)
        + _section("collected", "What we collect and why", _ul(collected))
        + _section("processors", "Who processes data for us", _ul(processors)
                   + "<p>We share data with them only to run AgenTack. We don’t sell personal data.</p>\n")
        + _section("retention", "How long we keep it", _ul(retention))
        + (_section("builder", "Build with AI", _builder_privacy(facts)) if facts.build_url else "")
        + _section(
            "rights",
            "Your rights",
            "<p>You can ask for a copy of your data (also in a format you can take elsewhere), ask us to correct "
            "or delete it, and object to how we use it. You can also complain to a data protection authority.</p>\n"
            f"<p>To ask, {ask} from the address on your account. There is no self-service account deletion "
            "yet: you can delete your sites in the dashboard, and we delete your account and its email on "
            "request.</p>\n",
        )
        + _section(
            "public",
            "Published sites are public",
            f"<p>Anyone with a site’s link can see it. {index} Don’t publish anything you want to keep "
            "private.</p>\n",
        )
        + _section("children", "Children", "<p>AgenTack is not for children under 16.</p>\n")
        + _section(
            "changes",
            "Changes",
            "<p>When this policy changes, its “Last updated” date changes too. We announce important "
            "changes on the site.</p>\n",
        )
        + f'<p class="legal-links">See also the <a href="{TERMS_PATH}">Terms of Service</a>.</p>\n'
        + "</article>\n"
    )
    return _legal_page(facts, "Privacy Policy", _seo(facts, PRIVACY_TITLE, PRIVACY_DESCRIPTION, PRIVACY_PATH), body)


def _providers(facts: ProductFacts) -> str:
    return escape(facts.build_providers) if facts.build_providers else "its AI model providers"


def _builder_processor(facts: ProductFacts) -> str:
    named = f" ({escape(facts.build_providers)})" if facts.build_providers else ""
    return (
        "<strong>The AgenTack build service and its AI model providers</strong>" + named + ": when you use "
        "Build with AI, they receive what you type and the files of the site being built. Photos you add go "
        "to the build service only; the providers get each photo’s place in the site, its size and the role you "
        "gave it, never the photo itself."
    )


def _builder_privacy(facts: ProductFacts) -> str:
    """What Build with AI sends where (only while AGENTACK_BUILD_URL is set)."""
    return (
        f'<p>When you use <a href="{BUILD_PATH}">Build with AI</a>, what you type and the files of the site it '
        "makes are sent to AgenTack’s build service, a separate server. It sends them to "
        f"{_providers(facts)} to plan, write and review your site. Free tiers of these providers may use "
        "what they receive to improve their models.</p>\n"
        "<p><strong>Never type personal or secret information into the builder</strong>: no passwords, "
        "keys, health or bank details, and nothing about other people you wouldn’t publish. The site it "
        "builds is public, like every AgenTack site.</p>\n"
        "<p><strong>Photos you add</strong> (up to three, with a role: logo, photo or a short caption) go to the "
        "build service. It removes their metadata, such as the camera and the place a photo was taken, resizes "
        "them, and publishes them as part of your site, so anyone who visits the site can see them. It keeps "
        "only these cleaned copies, as files of your site (and with your chat while it waits for your answers); "
        "the original photos you sent are never stored or logged. The AI model providers "
        "do not receive the photos themselves: only each photo’s file name in the site, its pixel size, its file "
        "size and the role you gave it, which becomes the photo’s description on the site.</p>\n"
        "<p>While a site is being built, the build service keeps each round’s draft so you can preview it on "
        "the Build with AI page. A preview link works for 30 minutes and only inside that page; the draft is "
        "deleted when the site is published or refused.</p>\n"
    )


def terms_page(facts: ProductFacts) -> bytes:
    """/terms: plain-words Terms of Service, with the free plan's limits from settings."""
    legal, trial = facts.legal, facts.trial
    abuse = (
        f"Report a site that breaks these rules to {_mailto(legal.abuse_email)}, with its address."
        if legal.abuse_email
        else "Report a site that breaks these rules to us, with its address."
    )
    not_allowed = ", ".join(trial_rules.NOT_ALLOWED[:-1]) + " or " + trial_rules.NOT_ALLOWED[-1]
    if trial is not None:
        t = trial.limits
        plan = (
            "<p>Guests and free accounts can have up to "
            f"{_plural(t.max_sites, 'site')}, {_plural(t.max_files, 'file')} and "
            f"{trial_rules.size_words(t.max_site_bytes)} per site ({trial_rules.size_words(t.max_file_bytes)} per "
            f"file), and {_plural(t.max_updates, 'site update')} in all. Guest sites are removed after "
            f"{duration_words(trial.ttl_minutes)[0]}"
            + (" unless you keep them with your email" if trial.keep_enabled else "")
            + ".</p>\n"
            f"<p>Guest and free sites can’t use {escape(not_allowed)}, and show a small “Demo site” bar.</p>\n"
        )
    else:
        plan = ""
    plan += (
        f"<p>Full accounts can have up to {facts.max_sites_per_key} sites of up to {facts.max_files} files. "
        "These limits may change; we say so on the site when they do.</p>\n"
    )
    law = (
        f"<p>These Terms are governed by the laws of {escape(legal.operator_country)}. If the law where you "
        "live gives you rights that can’t be waived, you keep them.</p>\n"
        if legal.operator_country
        else "<p>These Terms are governed by the laws of the country where AgenTack’s operator is based. If the "
        "law where you live gives you rights that can’t be waived, you keep them.</p>\n"
    )
    body = (
        _hero_block("Terms of Service", "The rules for using AgenTack, in plain words.")
        + '<article class="legal">\n'
        + _unclear_note(legal)
        + _updated()
        + f"<p>{_runner(legal)}. These Terms are an agreement between you and AgenTack’s operator. Using "
        f'AgenTack means you agree to them and to the <a href="{escape(legal.privacy_href)}">Privacy Policy</a>.</p>\n'
        + _section(
            "who",
            "Who may use AgenTack",
            "<p>You must be at least 16. If you use AgenTack for a company or another organization, you must be "
            "allowed to accept these Terms for it.</p>\n",
        )
        + _section(
            "accounts",
            "Accounts, guests and keys",
            "<p>You sign in with a link sent to your email, try AgenTack as a guest, or use an API key. Keep "
            "your email account and your keys safe: anyone who has them can change your sites. If a key "
            "leaks, tell us and we will turn it off.</p>\n",
        )
        + _section(
            "content",
            "Your content",
            "<p>What you publish stays yours. You give AgenTack the permission it needs to store, copy and "
            "show your sites to anyone with the link, only to run the service. That permission ends when you "
            "delete the site.</p>\n"
            "<p>You are responsible for what you publish, and you must have the right to publish it.</p>\n",
        )
        + _section(
            "acceptable-use",
            "Acceptable use",
            "<p>Don’t use AgenTack for:</p>\n"
            + _ul(
                (
                    "phishing, or pages that ask for passwords or payment details under false pretences",
                    "malware, or anything that harms visitors’ devices",
                    "scams and fraud",
                    "illegal content",
                    "content that infringes copyright or other people’s rights",
                    "attacking AgenTack or others, or getting around its limits",
                )
            ),
        )
        + _section(
            "enforcement",
            "When the rules are broken",
            "<p>AgenTack may remove sites or suspend accounts that break these Terms, at once when visitors are "
            f"at risk. {abuse}</p>\n",
        )
        + _section("free-plan", "The free plan", plan)
        + _section(
            "availability",
            "Availability",
            "<p>AgenTack is provided “as is”, without any warranty. We don’t guarantee that it is always "
            "available or free of errors, or that your sites are never lost. Keep your own copy of your "
            "files.</p>\n",
        )
        + _section(
            "liability",
            "Limitation of liability",
            "<p>As far as the law allows, AgenTack and its operator are not liable for indirect losses, lost "
            "profits or lost data from using AgenTack or from not being able to use it. Nothing here limits "
            "liability that the law doesn’t allow to be limited.</p>\n",
        )
        + _section(
            "ending",
            "Ending",
            "<p>You can stop using AgenTack at any time, delete your sites, and ask us to delete your account. "
            "AgenTack may end the service; where possible we will tell you in advance, so you can save your "
            "files.</p>\n",
        )
        + _section("law", "Governing law", law)
        + _section(
            "changes",
            "Changes",
            "<p>When these Terms change, their “Last updated” date changes too. We announce important changes "
            "on the site. Using AgenTack after that notice means you accept the new Terms.</p>\n",
        )
        + _section("contact", "Contact", f"<p>{_contact_sentence(legal)}</p>\n")
        + "</article>\n"
    )
    return _legal_page(facts, "Terms of Service", _seo(facts, TERMS_TITLE, TERMS_DESCRIPTION, TERMS_PATH), body)


# --- Guides for people, and the MCP page for developers ----------------------------------

PERSONAL_PATH = "/personal-website"
CV_PATH = "/cv-portfolio"
WAYS_PATH = "/publish-ai-website"
MCP_PAGE_PATH = "/agents/mcp"
GLAMA_CONNECTOR_URL = "https://glama.ai/mcp/connectors/io.github.mrprogrammingx/agentack-mcp"
CLAUDE_DIRECTORY_URL = "https://claude.ai/directory/agentack"
# Links that leave AgenTack (Claude's directory, Glama) open in a new tab and say so: a
# visible ↗ and, for screen readers, "(opens in a new tab)".
NEW_TAB = ' target="_blank" rel="noopener"'
NEW_TAB_MARK = '<span class="new-tab" aria-hidden="true">↗</span><span class="visually-hidden"> (opens in a new tab)</span>'
SECURITY_PATH = "/security"
SECURITY_TXT_PATH = "/.well-known/security.txt"
# Every indexable people's guide, in the order the home page and /connect list them.
GUIDE_PATHS = (PERSONAL_PATH, CV_PATH, WAYS_PATH)

# When each indexable page last changed in substance: the sitemap's lastmod. Bump a date
# by hand when its page changes (a test checks every sitemap URL has one). Privacy and Terms
# follow LEGAL_VERSION; the docs follow DOCS_UPDATED. Pages read their own date from here (dateModified).
PAGE_UPDATED = {
    "/": "2026-12-04",
    DOCS_PATH: DOCS_UPDATED,
    CONNECT_PATH: "2026-12-04",
    MCP_PAGE_PATH: "2026-12-04",
    PERSONAL_PATH: "2026-12-04",
    CV_PATH: "2026-12-04",
    WAYS_PATH: "2026-12-04",
    AI_BUILDER_PATH: "2026-12-04",
    PRICING_PATH: "2026-12-04",
    SECURITY_PATH: "2026-12-02",
    ABOUT_PATH: "2026-12-04",
    PRIVACY_PATH: LEGAL_VERSION,
    TERMS_PATH: LEGAL_VERSION,
}
# The footer's short names for the guides (site_footer), in the same order.
FOOTER_GUIDES = (
    (PERSONAL_PATH, "Personal website with AI"),
    (CV_PATH, "CV to portfolio"),
    (WAYS_PATH, "Ways to publish an AI website"),
)

# The people's pages the sites server serves at the bare sites domain (app/ui/site_domain.py),
# when that domain is free for them (siteurl.sites_apex_url). Every page answers a different
# question, one AI tool each, so none is a near-copy of another or of a product page.
APEX_HOME = "/"
APEX_GUIDES = (
    ("/from-chatgpt", "From ChatGPT"),
    ("/from-claude", "From Claude"),
    ("/from-gemini", "From Gemini"),
    ("/from-grok", "From Grok"),
    ("/from-cursor", "From Cursor"),
    ("/site-names", "Choosing a site name"),
)
# Only with free guest keys and "Keep my sites" on: how to keep a guest site (site_domain.py).
APEX_KEEP_PATH = "/keep-your-site"

PERSONAL_TITLE = "Make a Personal Website With AI and Get a Live Link"
PERSONAL_DESCRIPTION = (
    "Ask Claude or another AI agent to write your personal website from what it knows about "
    "you, then publish it with AgenTack and share the live link."
)
CV_TITLE = "Turn Your CV Into a Portfolio Website With an AI Agent"
CV_DESCRIPTION = (
    "Give your AI agent your CV and ask for a one-page portfolio site. AgenTack publishes it "
    "and gives you a live link to put on applications and profiles."
)
WAYS_TITLE = "Ways to Put an AI-Made Website Online, Compared Fairly"
WAYS_DESCRIPTION = (
    "You have HTML from ChatGPT, Claude or another AI. Here are the common ways to put it "
    "online, what each one needs from you, and when AgenTack fits."
)
MCP_PAGE_TITLE = "MCP Server for Publishing Websites: Eight Site Tools"
MCP_PAGE_DESCRIPTION = (
    "Add the AgenTack MCP server to Claude Code, Cursor or any MCP client. Its eight tools "
    "publish, update, rename, list and delete static sites with live URLs."
)


def mcp_tools() -> tuple[tuple[str, str], ...]:
    """The hosted MCP server's tools (agentack-mcp), each in one line: /agents/mcp, the docs
    and llms.txt name the same ones. Keep in step with that repository's server.py."""
    from app.names import RELEASE_DAYS

    return (
        ("create_website", "Publish a new static site from its files and return its live URL."),
        ("update_website", "Replace every file of a site with a new version: the address stays and the version goes "
         "up by one. Send every file, since any file left out is removed."),
        ("rename_website", f"Give a site a new name; the old address redirects to the new one for {RELEASE_DAYS} days."),
        ("delete_website", f"Delete a site. It can’t be undone; the same key can use the name again, other keys "
         f"can’t take it for {RELEASE_DAYS} days."),
        ("list_websites", "List the key’s sites: name, URL, version and when each was last updated."),
        ("get_website", "Show one site: its id, name, URL, version, dates, and its files’ paths and sizes (never "
         "their contents)."),
        ("check_site_name", "Check whether a name is free before publishing or renaming, with a suggestion if it "
         "isn’t."),
        ("account_status", "Show the key’s plan, its limits and what it has used."),
    )


MCP_TOOL_COUNT = "eight"


def site_guide() -> tuple[str, ...]:
    """How to make a site that looks finished, for agents: /agents/mcp and llms.txt say the
    same lines. Plain text (no HTML), one rule each."""
    return (
        "Give it a real typeface: a font from Google Fonts or Bunny Fonts in a <link>, or the font files "
        "themselves (.woff2) in the site, with one font for headings and one for text.",
        "Use real pictures: the person’s own photos and logo, pictures you made, or photos the person may use, "
        "uploaded with the site or linked over https. Never leave an empty box where a picture should be.",
        "Show only the person’s own logo. If they have none, set the name in type; never use AgenTack’s logo "
        "or another brand’s.",
        "Write only facts the person gave you: no made-up prices, reviews, awards, addresses or opening hours.",
        "Put the current year in the copyright line, or leave the year out.",
        "Give every section a job and a look: a clear first screen, generous spacing, a colour palette with one "
        "accent, and icons (inline SVG) or pictures beside lists of items.",
        "Make it work on a phone first: a meta viewport tag, text at least 16px, and images that scale.",
        "Keep it light: compress pictures (WebP or AVIF), and keep videos short and muted.",
    )

# The guides as the home page and /connect list them: (path, link text, one line).
_GUIDES = (
    (PERSONAL_PATH, "Make a personal website with AI", "A page about you, written by your agent, with a link to share."),
    (CV_PATH, "Turn your CV into a portfolio site", "Give your agent your CV and get a one-page portfolio online."),
    (WAYS_PATH, "Ways to put an AI-made website online", "What each way needs from you, and when AgenTack fits."),
)


def _guide_links(skip: str = "") -> str:
    items = "".join(
        f'<li><a href="{path}">{escape(text)}</a> <span class="hint">{escape(line)}</span></li>\n'
        for path, text, line in _GUIDES
        if path != skip
    )
    return f'<ul class="guide-list">\n{items}</ul>\n'


def _guides_section() -> str:
    """The home page's links to the people's guides, under How it works."""
    return (
        '<section class="section guides" aria-labelledby="guides-title">\n'
        '<h2 id="guides-title">Ideas to start with</h2>\n'
        + _guide_links()
        + f'<p class="hint"><a href="{ABOUT_PATH}">About AgenTack</a>: why it exists and who runs it.</p>\n'
        "</section>\n"
    )


def _publish_steps(facts: ProductFacts) -> tuple[str, ...]:
    """The three steps, as they are on this server: through a connected AI app when there
    is an MCP URL, else by uploading the files the agent wrote. Trusted markup; the page
    shows them with steps_ol and the HowTo JSON-LD reads the same tuple."""
    if facts.mcp_url:
        steps = (
            f'Connect AgenTack to your AI app once: see the <a href="{CONNECT_PATH}#claude">steps for Claude</a> '
            f'or for <a href="{OTHER_CLIENTS}">other apps</a>.',
            "Ask for the site, and say to publish it with AgenTack.",
            "Your agent replies with the live link. Share it with anyone.",
        )
    else:
        steps = (
            "Ask your agent for the site’s files: an <code>index.html</code> and anything it uses.",
            f'Save them in one folder and upload it in the <a href="{LOGIN_PATH}">dashboard</a>.',
            "You get the live link. Share it with anyone.",
        )
    return steps


def _free_start(facts: ProductFacts) -> str:
    """One plain sentence on what it costs to start, from the settings."""
    if facts.trial is None:
        return "The Free plan is $0."
    return (
        "It’s free to start: guest sites need no sign-up, and a free account keeps up to "
        f"{_plural(facts.trial.limits.max_sites, 'site')} with no time limit."
    )


def _free_words(facts: ProductFacts) -> str:
    trial = facts.trial
    if trial is None:
        return "<p>There is no sign-up or checkout yet: to get an account, contact us.</p>\n"
    sites = _plural(trial.limits.max_sites, "site")
    return (
        f"<p>{escape(_guest_fact(trial))}</p>\n"
        f'<p>Free accounts hold up to {sites}, with no time limit. <a href="{PRICING_PATH}">Need more? See the plans.</a></p>\n'
    )


def _good_to_know(facts: ProductFacts) -> str:
    items = [
        "Your site is public: anyone with the link can see it. Leave out anything private, like your home "
        "address or phone number.",
        "Free sites don’t show up in search engines: they are marked noindex, so share the link yourself."
        if facts.index_user_sites
        else "Sites don’t show up in search engines: every site is marked noindex, so share the link yourself.",
    ]
    if facts.trial is not None:
        items.append(
            "Free sites are plain web pages: no JavaScript or forms. Ask your agent for HTML and CSS only, and "
            "use an email link instead of a form."
        )
    items.append(
        "To change it, replace its files in the dashboard (it keeps its address), or ask your agent for a new "
        "version and delete the old one."
    )
    return _ul(items)


def _prompt(text: str) -> str:
    return f'<p class="prompt">“{escape(text)}”</p>\n'


def _guide_page(
    facts: ProductFacts, path: str, title: str, description: str, h1: str, sub: str, inner: str,
    crumb: str, howto: tuple[str, tuple[str, ...]] | None = None,
) -> bytes:
    """A people's guide: the hero (its H1 and the answer-first opening), the text, and a
    closing line to start or see the plans. JSON-LD: WebPage, BreadcrumbList (crumb is the
    page's short name) and, when the page shows numbered steps, HowTo from the same list
    (howto: its name and the steps, written with steps_ol(steps, "step"))."""
    body = (
        _hero_block(h1, sub)
        + '<article class="legal guide">\n'
        + inner
        + _guide_closing(facts)
        + "</article>\n"
    )
    url = f"{facts.api}{path}"
    json_ld = (webpage_ld(facts, path, h1, description), breadcrumbs_ld(f"{facts.api}/", url, crumb))
    if howto is not None:
        json_ld += (howto_ld(url, howto[0], howto[1], "step"),)
    return _legal_page(facts, h1, _seo(facts, title, description, path, json_ld), body)


def _guide_closing(facts: ProductFacts) -> str:
    """Every guide's last line: how to start, and the plans."""
    start = (
        f'<a href="{BUILD_PATH}">Describe your site to our builder</a>, '
        if facts.build_url
        else f'<a href="{LOGIN_PATH}">Start free</a>, '
    )
    return (
        '<p class="guide-cta">Ready to put your site online? '
        f'{start}or <a href="{PRICING_PATH}">see the plans and pricing</a>.</p>\n'
    )


def personal_page(facts: ProductFacts) -> bytes:
    """/personal-website: a personal page (or an event page) from your agent, with a link."""
    steps = _publish_steps(facts)
    inner = (
        _section("how", "How it works", steps_ol(steps, "step"))
        + _section(
            "ask",
            "Ask for it like this",
            _prompt("Make a personal website from what you know about me, and publish it with AgenTack.")
            + _prompt(
                "Make a one-page site about me: a short intro, what I do, and how to reach me by email. "
                "Publish it with AgenTack."
            )
            + _prompt(
                "Make a page for my birthday party with the date, the place and an email link to reply, and "
                "publish it with AgenTack."
            )
            + "<p>Say “publish it with AgenTack”: without it, your app may keep the page to itself.</p>\n",
        )
        + _section("cost", "What it costs", _free_words(facts))
        + _section("good-to-know", "Good to know", _good_to_know(facts))
        + _section("more", "More ideas", _guide_links(skip=PERSONAL_PATH))
    )
    return _guide_page(
        facts, PERSONAL_PATH, PERSONAL_TITLE, PERSONAL_DESCRIPTION,
        "Make a personal website with AI",
        # The answer to "Can AI make me a personal website for free?"
        "Yes: ask Claude or another AI agent to write your personal website and publish it with AgenTack, and "
        f"you get a live link to share. You don’t need to know HTML. {escape(_free_start(facts))}",
        inner,
        "Personal website with AI",
        ("Make a personal website with AI and publish it", steps),
    )


def cv_page(facts: ProductFacts) -> bytes:
    """/cv-portfolio: a one-page portfolio from your CV."""
    steps = _publish_steps(facts)
    inner = (
        _section("how", "How it works", steps_ol(steps, "step"))
        + _section(
            "ask",
            "Ask for it like this",
            "<p>Paste your CV into the chat, or attach it, then ask:</p>\n"
            + _prompt(
                "Here is my CV. Turn it into a one-page portfolio site with my experience, projects and skills, "
                "and publish it with AgenTack."
            )
            + _prompt("Make it short and clean, with a section for each job and a link to email me.")
        )
        + _section(
            "leave-out",
            "What to leave out",
            "<p>A portfolio is public, so keep only what you’d put on a business card:</p>\n"
            + _ul(
                (
                    "no home address, phone number or date of birth",
                    "no ID or passport numbers",
                    "an email address you’re happy to share",
                )
            ),
        )
        + _section("cost", "What it costs", _free_words(facts))
        + _section("good-to-know", "Good to know", _good_to_know(facts))
        + _section("more", "More ideas", _guide_links(skip=CV_PATH))
    )
    return _guide_page(
        facts, CV_PATH, CV_TITLE, CV_DESCRIPTION,
        "Turn your CV into a portfolio website",
        # The answer to "How do I turn my CV into a website?"
        "Give your AI agent your CV and ask for a one-page portfolio site: AgenTack publishes it and gives you a "
        f"live link to put on job applications and profiles. {escape(_free_start(facts))}",
        inner,
        "CV to portfolio",
        ("Turn your CV into a portfolio website", steps),
    )


def chatgpt_words(build: bool) -> str:
    """What every page says about ChatGPT, in one place: not tested with ChatGPT's own apps
    yet, and the ways that work today (upload its HTML; the builder, only with a build URL)."""
    builder = " or describe the site to Build with AI instead" if build else ""
    return (
        "AgenTack isn’t tested with ChatGPT’s own apps yet. You can save the HTML ChatGPT writes and upload it "
        f"in the dashboard{builder}."
    )


def comparison_rows(facts: ProductFacts) -> list[tuple[str, str, str, str, str, str]]:
    """/publish-ai-website's table, by approach and never by brand: (approach, what you need,
    time to a live link, cost to start, custom domain, good for). Only what holds for every
    service of that kind; AgenTack's own rows from the settings and PLANS."""
    rows = [
        ("Save the file and open it", "Nothing", "No link: only you can see it", "Free", "No",
         "Checking how a page looks"),
        ("A chat app’s own share link", "An app that offers it", "Seconds, if your app has it", "Depends on the app",
         "Depends on the app", "Showing someone a draft"),
        ("A static host with a Git repository", "An account, a repository, sometimes build settings",
         "Minutes once it’s set up; longer the first time", "Varies by host", "Usually",
         "Sites you keep and change for a long time"),
        ("A drag-and-drop host", "An account there", "Minutes", "Varies by host", "Usually",
         "One site, uploaded by hand"),
    ]
    domain = "With the Scale plan"
    if facts.mcp_url:
        rows.append(("AgenTack through your agent", "An AI app that can add a connector, connected once",
                     "Seconds after your agent has written the page", "Free plan, $0", domain,
                     "Getting what your agent made online without leaving the chat"))
    else:
        rows.append(("AgenTack’s dashboard", "The files your agent wrote, in one folder", "Seconds after you upload",
                     "Free plan, $0", domain, "Putting a page you already have online"))
    if facts.build_url:
        rows.append(("AgenTack’s builder", "A description of the site you want", "About 5 to 10 minutes",
                     "Free plan, $0", domain, "When you don’t have a site yet"))
    return rows


def ways_page(facts: ProductFacts) -> bytes:
    """/publish-ai-website: the ways to put an AI-made page online, by approach, not by
    brand, in one dated table. No claims about other services that can't be checked here."""
    checked = PAGE_UPDATED[WAYS_PATH]
    head = ("Way", "What you need", "Time to a live link", "Cost to start", "Custom domain", "Good for")
    body_rows = "".join(
        f'<tr><th scope="row">{escape(row[0])}</th>' + "".join(f"<td>{escape(cell)}</td>" for cell in row[1:]) + "</tr>\n"
        for row in comparison_rows(facts)
    )
    table = (
        '<div class="table-wrap" role="region" aria-labelledby="compare-title" tabindex="0">\n'
        '<table class="compare">\n'
        "<thead><tr>" + "".join(f'<th scope="col">{h}</th>' for h in head) + "</tr></thead>\n"
        f"<tbody>\n{body_rows}</tbody>\n</table>\n</div>\n"
        f'<p class="hint">Last checked <time datetime="{checked}">{checked}</time>. Prices and features of other '
        "services change: check theirs before you choose. AgenTack’s plans are on the "
        f'<a href="{PRICING_PATH}">pricing page</a>.</p>\n'
    )
    agentack = (
        f'<p>Connect AgenTack to your AI app once (<a href="{CONNECT_PATH}">how</a>), then ask for a site and '
        "say to publish it with AgenTack. Your agent replies with the live link.</p>\n"
        if facts.mcp_url
        else f'<p>Ask your agent for the files, then upload the folder in the <a href="{LOGIN_PATH}">dashboard</a>.</p>\n'
    )
    if facts.build_url:
        agentack += (
            f'<p>No site yet? <a href="{AI_BUILDER_PATH}">AgenTack’s AI website builder</a> writes one from a '
            "description and publishes it.</p>\n"
        )
    not_fit = [
        "You need your own domain name on the Free or Pro plan: custom domains come with Scale.",
        "You need a server or a database: AgenTack serves static pages only.",
    ]
    if not facts.index_user_sites:
        not_fit.append("You want the site to show up in search engines: every site is marked noindex.")
    else:
        not_fit.append("You want a free site to show up in search engines: free sites are marked noindex.")
    if facts.trial is not None:
        not_fit.append("You need scripts or forms on a free site: free sites are plain HTML and CSS.")
    inner = (
        _section("compare", "The ways, compared", table)
        + _section("agentack", "How AgenTack does it", agentack)
        + _section("not-fit", "When AgenTack isn’t the right fit", _ul(not_fit))
        + _section("chatgpt", "What about ChatGPT?", f"<p>{escape(chatgpt_words(bool(facts.build_url)))}</p>\n")
        + _section("cost", "What AgenTack costs", _free_words(facts))
        + _section("more", "More ideas", _guide_links(skip=WAYS_PATH))
    )
    return _guide_page(
        facts, WAYS_PATH, WAYS_TITLE, WAYS_DESCRIPTION,
        "Ways to put an AI-made website online",
        # The answer to "How do I put an HTML file an AI wrote online?"
        "To put a web page an AI wrote online, it needs a host that gives it an address: a chat app’s own share "
        "link, a web host you upload it to, or AgenTack, which publishes it and gives you a live link. The table "
        "compares what each way needs.",
        inner,
        "Ways to publish an AI website",
    )


def mcp_page(facts: ProductFacts) -> bytes:
    """/agents/mcp (developers, the dark agent look): the hosted MCP server and its one
    tool. Only with an MCP URL. No script."""
    mcp = escape(facts.mcp_url)
    limits = (
        f"<li>Full accounts: up to {facts.max_sites_per_key} sites of up to {facts.max_files} files; one upload "
        f"{_mib(facts.max_body_bytes)}, one file {_mib(facts.max_file_bytes)}.</li>\n"
    )
    if facts.trial is not None:
        t = facts.trial.limits
        limits += (
            f"<li>Free accounts: {_plural(t.max_sites, 'site')}, {_plural(t.max_files, 'file')} and "
            f"{trial_rules.size_words(t.max_site_bytes)} per site, plain HTML and CSS.</li>\n"
        )
    body = (
        '<section class="hero hero-compact">\n<div class="hero-copy">\n'
        '<p class="eyebrow">For developers and agents</p>\n'
        "<h1>MCP server for publishing websites</h1>\n"
        f'<p class="hero-lead">The AgenTack MCP server gives any MCP client {MCP_TOOL_COUNT} tools to publish, '
        "update, rename, list and delete static sites and to check names and limits. "
        "<code>create_website</code> publishes HTML and CSS and returns the site’s live URL.</p>\n"
        "</div>\n</section>\n"
        '<section class="section" aria-labelledby="url-title">\n'
        '<h2 id="url-title">Server address</h2>\n'
        f"<p><code>{mcp}</code> (Streamable HTTP).</p>\n"
        f'<p>Find AgenTack on: <a href="{CLAUDE_DIRECTORY_URL}"{NEW_TAB}>Claude directory{NEW_TAB_MARK}</a> · '
        f'<a href="{GLAMA_CONNECTOR_URL}"{NEW_TAB}>AgenTack on Glama{NEW_TAB_MARK}</a></p>\n'
        "<p>Chat apps such as Claude sign in with an email link when you add the server. Developer tools send "
        "an API key in the <code>Authorization</code> header instead; the server keeps no key of its own.</p>\n"
        "</section>\n"
        '<section class="section" aria-labelledby="tools-title">\n'
        '<h2 id="tools-title">The tools</h2>\n'
        "<ul>\n"
        + "".join(f"<li><code>{name}</code>: {escape(line)}</li>\n" for name, line in mcp_tools())
        + "</ul>\n"
        "<p>Every tool that takes a site finds it by its id, its current name or its current URL. Errors come back "
        "as the API’s code and message.</p>\n"
        "</section>\n"
        '<section class="section" aria-labelledby="tool-title">\n'
        '<h2 id="tool-title">Publishing: create_website</h2>\n'
        "<p>It takes the site’s files and publishes them with the same limits and errors as "
        f'<code>POST /v1/sites</code> (see the <a href="{DOCS_PATH}#reference">API reference</a>). The reply '
        "carries the site’s live URL. The site is named after the page’s <code>&lt;title&gt;</code>, or "
        f'gets a random name (see <a href="{DOCS_PATH}#names">site names</a>).</p>\n'
        "</section>\n"
        '<section class="section" aria-labelledby="looks-title">\n'
        '<h2 id="looks-title">Making a site that looks finished</h2>\n'
        "<p>For agents building a site to publish here:</p>\n"
        "<ul>\n" + "".join(f"<li>{escape(line)}</li>\n" for line in site_guide()) + "</ul>\n"
        "</section>\n"
        '<section class="section" aria-labelledby="clients-title">\n'
        '<h2 id="clients-title">Add it to your client</h2>\n'
        f'<p>Claude app: follow the <a href="{CONNECT_PATH}#claude">steps to connect Claude</a>. Claude Code:</p>\n'
        f"<pre><code>{escape(mcp_add_command(facts.mcp_url))}</code></pre>\n"
        f'<p>Cursor, Gemini CLI and others: the configs are in the <a href="{DOCS_PATH}#mcp">API docs</a>.</p>\n'
        "</section>\n"
        '<section class="section" aria-labelledby="mcp-limits-title">\n'
        '<h2 id="mcp-limits-title">Limits</h2>\n'
        f"<ul>\n{limits}</ul>\n"
        "</section>\n"
        + agree_line(facts.legal)
    )
    seo = _seo(facts, MCP_PAGE_TITLE, MCP_PAGE_DESCRIPTION, MCP_PAGE_PATH)
    return render_page("MCP server", body, "link", seo=seo, footer=site_footer(facts.legal, apex=facts.apex, build=bool(facts.build_url))).encode("utf-8")


# --- /ai-website-builder: Build with AI, explained for search -------------------------------

# Search cluster A5 "AI website builder" ("AI website builder", "make a website with AI",
# "describe a website and get it built"): the tool itself, how it works and what it costs.
# Not the home page's cluster (A1, both ways to get a site online with a link) and not the
# result pages' (A2 /personal-website, A3 /cv-portfolio: what to ask for). Only with a build
# URL: without one there is no builder to describe, so the page is a 404 and never linked.
AI_BUILDER_TITLE = "AI Website Builder: Describe Your Site, Get a Live Link"
AI_BUILDER_DESCRIPTION = (
    "Describe the website you want in a chat. AgenTack's AI builder asks a few questions, writes it, "
    "checks it and publishes it with a live link. Free to start."
)
AI_BUILDER_H1 = "AI website builder"
# The answer an assistant can quote to "Can AI build me a website?" (the hero, word for word).
AI_BUILDER_ANSWER = (
    "Yes. Describe the website you want in AgenTack's chat: its AI builder asks a few questions, then "
    "writes, checks and publishes the site and gives you a live link, in about 5 to 10 minutes."
)
AI_BUILDER_STEPS = (
    "Describe the site in a sentence or two. You can add up to three photos or a logo.",
    "The builder asks a few questions about what you want.",
    "It plans the site, writes it, checks it and reviews it. You see a preview as it takes shape.",
    "You get the live address and a QR code to share it.",
)


def ai_builder_faq(facts: ProductFacts) -> tuple[tuple[str, str], ...]:
    """The page's questions: shown on it and in its FAQPage JSON-LD, the same text."""
    t = facts.trial
    lim = t.limits if t is not None else trial_rules.TrialLimits()
    own = (
        "Yes. Ask Claude or another AI agent for a site and to publish it with AgenTack; you get a live link "
        "the same way. The Connect page has the steps for Claude."
        if facts.mcp_url
        else "Yes. Ask your own AI agent for a site and to publish it with AgenTack; you get a live link the same way."
    )
    return (
        (
            "Is the AI website builder free?",
            f"You can start free: the Free plan is $0 and holds up to {_plural(lim.max_sites, 'site')} of static "
            f"HTML and CSS. {plans_words()}",
        ),
        (
            "How long does it take?",
            "A build takes about 5 to 10 minutes. You can leave the page and come back to it.",
        ),
        (
            "Do I need to know HTML?",
            "No. You describe the site in your own words, and the builder writes the HTML and CSS for you.",
        ),
        (
            "Can I change the site after it's built?",
            "Yes. Ask for changes in the same chat, like a new color or another section, and the builder makes them.",
        ),
        ("Can I use my own AI agent instead?", own),
    )


def ai_builder_page(facts: ProductFacts, updated: str) -> bytes:
    """/ai-website-builder (only with a build URL): what Build with AI does, for people who
    search for an AI website builder. Each fact is the code's or the settings': the steps and
    times are /build's, the plans are PLANS, the limits are the FAQ's own answers. No script but
    /header.js (via _answer_page); the start button is a link to /build."""
    faq_answers = dict(faq_items(facts))
    t = facts.trial
    steps = steps_ol((escape(step) for step in AI_BUILDER_STEPS), "step")
    demo = (
        '<figure class="builder-demo">\n'
        f'<a href="{DEMO_VIDEO_PATH}"><img src="{DEMO_POSTER_PATH}" width="1152" height="648" loading="lazy" '
        'decoding="async" alt="The Build with AI chat beside a finished bakery website, with a QR code and the '
        'site’s live address"></a>\n'
        f"<figcaption>Someone asks for a website for their bakery. The builder asks three questions, plans, "
        f'writes and checks the site, and publishes it with its own address and a QR code. '
        f'<a href="{DEMO_VIDEO_PATH}">Watch the {DEMO_SECONDS}-second video</a>.</figcaption>\n'
        "</figure>\n"
    )
    asks = (
        _prompt("A personal website with a short intro, what I do, and an email link to reach me.")
        + _prompt("A portfolio for my design work, with three projects and a way to contact me.")
        + _prompt("A website for my bakery: opening hours, the menu, and where to find us.")
        + _prompt("A page for my birthday party with the date, the place and an email link to reply.")
        + f'<p>More ideas: <a href="{PERSONAL_PATH}">a personal website</a> and '
        f'<a href="{CV_PATH}">a portfolio from your CV</a>.</p>\n'
    )
    plans = (
        f"<p>Start on the Free plan at $0. {escape(plans_words())} "
        f'See <a href="{PRICING_PATH}">the plans</a>.</p>\n'
        "<p>To build, sign in first; a free account is enough to start.</p>\n"
    )
    if t is not None:
        plans += f"<p>Just trying AgenTack? {escape(_guest_fact(t))}</p>\n"
    # The FAQ's own answers, word for word, so the two never disagree.
    limits = _ul(
        (
            "<strong>Files:</strong> " + escape(faq_answers["What files can I publish?"]),
            "<strong>Custom domains:</strong> " + escape(faq_answers["Can I use a custom domain?"]),
            "<strong>Search engines:</strong> " + escape(faq_answers["Do published sites show up in search engines?"]),
        )
    )
    inner = (
        _section("how", "How it works", steps + "<p>It takes about 5 to 10 minutes.</p>\n")
        + _section("demo", "See it build a bakery website", demo)
        + _section("ask", "What you can ask for", asks)
        + _section(
            "changes",
            "Changing the site later",
            "<p>Ask for changes in the same chat, like a new color or another section. The builder updates "
            "the site and you see it in the preview.</p>\n",
        )
        + _section("plans", "What it costs", plans)
        + _section("limits", "What it can’t do yet", limits)
    )
    hero = (
        '<section class="ag-app-hero">\n'
        f"<h1>{AI_BUILDER_H1}</h1>\n"
        f'<p class="ag-sub">{escape(AI_BUILDER_ANSWER)}</p>\n'
        f'<div class="hero-cta builder-cta"><a class="ag-pill ag-pill-navy hero-btn" href="{BUILD_PATH}">'
        "Start building</a></div>\n"
        "</section>\n"
    )
    howto = howto_ld(
        f"{facts.api}{AI_BUILDER_PATH}", "Build a website with AI", [escape(step) for step in AI_BUILDER_STEPS], "step"
    )
    return _answer_page(
        facts, AI_BUILDER_PATH, AI_BUILDER_TITLE, AI_BUILDER_DESCRIPTION, AI_BUILDER_H1, "", inner,
        ai_builder_faq(facts), updated, extra_ld=(howto,), hero=hero, crumb="AI website builder",
    )


# --- Pricing and Security: what it costs, and how sites are kept apart -------------------

PRICING_TITLE = "AgenTack Pricing: Free, Pro and Scale Plans Compared"
PRICING_TITLE_NO_GUEST = PRICING_TITLE
PRICING_DESCRIPTION = (
    "AgenTack plans: Free at $0, Pro at $9 a month and Scale at $19 a month, saving 20% or more when paid "
    "yearly. Sites, sizes and file types for each."
)
PRICING_DESCRIPTION_NO_GUEST = PRICING_DESCRIPTION

# The plans on /pricing: (key, name, monthly price, yearly price). The yearly price is ten
# whole dollars a month for twelve months ("Save 20%": $84 for $108, $180 for $228, so a saving of
# just over 20%); the card shows it per month. Prices only:
# there is no checkout, and the operator moves an account to a plan by hand.
PLANS = (("free", "Free", 0, 0), ("pro", "Pro", 9, 84), ("scale", "Scale", 19, 180))
# Scale isn't a key kind on the server yet: its limits are the published plan's.
SCALE_SITES, SCALE_FILES, SCALE_SITE_MIB = 30, 250, 25


def plan_offer(api: str, name: str, monthly: int, yearly: int) -> dict:
    """One plan from PLANS as a schema.org Offer: /pricing's Product and the home JSON-LD."""
    specs = [{"@type": "UnitPriceSpecification", "price": str(monthly), "priceCurrency": "USD",
              "unitCode": "MON", "billingDuration": "P1M"}]
    if yearly:
        specs.append({"@type": "UnitPriceSpecification", "price": str(yearly), "priceCurrency": "USD",
                      "unitCode": "ANN", "billingDuration": "P1Y"})
    return {"@type": "Offer", "name": name, "price": str(monthly), "priceCurrency": "USD",
            "priceSpecification": specs, "url": f"{api}{PRICING_PATH}"}


def _dollars(amount: float) -> str:
    """9 → "$9", 7.5 → "$7.50", 15.8333 → "$15.83"."""
    cents = round(amount * 100)
    return f"${cents // 100}" if cents % 100 == 0 else f"${cents // 100}.{cents % 100:02d}"
SECURITY_TITLE = "AgenTack Security: How Sites Are Kept Apart and Reported"
SECURITY_DESCRIPTION = (
    "How AgenTack keeps every published site in a sandbox, protects your account and API keys, blocks "
    "look-alike names, and how to report a harmful site."
)


def _answer_page(
    facts: ProductFacts,
    path: str,
    title: str,
    description: str,
    h1: str,
    sub: str,
    inner: str,
    faq: tuple[tuple[str, str], ...],
    updated: str,
    lead: str = "",
    extra_ld: tuple[dict, ...] = (),
    hero: str = "",
    crumb: str = "",
) -> bytes:
    """A people's page that answers one question: the guides' layout, plus its questions shown
    and in FAQPage JSON-LD (the same text), and a WebPage with its date. lead: a wide block
    between the hero and the text (the pricing cards). hero: replaces the plain hero (one with a
    button)."""
    faq_html = "".join(f"<h3>{escape(q)}</h3>\n<p>{escape(a)}</p>\n" for q, a in faq)
    body = (
        (hero or _hero_block(h1, sub))
        + lead
        + '<article class="legal guide">\n'
        + inner
        + _section("questions", "Questions", faq_html)
        + "</article>\n"
    )
    webpage = webpage_ld(facts, path, h1, description)
    webpage["dateModified"] = updated
    json_ld = (
        webpage,
        {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq
            ],
        },
        *extra_ld,
        breadcrumbs_ld(f"{facts.api}/", f"{facts.api}{path}", crumb or h1),
    )
    return _legal_page(facts, h1, _seo(facts, title, description, path, json_ld), body)


def _not_allowed_words() -> str:
    words = trial_rules.NOT_ALLOWED
    return ", ".join(words[:-1]) + " or " + words[-1]


def _plan_card(
    key: str, name: str, monthly: int, yearly: int, best_for: str, button: str, href: str,
    included: str, features: tuple[str, ...], tag: str = "",
) -> str:
    """One plan card. Paid plans carry both prices and both button links: .pr-m (monthly)
    shows by default, .pr-a (annual) only when the Annual radio is checked (ui.css, :has()).
    Without :has() or CSS, the monthly ones are what is read and followed."""
    title = f"plan-{key}-title"
    head = f'<p class="pr-tag">{escape(tag)}</p>\n' if tag else ""
    if monthly == 0:
        price = '<p class="pr-price"><span class="pr-amount">$0</span> <span class="pr-per">forever</span></p>\n'
        cta = f'<a class="pr-btn" href="{escape(href)}">{escape(button)}</a>\n'
    else:
        price = (
            f'<p class="pr-price pr-m"><span class="pr-amount">{_dollars(monthly)}</span> '
            '<span class="pr-per">/ mo</span></p>\n'
            f'<p class="pr-price pr-a"><span class="pr-amount">{_dollars(yearly / 12)}</span> '
            '<span class="pr-per">/ mo, billed yearly</span></p>\n'
        )
        cta = (
            f'<a class="pr-btn pr-m" href="{escape(href)}">{escape(button)}</a>\n'
            f'<a class="pr-btn pr-a" href="{escape(href)}&amp;billing=annual">{escape(button)}</a>\n'
        )
    items = "".join(f"<li>{f}</li>\n" for f in features)
    return (
        f'<li class="pr-card pr-{key}" aria-labelledby="{title}">\n{head}'
        f'<h3 class="pr-name" id="{title}">{escape(name)}</h3>\n'
        f'<p class="pr-for">{best_for}</p>\n'
        f"{price}{cta}"
        f'<p class="pr-inc">{escape(included)}</p>\n'
        f'<ul class="pr-feats">\n{items}</ul>\n'
        "</li>\n"
    )


def pricing_page(facts: ProductFacts, updated: str) -> bytes:
    """/pricing: three plans (Free, Pro, Scale) with a Monthly / Annual switch made of two
    radios and CSS (no script: the page's only script is /header.js). Free's and Pro's
    numbers come from the limits the API enforces (kept keys: the trial limits; standard
    keys: the API's); Scale isn't a key kind yet, so its numbers are the published plan's.
    There is no checkout: a plan button signs the visitor in with the choice (/login?plan=),
    and the dashboard asks them to send the request; the operator switches the account."""
    t = facts.trial
    contact = facts.legal.contact_email
    lim = t.limits if t is not None else trial_rules.TrialLimits()
    free_size = trial_rules.size_words(lim.max_site_bytes)
    free = _plan_card(
        "free", "Free", 0, 0, "Trying the platform &amp; permanent static sites", "Start free", LOGIN_PATH,
        "What's included:",
        (
            "Sign up with email",
            f"Up to {_plural(lim.max_sites, 'site')} ({free_size} each, {lim.max_files} files/site)",
            "Static HTML &amp; CSS",
            "Permanent hosting &amp; no demo bar",
            "Rename &amp; replace sites keeping URL",
        ),
    )
    pro = _plan_card(
        "pro", "Pro", 9, 84, "Interactive sites, forms &amp; full API access", "Choose Pro", f"{LOGIN_PATH}?plan=pro",
        "Everything in Free, plus:",
        (
            f"Up to {facts.max_sites_per_key} sites ({_mib(facts.max_body_bytes)} each, {facts.max_files} files/site)",
            "JavaScript, forms, SVGs &amp; iframes",
            "Full API file type support",
        ),
        tag="Most popular",
    )
    scale = _plan_card(
        "scale", "Scale", 19, 180, "Multi-site projects &amp; heavy workflows", "Choose Scale",
        f"{LOGIN_PATH}?plan=scale", "Everything in Pro, plus:",
        (
            f"Up to {SCALE_SITES} sites ({SCALE_SITE_MIB} MiB each, {SCALE_FILES} files/site)",
            # Not on the server yet: published at the operator's request (see the hand-over).
            "Custom domains &amp; higher rate limits",
            "Priority support",
        ),
    )
    notes = ""
    if t is not None:
        lasting = duration_words(t.ttl_minutes)[0]
        keep = ""
        if t.keep_enabled:
            keep = (
                f' <a href="{escape(facts.apex)}{APEX_KEEP_PATH}">Keep them by adding your email</a>.'
                if facts.apex
                else " Keep them by adding your email."
            )
        notes += (
            f'<p class="pr-note"><strong>Just trying it?</strong> Publish as a guest with no sign-up: guest sites '
            f"stay online for {escape(lasting)}.{keep}</p>\n"
        )
    if facts.build_url:
        notes += (
            f'<p class="pr-note"><strong>No website yet?</strong> <a href="{AI_BUILDER_PATH}">Our AI website '
            "builder</a> makes one from a description and publishes it.</p>\n"
        )
    custom = f"Contact us at {_mailto(contact)}." if contact else "Contact us."
    notes += f'<p class="pr-note"><strong>Need more than Scale?</strong> {custom}</p>\n'
    lead = (
        '<section class="pr-plans" aria-labelledby="plans-title">\n'
        '<h2 id="plans-title" class="visually-hidden">Plans</h2>\n'
        f'<div class="pr-notes">\n{notes}</div>\n'
        '<fieldset class="pr-switch">\n<legend class="visually-hidden">Billing period</legend>\n'
        '<input type="radio" name="billing" id="billing-monthly" value="monthly" checked>\n'
        '<label for="billing-monthly">Monthly</label>\n'
        '<input type="radio" name="billing" id="billing-annual" value="annual">\n'
        '<label for="billing-annual">Annual <span class="pr-save">Save 20%</span></label>\n'
        "</fieldset>\n"
        f'<ul class="pr-cards">\n{free}{pro}{scale}</ul>\n'
        '<p class="pr-fine">Prices in US dollars. There is no online checkout yet: choose a plan, sign in, and we '
        "switch your account and email you.</p>\n"
        "</section>\n"
    )
    how = (
        "<ol>\n"
        "<li>Choose Pro or Scale above, monthly or annual.</li>\n"
        "<li>Sign in, or make a free account with your email.</li>\n"
        "<li>Send the request the dashboard shows you"
        + (f" (it goes to {_mailto(contact)})" if contact else "")
        + ". We switch your account and email you when it's done.</li>\n"
        "</ol>\n"
        "<p>Your sites keep their addresses and your key stays the same. AgenTack never asks for card or "
        "payment details on this site.</p>\n"
    )
    inner = (
        _section("upgrade", "How upgrading works", how)
        + _section(
            "more",
            "More details",
            _ul(
                (
                    f'Every limit and error, for developers: the <a href="{DOCS_PATH}#limits-title">API reference</a>.',
                    f'How sites are kept apart and how to report one: <a href="{SECURITY_PATH}">Security</a>.',
                    f'The rules for using AgenTack: the <a href="{TERMS_PATH}">Terms</a>.',
                )
            ),
        )
    )
    sub = "Start free, then pick the plan that fits. Save 20% when you pay yearly."
    is_free = f"Yes. The Free plan is $0 forever: up to {_plural(lim.max_sites, 'site')} of static HTML and CSS, with no time limit."
    if t is not None:
        is_free += f" Guests can also try it with no sign-up; guest sites stay online for {duration_words(t.ttl_minutes)[0]}."
    faq = [
        ("Is AgenTack free?", is_free),
        (
            "How much do Pro and Scale cost?",
            "Pro is $9 a month, or $84 a year ($7 a month). Scale is $19 a month, or $180 a year ($15 a "
            "month). Paying yearly saves you 20%.",
        ),
        (
            "How do I upgrade?",
            "Choose a plan on this page and sign in. The dashboard then shows a request to send us; we switch your "
            "account to the plan and email you when it's done.",
        ),
        (
            "Do I need a credit card?",
            "No. There is no online checkout yet, and AgenTack takes no payment details on the site.",
        ),
        (
            "Do my sites keep their addresses when my account is upgraded?",
            "Yes. The upgrade changes the account's limits, not its sites or their addresses.",
        ),
        ("What if I need more than Scale?", "Contact us" + (f" at {contact}" if contact else "") + " and tell us what you need."),
    ]
    if t is not None:
        faq.append(
            (
                "What happens when the guest time ends?",
                f"Guest sites are removed {duration_words(t.ttl_minutes)[0]} after the guest key was made"
                + (", unless you keep them with your email first." if t.keep_enabled else "."),
            )
        )

    product = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "AgenTack",
        "description": PRICING_DESCRIPTION,
        "brand": {"@type": "Brand", "name": "AgenTack"},
        "offers": [plan_offer(facts.api, name, m, y) for _key, name, m, y in PLANS],
    }
    title, description = PRICING_TITLE, PRICING_DESCRIPTION
    return _answer_page(
        facts, PRICING_PATH, title, description, "Plans and pricing", sub, inner, tuple(faq), updated,
        lead=lead, extra_ld=(product,), crumb="Pricing",
    )


def security_page(facts: ProductFacts, updated: str, security_txt: bool = False) -> bytes:
    """/security: how sites are kept apart from AgenTack and from each other, how accounts and
    keys are protected, and how to report a site. Each claim is enforced by the code (the
    sites server's sandbox CSP, the key hashes, __Host- cookies, the name filter)."""
    from app.names import RELEASE_DAYS

    t = facts.trial
    sandbox = (
        "<p>Every file of a published site is served with a <code>sandbox</code> Content Security Policy. Its "
        "pages run in an opaque origin: they can't read cookies or browser storage, and they can't reach AgenTack "
        "or other sites as themselves.</p>\n"
    )
    if facts.sites_domain:
        sandbox += (
            f"<p>Each site also has its own address under <code>{escape(facts.sites_domain)}</code>, so every site is "
            "its own origin in the browser.</p>\n"
        )
    sandbox += (
        "<p>The server that shows sites can only read their files. It never sees the database or your account.</p>\n"
    )
    account = (
        "<p>API keys are stored only as SHA-256 hashes and never written to logs. A key is shown once, when it's "
        "made: AgenTack can't show it again.</p>\n"
        "<p>Sign-in cookies use the <code>__Host-</code> prefix, so they belong to AgenTack's own address alone, "
        "and every change to your account or sites must come from AgenTack's own pages.</p>\n"
    )
    inner = _section("sandbox", "Every site runs in a sandbox", sandbox) + _section(
        "account", "Your account and keys", account
    )
    if t is not None:
        inner += _section(
            "free",
            "Free sites follow stricter rules",
            f"<p>Free sites can't use {escape(_not_allowed_words())}. Uploads that contain them are refused, and "
            "the browser is told to block them as well. Free sites carry a small “Demo site” bar and stay "
            "out of search engines.</p>\n",
        )
    inner += _section(
        "names",
        "Names that imitate others are blocked",
        "<p>Every new site name is checked against a list of brands, banks, sign-in and payment words and "
        "offensive terms, with look-alike digits read as letters. A deleted site's name is held for "
        f"{RELEASE_DAYS} days, so nobody else can put a different site at an address people still have.</p>\n",
    )
    abuse = facts.legal.abuse_email
    if abuse:
        report = (
            f"<p>Email {_mailto(abuse)} with the site's address and what's wrong with it. AgenTack's operator can "
            "take a site down at once; its name is then held from its owner too, so the same site can't come "
            "straight back at the same address.</p>\n"
            "<p>Found a security problem in AgenTack itself? Write to the same address"
            + (f', also listed in <a href="{SECURITY_TXT_PATH}">security.txt</a>' if security_txt else "")
            + ".</p>\n"
        )
        how_report = f"Email {abuse} with the site's address and what's wrong with it."
    else:
        report = (
            f'<p>Contact AgenTack\'s operator through the <a href="{ABOUT_PATH}">About</a> page with the site\'s '
            "address and what's wrong with it. The operator can take a site down at once.</p>\n"
        )
        how_report = "Contact AgenTack's operator through the About page with the site's address."
    inner += _section("report", "Report a site or a security problem", report)
    inner += _section(
        "more",
        "More details",
        _ul(
            (
                f'What AgenTack collects and why: the <a href="{PRIVACY_PATH}">Privacy Policy</a>.',
                f'What may be published: the <a href="{TERMS_PATH}">Terms</a>.',
                f'What each account can do: <a href="{PRICING_PATH}">Pricing</a>.',
            )
        ),
    )
    faq = (
        (
            "Can a site published on AgenTack read my AgenTack sign-in?",
            "No. Sites run in a sandbox with no access to cookies, and AgenTack's sign-in cookies belong to "
            "AgenTack's own address alone.",
        ),
        (
            "Can a site run JavaScript?",
            "Sites in full accounts can, inside the sandbox. Free sites can't."
            if t is not None
            else "Yes, inside the sandbox, which keeps it away from AgenTack and from other sites.",
        ),
        ("How do I report a phishing site?", how_report),
        (
            "Can AgenTack see my API key?",
            "Only while a request uses it. AgenTack keeps a hash of each key, never the key, and never logs it.",
        ),
    )
    return _answer_page(
        facts,
        SECURITY_PATH,
        SECURITY_TITLE,
        SECURITY_DESCRIPTION,
        "Security at AgenTack",
        "Anyone can publish a site here, so every site is kept apart from AgenTack and from the others, and a "
        "harmful one can be reported and taken down.",
        inner,
        faq,
        updated,
        crumb="Security",
    )


# --- The guest hop: sites.agentack.site/guest ---------------------------------------------

GUEST_PATH = "/guest"
GUEST_SCRIPT = "/guest.js"

# The AgenTack logo, drawn part by part so the page can move it while it waits: the A, the
# swoosh sweeping up, the circuit traces lighting in turn, the T settling. CSS only; still
# for people who ask for reduced motion.
_GUEST_LOGO = """<svg class="mark" viewBox="0 0 1240 360" role="img" aria-label="AgenTack">
<defs>
<linearGradient id="g-swoosh" x1="38" y1="294" x2="340" y2="88" gradientUnits="userSpaceOnUse">
<stop offset="0" stop-color="#1B2F4E"/><stop offset="1" stop-color="#1FA2A6"/>
</linearGradient>
<clipPath id="g-t-right"><rect x="306" y="0" width="200" height="360"/></clipPath>
</defs>
<path class="m-a" d="M20 290 L140 40 L260 290 L212 290 L140 140 L68 290 Z" fill="#1B2F4E"/>
<path class="m-swoosh" d="M30 296 C150 268 252 186 346 84 C282 214 196 282 124 296 Z" fill="url(#g-swoosh)"/>
<g class="m-traces" fill="none" stroke="#7FE6EA" stroke-width="2.5" stroke-linecap="round">
<path d="M92 280 L138 262 L150 250 L196 230"/><path d="M212 214 L250 186 L262 186 L292 150"/>
<path d="M250 150 L268 139"/><path d="M286 160 L300 151"/>
</g>
<g class="m-dots" fill="#9BF3F6">
<circle cx="92" cy="280" r="4.5"/><circle cx="196" cy="230" r="4.5"/><circle cx="212" cy="214" r="4"/><circle cx="292" cy="150" r="4.5"/>
</g>
<g class="m-t">
<path d="M240 168 H394 L382 200 H331 V262 L306 332 L281 262 V200 H240 Z" fill="#1B2F4E"/>
<path d="M240 168 H394 L382 200 H331 V262 L306 332 L281 262 V200 H240 Z" fill="#1FA2A6" clip-path="url(#g-t-right)"/>
</g>
<text class="m-word" x="440" y="290" font-family="Montserrat, Poppins, 'Helvetica Neue', Arial, sans-serif" font-size="176" font-weight="700" letter-spacing="-2"><tspan fill="#1B2F4E">Agen</tspan><tspan fill="#1FA2A6">Tack</tspan></text>
</svg>"""

_GUEST_STYLE = """
:root { color-scheme: light; --navy: #1b2f4e; --teal-ink: #0d6e72; --muted: #4a5a70; --bg: #f4f8f8;
  --danger: #b42318; --danger-bg: #fdeceb; --danger-border: #f2b8b2;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1.5rem;
  background: radial-gradient(60% 50% at 50% 55%, rgba(127, 230, 234, 0.35), transparent 70%), var(--bg);
  color: var(--navy); }
main { width: min(28rem, 100%); text-align: center; }
.mark { display: block; width: min(16rem, 80vw); height: auto; margin: 0 auto 1.75rem; overflow: visible; }
.status { margin: 0; min-height: 1.6em; font-size: 1.125rem; font-weight: 600; }
.hint { margin: 0.5rem 0 0; color: var(--muted); font-size: 0.9375rem; }
.error { margin: 1rem 0 0; padding: 0.75rem 1rem; border: 1px solid var(--danger-border); border-radius: 12px;
  background: var(--danger-bg); color: var(--danger); font-weight: 600; }
button { margin-top: 1rem; padding: 0.7rem 1.5rem; border: 0; border-radius: 999px; background: var(--navy);
  color: #fff; font: inherit; font-weight: 600; cursor: pointer; }
button:hover { background: #0f1e35; }
button:focus-visible { outline: 3px solid var(--teal-ink); outline-offset: 2px; }
a { color: var(--teal-ink); font-weight: 600; }
[hidden] { display: none !important; }
.m-a, .m-swoosh, .m-traces path, .m-dots circle, .m-t, .m-word { transform-box: fill-box; }
/* The entrance (once, about 1.2 s): the A rises, the swoosh sweeps out from its corner, the
   traces draw, the dots pop on in turn, the T drops in, the wordmark fades in. */
.m-a { transform-origin: 50% 100%; animation: rise 0.45s cubic-bezier(0.2, 0.8, 0.2, 1) both; }
.m-swoosh { transform-origin: 0% 100%; animation: sweep-in 0.55s cubic-bezier(0.2, 0.8, 0.2, 1) 0.15s both; }
.m-traces path { stroke-dasharray: 140; animation: draw 0.5s ease-out 0.45s both; }
.m-dots circle { transform-origin: 50% 50%; animation: pop 0.3s cubic-bezier(0.3, 1.6, 0.5, 1) both; }
.m-dots circle:nth-child(1) { animation-delay: 0.6s; }
.m-dots circle:nth-child(2) { animation-delay: 0.7s; }
.m-dots circle:nth-child(3) { animation-delay: 0.8s; }
.m-dots circle:nth-child(4) { animation-delay: 0.9s; }
.m-t { transform-origin: 50% 0%; animation: drop 0.5s cubic-bezier(0.3, 1.4, 0.5, 1) 0.5s both; }
.m-word { animation: fade 0.5s ease-out 0.75s both; }
/* Then, while it waits: light runs along the traces, the dots blink in turn and the swoosh
   breathes. */
.is-waiting .m-swoosh { animation: sweep-in 0.55s cubic-bezier(0.2, 0.8, 0.2, 1) 0.15s both,
  breathe 1.6s ease-in-out 1.2s infinite; }
.is-waiting .m-traces path { stroke-dasharray: 18 40; stroke-width: 4;
  animation: draw 0.5s ease-out 0.45s both, flow 1.1s linear 1.2s infinite; }
.is-waiting .m-dots circle { animation: pop 0.3s cubic-bezier(0.3, 1.6, 0.5, 1) both, blink 1.2s ease-in-out infinite; }
.is-waiting .m-dots circle:nth-child(1) { animation-delay: 0.6s, 1.2s; }
.is-waiting .m-dots circle:nth-child(2) { animation-delay: 0.7s, 1.5s; }
.is-waiting .m-dots circle:nth-child(3) { animation-delay: 0.8s, 1.8s; }
.is-waiting .m-dots circle:nth-child(4) { animation-delay: 0.9s, 2.1s; }
@keyframes rise { from { opacity: 0; transform: translateY(40%); } to { opacity: 1; transform: none; } }
@keyframes sweep-in { from { opacity: 0; transform: scale(0.1); } to { opacity: 1; transform: none; } }
@keyframes draw { from { stroke-dashoffset: 140; } to { stroke-dashoffset: 0; } }
@keyframes pop { from { opacity: 0; transform: scale(0); } to { opacity: 1; transform: none; } }
@keyframes drop { from { opacity: 0; transform: translateY(-60%); } to { opacity: 1; transform: none; } }
@keyframes fade { from { opacity: 0; transform: translateX(-3%); } to { opacity: 1; transform: none; } }
@keyframes breathe { 0%, 100% { opacity: 1; transform: none; } 50% { opacity: 0.55; transform: scale(0.9); } }
@keyframes flow { from { stroke-dashoffset: 58; } to { stroke-dashoffset: 0; } }
@keyframes blink { 0%, 100% { opacity: 1; transform: none; } 50% { opacity: 0.25; transform: scale(1.6); } }
@media (prefers-reduced-motion: reduce) { .mark * { animation: none !important; } }

"""


def guest_page(api_base_url: str, turnstile_site_key: str, trial_minutes: int = 60) -> bytes:
    """The light hop behind the people's "Try as a guest": the moving logo and one line of
    status while /guest.js runs the bot check and makes the free key, then straight back to
    the people's dashboard. On a failure: the error and Try again. Fixed markup, never user
    content; its own CSP (sites/main.py) lets in /guest.js, Turnstile and the API only."""
    api = escape(api_base_url.rstrip("/"))
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex">\n'
        "<title>Setting up your guest account · AgenTack</title>\n"
        '<link rel="icon" href="/agentack-favicon.svg" type="image/svg+xml">\n'
        f"<style>{_GUEST_STYLE}</style>\n"
        f'<script src="{GUEST_SCRIPT}" defer></script>\n'
        "</head>\n<body>\n"
        f'<main id="guest" class="is-waiting" data-api="{api}" data-sitekey="{escape(turnstile_site_key)}">\n'
        f"{_GUEST_LOGO}\n"
        '<p id="guest-status" class="status" role="status" aria-live="polite">Setting up your guest account…</p>\n'
        # The real guest time, as the sign-in card says it (not a fixed "an hour").
        f'<p class="hint">No sign-up: your guest sites stay online for {duration_words(trial_minutes)[0]}, '
        "then you can keep them.</p>\n"
        '<p id="guest-error" class="error" role="alert" hidden></p>\n'
        '<button type="button" id="guest-retry" hidden>Try again</button>\n'
        '<div id="guest-widget"></div>\n'
        f'<noscript><p class="error">This page needs JavaScript. <a href="{api}/login">Back to sign-in</a></p></noscript>\n'
        "</main>\n</body>\n</html>\n"
    ).encode("utf-8")

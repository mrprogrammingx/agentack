"""Shared UI: the stylesheet, the logo mark and a helper that renders a full HTML page.

Stdlib only (no web framework, no DB), so both servers can import it. Static assets are
read from disk once, at import; nothing is read per request.
"""

from __future__ import annotations

import hashlib
import html
import json
from dataclasses import dataclass, field
from pathlib import Path

_HERE = Path(__file__).parent

UI_CSS: str = (_HERE / "ui.css").read_text(encoding="utf-8")
UI_CSS_BYTES: bytes = UI_CSS.encode("utf-8")
DASHBOARD_JS_BYTES: bytes = (_HERE / "dashboard.js").read_bytes()
BUILD_JS_BYTES: bytes = (_HERE / "build.js").read_bytes()
COMPOSE_JS_BYTES: bytes = (_HERE / "compose.js").read_bytes()
QR_JS_BYTES: bytes = (_HERE / "qr.js").read_bytes()
HOME_JS_BYTES: bytes = (_HERE / "home.js").read_bytes()
GUEST_JS_BYTES: bytes = (_HERE / "guest.js").read_bytes()
ANALYTICS_JS_BYTES: bytes = (_HERE / "analytics.js").read_bytes()
# The AgenTack header's sign-in state (header.js): every API page with that header loads it
# in <head>, not deferred, so the first paint already has the right buttons.
HEADER_JS_BYTES: bytes = (_HERE / "header.js").read_bytes()
HEADER_SCRIPT = "/header.js"
# Pages load it as HEADER_JS_URL, versioned by its bytes and cached for a year: a blocking
# script that every page view had to fetch again would hold up the first paint. A new
# header.js gets a new URL. The plain /header.js stays no-store.
HEADER_JS_VERSION = hashlib.sha256(HEADER_JS_BYTES).hexdigest()[:16]
HEADER_JS_URL = f"{HEADER_SCRIPT}?v={HEADER_JS_VERSION}"
ANALYTICS_SCRIPT = "/static/analytics.js"


@dataclass(frozen=True)
class Analytics:
    """What a page tells /static/analytics.js. Empty ga_id: no analytics at all.
    ga_only (the dashboard): GA4 page views only, never Clarity. The footer (with its
    Privacy link, always /privacy) is pages.site_footer()."""

    ga_id: str = ""
    clarity_id: str = ""

    @classmethod
    def from_settings(cls, settings) -> Analytics:
        return cls(settings.ga_id, settings.clarity_id)

    @property
    def enabled(self) -> bool:
        return bool(self.ga_id)

    def script_tag(self, ga_only: bool = False) -> str:
        if not self.ga_id:
            return ""
        attrs = f' data-ga-id="{html.escape(self.ga_id)}"'
        if self.clarity_id and not ga_only:
            attrs += f' data-clarity-id="{html.escape(self.clarity_id)}"'
        return f'<script src="{ANALYTICS_SCRIPT}"{attrs} defer></script>\n'


NO_ANALYTICS = Analytics()

# CSP sources the analytics pages add. Users' sites never get any of these.
GA_SCRIPT_SRC = ("https://www.googletagmanager.com",)
GA_CONNECT_SRC = (
    "https://www.googletagmanager.com",
    "https://*.google-analytics.com",
    "https://*.google.com",
)
GA_IMG_SRC = ("https://www.googletagmanager.com", "https://*.google-analytics.com")
CLARITY_SRC = ("https://*.clarity.ms", "https://c.bing.com")


def analytics_sources(analytics: Analytics, ga_only: bool = False) -> dict[str, str]:
    """Extra CSP sources per directive (script-src, connect-src, img-src) as
    " host host" strings; empty strings when analytics is off."""
    if not analytics.enabled:
        return {"script-src": "", "connect-src": "", "img-src": ""}
    clarity = CLARITY_SRC if analytics.clarity_id and not ga_only else ()
    return {
        "script-src": "".join(" " + h for h in GA_SCRIPT_SRC + clarity),
        "connect-src": "".join(" " + h for h in GA_CONNECT_SRC + clarity),
        "img-src": "".join(" " + h for h in GA_IMG_SRC + clarity),
    }

# The header logo every page without its own header shows: the real AgenTack logo
# (brand/agentack-logo.png, served at the root of both hosts), and on a device in dark mode
# the white-lettered one (agentack-logo-dark.png), as those pages turn dark too. On a
# site's own host "/" is that site, so there the images come from the AgenTack home the
# header links to.
LOGO_PATH = "/agentack-logo.png"
LOGO_DARK_PATH = "/agentack-logo-dark.png"


def logo_img(home_href: str = "/") -> str:
    base = home_href.rstrip("/") if home_href.startswith(("http://", "https://")) else ""
    return (
        f'<picture><source srcset="{html.escape(base + LOGO_DARK_PATH)}" media="(prefers-color-scheme: dark)">'
        f'<img class="brand-logo" src="{html.escape(base + LOGO_PATH)}" alt="AgenTack" width="126" height="36">'
        "</picture>"
    )

# The favicon: AgenTack's simplified mark (no circuit traces, so it stays sharp at 16 px),
# its own small document with fixed colours. It is served at real root URLs (/favicon.svg,
# /favicon.png, /favicon.ico, /apple-touch-icon.png) on both hosts, because search engines
# ignore data: URI favicons, and /favicon.ico is also what a site without its own icon gets.
# The small PNG and ICO files in icons/ are drawn from it by scripts/make_favicons.py; the
# apple-touch icons and the social card come from the logo originals (brand/originals/)
# by scripts/make_og_image.py.
_FAVICON_SVG = (_HERE / "brand" / "agentack-favicon.svg").read_text()
_ICONS = _HERE / "icons"
# Root path -> (body, content type). Served with a long public cache on both hosts.
FAVICONS: dict[str, tuple[bytes, str]] = {
    "/favicon.svg": (_FAVICON_SVG.encode(), "image/svg+xml"),
    "/favicon.png": ((_ICONS / "favicon.png").read_bytes(), "image/png"),
    "/favicon.ico": ((_ICONS / "favicon.ico").read_bytes(), "image/x-icon"),
    "/apple-touch-icon.png": ((_ICONS / "apple-touch-icon.png").read_bytes(), "image/png"),
    # The AgenTack brand marks. The header shows agentack-logo.png: the real logo with a
    # transparent background, drawn from brand/originals/ by scripts/make_og_image.py. The
    # SVG is an older hand-drawn approximation, kept until a traced vector master replaces it.
    "/agentack-logo.png": ((_HERE / "brand" / "agentack-logo.png").read_bytes(), "image/png"),
    "/agentack-logo-dark.png": ((_HERE / "brand" / "agentack-logo-dark.png").read_bytes(), "image/png"),
    "/agentack-logo.svg": ((_HERE / "brand" / "agentack-logo-light.svg").read_bytes(), "image/svg+xml"),
    "/agentack-favicon.svg": ((_HERE / "brand" / "agentack-favicon.svg").read_bytes(), "image/svg+xml"),
    # PNG copies of the brand mark: Google shows a favicon whose size is a multiple of 48px
    # more reliably as PNG than as SVG (icon-192, from the SVG by scripts/make_favicons.py),
    # and phones use the apple-touch-icon on the home screen (the full mark, by
    # scripts/make_og_image.py).
    "/agentack-icon-192.png": ((_ICONS / "agentack-icon-192.png").read_bytes(), "image/png"),
    "/agentack-apple-touch-icon.png": ((_ICONS / "agentack-apple-touch-icon.png").read_bytes(), "image/png"),
}
# Logos of the apps people connect AgenTack to, served at /clients/<name>.svg. Optional:
# without the file in app/ui/brand/clients/, the "Add to …" button shows no logo.
# ChatGPT (OpenAI), Gemini, Cursor and VS Code's card (GitHub Copilot) are Simple Icons
# (simpleicons.org, CC0) in each brand's colour; the marks stay their owners' trademarks.
_CLIENTS = _HERE / "brand" / "clients"
CLIENT_LOGOS: dict[str, str] = {
    name: f"/clients/{name}.svg" for name in ("claude", "chatgpt", "gemini", "cursor", "vscode") if (_CLIENTS / f"{name}.svg").is_file()
}
for _name, _path in CLIENT_LOGOS.items():
    FAVICONS[_path] = ((_CLIENTS / f"{_name}.svg").read_bytes(), "image/svg+xml")
FAVICON_CACHE = "public, max-age=604800"
# Every page links the AgenTack icons by their agentack-* names. /favicon.svg, .png and
# .ico are the same mark, but browsers kept the old orange icon at those addresses for up
# to a week (FAVICON_CACHE), so pages name files no browser has an old copy of.
FAVICON_LINKS = (
    '<link rel="icon" href="/agentack-favicon.svg" type="image/svg+xml">',
    '<link rel="icon" href="/agentack-icon-192.png" sizes="192x192" type="image/png">',
    '<link rel="apple-touch-icon" href="/agentack-apple-touch-icon.png">',
)

# The social preview card (1200 x 630): the logo and the home page's line, drawn from the
# logo originals by scripts/make_og_image.py.
# Served by the API host at OG_IMAGE_PATH; pages point at it with an absolute URL.
OG_IMAGE_PATH = "/og-image.png"
OG_IMAGE_BYTES: bytes = (_ICONS / "og-image.png").read_bytes()
# The home page's demo video (demo-video/ in the repository makes it): the 58-second walk
# through /build with music and a closing voice, web-sized (H.264 Main, AAC), and the frame
# shown before it plays. Served by the API host with Range support, since Safari asks for
# video in pieces.
_MEDIA = _HERE / "media"
DEMO_VIDEO_PATH = "/agentack-demo.mp4"
DEMO_VIDEO_BYTES: bytes = (_MEDIA / "agentack-demo.mp4").read_bytes()
DEMO_POSTER_PATH = "/agentack-demo-poster.jpg"
DEMO_POSTER_BYTES: bytes = (_MEDIA / "agentack-demo-poster.jpg").read_bytes()
# The same frame at the video's own 1920 px, for wide or high-density screens (a srcset
# picks it), where the 1152 px poster looks soft.
DEMO_POSTER_LARGE_PATH = "/agentack-demo-poster-1920.jpg"
DEMO_POSTER_LARGE_BYTES: bytes = (_MEDIA / "agentack-demo-poster-1920.jpg").read_bytes()
# The same walk cut for phones (1080 x 1920, also with sound): narrow screens get it (a
# <source media> in pages._demo_video), and its poster, also without captions.
DEMO_VERTICAL_PATH = "/agentack-demo-vertical.mp4"
DEMO_VERTICAL_BYTES: bytes = (_MEDIA / "agentack-demo-vertical.mp4").read_bytes()
DEMO_VERTICAL_POSTER_PATH = "/agentack-demo-vertical-poster.jpg"
DEMO_VERTICAL_POSTER_BYTES: bytes = (_MEDIA / "agentack-demo-vertical-poster.jpg").read_bytes()
DEMO_SECONDS = 58
OG_IMAGE_SIZE = (1200, 630)
OG_IMAGE_ALT = "The AgenTack logo with the line Build a website by describing it"
SITE_NAME = "AgenTack"

CSS_MODES = ("inline", "link")


@dataclass(frozen=True)
class Seo:
    """Search and social metadata for one indexable page.

    title is the whole <title> (no " · AgenTack" suffix is added); canonical and image
    are absolute URLs built from the configured base URLs. json_ld objects are written as
    <script type="application/ld+json"> data blocks: browsers never execute them, so the
    API pages' CSP (script-src 'self') is unaffected."""

    title: str
    description: str
    canonical: str
    image: str
    json_ld: tuple[dict, ...] = field(default=())
    og_type: str = "website"
    image_alt: str = OG_IMAGE_ALT

    def head_tags(self) -> list[str]:
        e = html.escape
        width, height = OG_IMAGE_SIZE
        tags = [
            f'<meta name="description" content="{e(self.description)}">',
            f'<link rel="canonical" href="{e(self.canonical)}">',
            f'<meta property="og:type" content="{e(self.og_type)}">',
            f'<meta property="og:site_name" content="{SITE_NAME}">',
            f'<meta property="og:title" content="{e(self.title)}">',
            f'<meta property="og:description" content="{e(self.description)}">',
            f'<meta property="og:url" content="{e(self.canonical)}">',
            f'<meta property="og:image" content="{e(self.image)}">',
            f'<meta property="og:image:width" content="{width}">',
            f'<meta property="og:image:height" content="{height}">',
            f'<meta property="og:image:alt" content="{e(self.image_alt)}">',
            '<meta name="twitter:card" content="summary_large_image">',
            f'<meta name="twitter:title" content="{e(self.title)}">',
            f'<meta name="twitter:description" content="{e(self.description)}">',
            f'<meta name="twitter:image" content="{e(self.image)}">',
            f'<meta name="twitter:image:alt" content="{e(self.image_alt)}">',
        ]
        tags += [f'<script type="application/ld+json">{json_ld(obj)}</script>' for obj in self.json_ld]
        return tags


def json_ld(obj: dict) -> str:
    """JSON for a <script> data block: <, > and & escaped so no value can end the block."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_page(
    title: str,
    body_html: str,
    css_mode: str,
    *,
    noindex: bool = False,
    scripts: tuple[str, ...] = (),
    home_href: str = "/",
    analytics: Analytics = NO_ANALYTICS,
    ga_only: bool = False,
    footer: str = "",
    seo: Seo | None = None,
    header_html: str | None = None,
    favicon_links: tuple[str, ...] = FAVICON_LINKS,
    body_class: str = "",
) -> str:
    """Return a complete HTML document.

    title is escaped here; body_html is trusted markup (callers escape what they put in).
    css_mode "inline" embeds the stylesheet in <style> (sites server); "link" points at
    /ui.css (API server, whose CSP forbids inline styles). scripts are same-origin paths,
    loaded with <script src defer>. analytics adds /static/analytics.js at the end of
    <body> (ga_only: GA4 without Clarity); footer is the page's <footer> markup (trusted,
    from pages.site_footer); users' sites never get one.
    seo adds description, canonical, Open Graph, Twitter and JSON-LD tags, and its title
    replaces "<title> · AgenTack".
    """
    if css_mode not in CSS_MODES:
        raise ValueError(f"css_mode must be one of {CSS_MODES}, not {css_mode!r}")
    if css_mode == "inline":
        css = f"<style>\n{UI_CSS}</style>"
    else:
        css = '<link rel="stylesheet" href="/ui.css">'
    head = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
    ]
    if noindex:
        head.append('<meta name="robots" content="noindex">')
    full_title = seo.title if seo else f"{title} · AgenTack"
    head += [
        f"<title>{html.escape(full_title)}</title>",
        *(seo.head_tags() if seo else ()),
        *favicon_links,
        css,
    ]
    # Only on the API host ("link"): the sites host inlines this page and has no header.js,
    # and its header never knows the sign-in (another site), so it stays signed out.
    if css_mode == "link" and header_html is not None and 'class="ag-header"' in header_html:
        head.append(f'<script src="{html.escape(HEADER_JS_URL)}"></script>')
    head += [f'<script src="{html.escape(src)}" defer></script>' for src in scripts]
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n" + "\n".join(head) + "\n</head>\n"
        + "<body"
        + (f' class="{html.escape(body_class)}"' if body_class else "")
        + (' data-analytics="ga-only"' if ga_only and analytics.enabled else "")
        + ">\n"
        + (
            header_html
            if header_html is not None
            else '<header class="site-header">'
            f'<a class="brand" href="{html.escape(home_href)}">{logo_img(home_href)}</a>'
            "</header>\n"
        )
        + f"<main>\n{body_html}\n</main>\n"
        + footer
        + analytics.script_tag(ga_only)
        + "</body>\n"
        "</html>\n"
    )

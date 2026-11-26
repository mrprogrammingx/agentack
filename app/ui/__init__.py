"""Shared UI: the stylesheet, the logo mark and a helper that renders a full HTML page.

Stdlib only (no web framework, no DB), so both servers can import it. Static assets are
read from disk once, at import; nothing is read per request.
"""

from __future__ import annotations

import html
from pathlib import Path
from urllib.parse import quote

_HERE = Path(__file__).parent

UI_CSS: str = (_HERE / "ui.css").read_text(encoding="utf-8")
UI_CSS_BYTES: bytes = UI_CSS.encode("utf-8")
DASHBOARD_JS_BYTES: bytes = (_HERE / "dashboard.js").read_bytes()
HOME_JS_BYTES: bytes = (_HERE / "home.js").read_bytes()

# The logo mark: a rounded square with a chevron. Colours come from the page's CSS
# variables (.logo-bg / .logo-fg), so it follows light and dark mode; the stylesheet
# draws the chevron once on load unless reduced motion is asked for.
LOGO_SVG = (
    '<svg class="logo" viewBox="0 0 32 32" width="28" height="28" aria-hidden="true" focusable="false">'
    '<rect class="logo-bg" width="32" height="32" rx="8"/>'
    '<path class="logo-fg" d="M12.5 9l7 7-7 7"/>'
    "</svg>"
)

# The favicon is its own small document, so it carries fixed colours. As a data: URI,
# browsers never request /favicon.ico.
_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    '<rect width="32" height="32" rx="8" fill="#c2410c"/>'
    '<path d="M12.5 9l7 7-7 7" fill="none" stroke="#fbf6ec" stroke-width="3.2" '
    'stroke-linecap="round" stroke-linejoin="round"/>'
    "</svg>"
)
FAVICON_HREF = "data:image/svg+xml," + quote(_FAVICON_SVG, safe="")

CSS_MODES = ("inline", "link")


def render_page(
    title: str,
    body_html: str,
    css_mode: str,
    *,
    noindex: bool = False,
    scripts: tuple[str, ...] = (),
    home_href: str = "/",
) -> str:
    """Return a complete HTML document.

    title is escaped here; body_html is trusted markup (callers escape what they put in).
    css_mode "inline" embeds the stylesheet in <style> (sites server); "link" points at
    /ui.css (API server, whose CSP forbids inline styles). scripts are same-origin paths,
    loaded with <script src defer>.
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
    head += [
        f"<title>{html.escape(title)} · AgentPages</title>",
        f'<link rel="icon" href="{html.escape(FAVICON_HREF)}">',
        css,
    ]
    head += [f'<script src="{html.escape(src)}" defer></script>' for src in scripts]
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n" + "\n".join(head) + "\n</head>\n"
        "<body>\n"
        '<header class="site-header">'
        f'<a class="brand" href="{html.escape(home_href)}">{LOGO_SVG}<span>AgentPages</span></a>'
        "</header>\n"
        f"<main>\n{body_html}\n</main>\n"
        "</body>\n"
        "</html>\n"
    )

"""The HTML pages, built once as bytes. Stdlib only.

Error pages are static: they never contain anything from the request.
"""

from __future__ import annotations

from app.ui import render_page


def _error_page(code: int, title: str, message: str, extra: str = "") -> bytes:
    body = (
        f'<p class="big" aria-hidden="true">{code}</p>\n'
        f"<h1>{title}</h1>\n"
        f"<p>{message}</p>\n"
        f"{extra}"
        '<p><a class="button" href="/">Go to AgentPages home</a></p>'
    )
    return render_page(title, body, "inline", noindex=True).encode("utf-8")


# Sites server: one body for every kind of miss, byte-identical whatever the cause.
SITES_404 = _error_page(
    404,
    "Page not found",
    "This page doesn’t exist, or the site it belonged to was removed.",
    '<p class="muted">Following a link to a folder? Folder links need a trailing slash, '
    "like <code>/s/your-site/docs/</code>.</p>\n",
)
SITES_405 = _error_page(
    405,
    "Method not allowed",
    "This address only answers GET and HEAD requests.",
)
SITES_500 = _error_page(
    500,
    "Something went wrong",
    "The server hit an unexpected error. Please try again in a moment.",
)

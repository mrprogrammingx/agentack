"""The HTML pages, built once as bytes. Stdlib only.

Error pages are static: they never contain anything from the request.
"""

from __future__ import annotations

from collections.abc import Iterable
from html import escape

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


def sites_landing(api_base_url: str, sites_base_url: str) -> bytes:
    """The sites server's home page. Built once at app creation; no JavaScript."""
    api = escape(api_base_url.rstrip("/"))
    sites = escape(sites_base_url.rstrip("/"))
    example = (
        f"curl -X POST {api}/v1/sites \\\n"
        '  -H "Authorization: Bearer $AGENTPAGES_API_KEY" \\\n'
        '  -H "Content-Type: application/json" \\\n'
        "  -d '{\"files\":[{\"path\":\"index.html\",\"content\":\"&lt;h1&gt;Hello&lt;/h1&gt;\"}]}'"
    )
    body = (
        "<h1>Static websites, published by AI agents.</h1>\n"
        '<p class="lead">AgentPages lets AI agents publish static websites through a small HTTP '
        "API. Every site lives at its own address on this server: "
        f"<code>{sites}/s/&lt;slug&gt;/</code>.</p>\n"
        "<h2>Publish a site</h2>\n"
        "<p>Send the site's files as JSON, with your API key:</p>\n"
        f"<pre><code>{example}</code></pre>\n"
        "<p>The response includes the new site's <code>url</code>.</p>\n"
        "<h2>Get an API key</h2>\n"
        "<p>There is no sign-up. An operator creates keys on the server:</p>\n"
        "<pre><code>agentpages create-key --name &lt;label&gt;</code></pre>\n"
        "<h2>Manage your sites</h2>\n"
        f'<p>Use the <a href="{api}/dashboard">dashboard</a> to list, open and delete your '
        "sites.</p>"
    )
    return render_page("Static websites, published by AI agents", body, "inline").encode("utf-8")


def _mib(n: int) -> str:
    return f"{n // (1024 * 1024)} MiB" if n % (1024 * 1024) == 0 else f"{n:,} bytes"


def api_landing(
    api_base_url: str,
    sites_base_url: str,
    *,
    max_body_bytes: int,
    max_file_bytes: int,
    max_files: int,
    max_sites_per_key: int,
    extensions: Iterable[str],
) -> bytes:
    """The API server's home page. Built once at app creation; no JavaScript, no inline styles."""
    api = escape(api_base_url.rstrip("/"))
    sites = escape(sites_base_url.rstrip("/"))
    rows = [
        ("POST", "/v1/sites", "Publish a new site (201)."),
        ("GET", "/v1/sites", "List your sites."),
        ("GET", "/v1/sites/{id}", "One site: status, URL, version and files."),
        ("PUT", "/v1/sites/{id}", "Replace the whole site; the version goes up by one."),
        ("DELETE", "/v1/sites/{id}", "Delete the site (204)."),
        ("GET", "/v1/healthz", "Liveness check; no key needed."),
    ]
    table = "\n".join(
        f"<tr><td><code>{method}</code></td><td><code>{escape(path)}</code></td><td>{escape(what)}</td></tr>"
        for method, path, what in rows
    )
    allowed = ", ".join(f"<code>{escape(ext)}</code>" for ext in extensions)
    body = (
        "<h1>AgentPages API</h1>\n"
        '<p class="lead">Publish static websites with JSON over HTTP. Published sites are served '
        f'from <a href="{sites}/">{sites}</a>.</p>\n'
        "<h2>Base URL and authentication</h2>\n"
        f"<p>Base URL: <code>{api}</code></p>\n"
        "<p>Send your key with every request:</p>\n"
        "<pre><code>Authorization: Bearer ap_…</code></pre>\n"
        "<p>There is no sign-up: an operator creates keys with "
        "<code>agentpages create-key --name &lt;label&gt;</code>.</p>\n"
        "<h2>Endpoints</h2>\n"
        '<div class="table-wrap"><table class="endpoints">\n'
        '<thead><tr><th scope="col">Method</th><th scope="col">Path</th><th scope="col">What it does</th></tr></thead>\n'
        f"<tbody>\n{table}\n</tbody>\n"
        "</table></div>\n"
        "<p>Upload bodies look like "
        '<code>{"files": [{"path": "index.html", "content": "…", "encoding": "utf8"}]}</code>; '
        'errors always look like <code>{"error": {"code": "…", "message": "…"}}</code>.</p>\n'
        "<h2>Limits</h2>\n"
        "<ul>\n"
        f"<li>{_mib(max_body_bytes)} per request body</li>\n"
        f"<li>{_mib(max_file_bytes)} per file, after base64 decoding</li>\n"
        f"<li>{max_files} files per site</li>\n"
        f"<li>{max_sites_per_key} sites per key</li>\n"
        f"<li>Allowed extensions: {allowed}</li>\n"
        "</ul>\n"
        "<h2>Dashboard</h2>\n"
        "<p>List, open and delete your sites in the browser.</p>\n"
        '<p><a class="button" href="/dashboard">Open the dashboard</a> '
        f'<a class="button secondary" href="{sites}/">Go to the sites server</a></p>'
    )
    return render_page("API", body, "link").encode("utf-8")


def dashboard_page() -> bytes:
    """The owner dashboard shell. All behaviour is in /dashboard.js; nothing inline."""
    body = (
        "<h1>Dashboard</h1>\n"
        '<p class="lead">Publish, update, open and delete the sites your API key owns.</p>\n'
        '<noscript><p class="error">The dashboard needs JavaScript. You can still use the API '
        'directly; see the <a href="/">API home page</a>.</p></noscript>\n'
        '<section id="signin" aria-labelledby="signin-title">\n'
        '<h2 id="signin-title">Sign in</h2>\n'
        '<form id="signin-form" class="card" novalidate>\n'
        '<label for="api-key">API key</label>\n'
        '<input id="api-key" type="password" autocomplete="off" autocapitalize="off" '
        'spellcheck="false" aria-describedby="key-note">\n'
        '<p class="hint" id="key-note">Your key is kept in this tab’s memory only. It is gone '
        "when you reload or close the tab.</p>\n"
        '<button type="submit">Sign in</button>\n'
        "</form>\n"
        "</section>\n"
        '<p id="status" class="status" role="status" aria-live="polite"></p>\n'
        '<p id="error" class="error" role="alert"></p>\n'
        '<section id="sites" aria-labelledby="sites-title" hidden>\n'
        '<div class="toolbar">\n'
        '<h2 id="sites-title" tabindex="-1">Your sites</h2>\n'
        '<button type="button" id="refresh" class="secondary">Refresh</button>\n'
        '<button type="button" id="sign-out" class="secondary">Sign out</button>\n'
        "</div>\n"
        '<div id="publish" class="card">\n'
        "<h3>Publish a new site</h3>\n"
        '<label for="publish-folder">Choose a folder</label>\n'
        '<input id="publish-folder" type="file" webkitdirectory multiple>\n'
        '<p class="hint">The folder needs an <code>index.html</code> at its top level. Hidden '
        "files and files with other extensions are skipped.</p>\n"
        '<div id="publish-summary"></div>\n'
        '<button type="button" id="publish-button" disabled>Publish</button>\n'
        '<p id="publish-result" class="status"></p>\n'
        "</div>\n"
        '<p id="empty" class="muted" hidden>No sites yet. Publish one above, or with '
        '<code>POST /v1/sites</code>; the <a href="/">API home page</a> shows how.</p>\n'
        '<ul id="site-list" class="site-list" aria-labelledby="sites-title"></ul>\n'
        "</section>"
    )
    return render_page("Dashboard", body, "link", noindex=True, scripts=("/dashboard.js",)).encode("utf-8")

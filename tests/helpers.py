"""Plain helpers shared by the tests. Fixtures live in conftest.py."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import re
from html.parser import HTMLParser
from typing import Any, NamedTuple
from urllib.parse import unquote, urlsplit

import pytest

from app import cli
from app.config import Settings
from app.siteurl import site_url

# Settings the app reads from the environment without the AGENTACK_ prefix.
UNPREFIXED_SETTINGS = (
    "ADMIN_PASSWORD",
    "IP_HASH_SALT",
    "PURGE_INTERVAL_SECONDS",
    "TRIAL_KEYS_PER_IP_PER_DAY",
    "TRIAL_KEY_TTL_MINUTES",
    "TRIAL_MAX_FILES",
    "TRIAL_MAX_FILE_BYTES",
    "TRIAL_MAX_SITES",
    "TRIAL_MAX_SITE_BYTES",
    "TRIAL_MAX_UPDATES",
    "TURNSTILE_SECRET_KEY",
    "TURNSTILE_SITE_KEY",
)

# Where users' sites live in a test (app/siteurl.py). "path" (the default settings): under
# http://localhost:8001/s/<slug>/. "subdomain": at http://<slug>.localhost:8001/, with
# AGENTACK_SITES_DOMAIN=localhost:8001. `pytestmark = SITE_MODES` runs a module in both.
SITES_DOMAIN = "localhost:8001"
SITE_MODES = pytest.mark.parametrize("sites_mode", ["path", "subdomain"], indirect=True)

# A browser on the tests' API, http://localhost:8000. Browsers count localhost as secure and
# send its Secure (__Host-) cookies over plain http; httpx sends Secure cookies only over
# https. So a client that has to carry the session cookie plays that browser on
# https://localhost:8000, while the app's settings, and the Origin headers the tests send,
# stay http://localhost:8000.
BROWSER_BASE_URL = "https://localhost:8000"

SECURITY_HEADERS = {
    "content-security-policy": "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cache-control": "no-cache",
}


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def site_payload(**files: str | bytes) -> dict[str, Any]:
    """Upload body from path=content pairs; bytes are sent as base64.

    Paths with dots go through dict unpacking: site_payload(**{"index.html": "hi"}).
    With no arguments it is a one-page site.
    """
    files = files or {"index.html": "<h1>hello</h1>"}
    entries = []
    for path, content in files.items():
        if isinstance(content, bytes):
            entries.append({"path": path, "content": base64.b64encode(content).decode(), "encoding": "base64"})
        else:
            entries.append({"path": path, "content": content})
    return {"files": entries}


def create_site(api, key: str, **files: str | bytes) -> dict[str, Any]:
    r = api.post("/v1/sites", headers=auth(key), json=site_payload(**files))
    assert r.status_code == 201, r.text
    return r.json()


def error_code(response) -> str | None:
    try:
        return response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None


def run_cli(*args: str) -> tuple[int, str, str]:
    """Run app.cli.main in-process; return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(args))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


class PageParts(NamedTuple):
    tags: list[tuple[str, dict[str, str | None]]]  # every start tag with its attributes
    styles: list[str]  # contents of each <style>
    scripts: list[tuple[dict[str, str | None], str]]  # (attributes, inline text) of each <script>


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts = PageParts([], [], [])
        self._open: tuple[str, dict] | None = None
        self._buffer: list[str] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.parts.tags.append((tag, attributes))
        if tag in ("style", "script"):
            self._open, self._buffer = (tag, attributes), []

    def handle_startendtag(self, tag, attrs):
        self.parts.tags.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        if self._open and self._open[0] == tag:
            text = "".join(self._buffer)
            if tag == "style":
                self.parts.styles.append(text)
            else:
                self.parts.scripts.append((self._open[1], text))
            self._open = None

    def handle_data(self, data):
        if self._open:
            self._buffer.append(data)


def parse_page(text: str) -> PageParts:
    parser = _PageParser()
    parser.feed(text)
    parser.close()
    return parser.parts


def same_origin_or_data(url: str | None) -> bool:
    """A reference the page may load: a same-origin path ("/x", not "//host") or data:."""
    return bool(url) and ((url.startswith("/") and not url.startswith("//")) or url.startswith("data:"))


def offsite_references(text: str) -> list[str]:
    """Every <script src>, <link href>, <img src>, CSS url() or @import that is not
    same-origin or data:, across the page and its <style> blocks."""
    parts = parse_page(text)
    bad = []
    for tag, attrs in parts.tags:
        if tag == "link" and attrs.get("rel") == "canonical":
            continue  # never fetched: it names the page's preferred address
        for name in {"script": ("src",), "link": ("href",), "img": ("src", "srcset"), "source": ("src", "srcset")}.get(tag, ()):
            if name in attrs and not same_origin_or_data(attrs[name]):
                bad.append(f"<{tag} {name}={attrs[name]!r}>")
    for css in parts.styles:
        bad += css_offsite_references(css)
    return bad


def css_offsite_references(css: str) -> list[str]:
    bad = [f"@import {m}" for m in re.findall(r"@import[^;]*", css, flags=re.I)]
    for target in re.findall(r"url\(\s*['\"]?([^'\")]*)", css, flags=re.I):
        if not same_origin_or_data(target):
            bad.append(f"url({target})")
    return bad


class AsgiResponse(NamedTuple):
    status: int | None
    headers: dict[str, str]
    raw_headers: list[tuple[bytes, bytes]]
    body: bytes


def site_at(settings: Settings, slug: str, rel: str = "") -> str:
    """The full URL of a file of a site, as the settings place it (app.siteurl.site_url):
    http://localhost:8001/s/<slug>/<rel> in path mode, http://<slug>.localhost:8001/<rel>
    with AGENTACK_SITES_DOMAIN=localhost:8001."""
    return site_url(slug, settings.sites_base_url, settings.sites_domain) + rel


def asgi_get(app, raw_path: str, *, method: str = "GET", headers: dict[str, str] | None = None) -> AsgiResponse:
    """Call an ASGI app with a hand-built scope, the way uvicorn builds it.

    httpx normalizes '..' and re-encodes URLs before the app sees them; this does not.
    'path' is the percent-decoded raw path and 'raw_path' is the bytes as sent. raw_path may
    be a full URL ("http://host:port/path?query"): its host becomes the Host header (unless
    headers name one) and its scheme the scope's.
    """
    scheme = "http"
    headers = dict(headers or {})
    if raw_path.startswith(("http://", "https://")):
        parts = urlsplit(raw_path)
        scheme = parts.scheme
        if not any(name.lower() == "host" for name in headers):
            headers["Host"] = parts.netloc
        raw_path = raw_path[len(f"{parts.scheme}://{parts.netloc}") :] or "/"
    raw, _, query = raw_path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": method,
        "scheme": scheme,
        "path": unquote(raw),
        "raw_path": raw.encode("latin-1"),
        "query_string": query.encode("latin-1"),
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode("latin-1")) for k, v in headers.items()],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8001),
    }
    messages: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    start = next((m for m in messages if m["type"] == "http.response.start"), None)
    raw_headers = list(start["headers"]) if start else []
    return AsgiResponse(
        status=start["status"] if start else None,
        headers={k.decode().lower(): v.decode() for k, v in raw_headers},
        raw_headers=raw_headers,
        body=b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body"),
    )


# Compose files, parsed by indentation: the files are ours with a fixed layout, and no YAML
# library is a dependency.


def yaml_code(line: str) -> str:
    """The line without a trailing comment; empty for a whole-line comment."""
    if line.strip().startswith("#"):
        return ""
    return re.split(r"\s#", line, maxsplit=1)[0].rstrip()


def yaml_indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def yaml_block(lines: list[str], key: str, indent: int) -> list[str]:
    """The lines nested under `key:` at exactly `indent` spaces."""
    for start, line in enumerate(lines):
        code = yaml_code(line).strip()
        if yaml_indent(line) == indent and (code == f"{key}:" or code.startswith(f"{key}: ")):
            body = []
            for nested in lines[start + 1 :]:
                if yaml_code(nested) and yaml_indent(nested) <= indent:
                    break
                body.append(nested)
            return body
    raise AssertionError(f"no {key!r} at indent {indent}")


def yaml_keys(lines: list[str], indent: int) -> set[str]:
    return {yaml_code(line).strip().split(":")[0] for line in lines if yaml_code(line) and yaml_indent(line) == indent}


def yaml_values(lines: list[str], indent: int) -> dict[str, str]:
    """`key: value` pairs at exactly `indent` spaces; a key that opens a block maps to ""."""
    pairs = {}
    for line in lines:
        code = yaml_code(line)
        if code and yaml_indent(line) == indent:
            key, _, value = code.strip().partition(":")
            pairs[key] = value.strip()
    return pairs

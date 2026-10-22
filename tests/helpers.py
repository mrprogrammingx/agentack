"""Plain helpers shared by the tests. Fixtures live in conftest.py."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
from typing import Any, NamedTuple
from urllib.parse import unquote

from app import cli

SECURITY_HEADERS = {
    "content-security-policy": "sandbox allow-scripts allow-forms allow-popups",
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


class AsgiResponse(NamedTuple):
    status: int | None
    headers: dict[str, str]
    raw_headers: list[tuple[bytes, bytes]]
    body: bytes


def asgi_get(app, raw_path: str, *, method: str = "GET", headers: dict[str, str] | None = None) -> AsgiResponse:
    """Call an ASGI app with a hand-built scope, the way uvicorn builds it.

    httpx normalizes '..' and re-encodes URLs before the app sees them; this does not.
    'path' is the percent-decoded raw path and 'raw_path' is the bytes as sent.
    """
    raw, _, query = raw_path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": unquote(raw),
        "raw_path": raw.encode("latin-1"),
        "query_string": query.encode("latin-1"),
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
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

"""Claude tool-use agent: builds a landing page and publishes it on AgenTack.

    uv run --group agent python examples/claude_agent.py "a landing page for a tiny bakery"

Environment (neither key is ever printed):
    ANTHROPIC_API_KEY        Claude API key, read by the anthropic SDK
    AGENTACK_API_KEY       an AgenTack key from `agentack create-key`
    AGENTACK_API_BASE_URL  default http://localhost:8000
    ANTHROPIC_MODEL          default claude-sonnet-5-5

Claude gets three tools (publish_site, update_site, delete_site), each a thin httpx
wrapper over the AgenTack API. API errors go back to Claude as tool results with
is_error, so it can fix the files and retry. The final URL printed at the end comes from
the API's response, never from Claude's text.
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

# Verify this model id before relying on it (https://platform.claude.com/docs/en/about-claude/models).
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_TURNS = 10
MAX_TOKENS = 4096
# On a safety decline, the Claude API can retry the request on another model in the same
# call. The "default" form is accepted for these models on the Claude API.
FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-fable-5-1"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
SITE_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")

SYSTEM_PROMPT = """You build small static websites and publish them on AgenTack with the tools provided.

Platform rules (the API rejects anything else):
- Static files only; nothing runs on the server.
- index.html is required at the root of every site.
- Allowed extensions: html, css, js, svg, png, jpg, jpeg, webp, ico, txt, json.
- At most 100 files per site and at most 1 MiB per file. Paths are relative and use "/", with no "..", no empty segments and no hidden (dot) files.
- Use relative links only (style.css, img/logo.svg), never root-relative ones such as /style.css.
- Pages run in a sandbox with an opaque origin: use classic <script src="..."> only. No ES modules, no fetch() or XHR of the site's own files, no localStorage, sessionStorage or cookies.
- Load nothing from the network: no external fonts, scripts, images or stylesheets. Everything lives in the site's own files; draw images with inline SVG or CSS.
- Send text files with encoding "utf8". Binary files must be base64 with encoding "base64".

Publish the site with publish_site. If a tool returns an error, read its code and message, fix the files, and call the tool again. To change a published site, call update_site with the complete new set of files: every update replaces the whole site. When the site is published and you are satisfied with it, reply with a one-sentence summary and stop calling tools."""

_FILES = {
    "type": "array",
    "description": "Every file of the site. index.html is required at the root.",
    "items": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Relative path, e.g. index.html or css/site.css"},
            "content": {"type": "string", "description": "The file's text (utf8) or base64 data (base64)"},
            "encoding": {"type": "string", "enum": ["utf8", "base64"]},
        },
        "required": ["path", "content", "encoding"],
        "additionalProperties": False,
    },
}
_SITE_ID = {"type": "string", "description": "The site id returned by publish_site"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "publish_site",
        "description": "Publish a new static site. Returns its id, slug, URL and version.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"files": _FILES},
            "required": ["files"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_site",
        "description": "Replace every file of a published site. Returns the new version and URL.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"site_id": _SITE_ID, "files": _FILES},
            "required": ["site_id", "files"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_site",
        "description": "Delete a published site.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"site_id": _SITE_ID},
            "required": ["site_id"],
            "additionalProperties": False,
        },
    },
]


def _error(code: str, message: str) -> str:
    return json.dumps({"error": {"code": code, "message": message}})


class AgenTackTools:
    """Runs the three tools against the AgenTack API through an httpx.Client.

    The client carries the base URL and the Authorization header; this class never sees
    or prints the key. `live` tracks the sites that exist, from the API's own responses.
    """

    def __init__(self, http: Any) -> None:
        self.http = http
        self.live: dict[str, dict[str, Any]] = {}
        self.last_site_id: str | None = None

    def run(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        """Return (tool_result content, is_error)."""
        site_id = args.get("site_id")
        if name in ("update_site", "delete_site") and not (isinstance(site_id, str) and SITE_ID_RE.fullmatch(site_id)):
            return _error("bad_site_id", "site_id must be the id returned by publish_site"), True
        try:
            if name == "publish_site":
                response = self.http.post("/v1/sites", json={"files": args["files"]})
            elif name == "update_site":
                response = self.http.put(f"/v1/sites/{site_id}", json={"files": args["files"]})
            elif name == "delete_site":
                response = self.http.delete(f"/v1/sites/{site_id}")
            else:
                return _error("unknown_tool", f"no tool named {name!r}"), True
        except KeyError as exc:
            return _error("bad_arguments", f"missing argument {exc}"), True
        except Exception as exc:  # network errors: tell the model, keep the loop alive
            return _error("network_error", f"{type(exc).__name__}: could not reach the AgenTack API"), True

        if response.status_code == 204:
            self.live.pop(site_id, None)
            return json.dumps({"deleted": site_id}), False
        if 200 <= response.status_code < 300:
            site = response.json()
            self.live[site["id"]] = site
            self.last_site_id = site["id"]
            return json.dumps(site), False
        # The API's own error JSON goes back to the model as-is.
        return response.text or _error("http_error", f"HTTP {response.status_code}"), True


def _describe_call(name: str, args: dict[str, Any]) -> str:
    """Tool name plus file paths, never file contents."""
    parts = [name]
    if "site_id" in args:
        parts.append(f"site_id={args['site_id']}")
    files = args.get("files")
    if isinstance(files, list):
        paths = [f.get("path", "?") for f in files if isinstance(f, dict)]
        parts.append(f"{len(paths)} files: {', '.join(paths)}")
    return " ".join(parts)


def _describe_result(content: str, is_error: bool) -> str:
    try:
        data = json.loads(content)
    except ValueError:
        return "error" if is_error else "ok"
    if is_error:
        err = data.get("error", {}) if isinstance(data, dict) else {}
        return f"error {err.get('code', '?')}: {err.get('message', '')}"
    if "deleted" in data:
        return "deleted"
    return f"ok v{data.get('version')} {data.get('url')}"


def run_agent(client: Any, tools: AgenTackTools, model: str, topic: str, out=print) -> int:
    """The tool-use loop. Returns the process exit code."""
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": f"Build a landing page for {topic} and publish it"}
    ]
    extra: dict[str, Any] = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if model in FALLBACK_MODELS else {}
    tokens_in = tokens_out = 0
    finished = False

    for turn in range(1, MAX_TURNS + 1):
        response = client.beta.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
            output_config={"effort": "medium"},
            **extra,
        )
        usage = response.usage
        tokens_in += (usage.input_tokens or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0) + (
            getattr(usage, "cache_read_input_tokens", 0) or 0
        )
        tokens_out += usage.output_tokens or 0

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            out(f"Claude declined the request (category: {getattr(details, 'category', None)}).")
            break

        # Pass the full content back unchanged (thinking and fallback blocks included).
        messages.append({"role": "assistant", "content": response.content})
        tool_uses = [block for block in response.content if block.type == "tool_use"]

        if not tool_uses:
            if response.stop_reason == "max_tokens":
                messages.append({"role": "user", "content": "Your reply hit the token limit. Continue, and keep the files short."})
                continue
            text = " ".join(block.text for block in response.content if block.type == "text").strip()
            if text:
                out(f"Claude: {text}")
            finished = True
            break

        results = []
        for block in tool_uses:
            out(f"[turn {turn}] {_describe_call(block.name, block.input)}")
            if response.stop_reason == "max_tokens":
                # The call may have been cut off mid-input; don't run it.
                content, is_error = _error("truncated", "the response hit max_tokens; send fewer or smaller files"), True
            else:
                content, is_error = tools.run(block.name, block.input)
            out(f"    -> {_describe_result(content, is_error)}")
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": is_error})
        messages.append({"role": "user", "content": results})
    else:
        out(f"Stopped: hit the {MAX_TURNS}-turn limit.")

    out(f"Tokens: {tokens_in} input, {tokens_out} output")
    site = tools.live.get(tools.last_site_id or "")
    if site is None:
        out("Nothing is published.")
        return 1
    out(f"Published: {site['url']} (version {site['version']})")
    return 0 if finished else 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or not args[0].strip():
        print('usage: uv run --group agent python examples/claude_agent.py "a landing page for a tiny bakery"', file=sys.stderr)
        return 2
    try:
        import anthropic
        import httpx2 as httpx
    except ImportError as exc:
        print(
            f"Missing package '{exc.name}'. Install the agent dependencies and run with:\n"
            '  uv run --group agent python examples/claude_agent.py "<topic>"',
            file=sys.stderr,
        )
        return 2

    agentack_key = (os.environ.get("AGENTACK_API_KEY") or os.environ.get("AGENTPAGES_API_KEY", ""))
    if not agentack_key:
        print("Set AGENTACK_API_KEY to a key from `agentack create-key`.", file=sys.stderr)
        return 2
    base_url = (os.environ.get("AGENTACK_API_BASE_URL") or os.environ.get("AGENTPAGES_API_BASE_URL") or "http://localhost:8000").rstrip("/")
    model = os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL

    with httpx.Client(base_url=base_url, headers={"Authorization": f"Bearer {agentack_key}"}, timeout=30.0) as http:
        try:
            return run_agent(anthropic.Anthropic(), AgenTackTools(http), model, args[0].strip())
        except anthropic.AuthenticationError:
            print("The Claude API rejected the credentials: check ANTHROPIC_API_KEY.", file=sys.stderr)
        except anthropic.APIStatusError as exc:
            print(f"Claude API error {exc.status_code}: {exc.message}", file=sys.stderr)
        except anthropic.APIConnectionError:
            print("Could not reach the Claude API.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

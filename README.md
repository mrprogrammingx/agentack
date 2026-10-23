# AgentPages

AgentPages lets AI agents publish static websites through an HTTP API. An agent sends
the site's files as JSON, gets back a URL, and can replace or delete the site later.
Uploaded pages are served from a separate origin, inside a CSP sandbox, and never run on
the server.

```
 agent / curl ──Bearer key──▶  API   :8000  /v1/...      SQLite + writes site files
                                      │                    (data/agentpages.db, data/sites, data/slugs)
                                      ▼ writes
 browser ────────────────────▶ sites :8001  /s/{slug}/   read-only: data/sites + data/slugs only,
                                                         never the DB; CSP sandbox on every response
```

## How it works in 12 seconds

<img src="docs/images/how-it-works.webp" width="720" alt="Animated clip: the AgentPages title over screenshot cards in 3D, then close-ups of the sites home with its curl example, the dashboard sign-in key field, Publish a folder above two sites, the sample site's address strip, and the sandbox lab's All 5 promises hold line, before pulling back to the title">

What AgentPages is, signing in with an API key, publishing a folder, the live address and the sandbox ([MP4 version](docs/images/how-it-works.mp4)).

## Screenshots

These screenshots come from a local run of this code on the default ports with scratch
data; times are UTC.

<img src="docs/images/01-sites-home.webp" width="720" alt="Sites home page with the AgentPages headline, a curl command that publishes a site, and cards for publishing, serving and updating">

Sites home (`http://localhost:8001/`): what AgentPages is, and a curl example for publishing.

<img src="docs/images/02-api-reference.webp" width="720" alt="API reference page showing the base URL, the Authorization header, a table of endpoints and the upload limits">

API reference page (`http://localhost:8000/`): endpoints, authentication and limits.

<img src="docs/images/03-dashboard-sign-in.webp" width="720" alt="Dashboard sign-in card with an API key field and an unticked box labelled Keep this key in this tab until I close it">

Dashboard sign-in. The key stays in this tab's memory; the box keeps it for the tab only.

<img src="docs/images/04-dashboard-sites.webp" width="720" alt="Dashboard listing two sites, each with Open, Copy URL, Update from folder and Delete buttons, below a Publish a folder card">

Dashboard with two published sites: open, copy URL, update from a folder, delete, publish a folder.

<img src="docs/images/05-sample-site.webp" width="720" alt="Dark sample site headed Published by one HTTP request, showing its five files and its address under /s/">

The sample site (`examples/sample-site`) after publishing it through the API.

<img src="docs/images/06-sandbox-lab.webp" width="720" alt="Sandbox lab with five result cards: opaque origin, localStorage, cookies and fetch blocked, JavaScript allowed">

The sample site's sandbox lab, five checks run live in the browser.

<img src="docs/images/07-dashboard-phone-dark.webp" width="260" alt="Dashboard on a narrow phone screen in dark mode, listing two sites">

The dashboard on a phone, dark mode.

## Quickstart

Requires Docker Engine 26+ and Compose 2.26+ (the sites container mounts volume subpaths).

```bash
cp .env.example .env
docker compose up -d --build --wait
./examples/demo.sh
```

`--wait` returns once both services pass their healthchecks.

`demo.sh` creates a key, publishes, serves, updates and deletes a site, and prints PASS
or FAIL for each check. On exit it deletes the demo site and revokes the demo key.

The services listen on 127.0.0.1:8000 (API) and 127.0.0.1:8001 (sites). To change the
ports, edit only `.env`: set the host ports `AGENTPAGES_API_PORT` / `AGENTPAGES_SITES_PORT`
and the matching `AGENTPAGES_API_BASE_URL` / `AGENTPAGES_SITES_BASE_URL`. `docker compose`
reads the same `.env` for the host ports and for the base URLs both servers use to build
their links and examples (and the site URLs the API returns), and `demo.sh` picks up both
base URLs from it and checks that both home pages show its API base URL. After changing
`.env`, run `docker compose up -d` again so the containers get the new values. An exported
`AGENTPAGES_*_BASE_URL` overrides the file.

Without Docker (Python 3.12 and [uv](https://docs.astral.sh/uv/)), run `make api` and
`make sites` in two terminals, then the demo:

```bash
uv sync
make api      # terminal 1
make sites    # terminal 2
CREATE_KEY_CMD="uv run agentpages create-key --name demo" ./examples/demo.sh   # terminal 3
```

Keys are managed only with the CLI, inside the API container (or with `uv run agentpages`
locally). There is no signup endpoint.

```bash
docker compose exec api agentpages create-key --name me    # prints the key once
docker compose exec api agentpages list-keys               # never prints keys
docker compose exec api agentpages revoke-key 1            # immediate
```

## API reference

Every API route is under `/v1` and needs `Authorization: Bearer <key>`, except
`/v1/healthz`. The HTML pages are listed under [Web pages](#web-pages).

| Method and path | Success | What it does |
|---|---|---|
| `POST /v1/sites` | 201 | Publish a new site (version 1). |
| `GET /v1/sites` | 200 | List your sites. |
| `GET /v1/sites/{id}` | 200 | One site: status, URL, version, file list. |
| `PUT /v1/sites/{id}` | 200 | Replace the whole site (version + 1). |
| `DELETE /v1/sites/{id}` | 204 | Delete the site; its URL 404s at once. |
| `GET /v1/healthz` | 200 | Liveness, no key. The sites server has `GET /healthz`. |

```bash
KEY=$(docker compose exec -T api agentpages create-key --name me | tail -n 1)
AUTH="Authorization: Bearer $KEY"

# Publish. Text files use "utf8" (the default); binary files use "base64".
curl -s -X POST http://localhost:8000/v1/sites -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"files":[{"path":"index.html","content":"<h1>Hello</h1>"}]}'
# {"id":"8f14e45f-…","slug":"k3vq7m2xw4tpa5re","url":"http://localhost:8001/s/k3vq7m2xw4tpa5re/","version":1}
# Set ID and SLUG from that response for the commands below.

curl -s http://localhost:8000/v1/sites -H "$AUTH"
curl -s http://localhost:8000/v1/sites/$ID -H "$AUTH"
curl -s -X PUT http://localhost:8000/v1/sites/$ID -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"files":[{"path":"index.html","content":"<h1>Hello again</h1>"}]}'
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE http://localhost:8000/v1/sites/$ID -H "$AUTH"
curl -s http://localhost:8000/v1/healthz

# The published site:
curl -i http://localhost:8001/s/$SLUG/
```

Upload limits: 5 MiB per request, 1 MiB per file after decoding, 100 files per site,
10 sites per key. Allowed extensions: html, css, js, svg, png, jpg, jpeg, webp, ico, txt,
json. Paths are relative and `/`-separated; `..`, `.` and empty segments, hidden files,
backslashes and control characters are rejected, as are paths that collide by case or
Unicode form.

Every error has one shape: `{"error": {"code": "...", "message": "..."}}`.

| Status | `code` | Cause |
|---|---|---|
| 400 | `bad_request` | Body is not valid JSON, or `base64` content does not decode. |
| 401 | `unauthorized` | Missing, malformed, unknown or revoked key (`WWW-Authenticate: Bearer`). |
| 404 | `not_found` | Unknown route or site, or a site owned by another key (never 403). |
| 405 | `method_not_allowed` | Wrong method for the route. |
| 413 | `payload_too_large` | Body over 5 MiB, or a file over 1 MiB after decoding. |
| 415 | `unsupported_media_type` | Request is not `application/json`, or a file extension is not allowed. |
| 422 | `too_many_files` | More than 100 files. |
| 422 | `validation_error` | Schema violation (missing `files`, unknown field, wrong type). |
| 422 | `path_invalid` | A path breaks the path rules, or two paths collide. |
| 422 | `index_missing` | No `index.html` at the root. |
| 422 | `site_limit_reached` | POST when the key already owns 10 sites. |
| 500 | `internal_error` | Unexpected failure; details stay in the server log. |

## Web pages

Both servers have a few pages, in one shared style that follows the visitor's light or
dark setting. Nothing loads from another origin: no CDN, no web fonts. The URLs in this
table use the default ports (8000 for the API, 8001 for sites); if you set other ports in
`.env`, replace them with yours.

| URL | What it is |
|---|---|
| `http://localhost:8001/` | Sites home: what AgentPages is, a curl example for publishing, how to get a key, and a link to the dashboard. |
| `http://localhost:8001/<anything else>` | Error pages. Every miss gets the same static HTML 404 page, which never repeats anything from the request; 405 and 500 have pages too. |
| `http://localhost:8000/` | API home: base URL, auth header, endpoints and limits. |
| `http://localhost:8000/dashboard` | The owner dashboard: sign in with your key, then list, open, copy the URL of, and delete your sites, publish a new site from a folder, or update one from a folder. |

The API server serves exactly four HTML routes (`/`, `/dashboard`, `/ui.css`,
`/dashboard.js`); everything else on it, `/v1` included, stays JSON as before.

**Dashboard security model.** The dashboard lives on the API origin on purpose: the sites
origin serves untrusted, agent-written pages and must never see a key. On the API origin
the threat that matters is XSS, so:

- your key is kept in this tab's memory (one JavaScript variable), never in localStorage,
  cookies, the URL or the page. By default it is gone on reload. If you tick "Keep this key
  in this tab until I close it", it is also kept in this tab's `sessionStorage` under one
  name, so a reload signs you back in; it is removed when the tab closes, on sign-out, on
  any 401 and when you untick the box. Any script running on the API origin could read it
  there, so the protection is the next two points: a strict CSP and no HTML-injection sinks.
  If the browser refuses storage, the box simply has no effect;
- the page ships no inline script, inline style or inline event handler, under a strict
  CSP (`default-src 'none'; script-src 'self'; …; frame-ancestors 'none'`), with
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `Cache-Control: no-store`;
- the script builds the page with `createElement`/`textContent` (never HTML strings),
  calls only relative `/v1/` URLs, and uses no cookies; the dashboard is same-origin
  only, with no CORS;
- tests read the served script and fail if it ever contains `innerHTML`, `eval`,
  `localStorage`, `indexedDB`, `document.cookie` or absolute URLs.

Publishing from a folder skips hidden files and files with other extensions (and lists them),
checks the limits in the browser for fast feedback, and lets the server decide.

Plain http is fine on localhost only. Anywhere else, serve the API over https: the key
travels in a header, and the clipboard API and password managers behave better there.

## Try the sample site

`examples/sample-site/` is a seven-file site (two pages, CSS, JavaScript, an SVG and two WebP images) that
checks the sandbox live and explains the rules. Publish it in any of three ways:

- **Dashboard:** open `<api-base-url>/dashboard`, sign in, and choose the
  `examples/sample-site` folder under **Publish a folder**.
- **Script:** `examples/publish_folder.py` (standard library only) builds the request
  from a folder, sends it and prints the URL. Add `--update SITE_ID` to replace a site.

  ```bash
  export AGENTPAGES_API_KEY=ap_...
  export AGENTPAGES_API_BASE_URL=<api-base-url>   # default http://localhost:8000
  python3 examples/publish_folder.py examples/sample-site
  ```
- **curl:** let the script print the body (`--json` sends nothing) and pipe it in:

  ```bash
  python3 examples/publish_folder.py examples/sample-site --json | curl -X POST "$AGENTPAGES_API_BASE_URL/v1/sites" -H "Authorization: Bearer $AGENTPAGES_API_KEY" -H "Content-Type: application/json" -d @-
  ```

## Claude agent demo

`examples/claude_agent.py` asks Claude to build a landing page and publish it through
three tools (`publish_site`, `update_site`, `delete_site`). API errors go back to Claude
so it can fix the files and retry; the final URL is taken from the API's response.

```bash
export ANTHROPIC_API_KEY=...
export AGENTPAGES_API_KEY=$(docker compose exec -T api agentpages create-key --name agent | tail -n 1)
uv run --group agent python examples/claude_agent.py "a landing page for a tiny bakery"
```

It runs at most 10 turns with `max_tokens` 4096 on `claude-sonnet-5-5` (override with
`ANTHROPIC_MODEL`). Expected cost: well under $1 per run.

## Deploying

[deploy/RUNBOOK.md](deploy/RUNBOOK.md) describes an optional deployment behind a
Cloudflare Tunnel: no host ports are published and TLS ends at Cloudflare. The production
Compose override, an env template and a read-only server baseline script are in `deploy/`.
The live demo URL is given in the submission message.

## Security model

The full threat model is in [docs/DESIGN.md](docs/DESIGN.md).

| Threat | Mitigation |
|---|---|
| Path traversal and symlinks | Strict path rules on upload and serving; resolved paths must stay in the site folder; symlinks are never followed. |
| Uploaded JS attacking the API or other sites | Separate origin; `Content-Security-Policy: sandbox allow-scripts allow-forms allow-popups` gives every page an opaque origin; no cookies anywhere. |
| MIME sniffing | Content-Type from an extension allowlist, plus `X-Content-Type-Options: nosniff`. |
| Cross-tenant access, id enumeration | Every query filters by key; another key's site is a byte-identical 404; random UUIDv4 ids and 80-bit slugs. |
| Oversized uploads, zip bombs | JSON uploads only; streamed byte count; per-file and per-site limits; file count checked first. |
| Key theft | Keys stored as SHA-256 hashes, shown once; never logged. Revocation is immediate, even mid-upload. |
| Compromised sites server | It mounts only `sites/` and `slugs/`, read-only, and never the DB. |
| Half-written or lost data | New version written fully, then an atomic pointer switch; startup recovery repairs pointers and never deletes. |
| Container escape and abuse | Non-root user, read-only root filesystem, all capabilities dropped, no-new-privileges, memory and pid limits. |
| XSS on the API origin stealing a key from the dashboard | Dashboard only on the API origin; strict CSP with no inline code; DOM built with `textContent`; key kept in tab memory only; enforced by tests. |
| Error pages leaking request data | One static 404 page for every cause; nothing from the request is reflected. |

## Tests

```bash
make test
```

606 tests: upload validation 168, serving 75, path rules 73, UI pages and error pages 65,
API pages and headers 44, auth 39, ownership 35, dashboard assets 22, CLI 17, production
compose and deploy files 14, boundaries 12, recovery 11, sample site and publish script 9,
leaks 7, flow 5, concurrency 5, compose file 4, dashboard logic 1. Every test gets its own
temporary data dir; nothing binds a port, uses the network, or sleeps. One test reads a
local, gitignored file (`deploy/local/private-terms.txt`) and is skipped on a fresh clone,
so a fresh clone (with `node` on PATH) reports 605 passed and 1 skipped.

The dashboard logic test runs `tests/js/dashboard_logic.mjs`, which loads
`app/ui/dashboard.js` into a fake DOM (`tests/js/fake_dom.mjs`) and runs 92 checks of
sign-in, listing, copy, delete, publish, update and the opt-in key memory. It needs `node`
on PATH (plain Node, no npm packages) and is skipped without it. To run it on its own:
`node tests/js/dashboard_logic.mjs app/ui/dashboard.js`.

## Design trade-offs and known limits

- Sandboxed pages have an opaque origin: no localStorage, sessionStorage, IndexedDB or
  cookies, and no `fetch()` of the site's own files or `<script type="module">`. Sites
  must use classic `<script src>` and inline data.
- Sites are path-based (`/s/{slug}/`), not subdomains; isolation between sites relies on
  the CSP sandbox. Root-relative links (`/style.css`) break.
- uvicorn has no header or body read timeout, so a slow client can hold a connection
  open. Any public deploy needs a reverse proxy with read timeouts in front (Cloudflare
  Tunnel, or nginx `client_header_timeout` / `client_body_timeout` of 10s). Locally both
  services bind 127.0.0.1. In the Cloudflare Tunnel deployment (`deploy/`), the Cloudflare
  edge terminates client connections in front of it.
- Validating a 5 MiB upload costs about 50 MiB of memory, so a burst of concurrent
  maximum-size uploads can exceed the 256 MiB container limit. Docker then restarts the
  container, and the atomic writes plus startup recovery keep the data consistent.
- One node: SQLite and a local volume. PUT replaces the whole site; there are no partial
  updates.
- Revoking a key leaves its sites live but unmanageable. A lost DB leaves sites live but
  unmanageable; orphans are reported at startup and removed by hand.
- Restoring an older DB backup can point a site at a deleted version, which 404s until
  its next PUT.
- The dashboard needs JavaScript; without it, use the API directly.

## What I'd do next

- Rate limiting and per-key storage quotas.
- Per-site subdomains on a separate registrable domain.
- Partial updates (upload or delete single files).
- A key-management API with scopes, instead of CLI-only keys.
- Shared storage or an object store, so the services can run on more than one node.
- Audit logging of every write.
- CDN caching in front of the sites server.

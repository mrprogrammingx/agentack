# AgenTack design

AgenTack lets AI agents publish static websites through an HTTP API. This file is
the source of truth for later phases. "MUST" and "never" are binding.

## Overview

Two services run on different origins:

| Service | Default origin | Job |
|---|---|---|
| API (`app.api`) | `http://localhost:8000` | Authenticated management of sites under `/v1`, plus the owner dashboard and an API home page (see Web pages). Owns the SQLite DB and writes site files. |
| Sites server (`app.sites`) | `http://localhost:8001` | Public, read-only serving of each site at `{slug}.{AGENTACK_SITES_DOMAIN}/...` (or under `/s/{slug}/...` with the setting empty), plus a home page at `/` and `/healthz` on the sites host. When the bare `AGENTACK_SITES_DOMAIN` is neither the sites host nor the product, it also serves the people's pages there (`app/ui/site_domain.py`: a home page, one guide per AI tool, site names), with their own `sitemap.xml`, `robots.txt` and `llms.txt` (README "Site addresses"). |

`app.storage` holds the code both services share: on-disk layout, path validation and
the pointer-file format. The sites server mounts only `data/sites` and `data/slugs`,
both **read-only**. `data/agentpages.db` (which holds the key hashes) and its
`-wal`/`-shm` files are never mounted into it. It never opens the SQLite DB and never
imports DB code.

All runtime data lives under `AGENTACK_DATA_DIR` (default `./data`). Settings come
from the `AGENTACK_*` environment variables in `.env.example`.

## Stack

Python 3.12, FastAPI (served by uvicorn), SQLite (stdlib `sqlite3`, WAL mode), plain
files on disk, pytest with httpx2 (Starlette's test client) for tests. Dependencies are pinned in `uv.lock`.

## Auth

- Clients send `Authorization: Bearer ap_<random>`. `<random>` is
  `secrets.token_urlsafe(32)` (43 chars of `[A-Za-z0-9_-]`, 256 bits).
- Only `sha256(full_key)` (hex) is stored. Lookup is by hash. Keys are high-entropy, so
  an unsalted fast hash is enough.
- Standard keys are managed only by the CLI, which opens the SQLite DB directly and
  creates it with the schema if it doesn't exist yet. There is no public signup. The one
  key endpoint is `POST /v1/trial-keys` (see "Trial keys" below), which makes only
  short-lived trial keys.
  - `agentack create-key --name X` prints the new key **once**, plus its key id.
  - `agentack list-keys` prints id, name, kind, created_at, expires_at and revoked_at,
    never the key.
  - `agentack trial-stats` prints counts of trial keys and their publishes, never a key,
    hash or address.
  - `agentack revoke-key KEY_ID` sets `revoked_at`. Revocation is immediate.
- Operator actions (`delete-site`, `revoke-key`, `delete-key`, `upgrade-key`,
  `release-name`, `trial-disable`) are `SiteService.op_*` methods. The CLI and the `/admin`
  pages both call them, so every check lives once, in the service, and each run writes one
  line in the append-only `admin_log` table (when, `admin page` or `cli`, the action, the
  item, done or refused and why; never a secret, IP or email). Triggers refuse UPDATE and
  DELETE on it.
- `/admin` (README "Admin page") is behind `ADMIN_PASSWORD`: a constant-time compare with a
  per-IP lockout, an HMAC-signed `SameSite=Strict` cookie whose key is random per process,
  same-origin POSTs, and a CSP with no scripts. An action runs only from a confirmation form
  with the password again and a one-time token: HMAC(session key, cookie, action, item,
  nonce). A lock makes actions run one at a time, and a nonce whose action is done (its
  SHA-256 is in the log line, under a unique index) never runs again.
- Because the CLI opens the DB directly, it MUST run in the same OS and kernel as the API
  process: SQLite WAL needs shared memory between the processes. Under Docker, use
  `docker compose exec api agentack <command>`. Never run the CLI on the host against a
  bind-mounted DB.
- A missing header, a scheme other than `Bearer`, a key not matching
  `^ap_(trial_)?[A-Za-z0-9_-]{43}$`, an unknown key or a revoked key all return **401**
  `unauthorized` with `WWW-Authenticate: Bearer`. An unrevoked key past its `expires_at`
  returns **401** `key_expired`. Auth is checked before the request body is read, and
  every write re-checks revocation and expiry under its write lock.
- A site belongs to the key that created it. Ownership never transfers.

### Trial keys

- `keys.kind` is `standard` or `trial`. Trial keys are `ap_trial_<random>`, with
  `expires_at` = creation + `TRIAL_KEY_TTL_MINUTES` (60) and `created_ip_hash` =
  HMAC-SHA256(`IP_HASH_SALT`, visitor IP); the IP itself is never stored. An IPv6 visitor
  counts as its /64. Standard keys have no `expires_at` and never expire.
- `POST /v1/trial-keys` (no key) takes `{"turnstile_token": "…"}`, at most 8 KiB. Order:
  enabled (else 503 `trial_keys_disabled`) → Content-Type (415) → size (413) → JSON (400)
  → schema (422) → per-IP limit (429 `rate_limited`, with `Retry-After`) → Turnstile
  `siteverify` (403 `bot_check_failed`, or 503 `bot_check_unavailable`) → count again and
  insert under one `BEGIN IMMEDIATE` → 201 `{key, expires_at, ttl_seconds, example_curl}`
  with `Cache-Control: no-store`. The limit is `TRIAL_KEYS_PER_IP_PER_DAY` (3) per rolling
  24 hours.
- The visitor IP is the TCP peer, or the first value of `AGENTACK_CLIENT_IP_HEADER` when
  that is set (`CF-Connecting-IP` behind the Cloudflare Tunnel, which is the only way in).
- This route alone answers CORS: `Access-Control-Allow-Origin` is exactly the sites
  origin, on the 204 preflight, the 201 and every error; never credentials. No other route
  sends CORS headers.
- `sites.key_kind` records the kind of key that created a site, and `keys.publish_count`
  counts its successful `POST /v1/sites`.

### Purging expired trial sites

- `agentack purge-expired` lists keys with `kind = 'trial'`, `expires_at <= now` and
  `purged_at IS NULL`, and deletes each of their sites through `SiteService._delete`, the
  same code as `DELETE /v1/sites/{id}`: under `BEGIN IMMEDIATE`, re-check the key, write
  the marker `slugs/expired/{slug}`, remove the slug file (the site goes dark), delete the
  row, commit, then remove `sites/{id}/`. A rollback restores the slug and removes the
  marker. Then, under the lock again, a key with no sites left gets `purged_at`. Key rows
  are never deleted.
- The re-check under the lock reads the key's current state: anything but an expired trial
  key raises `PurgeRefused`. Standard keys are never purged, whatever their dates, and a
  trial key later turned standard keeps its sites. An expired key can't publish (auth and
  the write lock both refuse it), so no site can appear under it during a purge.
- One site failing is logged and skipped; its key stays unpurged and is retried next run.
  Runs are idempotent. Logs carry counts only (keys purged, sites deleted, bytes freed).
- The `purger` Compose service (same image, data volume read-write, no ports, no secrets) is
  the one runner: `purge-expired --loop`, every `PURGE_INTERVAL_SECONDS` (300). It shares
  the API's kernel and volume, so SQLite locking works across both containers.
- Live trial sites have `slugs/trial/{slug}` holding the key's `expires_at` (written before
  the slug file on publish, refreshed from the key's current state on update and at
  startup recovery, removed on delete and purge). While it exists the sites server adds
  `X-Robots-Tag: noindex, nofollow` to every response of that site (304s included), and to
  `text/html` pages: meta robots in `<head>` and the demo bar right after `<body>` (or
  first), with a new `Content-Length`, no `ETag`/`Last-Modified` (no 304 can mix the two
  versions), and `Cache-Control: no-store` (the middleware keeps a `no-store`). HTML is
  read whole, bounded by the 1 MiB file limit. Other files are unchanged. Standard sites
  pay one failed `open()` per request. The bar: Declarative Shadow DOM, `!important`
  inline host styles, a spacer, no external files; its inline script only counts down
  and re-attaches the bar. A site's script can still fight it: hard to hide, not
  impossible.
- Abuse protection for trial sites (never standard ones): every response carries
  `TRIAL_CSP` (app/sites/banner.py: sandbox without forms, `script-src` only the banner
  script's SHA-256, `'none'` for forms, fetches, frames, workers, plugins, base and
  embedding); the middleware keeps that exact header. The banner's place comes from
  `app.storage.htmlscan` (stdlib `html.parser`, Latin-1 so offsets are bytes; ignores
  scripts, styles, comments, templates and attributes). A marker whose expiry has passed
  gets the expired page at once. The API applies the trial upload rules under the write
  lock on publish and update (`check_trial_files`, `TrialLimits`): HTML must be valid UTF-8 with no UTF-16/32 BOM and no other declared charset (a BOM beats the `charset=utf-8` header in browsers, so the byte scan would otherwise check a different page), and every `<meta http-equiv="refresh">` is refused, since the spec accepts many URL forms; a rejection rolls the
  transaction back, then is counted by reason in `trial_rejections`. Global limits and the
  global extension list still apply to every key; `.htm`, `.gif` and fonts stay out
  because the global list doesn't allow them.
- Key kinds: `standard`, `trial`, `kept`. `db.RESTRICTED_KINDS = {trial, kept}` is what
  every restriction checks (API upload rules; the marker the sites server reads). Kept
  keys (`ap_kept_…`) come only from `POST /v1/trial-keys/keep` and have no expiry, an
  email and `kept_at`. The keep runs under `BEGIN IMMEDIATE`, like publish, delete and
  purge: re-check the trial key (unrevoked, unexpired, unpurged), the email count and the
  per-IP keep count, insert the kept key, move the sites (`key_kind = 'kept'`), revoke the
  trial key, commit; then the markers become `kept` (`slugs/trial/{slug}` holds `kept`
  instead of an expiry: trial CSP and noindex, no banner, no expiry). A purge racing it
  either deleted the sites first (then the keep finds the key expired) or finds them gone
  from the trial key (a 404 it skips): never half. `upgrade-key` makes a kept key standard
  and removes its markers. The kind CHECKs were widened by rebuilding `keys` and `sites`
  once (`db._rebuild_for_kept`, SQLite's copy-and-rename procedure, foreign keys checked).
  Emails never reach logs, stats or API responses other than the operator CLI.
- The sites server answers a valid slug whose slug file is missing and whose marker exists
  with a static 404 "This demo site has expired" page (noindex), for any path under it.
  Markers stay; recovery doesn't count `slugs/expired/` as an orphan.
- Columns added after the first release are added on startup by `db.migrate()` (inside
  `BEGIN IMMEDIATE`, so the API and the CLI can both run it); existing rows get the
  defaults, so existing keys stay standard with no expiry.

## Build with AI

The AI site builder (README "Build with AI") lives in **agentack-agents**, a separate
service and container that uses only the public `/v1` API with the person's own account.
AgenTack adds a stable account id, short-lived build tokens and the `/build` page, all off
until `AGENTACK_BUILD_URL` is set (the account id and the token endpoints are always on).

**Account id.** `keys.account_id`: `acct_` + `secrets.token_urlsafe(16)`, made in
`db.create_key`, so it never encodes the key, its row id or the email. Key rotation
(`rotate_account_key`) copies it to the new key, and keeping guest sites
(`keep_trial_key`) copies the guest key's id to the kept key. A key with an email gets it
at email sign-in from that same row, so one email account has one id. `migrate()` gives
older keys ids (keys sharing an email share one). Not unique on purpose: a rotated
(revoked) key keeps the id of the account it was.

**Tokens.** Table `build_tokens(token_hash, account_id, created_at, expires_at,
revoked_at)`; `token_hash` is SHA-256 of `ap_bt_` + `token_urlsafe(32)`. A token names an
account, not a key: `build_token_key` resolves it on every request to the account's one
unrevoked key, so it follows a rotation and stops the moment the account has no unrevoked
key (revoked or deleted), or more than one (ambiguous, for the operator). The key's own
expiry still applies (a guest's token ends with the guest time: `key_expired`).

- `require_site_access` (auth.py) accepts `BUILD_TOKEN_RE` Bearers, then falls back to
  `require_key`. Only `GET /v1/account` and the `/v1/sites` routes use it. `require_key`
  can't accept a token (`KEY_RE` needs exactly 43 characters after `ap_`, `trial_` or
  `kept_`), so every other route refuses one with the usual 401.
- `POST /v1/build-tokens` and `DELETE /v1/build-tokens` use `require_key` behind
  `routes.from_this_origin`: with the session cookie, `email_login.same_origin` (the check
  every cookie write uses); with a Bearer key, refused when `Sec-Fetch-Site` is anything but
  `same-origin` or `none`, or `Origin` is another origin; a program with neither header
  passes. No key and no cookie is the usual 401.
- Minting runs under the write lock: at most `BUILD_TOKENS_PER_HOUR` (20) rows with
  `created_at` in the last hour per account, revoked ones included, else 429 with
  `Retry-After` until the oldest leaves the window. A token lasts `BUILD_TOKEN_MINUTES` (60).
  The response is `no-store`.
- `DELETE` sets `revoked_at` on the account's live tokens. `delete_key` deletes the
  account's tokens once no unrevoked key has its id. The purger deletes rows past
  `expires_at` (always older than the hour the limit counts).

**The page.** `/build` and `/build.js` are 404 without the setting. The page's CSP is
`PAGE_CSP` plus, on `/build` only: the build service's **origin** in `connect-src` (its
`fetch()` calls) and in `frame-src` (draft previews); the sites in `frame-src`
(`siteurl.sites_frame_source`: `<scheme>://*.<AGENTACK_SITES_DOMAIN>` with subdomains, else
the sites host's origin), for the live site; and `blob:` in `img-src`, for the thumbnails
of the photos picked to upload, which the page makes itself. `frame-ancestors 'none'` and
`X-Frame-Options: DENY` stay, so `/build` itself can't be framed. No analytics. `build.js`
reads `data-build-url` and `data-sites-frame`, signs in with the email session or the tab's
dashboard key (`sessionStorage`, as the dashboard keeps it), and keeps the token only in
memory, getting a new one when less than 15 minutes are left. Calls to the build service
send `credentials: "omit"`, `referrerPolicy: "no-referrer"`, `redirect: "error"` and the
token as a Bearer; the API key never goes there. Everything the service returns is shown
with `textContent` (no `innerHTML`, no inline scripts or styles); a link must parse as
http(s) and opens with `rel="noopener noreferrer"`. Chat ids must match
`^[A-Za-z0-9_-]{1,100}$`, question ids `^[a-z][a-z0-9_]{0,29}$`.

**The home page's prompt box.** With the setting, the home page loads `/compose.js` (404
without it) and keeps `PAGE_CSP` unchanged: its photo thumbnails are `data:` URLs, so it
needs no `blob:`, and it makes no requests. The box is a `method="post"` form under
`form-action 'none'`, so it can never submit itself into an address. On send it writes
`{"text", "photos", "at"}` to `sessionStorage["agentack.build.handoff"]` and the photos
(Blobs with their names) to IndexedDB `agentack-handoff` / `photos` / `next`, then goes to
`/build`. Once someone is signed in on a new chat (no `?chat=`), `build.js` takes both in
one go each (read, then delete at once), drops anything malformed or older than 30
minutes, runs the photos through the same checks as picked ones, and sends; photos that
were expected but missing, or that break the rules, are explained and nothing is sent until
the person chooses. `pages.BUILD_HANDOFF_KEY` / `BUILD_HANDOFF_DB` name both ends.

**The contract.** The build service's API is defined in **agentack-agents' `docs/API.md`**
(checked against its code by that repository's `tests/test_api_doc.py`); the page is built
only from it, and follows it, not the other way round. In short, as `/build.js` uses it:
the base is `AGENTACK_BUILD_URL`; CORS allows exactly one origin, AgenTack's product origin
(`AGENT_ALLOWED_ORIGIN`), for `GET` and `POST` with `Authorization` and `Content-Type`,
`Retry-After` exposed, never credentials. Every call carries the build token as a Bearer;
the service checks it with AgenTack's `GET /v1/account` and keeps chats by account, so they
survive a new token or a rotated key.

| Request | As the page uses it |
|---|---|
| `POST /v1/build` `{"message", "chat_id": null \| "<id>", "images"?}` | A new chat (`null`) or a follow-up. `message` 1 to 4000 characters; `images` 0 to 3 `{"name", "role", "data"}` (`role` `logo`, `photo` or a caption of up to 80 characters, `data` standard base64). The whole body is at most 8 MiB, so the page lets the photos add up to 6,000,000 bytes. |
| `POST /v1/build` `{"chat_id", "answers": {"<question id>": "<option value or own text>"} \| "skip"}` | Only for a chat waiting for answers; no `images`. |
| `GET /v1/chats/{chat_id}` | `messages` (`user` / `service`; a service message may carry `questions`, or `made_up` and `suggestions`), `site`, `build` (`running`, `stage`), `questions` (the ones it waits for, or `null`) and `draft` (`{"url", "round"}`, a fresh 30-minute link, or `null`). |
| `GET /v1/chats?limit=&cursor=` | `{"chats": [{"chat_id", "title", "site", "build", "waiting_for_answers", ...}], "next_cursor"}`. |

The stream (`event: <name>`, one JSON `data:` line; `: ping` comments are skipped) and what
the chat shows for each event, one short line each:

| Event | Shown |
|---|---|
| `chat {"chat_id"}` | Nothing; the id goes in the address (`/build?chat=<id>`). |
| `questions {"questions"}` | A question card; the stream ends. |
| `planning`, `building`, `checking`, `reviewing` | "Planning your site…", "Writing the site…", "Checking the code…", "Reviewing the site…". |
| `plan {"summary", "pages", "style"}` | "Plan: …", "Pages: …", "Style: …". |
| `file {"path", "round"}` | "Writing <path>…"; an `.html` path joins the page picker. |
| `preview {"url", "round"}` | A draft (a URL under `<AGENTACK_BUILD_URL>/preview/`) loads in the frame. The live site's `preview`, right before `published`, is left to `published`. |
| `checks {"problems"}`, `review {"issues", "round"}` | "The checks passed." / "The checks found n problems:" with the list; "The review approved the site." / "The review asks for changes:" with the list. |
| `fixing {"n_issues", "round"}` | "Fixing (round n): n issues to fix…". |
| `summary {"text", "made_up", "suggestions"}` | A summary card: the text, a "Made up (please check)" list (`what: value`), and the suggestions as buttons. |
| `published {"url", "site_id", "version"}`, `renamed {"url", "site_id", "name"}` | The link in the chat; the preview shows the live site, with "Open site". |
| `refused {"reason"}` | The reason, marked; the preview is cleared at once (the service deletes the draft). Nothing after it is read. |
| `failed {"code", "status"?}` | The code in plain words; a draft on screen is marked "not published". |

The status line (`role="status"`) says what runs now; the live steps' pills are gone, since
the feed shows every step they showed, and more. A stream that ends without one of the
outcomes is treated as cut off: the page says the build may still be running and polls
`GET /v1/chats/{id}` every 10 seconds until `build.running` is false. Coming back to a chat
shows its messages (summaries as cards, "Failed: <code>" in plain words), its question card
if it waits, its draft or its live site, and the running stage.

**Question cards.** One `<fieldset>` per question with its text as the `<legend>`, a native
radio per option (label, and description tied with `aria-describedby`), the recommended
option marked "(recommended)" and preselected, and, only with `allow_custom`, a "Write your
own" radio with a text field (200 characters; typing in it selects it). Submit sends
`{"chat_id", "answers": {id: value}}` with every question answered (an empty own answer is
asked for, nothing sent); Skip sends `"answers": "skip"`. A message sent instead goes as a
message, and the service drops the questions. `409 not_waiting` reloads the chat.

**Suggestions** put their `message` into the box (focused, editable); nothing is sent until
Send.

**The preview.** An `<iframe sandbox="allow-scripts allow-forms allow-popups"
referrerpolicy="no-referrer">` from the page's HTML; `build.js` sets only its `src`, never
its sandbox (never `allow-same-origin`, which would let a draft's scripts reach the build
service's origin). It loads only (1) a draft URL under `<AGENTACK_BUILD_URL>/preview/<token>/`
(pages stay under that prefix; the service answers 403 to a preview opened in a tab of its
own, so there is no link to one) and (2) a live site's address that matches
`data-sites-frame`. A guest's live site sends `frame-ancestors 'none'`, so for guests the
live site is only a link. A desktop / phone width switch (`aria-pressed`), a page picker
(the `file` events' `.html` paths that are relative, with no `..`), and Reload (after 25
minutes a draft link is swapped for the fresh one `GET /v1/chats/{id}` gives). The same
round's draft is not reloaded when the chat is polled. On wide screens the chat and the
preview sit side by side; on phones the preview is below, and "Hide preview" collapses it.

**Photos.** Up to 3, PNG, JPEG or WebP (by the browser's type, or the extension when it
has none), not empty, at most 6,000,000 bytes together, all checked before anything is
read; each problem is explained. Each gets a thumbnail (`URL.createObjectURL`, revoked when
it is removed or sent), its name and size, a role (Photo, Logo, or Caption… with a field of
up to 80 characters) and Remove. They are read and sent only with a message, and cleared
once the build starts; on an error before it, they stay. The page says that their metadata
is removed and that they become part of the public site. The service checks them again by
their bytes (`image_invalid`, `image_too_large`, `413 payload_too_large`).

JSON errors are `{"error": {"code", "message"}}`: 401 `unauthorized` (the page gets one
fresh token and retries once), 403 `guest_builds_off`, 404 `not_found`, 409 `build_running`
(the page polls that chat) and `not_waiting`, 413 `payload_too_large`, 422
`validation_error`, `image_invalid` and `image_too_large`, 429 `rate_limited` and 503
`busy` (both with `Retry-After`), 502 `agentack_unavailable`. The page has words for each,
and for the `failed` codes `quota_exhausted`, `llm_timeout`, `llm_unreachable`,
`llm_invalid_output`, `llm_http_<status>`, `rate_limited`, `shutdown`, `internal_error` and
AgenTack's `site_limit_reached`, `update_limit`, `trial_limit`, the name codes,
`agentack_timeout`, `agentack_unreachable` and `key_expired`; anything else shows the
service's message (at most 300 characters). Before an error, the message goes back in the
box.

"Your builds" on `/build` lists `GET /v1/chats` (10 at a time, "Show more" passes
`next_cursor`): each title links to `/build?chat=<id>`, with the site's link, "Building
now" or "Waiting for your answers". It loads quietly: without a token it just stays hidden.
Each page load gets one token (for this list), so loading `/build` more than 20 times an
hour in one account runs into the token limit until the hour passes.

## API contract

All API routes are under `/v1`. Every route except `/v1/healthz` needs a key. Requests and
responses are JSON (`Content-Type: application/json`). FastAPI's `/docs`, `/redoc` and
`/openapi.json` are disabled. Outside `/v1` the API server serves only the four fixed
HTML routes in Web pages; every other path, and every error, stays JSON.

| Method and path | Success | Notes |
|---|---|---|
| `POST /v1/sites` | 201 | Body: upload. Creates version 1. |
| `GET /v1/sites` | 200 | Only the caller's sites. No pagination (max 10). |
| `GET /v1/sites/{id}` | 200 | Status, URL, version and the current file list. |
| `PUT /v1/sites/{id}` | 200 | Body: upload. Replaces the whole site, `version += 1`. |
| `DELETE /v1/sites/{id}` | 204 | Unpublishes and deletes all files. No body. |
| `GET /v1/healthz` | 200 | No auth. `{"status":"ok"}`. |

**Upload body** (POST and PUT):

```json
{"files": [
  {"path": "index.html", "content": "<!doctype html><h1>Hi</h1>", "encoding": "utf8"},
  {"path": "img/logo.png", "content": "iVBORw0KGgo...", "encoding": "base64"}
]}
```

- `encoding` is `"utf8"` (default when omitted) or `"base64"` (standard alphabet,
  padded, strictly validated). Unknown fields are rejected.
- `utf8` content is written as its UTF-8 bytes. `base64` content is written decoded.

**POST / PUT response:**

```json
{"id": "8f14e45f-ceea-467f-a8b9-0d5c3b1f2a6e", "slug": "k3vq7m2xw4tpa5re",
 "url": "http://localhost:8001/s/k3vq7m2xw4tpa5re/", "version": 1}
```

**GET /v1/sites:**

```json
{"sites": [{"id": "8f14e45f-...", "slug": "k3vq7m2xw4tpa5re",
  "url": "http://localhost:8001/s/k3vq7m2xw4tpa5re/", "version": 3,
  "created_at": "2026-10-21T19:00:00Z", "updated_at": "2026-10-21T19:30:00Z"}]}
```

**GET /v1/account:** what the key is and how much of its limits it has used. Counts only:
never the key, its name or its email. `next_step` is one sentence for the person behind the
agent (`null` for a full key); `contact` is `AGENTACK_CONTACT_EMAIL` or `null`. A trial key
also has `expires_in`, the seconds left by the server's clock, so a countdown on a device
with a wrong clock still ends on time.

```json
{"kind": "kept", "expires_at": null, "expires_in": null,
 "sites": {"used": 3, "limit": 3}, "updates": {"used": 4, "limit": 10},
 "uploads": {"max_files": 20, "max_file_bytes": 524288, "max_site_bytes": 2097152,
             "file_types": ["css", "html", "ico", "jpeg", "jpg", "json", "png", "txt", "webp"],
             "rules": "http://localhost:8001/#trial-rules"},
 "next_step": "This key has the free-trial limits. To have them lifted, email info@example.com.",
 "contact": "info@example.com"}
```

A full key has `"updates": {"used": n, "limit": null}`, `"uploads": {"max_files": 100,
"max_file_bytes": 1048576}`, and `next_step` `null`. The dashboard shows the same facts in one
line under its toolbar, and a trial key's live countdown ("Expires in 59:37") below it.

**GET /v1/sites/{id}:**

```json
{"id": "8f14e45f-...", "slug": "k3vq7m2xw4tpa5re", "status": "live",
 "url": "http://localhost:8001/s/k3vq7m2xw4tpa5re/", "version": 3,
 "files": [{"path": "index.html", "size": 27}, {"path": "img/logo.png", "size": 5120}],
 "created_at": "2026-10-21T19:00:00Z", "updated_at": "2026-10-21T19:30:00Z"}
```

- `id` is a random UUIDv4 (unguessable). `slug` is the site's name (README "Site names",
  `app/names.py`): chosen with `"name"` on `POST /v1/sites`, or picked by the server from the
  page's `<title>`, else a readable random `adjective-noun-NNNN`. Sites made before names
  keep their 16 random chars of `[a-z2-7]` (80 bits). Names are readable, so guessable.
  `PATCH /v1/sites/{id}` with `{"name": …}` renames a site (README "Renaming"): the old name
  is held for the owner for 90 days and redirects (301) to the new one until then, through
  `slugs/moved/{old}` (`"{new} {hold end}"`), which the sites server ignores after its end.
  `url` is built by `app.siteurl.site_url()`:
  `{scheme}://{slug}.{AGENTACK_SITES_DOMAIN}/` (scheme from `AGENTACK_SITES_BASE_URL`), or
  `{AGENTACK_SITES_BASE_URL}/s/{slug}/` when `AGENTACK_SITES_DOMAIN` is empty.
- `status` is always `"live"` in this phase (uploads are synchronous).
- `files` is sorted by path. `size` is in bytes on disk.

**Errors.** Every error, including FastAPI's own 404/405/422, uses one shape:

```json
{"error": {"code": "path_invalid", "message": "segment '..' is not allowed: a/../b.html"}}
```

| Status | `code` | Cause |
|---|---|---|
| 400 | `bad_request` | Body is not valid JSON, or `base64` content does not decode. |
| 401 | `unauthorized` | Missing, malformed, unknown or revoked key. |
| 404 | `not_found` | Unknown route, unknown site id, or a site owned by another key. |
| 413 | `payload_too_large` | Request body over 5 MiB, or one file over 1 MiB after decoding. |
| 415 | `unsupported_media_type` | Request media type is not `application/json` (parameters such as `charset` are ignored; a missing header counts), or a file extension is not allowed. |
| 422 | `validation_error` | Schema violation (missing `files`, unknown field, bad `encoding`). |
| 422 | `path_invalid` | A path breaks the path rules, or two paths collide. |
| 422 | `index_missing` | No `index.html` at the root. |
| 422 | `too_many_files` | More than 100 files. |
| 422 | `site_limit_reached` | POST when the key already owns 10 sites. |

Outside the table, an unsupported method returns 405 `method_not_allowed`, and an
unexpected failure returns 500 `internal_error` with no internal details.

A site you don't own returns **404, never 403**, so ids can't be probed.

Checks run in this order, and the first failure wins: auth (401) → site lookup and
ownership (404) → request `Content-Type` (415) → streamed body size (413) → JSON parse
(400) → file count (422 `too_many_files`, on the raw `files` list) → schema (422) →
per-file checks: path rules, extension, decode, file size → whole-upload checks: path
collisions, `index.html` → (POST only) site count, checked inside the write transaction
(see Storage). The file count comes first because it bounds all later work to 100
entries: a 5 MiB body can hold about 150,000 entries, and validating them all costs
seconds of CPU and up to about 1 GiB of memory.

## Storage and versioning

```
data/
  agentpages.db              SQLite, API and CLI only. Never mounted into the sites server.
  slugs/{slug}               text file: the site id        (sites server: read-only)
  sites/{site_id}/current    text file: "v{n}"             (sites server: read-only)
  sites/{site_id}/v{n}/...   the site's files              (sites server: read-only)
```

- The API container mounts all of `data/` read-write. The sites container mounts only
  `data/sites` and `data/slugs`, read-only.

- SQLite tables: `keys(id, name, key_hash UNIQUE, created_at, revoked_at)` and
  `sites(id, slug UNIQUE, key_id, version, created_at, updated_at)`.
- The sites server never reads the DB (WAL can't work on a read-only mount). It
  resolves a request with two small files: `slugs/{slug}` gives the site id, and
  `sites/{id}/current` gives the live version folder. Both are written to a temp file in
  the same directory, then `os.replace`d, so readers see old or new, never partial. No
  symlinks are used.
- **Pointer-file format.** Each pointer file holds exactly its value, with no whitespace
  or trailing newline. The sites server accepts `slugs/{slug}` only if its contents fully
  match the UUIDv4 pattern
  `^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`, and `current`
  only if its contents fully match `^v[1-9][0-9]*$`, using `re.fullmatch` with no
  stripping. Anything else, or an unreadable file, returns 404. Unvalidated file contents
  are never joined into a path.
- The API writes regular files only. Directories are created as needed.
- **Serialization.** Every write runs inside one SQLite `BEGIN IMMEDIATE` transaction
  that is held until COMMIT. That includes POST, PUT, DELETE and startup recovery, and
  covers the file writes and the `current` switch. This serializes all writers on the
  node. The request is fully read and validated in memory before the transaction
  starts, so no lock is held while the body streams. Inside the transaction, the site
  row is re-read; if it is gone, or belongs to another key, the result is 404.
- **POST:**
  1. `BEGIN IMMEDIATE`. Count the key's sites. If there are already 10, roll back and
     return 422 `site_limit_reached`.
  2. Write `v1/` fully, then write `current`.
  3. Insert the row and COMMIT.
  4. Write `slugs/{slug}`. Writing the slug file is what publishes the site.
  On any failure before COMMIT, delete `sites/{site_id}/` and roll back.
- **PUT:**
  1. `BEGIN IMMEDIATE`. Re-read the row and let `n` be its version. Delete any leftover
     `v{k}/` with `k > n`; those come from a crashed PUT and are never live.
  2. Write `v{n+1}/` fully.
  3. Switch `current` to `v{n+1}` with `os.replace`. This is the atomic switch.
  4. Set the version to `n+1` and COMMIT. If this fails, `os.replace` `current` back to
     `v{n}`, delete `v{n+1}/` and return 500.
  5. After COMMIT, delete every `v{k}/` with `k <= n`, which removes the previous
     version. Ignore folders that are already gone.
- **DELETE:** `BEGIN IMMEDIATE` → re-read the row → remove `slugs/{slug}` (the site 404s
  at once) → delete the row → COMMIT → delete `sites/{site_id}/`.
- **Crash recovery:** on startup, inside one `BEGIN IMMEDIATE`, the API:
  1. sets `current` to `v{db_version}` and writes `slugs/{slug}` for every site where
     either is missing or differs;
  2. counts the orphans (the `slugs/*` entries whose name is not the slug of a DB row,
     and the `sites/*` entries whose name is not the id of a DB row) and logs one
     warning with both counts. It never deletes them.
  Startup is never destructive: a lost or replaced DB must not wipe the sites on disk,
  and nothing on disk can tell a lost DB from a crash. A crash between PUT steps 3 and 4
  is safe: `v{n}/` still exists, because cleanup only runs after COMMIT. Orphans left by
  a crashed POST or DELETE stay on disk, are reported at every startup, and are removed
  by an operator.
- A request already streaming a file from a deleted version finishes, because POSIX
  keeps unlinked open files readable. A request that resolved the old version but had not
  opened the file yet gets 404. That race is accepted.
- The file list in `GET /v1/sites/{id}` comes from walking the current version folder.

## Limits

| Limit | Value | How it is enforced |
|---|---|---|
| Request body | 5 MiB (5,242,880 bytes) | Bytes counted while streaming. Abort with 413 once over. `Content-Length` over the limit is rejected early, but never trusted alone, so chunked bodies are covered. |
| One file | 1 MiB (1,048,576 bytes) | Measured on the bytes written: after base64 decode, or UTF-8 encoded. |
| Files per site | 100 | Counted per upload, since every upload is the whole site. Checked right after JSON parsing, before any per-file work. |
| Sites per key | 10 | Counted inside the POST write transaction, so concurrent POSTs can't exceed it. Revoked keys keep their sites. |
| Extensions | `html css js svg png jpg jpeg webp ico txt json` | Case-insensitive match on the last `.` suffix. Files with no extension are rejected. |

Content-Type comes from the extension only, never from sniffing. The text types (html,
css, js, txt) are declared `charset=utf-8`, so uploads of those types should be UTF-8.
The API does not check this. json, svg and the image types carry no charset parameter:

| Ext | Content-Type |
|---|---|
| html | `text/html; charset=utf-8` |
| css | `text/css; charset=utf-8` |
| js | `text/javascript; charset=utf-8` |
| svg | `image/svg+xml` |
| png | `image/png` |
| jpg, jpeg | `image/jpeg` |
| webp | `image/webp` |
| ico | `image/x-icon` |
| txt | `text/plain; charset=utf-8` |
| json | `application/json` |

## Path rules

Upload paths are relative, `/`-separated, and used exactly as given. Reject (422
`path_invalid`) a path that:

- is empty, or absolute (starts with `/`);
- has an empty segment (`a//b`, a trailing `/`) or a `.` or `..` segment;
- contains a backslash, NUL, or any other control character (U+0000–U+001F, U+007F);
- has a hidden segment (any segment starting with `.`);
- has a segment over 255 UTF-8 bytes, or is over 1024 UTF-8 bytes in total;
- collides with another path in the same upload. Let
  `key(s) = unicodedata.normalize("NFC", s).casefold()`. Collect a key for each file path
  and for each of its directory prefixes (`a`, then `a/b` for `a/b/c.html`). Reject when
  two file keys are equal, when a file key equals a directory key (`x.js` together with
  `x.js/a.html`), or when two directory prefixes share a key but are spelled differently
  (`A/x.html` together with `a/y.html`). This covers duplicates that differ only by case
  or Unicode form, which collide on case- or normalization-insensitive filesystems such
  as macOS.

A path that passes these rules but is still too long for the server's filesystem (for
example over macOS's 1024-byte absolute-path limit once the data dir is prefixed) is
rejected with the same 422 `path_invalid`, never a 500.

After those checks, `(version_dir / path).resolve()` MUST pass
`is_relative_to(version_dir)`. Symlinks are never followed: the API only creates regular
files, and the sites server rejects any path whose resolved form differs from its joined
form (the data dir is resolved once at startup).

JSON upload paths are never URL-decoded, so `%2e%2e` in an upload is a literal file
name. Percent-encoded traversal is the sites server's problem (see below).

## Serving rules

With `AGENTACK_SITES_DOMAIN` set, the sites server first routes by `Host` (lowercased, any
port stripped the same way on both sides):

- `{slug}.{domain}`, exactly one label that is a valid site name (`app.names.is_site_label`:
  an old `^[a-z2-7]{16}$` slug or a 3-30 character name) and not a reserved name
  (`www`, `api`, `mcp`, `sites`, `agents`, `trial`, `expired`, `moved`, …): that site, served at the root. Its paths follow the
  rules below with `/` in place of `/s/{slug}/`. A site with no `robots.txt` gets a default
  one (search engines allowed, so they read the noindex; AI training crawlers kept out).
- The host of `AGENTACK_SITES_BASE_URL`: the home page, `/guest`, static files,
  `robots.txt` and favicons, as below. `/s/{slug}/{path}?{query}` answers 301 to
  `{scheme}://{slug}.{domain}/{path}?{query}`, built only from the validated slug and the
  configured domain (never the request's `Host`), with no existence check: the site's
  host answers 200, 404 or 410.
- Any other host: the plain 404, except `/healthz` (the container health check asks
  `127.0.0.1`).

With the setting empty the server ignores `Host` and everything below applies as written.

- Only `GET` and `HEAD` are served. Other methods return 405 (an HTML page, with
  `Allow: GET, HEAD`). HEAD responses carry the GET headers and no body.
- `GET /healthz` returns 200 `{"status":"ok"}`. It exists for container health checks.
  It touches no data, does no slug regex check and carries the same security headers.
- `GET /` returns the sites home page (see Web pages). Any other path outside `/s/`
  returns 404.
- `/s/{slug}` redirects (308) to `/s/{slug}/` when the slug is a valid site name.
  It doesn't check whether the slug exists, so the redirect reveals nothing. The query
  string is dropped.
- `index.html` is required at the root of every site. A request path that is empty or
  ends in `/` gets `index.html` appended first, so `/s/{slug}/` serves the root
  `index.html` and `/s/{slug}/docs/` serves `docs/index.html`.
- The sites server checks the resulting **decoded** path with the same per-path rules as
  uploads. It also rejects a raw path containing `%2f`, `%5c` or `%00` (any case).
- Lookup order for `/s/{slug}/{path}`: check the slug format → read and validate
  `slugs/{slug}` (UUIDv4) → read and validate `sites/{id}/current` (`^v[1-9][0-9]*$`) →
  check the path rules → resolve the path and confirm it stays inside the version folder.
  A failure at any step returns 404 (see Pointer-file format), except for a renamed site's
  old name: no `slugs/{slug}`, and a valid `slugs/moved/{slug}` whose end is after this
  server's clock, answers 301 to the same path and query at the new name (built with
  `site_url()` from the validated new name). A live pointer always wins over a redirect.
- A slug that isn't a valid site name, an unknown slug, a missing file, a
  directory requested without a trailing `/`, a hidden file, any traversal attempt or
  any other unknown path returns **404** with one static HTML page, byte-identical
  whatever the cause. It never reflects any part of the request (path, query, headers
  or slug) and carries `<meta name="robots" content="noindex">`. Unexpected errors get a
  static HTML 500 page.
- Every response, including `/healthz`, redirects, 404s and 405s, carries:
  - `Content-Security-Policy: sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox`
  - `X-Content-Type-Options: nosniff`
  - `Referrer-Policy: no-referrer`
  - `Cache-Control: no-cache`. The browser revalidates on every load, so a PUT shows up
    immediately; `ETag`/`Last-Modified` keep revalidation cheap.
- Files are served with `ETag` and `Last-Modified`. A matching `If-None-Match` or
  `If-Modified-Since` gets 304 with no body.
- The sites server never sets a cookie (it strips any `Set-Cookie`). Uploaded files are
  served as bytes: never executed, never rendered or templated on the server.

## Web pages

All pages share one stylesheet (`app/ui/ui.css`: AgenTack's light navy-and-teal look,
light only because the logo is drawn for light backgrounds, system fonts, WCAG AA
contrast) and the same logo (`/agentack-logo.png`), rendered by
`app/ui`, which uses only the standard library. Pages and assets are built once, when the
app starts; nothing is read from disk per request. Nothing loads from another origin: no
CDN, no web fonts, and the favicon is a `data:` URI. The one exception is Cloudflare
Turnstile on the sites home page, loaded only when a visitor asks for a trial key.

The sites home page is the one sites-server response without the CSP sandbox, and only
when `TURNSTILE_SITE_KEY` is set, because Turnstile cannot run in a sandboxed document. It
is a fixed page built at startup, never user content, and a 200 for exactly `/` gets
instead: `default-src 'none'; script-src 'self' https://challenges.cloudflare.com;
frame-src https://challenges.cloudflare.com; connect-src <API origin>; style-src
'sha256-<its inline style>'; img-src data:; base-uri 'none'; form-action 'none';
frame-ancestors 'none'`, plus `X-Frame-Options: DENY` and the usual `nosniff`,
`no-referrer` and `no-cache`. Everything else on the sites server, the 405 for `/` and
`/home.js` included, keeps the sandbox headers. `/home.js` never stores the key; it hands
it to the dashboard as `<api>/dashboard#key=…`, a fragment browsers never send, which the
dashboard reads once and removes with `history.replaceState`.

| Server | Route | Page |
|---|---|---|
| Sites | `GET/HEAD /` | What AgenTack is, where sites live, a curl example built from the configured API base URL, "Try it free" (or, with no `TURNSTILE_SITE_KEY`, how an operator makes a key), a link to the dashboard. Stylesheet inlined. With trial keys off: no JavaScript and the usual sandbox headers. With them on: see below. |
| Sites | `GET/HEAD /home.js` | The "Try it free" script; exists only when `TURNSTILE_SITE_KEY` is set. |
| Sites | any miss, 405, 500 | Static HTML error pages (see Serving rules). |
| API | `GET/HEAD /` | Base URL, the auth header, the endpoint table, the limits, links to the dashboard and the sites server. No JavaScript. |
| API | `GET/HEAD /dashboard` | The owner dashboard shell (sign in, list, open, copy, delete, publish or update from a folder); all behaviour is in `/dashboard.js`. |
| API | `GET/HEAD /ui.css` | The shared stylesheet. |
| API | `GET/HEAD /dashboard.js` | The dashboard script. |

The four API routes are fixed routes served from in-memory bytes: there is no static-files
mount and no filesystem lookup by request path. Any other method on them gets the JSON
405, and `/dashboard/`, `/docs/`, `/openapi.json` and `/favicon.ico` stay JSON 404s (a
browser asking for a missing page with `Accept: text/html` gets the branded 404 page
instead, outside `/v1/` and `/auth/`; app.api.errors). Every
response from these four routes carries exactly:

- `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`
- `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `X-Frame-Options: DENY`, `Cache-Control: no-store`
- `Content-Type` with `charset=utf-8` (`text/html`, `text/css` or `text/javascript`)

No Set-Cookie, and no CORS headers anywhere: the dashboard is same-origin only. `/v1`
responses get none of these headers; they are unchanged.

**The dashboard is on the API origin on purpose.** The sites origin serves untrusted,
agent-written content, so it must never see an API key. On the API origin, XSS is the
threat that matters, so the dashboard is built to leave no opening:

- The key is typed into a password input (`autocomplete="off"`, no `name`; the input is
  cleared after sign-in), kept in one JavaScript variable for the tab only, and checked
  with `GET /v1/sites`. By default it is gone on reload. Remembering it is opt-in: an
  unticked box, "Keep this key in this tab until I close it", stores it after a successful
  sign-in in `sessionStorage` under one fixed name, which is per tab and is cleared when
  the tab closes. On load a stored key goes through the normal sign-in (one list call).
  The script removes it on sign-out, on any 401 and when the box is unticked. Every
  storage call is wrapped in `try`/`catch`; if storage throws, the key stays in memory
  only. It is never written to localStorage, cookies, the URL, the DOM or the console.
  A stored key is readable by any script that runs on the API origin, so this does not
  add a defence against XSS; it relies on the ones below (the strict CSP and no
  HTML-injection sinks). Owners on a shared computer should leave the box unticked.
- The page has no inline script, no inline style and no inline event handlers; the CSP
  forbids them anyway. The script builds every node with `createElement`, `textContent`
  and `setAttribute`, shows server text only through `textContent`, sets a link's `href`
  only for `http:`/`https:` URLs, and calls `fetch` only with relative `/v1/` URLs.
  Tests read the served script and fail on `innerHTML`, `eval`, `localStorage`,
  `indexedDB`, `document.cookie`, absolute URLs and the like.
- Delete, and update from a folder, are two-step confirmations inside the page; nothing
  uses browser dialogs.
- Publish and update from a folder (`<input type="file" webkitdirectory>`): the folder's
  own name is stripped from paths; hidden files and other extensions are skipped and
  listed; text files (html, css, js, svg, txt, json) go as utf8 when they decode cleanly,
  everything else as base64. The limits (100 files, 1 MiB per file, 5 MiB body,
  `index.html` at the root) are checked in the browser only for fast feedback; the server
  stays authoritative.

## Threat model

| Threat | Mitigation |
|---|---|
| Path traversal on upload | Strict path rules, then `is_relative_to(version_dir)`. |
| Path traversal on serving (`..`, `%2e%2e`, `%2f`) | Decoded path checked with the same rules, encoded separators rejected, resolved path checked, 404. |
| Symlink escape | API writes regular files only. Sites server rejects any path whose resolved form differs. No symlinks in the layout. |
| Zip-slip, zip bombs | No archives: uploads are JSON with one entry per file. |
| Oversized or chunked uploads | Streamed byte count (5 MiB), per-file limit after decode (1 MiB), 100 files per site, 10 sites per key. |
| Cross-tenant access | Every site query filters by the caller's key id. Another key's site is 404, never 403. |
| ID or slug enumeration | Random UUIDv4 ids. Site names are readable and guessable (old sites keep 80-bit random slugs); `GET /v1/names/{name}` needs a key and is limited to 30 checks a minute. Uniform 404s. The redirect doesn't check existence. |
| Uploaded JS attacking the API | Separate origin. API keys are bearer headers; the email sign-in session is a `__Host-` cookie that a site's subdomain can't read or set, and the `/v1` routes accept it for writes only from the API's own origin. Only `POST /v1/trial-keys` sends CORS headers, for exactly the sites home origin; sandboxed pages send `Origin: null`, so their JSON preflight fails. |
| Uploaded JS attacking other sites | CSP `sandbox` without `allow-same-origin` gives every page an opaque origin, so pages can't read each other or share storage. |
| Malicious SVG or HTML | Served only from the sites origin, under the same CSP sandbox. |
| MIME sniffing | Content-Type from an extension allowlist, plus `nosniff`. |
| Key leakage from the DB | Only SHA-256 hashes are stored. Keys are shown once at creation. |
| Compromised sites server reads key hashes | The DB is not mounted there: the sites container gets only `data/sites` and `data/slugs`, read-only. |
| Tampered or corrupt pointer files | `slugs/*` must be a UUIDv4 and `current` must match `^v[1-9][0-9]*$`, or the result is 404. Unvalidated contents are never joined into a path. |
| Key leakage via referrer | `Referrer-Policy: no-referrer`. Keys only ever travel in headers. |
| Abuse through signup | No public signup. Standard keys come only from the CLI. Trial keys need an invisible Turnstile check verified server-side, are limited to 3 per visitor IP per 24 hours (counted under a write lock), and work for an hour; their sites are deleted within `PURGE_INTERVAL_SECONDS` after that. IPs are stored only as salted hashes. Limiting trial sites' size and content is a later step. |
| The purge deleting the wrong sites | Keys are chosen by current kind and expiry, re-checked under the write lock per site; standard keys raise `PurgeRefused`; tests cover old standard keys and a trial key turned standard. |
| Uploaded JS reading a trial key off the sites home page | The home page is on the sites origin, but uploaded pages are sandboxed into an opaque origin, so they can't script it, frame it (`frame-ancestors 'none'`) or read its storage (it stores nothing). The key is a one-hour trial key. |
| Half-written site served | New version written fully before the atomic `os.replace` of `current`. |
| Lost or replaced DB wipes the sites on disk | Startup recovery never deletes anything. It only repairs pointers for sites in the DB and logs a count of orphans. |
| A key exposed to untrusted site content | The dashboard lives on the API origin only. The sites origin sees only a trial key, on its home page, which is never user content (see above). |
| XSS on the API origin steals a key from the dashboard | Strict CSP (`script-src 'self'`, no inline script or style), DOM built with `textContent`, no HTML from strings, fetch only to `/v1/`; covered by tests that read the served script. |
| Key persisted in the browser | Kept in a variable for the tab only. Only if the owner ticks the box is it also kept in that tab's `sessionStorage`, cleared on tab close, sign-out, any 401 and untick; never in localStorage, cookies, the URL or the DOM. Scripts on the API origin can read it there; the strict CSP and the absence of HTML-injection sinks are the mitigation. |
| Clickjacking the dashboard | `frame-ancestors 'none'` and `X-Frame-Options: DENY`. |
| A forged, replayed or misclicked admin action | Only a POST from the API's own origin, with a valid admin session, a one-time token bound to that session, action and item, and `ADMIN_PASSWORD` again (wrong ones count toward the sign-in lockout). A done token never acts twice. Buttons sit only on detail pages and open a confirmation page first; every attempt is in the append-only admin log. |
| A build token stolen from the build service or the page | It opens only `GET /v1/account` and the site routes, for one account, for at most 60 minutes; never key management, sign-in or more tokens. Stored only as a hash; `DELETE /v1/build-tokens`, revoking the key or deleting the account stops it at once. |
| Another site minting tokens with someone's session | `POST /v1/build-tokens` takes the cookie only from this origin (`Sec-Fetch-Site`/`Origin`), like every cookie write; a user's site on a sibling subdomain is `same-site`, not `same-origin`, and is refused. |
| The build page talking to more hosts than it needs | Only `/build`'s CSP adds a `connect-src` source, and only the build service's origin; the setting is validated so nothing can break out of the CSP source. |
| Error pages leaking request data | One static 404 body for every cause; nothing from the request is reflected. |

## Known limits and trade-offs

- Sandboxed pages have an opaque origin, so they can't use localStorage, sessionStorage,
  IndexedDB or cookies. For the same reason, `fetch()`/XHR of the site's own files and
  `<script type="module">` fail, because those requests are cross-origin (`Origin: null`)
  and no CORS headers are sent. Sites must use classic `<script src>` and inline data.
- With `AGENTACK_SITES_DOMAIN` set, each site is its own origin (`{slug}.{domain}`) and
  root-relative links (`/style.css`) work. The sites are still subdomains of the product's
  registrable domain, so a site and the API are the same *site* to a browser: SameSite
  cookies flow between them and `Sec-Fetch-Site` says `same-site`. The API's only cookies
  are `__Host-` cookies (no `Domain`, `Secure`, `Path=/`: a subdomain can neither read nor
  overwrite them), every state-changing request must come from the API's exact origin,
  and no site origin gets CORS. The sandbox also keeps a site's own scripts from setting
  cookies at all. A separate registrable domain is still the stronger setup, and needs only
  a new `AGENTACK_SITES_DOMAIN` plus DNS.
- With the setting empty, sites are path-based (`/s/{slug}/`): isolation between sites
  relies on the CSP sandbox, not on origins, and root-relative links break.
- PUT replaces the whole site. There are no partial updates.
- SQLite and local disk mean a single node.
- Rate limiting is optional and not designed here.
- Revoking a key leaves its sites live but unmanageable through the API.
- If the DB is lost, the sites on disk stay live (their slug and `current` files are
  intact) but can't be managed through the API. Orphans are never cleaned up
  automatically; an operator restores the DB or removes them by hand.
- uvicorn has no header or body read timeout, so a client that trickles bytes (or sends
  nothing at all) can hold a connection open indefinitely. Deployments MUST put a proxy
  with read timeouts in front (Cloudflare Tunnel, or nginx `client_header_timeout` and
  `client_body_timeout` of 10s). Locally both services bind 127.0.0.1.
- Restoring an older DB backup makes startup recovery point each site's `current` at
  the backup's version. If that version folder was already deleted, the site returns
  404 until its next PUT.
- The dashboard needs JavaScript. Plain http is only for localhost: beyond it, serve the
  API over https, which the key needs in transit and which the clipboard API and password
  managers expect.

## Out of scope for now

Custom domains, a user signup UI, partial updates, server-side code.

# AgenTack

Website: [agentack.site](https://agentack.site)

AgenTack makes and hosts websites with AI: describe your site in our chat, or ask your own AI agent, and get a live link. Developers and agents publish a static site with one HTTP request or the create_website MCP tool.

Three ways in, each turned on by a setting:

- **Build with AI** (`/build`, with `AGENTACK_BUILD_URL`): people describe their site in a chat,
  and the builder writes and publishes it in about 5 to 10 minutes. No agent of their own needed.
- **Your own AI agent** through the [MCP server](#mcp-server) (`create_website`, with
  `AGENTACK_MCP_URL`): Claude and other MCP apps publish a site and reply with its link.
- **The HTTP API** (`/v1`): any agent, script or curl command.

People can try it as a guest with no sign-up (with free keys on). Plans are on `/pricing`: Free,
Pro and Scale; there is no checkout yet, and the operator moves an account to a plan by hand.

Under the hood an agent sends the site's files as JSON, gets back a URL, and can replace or
delete the site later.
Uploaded pages are served from a separate origin, inside a CSP sandbox, and never run on
the server.

```
 agent / curl ──Bearer key──▶  API   :8000  /v1/...      SQLite + writes site files
                                      │                    (data/agentpages.db, data/sites, data/slugs)
                                      ▼ writes
 browser ────────────────────▶ sites :8001  {slug}.<AGENTACK_SITES_DOMAIN>/ (or /s/{slug}/)
                                             read-only: data/sites + data/slugs only,
                                             never the DB; CSP sandbox on every response
```

## Build with AI in 58 seconds

<a href="docs/images/agentack-demo.mp4"><img src="docs/images/agentack-demo-poster.jpg" width="720" alt="Still from the demo video: the Build with AI chat beside the finished Golden Crust Bakery site, a floating QR code, the address golden-crust-bakery.agentack.site marked Live, and a phone showing the same site"></a>

Someone asks Build with AI for "A website for my bakery"; the builder asks three questions, plans,
writes, checks and reviews the site, publishes it with its address and a QR code, and turns it blue
on request ([MP4, no sound](docs/images/agentack-demo.mp4)). The home page plays it with music.
The bakery is invented. The video is made in code: see [demo-video/](demo-video/README.md).

## How it works in 12 seconds

<img src="docs/images/how-it-works.webp" width="720" alt="Animated clip: the AgenTack title over screenshot cards in 3D, then close-ups of the sites home with its curl example, the dashboard sign-in key field, Publish a folder above two sites, the sample site's address strip, and the sandbox lab's All 5 promises hold line, before pulling back to the title">

What AgenTack is, signing in with an API key, publishing a folder, the live address and the sandbox ([MP4 version](docs/images/how-it-works.mp4)).

## Screenshots

These screenshots come from a local run of this code on the default ports with scratch
data; times are UTC.

<img src="docs/images/01-sites-home.webp" width="720" alt="Sites home page with the AgenTack headline, a curl command that publishes a site, and cards for publishing, serving and updating">

Sites home (`http://localhost:8001/`): what AgenTack is, and a curl example for publishing.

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
ports, edit only `.env`: set the host ports `AGENTACK_API_PORT` / `AGENTACK_SITES_PORT`
and the matching `AGENTACK_API_BASE_URL` / `AGENTACK_SITES_BASE_URL`. `docker compose`
reads the same `.env` for the host ports and for the base URLs both servers use to build
their links and examples (and the site URLs the API returns), and `demo.sh` picks up both
base URLs from it and checks that both home pages show its API base URL. After changing
`.env`, run `docker compose up -d` again so the containers get the new values. An exported
`AGENTACK_*_BASE_URL` overrides the file.

Without Docker (Python 3.12 and [uv](https://docs.astral.sh/uv/)), run `make api` and
`make sites` in two terminals, then the demo:

```bash
uv sync
make api      # terminal 1
make sites    # terminal 2
CREATE_KEY_CMD="uv run agentack create-key --name demo" ./examples/demo.sh   # terminal 3
```

### Site addresses

`AGENTACK_SITES_DOMAIN` decides where users' sites live. Every address is built by one
function, `site_url()` in `app/siteurl.py`: the API's `url`, the internal key endpoint, the
trial bar's report link, the dashboards (they show the API's `url`), llms.txt, the docs and
the home page demo.

- **Set** (production: the zone, e.g. `example.com`): each site lives at
  `<scheme>://<slug>.<domain>/`, the scheme taken from `AGENTACK_SITES_BASE_URL`. Every
  site is its own origin, so root-absolute links (`href="/style.css"`) work. The sites
  server routes by `Host`: exactly one label that is a valid site name (see
  [Site names](#site-names); compared in lowercase, any port ignored on both sides) directly
  under the domain serves that site at `/`; the host of `AGENTACK_SITES_BASE_URL` keeps the sites home page, `/guest`, static
  files and `robots.txt`, and answers every old `/s/<slug>/<path>?<query>` with a 301 to the
  site's own address (built only from the validated slug and the configured domain, never
  from the request). Every other host gets the plain 404; `/healthz` answers on any
  host that isn't a site, for the container health check. A site without its own
  `robots.txt` gets one that lets search engines read its noindex and keeps AI training
  crawlers out. Needs a wildcard DNS record and proxy route for `*.<domain>`
  (deploy/RUNBOOK.md, step l3).
- **Empty** (the default): sites stay at `AGENTACK_SITES_BASE_URL/s/<slug>/` and the
  sites server ignores `Host`, exactly as before.

Both the api and sites services need the same value (docker-compose.yml passes it to
both). Locally, browsers resolve every `*.localhost` name to this machine, so
`AGENTACK_SITES_DOMAIN=localhost:8001` puts a site at `http://<slug>.localhost:8001/`
with no DNS setup.

Production keeps users' sites on a registrable domain of their own, apart from the
product's: the API, pages and MCP server on one domain (`AGENTACK_API_BASE_URL`), the sites
on another (`AGENTACK_SITES_DOMAIN`). A browser then treats every site as another site
than the product, so SameSite cookies and the same-origin checks never meet a site's
origin, and a bad site can't borrow the product's name or reputation. Putting the product
on its own domain is configuration only (deploy/RUNBOOK.md, step l4). Sign-in cookies
belong to one host, so everyone signs in again after it.

The sites domain then has three kinds of host, all served by the read-only sites server:

| Host | Serves |
|---|---|
| `agents.<sites domain>` (`AGENTACK_SITES_BASE_URL`) | the page for developers and agents, `/guest`, and that host's own `sitemap.xml` and `robots.txt` |
| `<sites domain>` | the people's pages (`app/ui/site_domain.py`): a landing page (hero, how it works, a card per guide, what you get and its limits, questions in FAQPage JSON-LD, a closing call to action) and one guide per AI tool (ChatGPT, Claude, Gemini, Grok, Cursor) plus site names, each with a breadcrumb, and `/keep-your-site` (how to keep a guest site, built only with free guest keys and `AGENTACK_KEEP_ENABLED` on); in the light look of the product's pages with their own layout (`.ag-sites` in `ui.css`), and their own `sitemap.xml`, `robots.txt` (every crawler welcome) and `llms.txt` |
| `<name>.<sites domain>` | users' sites |

The bare domain gets those pages only when it is neither the sites host nor the product
(`siteurl.sites_apex_url`); otherwise it is the plain 404 as before. `agent` and `agents`
are reserved site names, so no site can take the sites host's address. Each people's page
answers a different question (no reworded copies, which search engines demote as doorway
pages), says only what the settings enforce, and calls a tool AgenTack hasn't been tested
with untested. The product's guides and these pages link to each other in their footers.

### Site names

A site's name is the first label of its address (`<name>.<domain>`, or the part after
`/s/`). `app/names.py` is the one check of what may name a site, used by the storage
layout, the sites server's routing and `/s/` links. Two shapes are valid:

- **Names** (every new site): 3 to 30 characters of `[a-z0-9-]`, starting with a letter,
  ending with a letter or a digit, with no `--` (so no `xn--` punycode). A requested name
  is trimmed and lowercased; anything else is refused (`name_invalid`), never fixed.
- **Old slugs**: the 16 random characters of `[a-z2-7]` of sites made before names. They
  keep working at the same addresses in both modes; nothing rewrites them.

`www`, `api`, `mcp`, `sites`, `admin`, `app`, `mail`, `static`, `status`, `send`, `rsend`,
`agent`, `agents`, `expired`, `trial` and `moved` are reserved (`RESERVED_LABELS`; the last
three are directories inside `data/slugs/`): they never route to a site, even if a pointer
file existed.

**Choosing.** `POST /v1/sites` takes an optional `"name"`. Without one, standard and kept
keys get a name from the uploaded `index.html`'s `<title>` (else its first `<h1>`):
accents dropped, lowercased, hyphens between words, cut to 30 at a hyphen. If that name is
taken, `-2` to `-9` are tried; if it's blocked or all are taken, the site gets a readable
random name, `adjective-noun-NNNN` (`calm-river-4821`, from `app/name_words.py`), and after
a few collisions an old-style random slug, so publishing never fails because of names. Free
trial keys always get a random name and can't choose one (`name_not_allowed`). The
dashboard's "Site name" field fills itself from the folder's title, shows the full address
and checks it as you type (`GET /v1/names/{name}`); empty, the server picks.

**Blocked names.** Every new name, chosen or picked, goes through a filter
(`app/names_blocklist.txt`): profanity and slurs (the English list from LDNOOBW, CC BY 4.0,
plus a few common words in German, French, Spanish and Persian), names that imitate this
service, AI companies, big brands, banks, couriers and tax offices, and phishing words
(`login`, `verify`, `account`, `wallet`, …). Matching ignores hyphens and digits after
mapping look-alikes (`0`→o, `1`→l, `3`→e, `4`→a, `5`→s, `7`→t, `8`→b). Every term blocks
as a whole word or a run of words (`sign-in` is `signin`); terms of 5 or more letters also
block inside a word, except the phishing words and generic ones like `bank` and `police`
(marked `=` in the list), which block only as whole words: `my-account` is blocked,
`accountant-portfolio` isn't. Brands block anywhere, so `apple-support` is blocked while
`customer-support-guide` passes, and `classroom-notes`, `assistant-guide` and
`upsilon-math` pass too. A short allow list keeps ordinary words such as `therapist`,
`basement` and `pineapple` usable.

**Released names.** When a site is deleted (by its owner, the purger or an operator), its
name goes into the `released_names` table and stays unavailable to every other key for 90
days, so nobody else can put a site at an address people still have; the key that deleted
it can take it back. After an operator's `delete-site` (an abuse report) the name is held
from its own key too, so the same site can't come straight back at the same address.
`agentack release-name NAME` frees one early. Taken, reserved, blocked
and released names all get the same answer, `409 name_unavailable`, so the API can't be
used to learn which. The name is checked and inserted in one write transaction, and
`sites.slug` is `UNIQUE`, so two requests can never get the same name.

Names are readable on purpose, which also makes them guessable: an unlisted site is found
by anyone who tries its name. The old 80-bit slugs were not.

### Renaming

`PATCH /v1/sites/{id}` with `{"name": "new-name"}` renames a site (its owner only; free
trial keys can't, `name_not_allowed`). The new name goes through the same format check,
filter and availability as a new site's; the same name again changes nothing. The dashboard
has a **Rename** button on each site with the same live address and check.

- **The old name** is released like a deleted site's: held for 90 days from every other key,
  while the renaming key may take it back (a new site or a rename back).
- **It redirects.** Until that hold ends, every request to the old name (its own host, or
  `/s/<old>/…`) gets a 301 to the same path and query at the new name. The redirect is a
  file, `data/slugs/moved/<old>`, holding the new name and the hold's end; the sites server
  ignores it from that moment, so it can't outlive the hold even if the purger never runs
  (the purger removes ended ones). It also ends at once when the hold ends early or the name
  is used again: `agentack release-name`, the key taking the name back, or the site being
  deleted (its old names stay held; after an operator's `delete-site` from the owner too). A
  live site always wins over a redirect. Renaming again points every old name straight at
  the newest one.
- **Limit:** 5 renames per site in any 24 hours (`429 rate_limited`, with `Retry-After`).
- **Crash-safe order.** With the DB write lock held: (1) the new name's trial or kept
  marker (so a restricted site is never served without it), then its pointer; (2) the old
  name's redirect file (the old pointer still wins); (3) one transaction: the site's new
  name, the old one released with the site it moved to (`released_names.moved_site`), the
  rename counted (`site_renames`); (4) after COMMIT, earlier old names are repointed, then
  the old pointer and marker go. A failure before COMMIT undoes every file. After a crash,
  startup recovery keeps the pointer the DB names and removes a second pointer to the same
  site (and its marker), then rebuilds `data/slugs/moved/` from the DB.

Standard keys are managed only with the CLI, inside the API container (or with
`uv run agentack` locally). There is no signup endpoint; the only other way to get a key
is a [free trial key](#free-trial-keys), which works for an hour.

```bash
docker compose exec api agentack create-key --name me    # prints the key once
docker compose exec api agentack list-keys               # never prints keys
docker compose exec api agentack revoke-key 1            # immediate
docker compose exec api agentack trial-stats             # how trial keys are used
docker compose exec api agentack purge-expired --dry-run # what the purge would delete
```

## Free trial keys

"Try it free" on the sites home page gives a visitor a key that works for one hour, with
no sign-up and no email. The visitor clicks **Get a free 1-hour key**, an invisible
[Cloudflare Turnstile](https://developers.cloudflare.com/turnstile/) check runs, and the
page shows the key once, with a countdown, a ready-to-copy curl command and a link that
opens the dashboard already signed in. Trial keys look like `ap_trial_…`, so logs and
support can tell them apart.

- `POST /v1/trial-keys` with `{"turnstile_token": "…"}` checks the token with Cloudflare
  (`siteverify`), then answers 201 with `{"key", "expires_at", "ttl_seconds", "example_curl"}`.
- One visitor IP may make `TRIAL_KEYS_PER_IP_PER_DAY` keys (3) in any 24 hours; the next
  one is 429 `rate_limited` with `Retry-After`. The limit is checked before Cloudflare, so
  a blocked visitor never spends a token. The IP is stored only as an HMAC-SHA256 with
  `IP_HASH_SALT`, never in the clear; an IPv6 /64 counts as one visitor.
- Expired keys get 401 `key_expired`, "Trial key expired. Create a new one or keep your site
  (coming soon).", on every endpoint and in the dashboard sign-in, also mid-upload.
- Sites published with a trial key are deleted after it expires, by the purge below. Each
  site also records the kind of key that made it (`sites.key_kind`).
- Existing keys are untouched: the schema migration on startup adds the new columns, and
  existing keys stay `standard`, with no expiry.

| Variable | Server | Default | What it does |
|---|---|---|---|
| `TURNSTILE_SITE_KEY` | sites | empty | Public Turnstile site key. Empty: the home page keeps the old "an operator creates keys" card. |
| `TURNSTILE_SECRET_KEY` | API | empty | Turnstile secret. Empty: `POST /v1/trial-keys` is 503 `trial_keys_disabled`. **Secret.** |
| `IP_HASH_SALT` | API | empty | Salt for the IP hash, at least 16 characters (`openssl rand -hex 32`). Required when the secret is set; the API refuses to start without it. **Secret.** |
| `TRIAL_KEY_TTL_MINUTES` | both | 60 | How long a trial key works. |
| `TRIAL_KEYS_PER_IP_PER_DAY` | both | 3 | Trial keys per visitor IP in any 24 hours. |
| `PURGE_INTERVAL_SECONDS` | purger | 300 | How often expired trial sites are deleted. |
| `ADMIN_PASSWORD` | API | empty | Turns on the `/admin` pages (stats, sites, keys, names, the admin log, and the operator actions); at least 16 characters. Empty: `/admin` is a 404. A secret: only in `.env`. |
| `AGENTACK_ADMIN_TIMEZONE` | API | empty | An IANA time zone such as `Europe/Berlin`: the `/admin` pages show times in it, with UTC in brackets. Display only; everything is stored, compared and logged in UTC, and the per-day counts stay UTC days. Empty: UTC. An unknown name stops the API at startup. |
| `AGENTACK_CLIENT_IP_HEADER` | API | empty | Header holding the visitor's IP, set by the proxy in front: `CF-Connecting-IP` behind Cloudflare. Empty: the TCP peer address. Set it only when the proxy is the only way in, or visitors can fake it. |
| `AGENTACK_GA_ID` | both | empty | GA4 measurement id (`G-…`). Empty: no analytics anywhere. See "Analytics". |
| `AGENTACK_CLARITY_ID` | both | empty | Microsoft Clarity project id. Empty: GA4 only. |
| `AGENTACK_OPERATOR_NAME` | both | empty | Who runs AgenTack (a person or a company), on `/about`, `/privacy`, `/terms` and in the footer. Empty: "run by its operator". See "About, Privacy and Terms". |
| `AGENTACK_OPERATOR_COUNTRY` | API | empty | The operator's country, also the Terms' governing law. Empty: no country line. |
| `AGENTACK_OPERATOR_ADDRESS` | API | empty | A postal address for the Privacy Policy. Empty: not shown. |
| `AGENTACK_FOUNDER_NAME` | API | empty | "Meet the founder" on `/about`, and a Person as the Organization's `founder` in the JSON-LD on `/about` and `/`. Empty: no section, no Person. See "About, Privacy and Terms". |
| `AGENTACK_FOUNDER_ROLE` | API | empty | The founder's role line, e.g. "Founder and developer". |
| `AGENTACK_FOUNDER_BIO` | API | empty | Plain text, escaped (no HTML). Paragraphs: a blank line, or `\n\n` in a one-line value. At most 2000 characters. |
| `AGENTACK_FOUNDER_LINKS` | API | empty | Comma-separated `https://` URLs (at most 6), shown as small links named after the site (LinkedIn, GitHub, X, else the domain) and used as `sameAs`. Anything else stops startup. |
| `AGENTACK_FOUNDER_PHOTO` | API | empty | A file path, e.g. `/data/about/founder.jpg`: JPEG, PNG or WebP (checked by content), at most 500 KB. A missing or bad file logs a warning and the section shows without a photo. |
| `AGENTACK_MCP_URL` | API | empty | The hosted [agentack-mcp](https://github.com/mrprogrammingx/agentack-mcp) endpoint, e.g. `https://mcp.example.com/mcp`. Shown on the home page, `/agents/docs` and `llms.txt`. Empty: not shown. See "MCP server". |
| `AGENTACK_INTERNAL_SECRET` | API | empty | Bearer secret for the internal key endpoint agentack-mcp calls, at least 32 characters (`openssl rand -hex 32`). Empty: the internal app does not start. **Secret.** See "Internal key endpoint". |
| `AGENTACK_INTERNAL_PORT` | API | 8002 | Port of the internal app inside the api container. Never published, never in the tunnel. |
| `AGENTACK_BUILD_URL` | API | empty | The [agentack-agents](#build-with-ai) build service's public address, e.g. `https://build.example.com` (an http(s) address with an optional path; nothing else is accepted). Set: the `/build` page exists, the header, home page and dashboard link to it, `/build`'s CSP may connect to that origin (no other page's may), and `/privacy` describes the builder. Empty: none of that. See "Build with AI". |
| `AGENTACK_BUILD_PROVIDERS` | API | empty | Plain text naming the AI model providers the build service sends requests to, for `/privacy`, e.g. `Google (Gemini) and OpenRouter`. At most 200 characters. Empty: "its AI model providers". Read only while `AGENTACK_BUILD_URL` is set. |

Compose passes the secret and the salt to the API only; the sites server gets the public
site key and the TTL. Set them in `.env` (or the server's `.env`, see
[deploy/RUNBOOK.md](deploy/RUNBOOK.md)) and never commit real values.

**Cloudflare setup.** In the Cloudflare dashboard, open **Turnstile** and choose **Add
widget**. Name it `AgenTack`, add your sites hostname (the host of
`AGENTACK_SITES_BASE_URL`, where the home page lives) under **Hostnames**, choose the
**Invisible** widget mode, answer **No** to pre-clearance, and create it. Copy the
**Site Key** into `TURNSTILE_SITE_KEY` and the **Secret Key** into `TURNSTILE_SECRET_KEY`.

**Local testing.** Cloudflare publishes
[test keys](https://developers.cloudflare.com/turnstile/troubleshooting/testing/) that
work on any hostname, `localhost` included: site key `1x00000000000000000000BB` (invisible,
always passes) with secret `1x0000000000000000000000000000000AA` (always passes), or secret
`2x0000000000000000000000000000000AA` (always fails). Use them only locally: a server with
the passing test secret hands keys to anyone. Set `TRIAL_KEY_TTL_MINUTES=2` to watch a key
expire.

**Expired trial sites are deleted.** The `purger` service in `docker-compose.yml` runs
`agentack purge-expired --loop`: every `PURGE_INTERVAL_SECONDS` (300) it finds trial keys
past their `expires_at` that aren't purged yet, deletes each of their sites with the same
code as `DELETE /v1/sites/{id}` (slug file first, so the site goes dark at once, then the
DB row, then the files), and sets the key's `purged_at`. Key rows are never deleted, so
`trial-stats` keeps counting them. Which keys qualify is decided by the key's current kind
and expiry, re-checked under the write lock for every site, so standard keys are never
touched, and neither is a trial key that a later "Keep it" step turns into a standard one.
A failure on one site is logged and the run carries on; that key is retried next time. The
old site URL then answers 404 with a "This demo site has expired" page (noindex), using a
small marker file in `slugs/expired/`; every other miss keeps the one generic 404. Run it by
hand with `agentack purge-expired` (`--dry-run` only lists), and pause it with
`docker compose stop purger`. Logs carry counts only: keys purged, sites deleted, bytes freed.

**Trial sites are marked as demos.** While a trial site is live, every response from it
carries `X-Robots-Tag: noindex, nofollow`, and every HTML page gets `<meta name="robots"
content="noindex, nofollow">` plus a fixed bar at the top: "Demo site · made with
AgenTack · expires in 47 min · Keep this site → · Make your own →" (phones drop "made
with AgenTack"). Visitors of a trial site are people, so the links go to the people's pages
on the API host: "Make your own" to the home page, "Keep this site" to
`/dashboard#keep-help`, a note on the sign-in card saying where Keep my sites is (a guest's
key lives only in the tab it was made in, so a site opened in a new tab arrives signed out).
The sites server can't read the DB, so the API writes `slugs/trial/{slug}` (the key's
`expires_at`) when a trial key publishes or updates, and removes it on delete and purge;
a future "Keep it" only has to remove that file. The bar is a Declarative Shadow DOM (no
script needed, the site's CSS can't reach inside) with `!important` inline styles and a
spacer below it; a small inline script counts down and puts the bar back if the site's
script removes or restyles it. If a site's CSP blocks inline script, the bar stays with a
static "expires at 14:05 UTC". Injected pages get a new `Content-Length`, no `ETag`, and
`Cache-Control: no-store`; Range is ignored, as everywhere on this server; CSS, JS and
images are served unchanged. Standard sites are byte-for-byte as before.

**Abuse protection.** A free key must be useless for phishing, malware or spam. On top
of Turnstile and the per-IP limit, trial sites (never standard ones) get:

- **A locked-down CSP header** on every response, 304s included: the usual sandbox
  without `allow-forms`, `script-src` only the banner's own script (by its SHA-256,
  computed from the script at startup), and `'none'` for `form-action`, `connect-src`,
  `object-src`, `base-uri`, `frame-src`, `worker-src`, `manifest-src` and
  `frame-ancestors`. Images, CSS (inline too), fonts and media may come from the site or
  any https URL. No page script runs, so it can't remove or empty the banner, and no form
  can submit. Pure CSS can still cover the bar; it is a warning, the CSP is the guard.
- **Banner placement by a real HTML tokenizer** (`app/storage/htmlscan.py`): right after
  the real `<body>`, ignoring "<body>" in scripts, comments, templates and attributes;
  without one, after `</head>` or the doctype, never before `<!DOCTYPE>`. The banner has a
  "Report abuse" mailto link when `AGENTACK_ABUSE_EMAIL` is set.
- **Expiry by time:** the sites server shows "This demo site has expired" as soon as the
  key's expiry passes; the purger still deletes the files.
- **Upload rules** (422 `trial_limit`, checked on publish and update; each message ends
  "Permanent keys don't have this limit.", or for a kept key says the operator can lift
  the rules, whom to email when `AGENTACK_CONTACT_EMAIL` is set, and tells the agent to send
  the request again once the user says they did; the site and update limits also say how
  much is used):
  at most `TRIAL_MAX_SITES` (3) sites per key, `TRIAL_MAX_FILES` (20) files and
  `TRIAL_MAX_SITE_BYTES` (2 MB) per site,
  `TRIAL_MAX_FILE_BYTES` (512 KB) per file, `TRIAL_MAX_UPDATES` (10) updates per key; only
  `.html .css .png .jpg .jpeg .webp .gif .avif .ico .txt .json .woff2 .woff .ttf .otf`; and no `<script>`, `<form>`,
  password, card-number or one-time-code inputs, `<iframe>`/`<object>`/`<embed>`, or
  `<meta http-equiv="refresh">` of any kind. HTML must be valid UTF-8 (no UTF-16/32 byte
  order mark, no other declared charset), so the rules check what the browser will show.
  Rejections are counted by reason in `trial-stats`.
- **Operator tools:** `agentack trial-disable --yes` (emergency stop: revokes every
  valid trial key and shows its sites as expired at once), `agentack site-info NAME`,
  `agentack delete-site NAME --yes`, `agentack release-name NAME` (frees a deleted site's
  name before its 90 days are up). The purger also removes "expired" markers older
  than 30 days. See deploy/RUNBOOK.md, "Abuse reports".

**The rules, shown before trying.** The "Try it free" card on the sites home page and a
"Limits for free trial keys" section on the API page (next to "Limits for full keys")
list what a trial allows: sites, files and sizes, file types, the demo bar and the TTL,
what's not allowed, how to keep a site, and the daily key limit. Both are rendered by one
helper from the same settings and constants the API enforces (`app/trial_rules.py`), so
the pages and the server can't disagree. The block has `id="trial-rules"`, and every
trial 422 upload rejection carries `"docs": "<sites base URL>/#trial-rules"` in its error
JSON. `AGENTACK_KEEP_ENABLED` (true) turns "Keep my sites" off everywhere: the pages then
say "(coming soon)" and `POST /auth/keep` answers 503 `keep_disabled`. It also needs email
sign-in (see "Email sign-in"), because keeping confirms the address.
`AGENTACK_CONTACT_EMAIL` (or else `AGENTACK_ABUSE_EMAIL`) adds "Need JavaScript or
forms? Ask for a full key."

**Keep my sites.** Before a guest's free key expires, its owner can keep the sites, with a
confirmed email. In either dashboard, "Keep my sites" (shown only for a free key) opens a
popup that asks for an email and calls `POST /auth/keep` (Bearer: the free key; body
`{"email"}`; from this origin only). The email gets a link that works once, for 15 minutes,
in that browser, and shares the sign-in limits (3 per address, 10 per IP, per hour). Opening
it shows a "Keep my sites" button; clicking it, before the guest time runs out:

- moves the free key's sites into the email's account (a new kept key if the email is
  new; an existing account otherwise, which is never rotated, so agentack-mcp keeps
  working), adds the free key's counters to it, and revokes the free key;
- signs the browser in to that account (the email sign-in session) and opens `/dashboard`.

Sites moved into a full (standard) account lose every restriction; into a kept account,
the restrictions stay, and its limits apply only to new publishes, so nothing moved is
lost. A confirmation after the guest time ran out changes nothing. The sites home page's
"Keep your site" card explains this for keys made there and opens the agent dashboard. The old `POST /v1/trial-keys/keep`, which took an email
without checking it, answers 410 `keep_moved`.

A kept key never expires, its sites lose the banner and are never purged, but **every
trial restriction stays**: the upload rules and limits, the trial CSP and noindex. Only an
operator lifts them, with `agentack upgrade-key KEY_ID` (kept → standard). Errors from
`POST /auth/keep`: `invalid_email`, `not_a_trial_key` (422), `unauthorized` or
`key_expired` (401), `forbidden` (403, not this origin), `rate_limited` (429).
Emails are personal data: they live only in the DB, never in logs or stats, and only the
operator sees them (`agentack list-kept`); `agentack delete-key KEY_ID --yes`
deletes a key, its sites and its email. The keep card says what the email is for and
how to have it deleted (`AGENTACK_ABUSE_EMAIL`). `trial-stats` counts keeps (all, 24 h,
7 days) and the keep rate (keeps ÷ trial keys that published).

**Measuring demand.** `agentack trial-stats` (add `--json` for one JSON object) prints
counts only: trial keys created (all time, last 24 hours, last 7 days), still valid,
those that published at least one site, sites published per trial key, a breakdown by
number of publishes, and trial sites live now. The API also logs `trial key N created` and
`trial key N published a site`, with no IPs or keys.

**The sites home page and its CSP.** Turnstile can't run inside the CSP sandbox that every
sites-server response gets, so when `TURNSTILE_SITE_KEY` is set the home page `/` (a fixed
page built at startup, never user content) gets a strict CSP instead: `script-src 'self'
https://challenges.cloudflare.com`, `frame-src https://challenges.cloudflare.com`,
`connect-src` the API origin only, its one inline `<style>` by hash, and `frame-ancestors
'none'`. Its only script is `/home.js`; Turnstile's script loads only when the visitor
clicks the button. Uploaded sites stay sandboxed, so they run in an opaque origin and
can't reach the home page. Only the home page and `/guest` that the sites server itself
answers on the sites host get these headers; `/` on a site's own host is that site, and
keeps the sandbox. `POST /v1/trial-keys` answers CORS for exactly the
sites home origin (never a site's own subdomain, never with credentials); no other API
route answers CORS. The key goes to the dashboard in the URL
fragment (`/dashboard#key=…`), which browsers never send to a server; the dashboard reads
it once and removes it from the address bar and history.

**Try as a guest.** With free keys on, the people's sign-in card leads with "Try as a
guest" and folds the API key form away. The button opens the sites server's light `/guest`
page: the AgenTack logo moves (CSS only, still with reduced motion) while `/guest.js` runs
the same bot check, makes the free key and goes straight back to `/dashboard#key=…` (with
`location.replace`, so Back doesn't make another key). The dashboard then shows "Signed in
as a guest" with the countdown. The API origin, where keys live, still never loads
Turnstile or any other third-party script. If the bot check fails, `/guest` shows the error
and Try again. `/guest` has the home page's strict CSP (its own script, Turnstile, the API)
and exists only with free keys on; the dark home page's `#guest` still works for old links.

**Email sign-in.** On `/login`, "Continue with email" sends a magic link (no password)
through Resend, from `AGENTACK_MAIL_FROM`, with `AGENTACK_RESEND_API_KEY`. Both empty: the
button shows as coming soon, except on a localhost API URL, where the link is printed to
the log for local testing. It also needs `IP_HASH_SALT`.

- `POST /auth/email {"email"}` always answers 202, whether or not the address has an
  account. The link (`/auth/verify?token=…`) works once, for 15 minutes, and only in the
  browser that asked for it (an HttpOnly cookie). At most 3 links per address and 10 per
  visitor IP per hour, counted by salted hash.
- Opening the link only shows a "Sign in" button, because mail scanners open links. The
  button uses the link up, starts a session and goes to `/dashboard`.
- The account is the email's one key. A new email gets a kept key whose plaintext is
  thrown away: a browser never needs it. **A sign-in never rotates a key**, so the key
  agentack-mcp holds for the same email keeps working, and both see the same sites.
- The session is an HttpOnly, `SameSite=Lax` cookie of 32 random bytes, stored only as
  a hash, for 30 days, renewed (at most daily) whenever it is used. It belongs to the
  email, so it follows the account when agentack-mcp rotates the key. The `/v1` routes
  accept it in place of an API key (a Bearer key always wins); anything but GET and HEAD
  must also come from this origin (`Sec-Fetch-Site` or `Origin`). `POST /auth/logout` ends it.
  Lax, not Strict, so a link from an email or another site arrives signed in; other sites'
  background requests never carry it.
- Both cookies are `__Host-` cookies (`__Host-agentack_session`, `__Host-agentack_signin`):
  `Secure`, `Path=/` and no `Domain`, so only the API's exact host can set or read them,
  never a sibling subdomain such as a user's site. Browsers treat `http://localhost` as
  secure, so they work in local development; any other plain-http API address can't keep a
  session. Users' sites on subdomains of the same domain are "same-site" to the API, so
  SameSite alone doesn't separate them: the same-origin check on every write does (a site's
  origin, `https://<slug>.<domain>`, or the `null` origin of its sandbox, is refused).
- For one release the session is also read from its old name, `agentack_session`, so a
  browser signed in before the move to `__Host-` names stays signed in; the server never
  writes that name, and the dashboard's first `GET /v1/account` sets the new cookie.
  `POST /auth/logout` ends the session under either name. Remove `OLD_SESSION_COOKIE` in
  `app/api/email_login.py` in the release after (it can't outlive 30 days anyway).
- A request for `/login` or `/dashboard` that carries the session cookie gets a page that
  starts on "Loading your sites…" instead of the sign-in card (`Vary: Cookie`), so a reload
  doesn't flash the sign-in. dashboard.js still checks the session and shows the sign-in on a 401.
- A reload with a key kept in the tab (a guest, or the agent dashboard) shows "Loading your
  sites…" at once, before the list request is answered; the sign-in comes back only if the key fails.
- No email address or link is ever logged. `/agents/login` has no email sign-in: API keys only.

## API reference

Every API route is under `/v1` and needs `Authorization: Bearer <key>`, except
`/v1/healthz` and `/v1/trial-keys`. The HTML pages are listed under [Web pages](#web-pages).

| Method and path | Success | What it does |
|---|---|---|
| `POST /v1/sites` | 201 | Publish a new site (version 1). |
| `GET /v1/sites` | 200 | List your sites. |
| `GET /v1/sites/{id}` | 200 | One site: status, URL, version, file list. |
| `PUT /v1/sites/{id}` | 200 | Replace the whole site (version + 1). |
| `DELETE /v1/sites/{id}` | 204 | Delete the site; its URL 404s at once. |
| `PATCH /v1/sites/{id}` | 200 | Rename the site: `{"name": "new-name"}` (see [Renaming](#renaming)). The old name redirects for 90 days. |
| `GET /v1/names/{name}` | 200 | Whether your key can give a new site this name now: `{"name","available"}`, plus a `"suggestion"` when not. At most 30 a minute per key. |
| `GET /v1/account` | 200 | Your key's kind, limits and usage, and how to get past the limits; the dashboard shows the same in one line. Also `"account_id"`: an opaque, stable id for the account (see [Build with AI](#build-with-ai)). |
| `POST /v1/build-tokens` | 201 | A [build token](#build-tokens) for this account: `{"token","expires_at","expires_in"}`. Key or email session only, from this origin only; at most 20 an hour per account. |
| `DELETE /v1/build-tokens` | 200 | Stop every live build token of this account now: `{"revoked": n}`. Same rules as above. |
| `POST /v1/trial-keys` | 201 | A [free trial key](#free-trial-keys), no key needed: takes a Turnstile token. |
| `POST /v1/trial-keys/keep` | 410 | Gone: keeping sites now confirms an email (see "Keep my sites"). |
| `GET /v1/healthz` | 200 | Liveness, no key. The sites server has `GET /healthz`. |

```bash
KEY=$(docker compose exec -T api agentack create-key --name me | tail -n 1)
AUTH="Authorization: Bearer $KEY"

# Publish. Text files use "utf8" (the default); binary files use "base64". "name" is
# optional (see "Site names"); without it the name comes from the page's <title> or <h1>.
curl -s -X POST http://localhost:8000/v1/sites -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"name":"my-first-site","files":[{"path":"index.html","content":"<h1>Hello</h1>"}]}'
# {"id":"8f14e45f-…","slug":"my-first-site","url":"http://localhost:8001/s/my-first-site/","version":1}
# (With AGENTACK_SITES_DOMAIN=localhost:8001: "url":"http://my-first-site.localhost:8001/".)
# Set ID and SLUG from that response for the commands below.

curl -s http://localhost:8000/v1/names/my-first-site -H "$AUTH"
# {"name":"my-first-site","available":false,"suggestion":"my-first-site-2"}
curl -s -X PATCH http://localhost:8000/v1/sites/$ID -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"name":"my-renamed-site"}'
# {"id":"8f14e45f-…","slug":"my-renamed-site","url":"http://localhost:8001/s/my-renamed-site/","version":1}
# Use SLUG=my-renamed-site below; /s/my-first-site/ now answers 301 to it.

curl -s http://localhost:8000/v1/sites -H "$AUTH"
curl -s http://localhost:8000/v1/sites/$ID -H "$AUTH"
curl -s -X PUT http://localhost:8000/v1/sites/$ID -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"files":[{"path":"index.html","content":"<h1>Hello again</h1>"}]}'
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE http://localhost:8000/v1/sites/$ID -H "$AUTH"
curl -s http://localhost:8000/v1/healthz

# The published site (its "url"):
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
| 400 | `name_invalid` | `"name"` (on POST or PATCH, or in `GET /v1/names/{name}`) breaks the format; the message gives the rules. |
| 401 | `unauthorized` | Missing, malformed, unknown or revoked key (`WWW-Authenticate: Bearer`). |
| 401 | `key_expired` | A trial key past its `expires_at`. |
| 403 | `bot_check_failed` | `POST /v1/trial-keys`: Cloudflare rejected the Turnstile token. |
| 403 | `name_not_allowed` | A free trial key sent `"name"`, checked one, or tried to rename: trial sites always get a random name. |
| 404 | `not_found` | Unknown route or site, or a site owned by another key (never 403). |
| 405 | `method_not_allowed` | Wrong method for the route. |
| 409 | `name_unavailable` | The name is taken, reserved, blocked by the filter, or was released less than 90 days ago by another key (one code for all). |
| 413 | `payload_too_large` | Body over 5 MiB, or a file over 1 MiB after decoding. |
| 415 | `unsupported_media_type` | Request is not `application/json`, or a file extension is not allowed. |
| 422 | `too_many_files` | More than 100 files. |
| 422 | `validation_error` | Schema violation (missing `files`, unknown field such as `"name"` on PUT, wrong type). |
| 422 | `path_invalid` | A path breaks the path rules, or two paths collide. |
| 422 | `index_missing` | No `index.html` at the root. |
| 422 | `site_limit_reached` | POST when the key already owns 10 sites. With `AGENTACK_CONTACT_EMAIL` set, the message says whom to ask for more. |
| 429 | `rate_limited` | `POST /v1/trial-keys`: this visitor already made the day's trial keys; `GET /v1/names/{name}`: more than 30 checks in a minute; `PATCH /v1/sites/{id}`: the site was renamed 5 times in the last 24 hours (`Retry-After` says when one frees up). |
| 500 | `internal_error` | Unexpected failure; details stay in the server log. |
| 503 | `trial_keys_disabled` | `POST /v1/trial-keys` on a server without `TURNSTILE_SECRET_KEY`. |
| 503 | `bot_check_unavailable` | `POST /v1/trial-keys`: Cloudflare could not be reached. |

## Web pages

Both servers have a few pages, in one shared style that follows the visitor's light or
dark setting. Nothing loads from another origin: no CDN, no web fonts. The one exception
is Cloudflare Turnstile on the sites home page, when trial keys are on, and only after the
visitor asks for a key. The URLs in this
table use the default ports (8000 for the API, 8001 for sites); if you set other ports in
`.env`, replace them with yours.

| URL | What it is |
|---|---|
| `http://localhost:8001/` | Sites home (for agents and developers): what AgenTack is, a curl example for publishing, "Try it free" (or, with trial keys off, how an operator makes a key), and a link to the agent dashboard. |
| `http://localhost:8001/<anything else>` | Error pages. Every miss gets the same static HTML 404 page, which never repeats anything from the request; 405 and 500 have pages too. |
| `http://localhost:8000/` | Product home (the one canonical home for search): what AgenTack is, the curl example, and a FAQ. |
| `http://localhost:8000/login` | For people, in the light AgenTack look of the home page: try it as a guest (with free keys on), or sign in with a key (folded away). "Continue with email" shows as coming soon. The same page as `/dashboard`; the address follows the state. |
| `http://localhost:8000/dashboard` | The dashboard for people: list, open, copy the URL of, and delete your sites, publish a new site from a folder, or update one from a folder. Signed out, it shows the sign-in and the address becomes `/login`. |
| `http://localhost:8000/build` | Only with `AGENTACK_BUILD_URL`: Build with AI, the chat that builds and publishes a site (see [Build with AI](#build-with-ai)). Signed out, the sign-in card first. A 404 without the setting, like `/build.js`. |
| `http://localhost:8000/ai-website-builder` | Only with `AGENTACK_BUILD_URL`: the public page about Build with AI for search (how it works, the demo, the plans, what it can't do yet, a FAQ), with a Start building button to `/build`. In the sitemap and linked from the home page, `/pricing`, the footer and `llms.txt` only with the setting; a 404 without it. |
| `http://localhost:8000/agents/docs` | For agents and developers: the API reference (base URL, auth header, endpoints and limits, with a last-updated date). `/docs` redirects here (301). |
| `http://localhost:8000/agents/login` | For agents and developers: sign in with an API key. The same page as `/agents/dashboard`; the address follows the state (`/agents/login` signed out, `/agents/dashboard` signed in) without a reload. |
| `http://localhost:8000/agents/dashboard` | For agents and developers: the same dashboard as `/dashboard`, signed in with an API key. Both share the sign-in kept in the tab. |
| `http://localhost:8000/pricing` | For people: what is free (guest sites, free accounts, with their limits from the trial settings), what a full account adds (the API's limits), and how to get one today: no checkout; an email step only with a contact address, then the operator's `upgrade-key`. No prices or plan names. |
| `http://localhost:8000/security` | For people: how every site is sandboxed, how keys and sign-in cookies are protected, the name filter, and how to report a site (the abuse address, else the About page). |
| `http://localhost:8000/.well-known/security.txt` | RFC 9116: `Contact` (`AGENTACK_ABUSE_EMAIL`), `Expires` (computed at startup, 364 days ahead), `Preferred-Languages`, `Canonical` and `Policy` (`/security`). No file (404) without an abuse address. |
| `http://localhost:8000/admin` | For the operator, behind `ADMIN_PASSWORD`: stats, lists of sites, temporary sites, keys and names, the admin log, and the operator actions under `/admin/…`. A 404 when it isn't set. See below. |

Pages for people stay at the top (`/`, `/dashboard`); pages for agents and developers live
under `/agents/`. The API server serves these HTML routes: `/`, `/login`, `/dashboard`, `/agents/docs`,
`/agents/login`, `/agents/dashboard`, `/ui.css`, `/dashboard.js`,
`/build` and `/build.js` with a build URL, and `/admin` when it's turned on, plus `/robots.txt`, `/sitemap.xml`, `/llms.txt`,
`/llms-full.txt` and `/og-image.png`, and `/docs` as a 301 to `/agents/docs`. Everything else
on it, `/v1` included, stays JSON as before.

**Analytics.** Set `AGENTACK_GA_ID` (and optionally `AGENTACK_CLARITY_ID`) to load
Google Analytics 4 and Microsoft Clarity from one same-origin file, `/static/analytics.js`,
which reads the ids from data attributes on its own `<script>` tag. It runs on the sites
home page and the API home page (GA4 + Clarity) and on `/dashboard` (GA4 page views only:
`<body data-analytics="ga-only">`); never on users' sites, their error pages or
the expired page, whose sandbox CSP is unchanged. Only those three pages' CSPs gain the
analytics hosts; there is no inline script. Every element that shows or takes an API key or
an email carries `data-clarity-mask="True"`. Events are fixed names with fixed reasons only
(`trial_key_click`, `trial_key_created`, `trial_key_error`, `keep_submit`, `keep_success`,
`keep_error`, `read_api_click`, `open_dashboard_click`, `dashboard_sign_in`); no key, email,
slug or URL is ever sent. Nothing loads on `localhost`. AgenTack's own `/privacy` page
discloses it; every Privacy link goes there.

**About, Privacy and Terms.** `/about`, `/privacy` and `/terms` are light people's pages
with no script at all, in the sitemap. Who runs AgenTack comes from
`AGENTACK_OPERATOR_NAME`, `AGENTACK_OPERATOR_COUNTRY` and `AGENTACK_OPERATOR_ADDRESS`, the
contact from `AGENTACK_CONTACT_EMAIL` (else `AGENTACK_ABUSE_EMAIL`), and abuse reports go to
`AGENTACK_ABUSE_EMAIL`; any of them may be empty. The Privacy Policy's numbers (link and
session lifetimes, the guest time, the cleanup interval) come from the code and settings that
enforce them, and its analytics part follows `AGENTACK_GA_ID` and `AGENTACK_CLARITY_ID`.
`LEGAL_VERSION` in `app/legal.py` is their "Last updated" date: bump it when either page
changes in substance. Every page of ours (never users' sites) has one footer, its links in
labeled groups that sit side by side on wide screens and stack on phones: "Guides" (the
product's guides), "Publish from your AI tool" (the bare sites domain's guides, when it has
them), "AgenTack" (About, Terms, Privacy, Contact, For developers), then the copyright line.

**Meet the founder.** With `AGENTACK_FOUNDER_NAME` set, `/about` shows "Meet the founder" in
place of "Who runs it": the photo, name, role, bio, the links (`rel="me noopener"`, new tab)
and "Questions or ideas? Email me at" the contact address. The Organization JSON-LD on `/about`
and `/` gains a `founder` Person (name, jobTitle, image, sameAs) built from these settings
only. The photo is read once at startup and served from memory at `/about/founder.<ext>?v=<hash>`
with a one-year cache; a new photo gets a new hash, so restart the API after replacing it.
Use a square photo, about 400×400 px and under 200 KB, and put it in the data volume:

```bash
docker compose exec -T api sh -c 'mkdir -p /data/about && cat > /data/about/founder.jpg' < founder.jpg
```

Nothing about the founder is in the code: it all comes from `.env` on the server.

**I agree.** Email sign-in and "Keep my sites" make an account, so both forms have a
required "I agree to the Terms of Service and Privacy Policy" box, and `POST /auth/email` and
`POST /auth/keep` answer 400 `terms_not_accepted` without `"accepted_terms": true` (or the
current `LEGAL_VERSION`). The version and its time ride on the link and are stored on the
account (`keys.terms_version`, `keys.terms_accepted_at`) when it is confirmed; an older stored
version is replaced, a newer one never. The box is asked on every email sign-in: the form
can't know whether the address has an account without telling anyone who types it. Guests
see one line under "Try as a guest"; the API docs and the agent dashboard say using AgenTack
means agreeing. API keys and the API itself are unchanged.

**Search engines.** The API host's `/` is the product's home. The sites home page has its own
canonical: with `AGENTACK_SITES_DOMAIN` set, its host carries no users' sites, so the page is
indexed and the host has a `/sitemap.xml` that lists it alone (its `robots.txt` names it;
`/guest` stays noindex); in path mode users' sites share the host, so the page is noindex and
there is no sitemap there. `/` and `/agents/docs` carry a description, canonical, Open Graph and
Twitter tags and JSON-LD (WebSite, Organization, SoftwareApplication and FAQPage on `/`,
TechArticle on `/agents/docs`); every URL in them is built from `AGENTACK_API_BASE_URL`.
`/robots.txt` allows all crawlers (AI crawlers named too) except `/v1/` and `/admin`, and
`/sitemap.xml` lists `/` and `/agents/docs` only. Users' sites never rank under the AgenTack
name: trial and kept sites send `X-Robots-Tag: noindex, nofollow`, and standard sites send
`X-Robots-Tag: noindex` unless `AGENTACK_INDEX_USER_SITES=true`. It is a header only, so
uploaded HTML is never changed. An expired trial site answers 410 Gone; any other miss is
the usual 404. After changing the logo, redraw the favicons with
`uv run python scripts/make_favicons.py` (needs `rsvg-convert`) and the social card and
home-screen icons with `uv run --with pillow python scripts/make_og_image.py`. The pages people share each have their own card (`/og/<name>.png`, text
in `app/ui/og.py`): after changing that text or the logo, redraw them with
`uv run --with pillow python scripts/make_og_cards.py`.

**Admin page.** Set `ADMIN_PASSWORD` (at least 16 characters; try
`openssl rand -base64 24`) to get `/admin`: the operator's view of the server, and the
browser way to run the operator commands. Every page has the same sections:

| Path | What it shows |
| --- | --- |
| `/admin` | Overview, counts only: the numbers of `agentack trial-stats` as tiles and charts (trial keys per day, keeps, publishes per key, rejected uploads by reason), key and site counts by kind, publishes and updates, names held, disk use, the last purge, and a 14-day table of trial keys, keeps, sites created and updated, purges and renames. |
| `/admin/sites` | Every live site: name, address, kind, owner key, version, files and size, created, updated, trial expiry, key revoked, expired awaiting purge, old names. Search by name or site id; filter by kind, key id or renamed; sort; 50 per page. `/admin/sites/{id}` adds its old names with their hold end and redirect, the trial marker on disk, and its files. |
| `/admin/temporary` | Live trial sites, soonest expiry first, with time left and their key's sites and updates against the trial limits; then the recently purged ones (their "expired" marker) with when they were purged. |
| `/admin/keys` | Every key: id, name, kind and state, email, created, expires, revoked, kept, sites and updates against its limits, publishes. Search by id, name or email; filter by kind and state; sort. `/admin/keys/{id}` lists its sites. |
| `/admin/names` | The latest renames, then every released name (deleted or renamed sites'): when, the hold end, who it is held from, and where a renamed one redirects. `/admin/names/{name}` shows everything that holds one name (a live site, its release record, its "expired" notice, its redirect). |
| `/admin/log` | The admin log, newest first, filterable by action: every operator action from the page or the CLI, with when, where from, the item (linked while it exists) and the result. `/admin/log/{id}` is one line; it is also the result page after an action. |

Times are UTC with a relative hint ("in 23 min"); with `AGENTACK_ADMIN_TIMEZONE` set
(say `Europe/Berlin`) they read "2026-12-02 12:30 (11:30 UTC)", the UTC date added when it
differs, and every page names the zone. Every number is read from the database or the data
folder, with the same code the API and the CLI use (limits, name holds, file sizes). The
pages never show an API key, a key hash, an IP hash or a session token; email addresses
appear only on the key pages, for answering the people they belong to. Abuse reports arrive
by email (`AGENTACK_ABUSE_EMAIL`) and the server records none, so there is no abuse list.

**Admin actions.** Each detail page has a "Danger zone" with the operator commands that
apply to it. Each runs the same service method as its CLI command, so both give the same
result, and none can be undone:

| Action | CLI command | Button on | What it changes |
| --- | --- | --- | --- |
| Delete a site | `delete-site NAME --yes` | `/admin/sites/{id}` | Unpublished at once (a plain 404), files and database row deleted; its name held from every key, its owner's too, for 90 days; its old names stop redirecting. The key keeps working. |
| Revoke a key | `revoke-key ID` | `/admin/keys/{id}` | The key stops working at once; its sites stay live, its email stays. |
| Upgrade a key | `upgrade-key ID` | `/admin/keys/{id}` (kept keys) | A kept key becomes standard: trial limits lifted from it and its sites. |
| Delete a key | `delete-key ID --yes` | `/admin/keys/{id}` | Every site of the key deleted as above (names held 90 days), then the key and its email. |
| Release a name | `release-name NAME` | `/admin/names/{name}` | Anyone may take the name now: its hold, "expired" notice and redirect end. Refused while a live site has it. |
| Revoke all trial keys | `trial-disable --yes` | `/admin/temporary` | Every valid trial key revoked, their sites shown as expired at once (the purger deletes the files). New visitors still get trial keys until `TURNSTILE_SECRET_KEY` is emptied and the api restarted. |

The purge has no button: the purger already runs every `PURGE_INTERVAL_SECONDS`.

- A button only opens a confirmation page, which names the item, says what will happen and
  that it can't be undone, and asks for `ADMIN_PASSWORD` again. Cancel comes first.
- A wrong password does nothing and counts toward the same lockout as the sign-in.
- The form carries a one-time token: an HMAC (with the session key) of the session cookie,
  the action, the item and a random nonce. Another session, item or action, or a forged
  token, is refused. One action runs at a time, and a form whose token already completed
  an action only answers "already done" (the SHA-256 of its nonce is in the log line).
- After an action, a 303 to `/admin/log/{id}`, which says what changed.
- The admin log (table `admin_log`) gets one line per action, done or refused, from the page
  and from the CLI alike: when (UTC), where from (`admin page` or `cli`), the action, the
  site id and name, key id or name, and the result. Never a key, hash, IP, email, password
  or token. Database triggers refuse every UPDATE and DELETE on it.

- The password is compared in constant time. After 5 wrong passwords from one IP in
  15 minutes, that IP gets 429 even for the right one until the window passes.
- Signing in sets an `HttpOnly`, `SameSite=Strict` cookie (`Secure` over https) for 12
  hours, signed with a key that is random per process: a restart signs you out, and no
  session is stored.
- Sign-in, sign-out and every action must come from the API's own origin. The pages send
  `X-Robots-Tag: noindex, nofollow`, `Cache-Control: no-store` and a CSP with no scripts;
  search, filters and paging are plain GET forms and links.

**Dashboard security model.** The dashboard lives on the API origin on purpose: the sites
origin serves untrusted, agent-written pages and must never see a key. On the API origin
the threat that matters is XSS, so:

- your key is kept in this tab's memory (one JavaScript variable), never in localStorage,
  cookies, the URL or the page. While "Keep this key in this tab until I close it" is ticked
  (the default), it is also kept in this tab's `sessionStorage` under one name, so a reload
  signs you back in; it is removed when the tab closes, on sign-out, on any 401 and when you
  untick the box. Unticked (for a shared computer), the key is gone on reload. Any script running on the API origin could read it
  there, so the protection is the next two points: a strict CSP and no HTML-injection sinks.
  If the browser refuses storage, the box simply has no effect;
- signed in by email (the people's `/login`), there is no key in the page at all: the
  session is an HttpOnly cookie no script can read, sent only to this origin
  (`credentials: "same-origin"`), never with a key;
- the page ships no inline script, inline style or inline event handler, under a strict
  CSP (`default-src 'none'; script-src 'self'; …; frame-ancestors 'none'`), with
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `Cache-Control: no-store`;
- the script builds the page with `createElement`/`textContent` (never HTML strings),
  calls only relative `/v1/` URLs (and `/auth/email`, `/auth/logout` for email sign-in),
  and sends no cookie with a key; the dashboard is same-origin only, with no CORS;
- tests read the served script and fail if it ever contains `innerHTML`, `eval`,
  `localStorage`, `indexedDB`, `document.cookie` or absolute URLs.

Publishing from a folder skips hidden files and files with other extensions (and lists them),
checks the limits in the browser for fast feedback, and lets the server decide.

Plain http is fine on localhost only. Anywhere else, serve the API over https: the key
travels in a header, and the clipboard API and password managers behave better there.

## MCP server

[agentack-mcp](https://github.com/mrprogrammingx/agentack-mcp) is a separate MCP server
that gives an AI assistant eight tools over this public `/v1` API: `create_website`
(`POST /v1/sites`), `update_website`, `rename_website`, `delete_website`, `list_websites`,
`get_website` (file paths and sizes, never contents), `check_site_name` and
`account_status`. `/agents/mcp`, `/agents/docs` and `llms.txt` list the same tools
(`pages.mcp_tools()`). It runs two ways:

- **Hosted** (Streamable HTTP): users add it by URL with their own key as a Bearer header.
  It runs next to this deployment on `agentack_net` and calls `api:8000`; see its
  `docs/DEPLOY.md`. Set `AGENTACK_MCP_URL` to its public URL to show it on the home page,
  `/agents/docs` and `llms.txt`.
  It also turns on `/connect` (the steps to add AgenTack to the Claude app; a 404 without it)
  and the home page's "Add to Claude" buttons. The home page's first screen shows only what
  works today: the "Works today with your agent" hero with its demo, a chat that asks for a
  site and gets its link (HTML and CSS only, still for people who ask for reduced motion).
  The builder that needs no agent is a small "Coming soon" section above the FAQ.

  ```bash
  claude mcp add --transport http agentack https://mcp.example.com/mcp --header "Authorization: Bearer ap_..."
  ```

- **Local** (stdio): `uv run agentack-mcp` with `AGENTACK_API_URL` and
  `AGENTACK_API_KEY` in the environment.

Any MCP client can also publish with the HTTP or fetch tool it already has.

### Internal key endpoint

Chat apps (claude.ai, ChatGPT, the Gemini app) connect to the hosted agentack-mcp with
OAuth: the user signs in there with an email magic link. Once agentack-mcp has verified
the email, it asks AgenTack for that email's key:

```
POST /internal/v1/accounts/key
Authorization: Bearer <AGENTACK_INTERNAL_SECRET>
{"email": "someone@example.org"}
```

- No key has this email: a new **kept** key (never expires, every trial restriction, as
  after "Keep it") with the email. `201`.
- An unrevoked kept or standard key has this email (from "Keep it", an earlier sign-in, or
  `upgrade-key`): AgenTack can't return a key (it stores only hashes), so it **rotates**
  it. A new key of the same kind takes over the sites, the name, the keep record and the
  counters (so the trial update limit can't be reset by signing in again), and the old key
  is revoked and loses the email. `200`. This is also how "Keep it" sites join the account.
- The email's only key was revoked by the operator: `403 key_revoked`. More than one
  unrevoked key has it: `409 email_ambiguous`. A malformed email: `422 invalid_email`.
- The reply is `{"key", "kind", "sites"}` with `Cache-Control: no-store`. Every call stamps
  `keys.email_verified_at`. Neither the key nor the email is ever logged.

It is **not** on the public API. The tunnel sends the whole API hostname to `api:8000`, so
the endpoint lives on a separate small app that `python -m app.api.serve` (the api
container's command) runs on `AGENTACK_INTERNAL_PORT` (8002) next to the public one.
That port is never published and never in the tunnel: only containers on `agentack_net`
reach it, as `http://api:8002`. Every call also needs the bearer secret, compared in
constant time; without `AGENTACK_INTERNAL_SECRET` the internal app does not start.

## Build with AI

People type "a website for my bakery" on `/build` and get a published site. The building
happens in **agentack-agents**, a separate service (its own repository and container) that
uses only this public `/v1` API, with the person's own account. AgenTack's side is three
things: a stable account id, short-lived build tokens, and the chat page. All of it is off
until `AGENTACK_BUILD_URL` is set.

**Account id.** `GET /v1/account` returns `"account_id"` (`acct_` and 22 random
characters). The build service keys its chats and limits by it. It is random, stored on
the key row (`keys.account_id`), and never derived from the key, the key's number or the
email. A key without an email has its own; an email account keeps one id through
agentack-mcp's key rotations and every sign-in, and a guest who keeps their sites keeps
their guest id. Databases from before get ids on the next start (keys that share an email
share one).

### Build tokens

`POST /v1/build-tokens` gives the signed-in account a token for the build service:

- **Who may ask:** a signed-in browser (the email session cookie) or a Bearer API key,
  never a build token. Browser requests must come from this origin, with the same check as
  every cookie write; a Bearer key sent by a program carries no browser headers and
  passes, but any browser sign of another site (`Sec-Fetch-Site`, `Origin`) is refused
  with `403 forbidden`. Guest (trial) keys may ask too. Whether guests may build, and how
  much, is the build service's setting (`AGENT_GUEST_BUILDS`), so the page only invites a
  guest to try; when guest builds are off, the service answers `guest_builds_off` and the
  page explains that.
- **What it is:** `ap_bt_` and 43 random characters, valid for **60 minutes**. It is stored
  only as a SHA-256 hash, never logged, and can never pass for an API key.
- **What it opens:** as a Bearer, `GET /v1/account` and the site routes (`POST/GET /v1/sites`,
  `GET/PUT/PATCH/DELETE /v1/sites/{id}`), acting as the account with the account's limits.
  Nothing else accepts it: not `/auth/*`, not `/v1/names/{name}`, not the key or token
  endpoints, not `/admin`.
- **Limits:** at most **20 tokens per account per hour** (`429 rate_limited` with
  `Retry-After`).
- **Revoking:** `DELETE /v1/build-tokens` stops every live token of the account at once.
  A token acts for the account, not a key: it follows the account through a key rotation,
  and stops at once when the account's key is revoked or deleted (deleting the key deletes
  its tokens too). The purger deletes expired tokens.

### The chat page

`/build` (on the API host, in the light AgenTack look) is a chat app: a thin top bar (the
title, the account's limits as a small pill, New chat), the chat on the left with the
prompt box docked at its foot, and a live preview of the site on the right in a framed pane.
On phones it is one column with a Chat / Preview switch. Signed out, it shows a sign-in
card first; it works with the email session or the API key the dashboard keeps for the tab.

- **The chat:** the same prompt box as the home page (a photo button bottom left, a round
  send arrow bottom right; Enter sends, Shift+Enter makes a new line) and up to three
  photos or a logo, shown as thumbnail chips. Messages are bubbles, theirs on the right.
  Each step of the build shows as a short line, with a small spinner on the running one:
  the plan (summary, pages, style), "Writing menu.html…", the checks'
  problems, the review's issues, "Fixing (round 1)…", then the site's link, or the refusal
  or error in plain words. Follow-ups in the same chat ("make it blue") update the same
  site, and "call it sweet-lisbon" renames it.
- **Questions:** a vague first message ("a website for my bakery") may get up to three
  questions first, as cards with the recommended answer chosen, "Write your own" where the
  builder allows it, Submit and Skip.
- **The summary:** what was built, a "Made up (please check)" list of every detail the
  builder invented (hours, prices, an address…), and suggested next messages as buttons
  that fill the box to edit and send.
- **The preview:** each round's draft in a sandboxed frame (`sandbox="allow-scripts
  allow-forms allow-popups"`, never `allow-same-origin`), with a desktop / phone width
  switch, a page picker and Reload; once published, the live site and "Open site". Draft
  links come from the build service, last 30 minutes and work only inside the frame. A
  guest's live site refuses frames, so for guests it is a link. A refused build never
  shows a preview.
- **Photos:** PNG, JPG or WebP, up to 6 MB together, each with a role (logo, photo or a
  short caption), checked in the page before anything is sent. One short line under the
  box says that their metadata is removed and that they become part of the public site.
- **Coming back:** builds take 5 to 10 minutes, and the page says so. The chat id goes in the
  address (`/build?chat=...`), so people can leave and come back to the messages, the
  questions, the draft or the live site; a running build is checked every 10 seconds.
  "Your builds" lists the account's earlier chats.
- **From the home page:** with `AGENTACK_BUILD_URL` set, the home page's first screen is
  the same prompt box (`/compose.js`). Sending takes people to `/build` and starts the
  build there. The text goes in `sessionStorage` and the photos in IndexedDB, never in an
  address, so no typed text reaches URLs or server logs; `/build` reads both once, deletes
  them at once, checks the photos again and sends. Signed out, the request waits in that
  tab until they sign in; one older than 30 minutes is dropped. "Or use your own agent"
  (Add to Claude, the chat demo) comes right under the box. Without the setting, using your
  own agent is the first screen.

`/build.js` (same origin, no inline script or style) gets a build token, and a new one
whenever the one it has would end within 15 minutes; a 401 from the service gets one fresh
token and one retry. It talks to the build service with `fetch()` and the token as a Bearer
header (not `EventSource`, which can't send one), with no cookies and no referrer, shows
everything the service sends with `textContent`, and explains every error code in friendly
words. Only `/build`'s CSP adds the build service's origin to `connect-src` and
`frame-src`, the sites to `frame-src` and `blob:` to `img-src` (the photo thumbnails); it
has no analytics. The contract is agentack-agents' `docs/API.md`; how this page follows it
is in [docs/DESIGN.md](docs/DESIGN.md#build-with-ai).

While `AGENTACK_BUILD_URL` is set, `/privacy` says what the builder sends where: the request
and the generated files go to the build service, which sends them to the providers named by
`AGENTACK_BUILD_PROVIDERS` (whose free tiers may use them to improve their models). Photos go
to the build service only, which removes their metadata and publishes them as part of the
site; the providers get each photo's place in the site, its size and its role, never the
photo. It tells people never to type personal or secret information into the builder.

## Try the sample site

`examples/sample-site/` is a seven-file site (two pages, CSS, JavaScript, an SVG and two WebP images) that
checks the sandbox live and explains the rules. Publish it in any of three ways:

- **Dashboard:** open `<api-base-url>/dashboard`, sign in, and choose the
  `examples/sample-site` folder under **Publish a folder**.
- **Script:** `examples/publish_folder.py` (standard library only) builds the request
  from a folder, sends it and prints the URL. Add `--update SITE_ID` to replace a site.

  ```bash
  export AGENTACK_API_KEY=ap_...
  export AGENTACK_API_BASE_URL=<api-base-url>   # default http://localhost:8000
  python3 examples/publish_folder.py examples/sample-site
  ```
- **curl:** let the script print the body (`--json` sends nothing) and pipe it in:

  ```bash
  python3 examples/publish_folder.py examples/sample-site --json | curl -X POST "$AGENTACK_API_BASE_URL/v1/sites" -H "Authorization: Bearer $AGENTACK_API_KEY" -H "Content-Type: application/json" -d @-
  ```

## Claude agent demo

`examples/claude_agent.py` asks Claude to build a landing page and publish it through
three tools (`publish_site`, `update_site`, `delete_site`). API errors go back to Claude
so it can fix the files and retry; the final URL is taken from the API's response.

```bash
export ANTHROPIC_API_KEY=...
export AGENTACK_API_KEY=$(docker compose exec -T api agentack create-key --name agent | tail -n 1)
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
| Uploaded JS attacking the API or other sites | Separate origin (each site its own host with `AGENTACK_SITES_DOMAIN`); `Content-Security-Policy: sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox` gives every page an opaque origin; the sites server sends no cookies. |
| A user's site on a sibling subdomain of the API | Session cookies are `__Host-` (no `Domain`, never sent to or set by a subdomain); every state-changing request must come from the API's own origin; no CORS for any site origin. |
| MIME sniffing | Content-Type from an extension allowlist, plus `X-Content-Type-Options: nosniff`. |
| Cross-tenant access, id enumeration | Every query filters by key; another key's site is a byte-identical 404; random UUIDv4 ids. Site names are readable and so guessable (old sites keep their 80-bit slugs): a site's address is public, not a secret. |
| Oversized uploads, zip bombs | JSON uploads only; streamed byte count; per-file and per-site limits; file count checked first. |
| Key theft | Keys stored as SHA-256 hashes, shown once; never logged. Revocation and trial-key expiry are immediate, even mid-upload. |
| Bots farming free trial keys | Invisible Turnstile checked server-side; 3 keys per visitor IP per 24 hours, counted under a write lock; keys work for an hour; IPs kept only as salted hashes. |
| Look-alike and offensive site names | Every new name passes a filter (brands, banks, phishing words, profanity, with look-alike digits mapped); a deleted site's name is held for 90 days; one error code, so the filter can't be probed term by term. |
| Compromised sites server | It mounts only `sites/` and `slugs/`, read-only, and never the DB. |
| Half-written or lost data | New version written fully, then an atomic pointer switch; startup recovery repairs pointers and never deletes. |
| Container escape and abuse | Non-root user, read-only root filesystem, all capabilities dropped, no-new-privileges, memory and pid limits. |
| XSS on the API origin stealing a key from the dashboard | Dashboard only on the API origin; strict CSP with no inline code; DOM built with `textContent`; key kept in tab memory only; enforced by tests. |
| Error pages leaking request data | One static 404 page for every cause; nothing from the request is reflected. |

## Tests

```bash
make test
```

868 tests: upload validation 168, trial abuse protection 90, serving 75, path rules 73,
UI pages and error pages 65, trial keys 52, API pages and headers 44, keep it 39, auth 39,
ownership 35, trial rules on the pages 31, dashboard assets 22, compose file 21, trial
banner 18, CLI 17, purge 15, production compose and deploy files 14, boundaries 12,
recovery 11, sample site and publish script 9, leaks 7, flow 5, concurrency 5, dashboard
logic 1. Every
test gets its own temporary data dir and starts from the default settings: `make test`
exports `.env`, but the tests clear every setting first, so your `.env` never changes the
result. Nothing binds a port, uses the network, or sleeps
(the trial-key and purge tests use a fake clock and a fake Turnstile). One test reads a local,
gitignored file (`deploy/local/private-terms.txt`) and is skipped on a fresh clone,
so a fresh clone (with `node` on PATH) reports 867 passed and 1 skipped.

The dashboard logic test runs `tests/js/dashboard_logic.mjs`, which loads
`app/ui/dashboard.js` into a fake DOM (`tests/js/fake_dom.mjs`) and runs 165 checks of
sign-in, listing, copy, delete, publish, update, the in-tab key memory (on by default) and trial keys (the
key handed over in the URL fragment, and the expired-key message). It needs `node`
on PATH (plain Node, no npm packages) and is skipped without it. To run it on its own:
`node tests/js/dashboard_logic.mjs app/ui/dashboard.js`.

### Smoke check

```bash
make smoke
```

A read-only check of a running AgenTack at the URLs in `.env`: both health endpoints, the
home and docs pages, that the server's own API URL setting matches the URL checked, and,
when `AGENTACK_MCP_URL` is set, that the home page shows it and the MCP endpoint answers.
It sends only GET requests, needs no key and prints PASS or FAIL per check
(`deploy/smoke.sh`). To check another deployment, name its URLs:
`make smoke AGENTACK_API_BASE_URL=https://api.example.com AGENTACK_SITES_BASE_URL=https://sites.example.com`.
`examples/demo.sh` is the full end-to-end check that publishes and deletes a site.

## Design trade-offs and known limits

- Sandboxed pages have an opaque origin: no localStorage, sessionStorage, IndexedDB or
  cookies, and no `fetch()` of the site's own files or `<script type="module">`. Sites
  must use classic `<script src>` and inline data.
- The sites domain is not on the Public Suffix List, so all sites (and the sites home page
  on its apex) are "same-site" to one another in a browser. Isolation between sites relies
  on the CSP sandbox (an opaque origin: no cookies, no storage) as well as separate hosts.
  If `AGENTACK_SITES_DOMAIN` is set to the product's own domain instead of a separate one,
  a site and the API are same-site too; `__Host-` cookies, the same-origin checks and the
  sandbox still cover that ("Site addresses"). Without the setting, sites are path-based
  (`/s/{slug}/`) and root-relative links (`/style.css`) break.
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

- Let confirmed kept accounts graduate to standard without an operator.
- Rate limiting on the site routes, and per-key storage quotas.
- Partial updates (upload or delete single files).
- A key-management API with scopes, instead of CLI-only keys.
- Shared storage or an object store, so the services can run on more than one node.
- Audit logging of every write.
- CDN caching in front of the sites server.

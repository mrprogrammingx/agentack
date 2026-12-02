# AgenTack production runbook (Cloudflare Tunnel)

This deploys AgenTack to a shared VPS behind a Cloudflare Tunnel. It has been run against
the server: the first deploy used the archive of step d; updates now use `git pull` (step
d2 sets it up once, step j uses it). No real hostname,
domain or other app is named here: they live in the Mac shell variables below, the
server's `.env` and the gitignored `deploy/local/`.

| | |
|---|---|
| Server | Shared VPS that runs other apps. |
| AgenTack | `/opt/agentack`, Compose project `agentack`, network `agentack_net`, volume `agentack_agentack_data`, image `agentack:local`, containers `agentack-api-1`, `agentack-sites-1`, `agentack-purger-1`, `agentack-cloudflared-1`. |
| Host ports | None. `deploy/docker-compose.prod.yml` resets the base file's ports. |
| Public URLs | `$AP_API` → `http://api:8000`, `$AP_SITES` → `http://sites:8001`, both inside `agentack_net`. TLS ends at Cloudflare. |
| Tunnel | Remotely managed, token-based, run by the `cloudflared` service. |

## Never

- Touch anything that isn't AgenTack'. Only these may be created, changed or removed:
  the directory `/opt/agentack`, the Compose project `agentack`, the network
  `agentack_net`, the volume `agentack_agentack_data`, the containers
  `agentack-*`, the image `agentack:local` and the pinned `cloudflare/cloudflared`
  image. Everything else on the server is off limits: other directories, containers,
  networks, volumes, env files, reverse proxies, ports 80/443, the firewall and TLS.
- Run `docker system prune`, `docker network prune` or `docker volume prune` (or any other
  prune).
- Run `docker compose down -v`, except in `/opt/agentack` during the AgenTack rollback
  (step k), and only when the AgenTack data should go.
- Use `latest` tags.
- Print the tunnel token, or paste real `docker compose config` output anywhere: it prints
  the token. Review the configuration only as `TUNNEL_TOKEN=dummy docker compose config`.
- Commit `.env`, the token or a real hostname, or put the token in a chat, ticket or
  screenshot.

Docker adds its own iptables NAT rules when it creates `agentack_net`, as it does for
every Compose network. That is Docker's bookkeeping, not a firewall change, and no host
port is opened: `ss -ltn` in the baseline must not change.

## Conventions

- **Mac** commands run in zsh, from the repo root. **VPS** commands run in the shell you
  get with `ssh "$AP_HOST"`; the login is root. No command line has a trailing `#`
  comment, so every block pastes as is.
- If you log in as a non-root user instead, prefix the `install -d` of step d and the
  `rm -rf` of step k with `sudo`.
- Run every `docker compose` command on the VPS inside `/opt/agentack`: that is where
  `.env` sets `COMPOSE_FILE` to the base file plus the production override.
- Set these once per Mac terminal, with the real values in place of the examples (full
  `https://` URLs, no trailing slashes). `AP_ZONE` is the Cloudflare domain the sites
  hostname belongs to (before step l4, the API's too). `AP_MCP` is the MCP URL (with its
  path), for the checks of steps l3 and l4. `AP_WATCH` is the URL of another app on the server whose answer
  must not change; it is optional, so set it to `''` to skip that check. To keep the real
  values out of git, save these lines in `deploy/local/vars.zsh` (gitignored) and run
  `source deploy/local/vars.zsh` in each new terminal. Baseline files go to
  `~/agentack-deploy`, outside the repo.

  ```sh
  AP_HOST='root@vps-address'
  AP_ZONE='example.com'
  AP_API='https://api-hostname.example.com'
  AP_SITES='https://sites-hostname.example.com'
  AP_MCP='https://mcp-hostname.example.com/mcp'
  AP_WATCH='https://other-app.example.com'
  mkdir -p ~/agentack-deploy
  ```

- **Stop rule:** decide a stop time before you start. If the public URLs aren't working by
  then, roll back (step k) and use the local instructions instead.

## a. Go / no-go

Mac:

```sh
ssh "$AP_HOST" "WATCH_URL='$AP_WATCH' WATCH_ZONE='$AP_ZONE' bash -s" < deploy/baseline.sh > ~/agentack-deploy/go-no-go.txt
cat ~/agentack-deploy/go-no-go.txt
dig +short NS "$AP_ZONE"
```

Go only if every row holds:

| Check | Where in the output | Go if |
|---|---|---|
| Docker Engine | `client …, server …` | server 26.0 or newer |
| Compose | `Docker Compose version v2.…` | 2.26.0 or newer (the override uses `!reset`) |
| Docker answers | the versions section | no `permission denied` or other error |
| Memory | `free -m`, the `available` column of the `Mem:` row | 1024 or more |
| Disk | `df -h`, the filesystem that holds the `docker root dir` | 3G or more available |
| DNS | `dig +short NS "$AP_ZONE"` | every line ends in `.ns.cloudflare.com.` |
| Names are free | containers, networks, volumes, `ls -la /opt` | nothing called `agentack…` yet |

Expected `dig` output: two lines such as `name1.ns.cloudflare.com.` and
`name2.ns.cloudflare.com.` (the names belong to the Cloudflare account).

No-go: stop here. Nothing has changed on the server.

## b. Cloudflare dashboard

The dashboard's labels change over time; the steps below go by meaning. Below,
`<api-hostname>` and `<sites-hostname>` are the host parts of `$AP_API` and `$AP_SITES`.
Each should sit one level below the zone (`name.zone`): Cloudflare's free certificate
covers only that level.

1. Cloudflare dashboard → **Zero Trust** → **Networks** → **Tunnels** → **Create a
   tunnel**. Connector type: **Cloudflared**. Name: `agentack`. Save.
2. Under the environment choice, pick **Docker**. The page shows a `docker run` command
   that ends in `--token` followed by a long string. Copy only that long string, the
   token, into your password manager. Don't run the shown command (it uses `latest`).
3. Next, add two **public hostnames** (newer dashboards call them published application
   routes) on the zone `$AP_ZONE`, with path empty and service type **HTTP**:

   | Hostname | Service type | URL |
   |---|---|---|
   | `<api-hostname>` | HTTP | `api:8000` |
   | `<sites-hostname>` | HTTP | `sites:8001` |

4. Save the tunnel.

Expected: the tunnel `agentack` is listed as inactive or down, because no connector runs
yet. Under DNS for the zone there are two new proxied CNAME records, `<api-hostname>` and
`<sites-hostname>`, pointing at `<tunnel id>.cfargotunnel.com`.

## c. Baseline before

Mac:

```sh
ssh "$AP_HOST" "WATCH_URL='$AP_WATCH' WATCH_ZONE='$AP_ZONE' bash -s" < deploy/baseline.sh > ~/agentack-deploy/baseline-before.txt
cat ~/agentack-deploy/baseline-before.txt
```

Expected: the sections from `deploy/baseline.sh`, with the other apps' containers, networks
and volumes listed and nothing called `agentack…`. Keep this file until the deploy (or
the rollback) is finished.

## d. Ship the code

The server gets no GitHub credentials. The code travels as an archive of the committed
`HEAD`: `.git`, `.env` and `deploy/local/` are never in it, so commit first. The image is
built on the VPS (the Mac is ARM; the VPS may not be).

Mac:

```sh
git status --short
git archive --format=tar.gz -o /tmp/agentack.tgz HEAD
tar -tzf /tmp/agentack.tgz | grep -c -E '^[.]git/|(^|/)[.]env$|^deploy/local/'
scp /tmp/agentack.tgz "$AP_HOST":/tmp/agentack.tgz
```

Expected: `git status --short` prints nothing, the `grep -c` prints `0`, and `scp` shows
one progress line.

VPS:

```sh
install -d -m 755 /opt/agentack
(umask 022 && tar -xzf /tmp/agentack.tgz -C /opt/agentack)
rm /tmp/agentack.tgz
ls -A /opt/agentack
```

The `umask 022` keeps the files world-readable whatever your shell's umask is: the image
copies them with their modes, and the services run as uid 10001, not as you.

Expected:

```text
.dockerignore  .env.example  .gitignore  .python-version  Dockerfile  Makefile  README.md
app  deploy  docker-compose.yml  docs  examples  pyproject.toml  tests  uv.lock
```

No `.git`, no `.env`.

## d2. Switch the server to git (once)

After the first deploy, the server pulls the code from GitHub instead of receiving
archives. It gets a **read-only deploy key** for this repository only, under its own SSH
host alias. Never add a `Host github.com` block on the server: other apps there may use
GitHub over SSH, and a deploy key opens only one repository, so it would break their pulls.

VPS:

```sh
ssh-keygen -t ed25519 -N "" -f /root/.ssh/agentack_deploy -C "agentack-server-readonly"
cat /root/.ssh/agentack_deploy.pub
```

GitHub → the repository → **Settings** → **Deploy keys** → **Add deploy key**: paste that
one line (the `.pub` file, never the private key). Leave **Allow write access** unticked.

VPS (appends the alias; check the file first with `cat -n /root/.ssh/config` and leave
other apps' entries alone):

```sh
printf '\nHost github-agentack\n  HostName github.com\n  User git\n  IdentityFile /root/.ssh/agentack_deploy\n  IdentitiesOnly yes\n' >> /root/.ssh/config
chmod 600 /root/.ssh/config
ssh -T github-agentack
```

Expected: `Hi <owner>/<repo>! You've successfully authenticated…`. Then put a `.git` into
the existing directory, without touching `.env`:

```sh
git clone github-agentack:<owner>/<repo>.git /opt/agentack-git
mv /opt/agentack-git/.git /opt/agentack/.git
rm -rf /opt/agentack-git
cd /opt/agentack
git status --short
```

Expected: only `M` and `D` lines (the deployed code is older than `main`), no `??`
lines: `.env` is ignored. Nothing changes for the running services yet. Step j's
`git checkout -- .` brings the files to `main`.

Rules from now on: never commit or edit tracked files on the server (`git pull --ff-only`
refuses if you do), and secrets stay in `.env`, which git ignores.

## e. The server's .env

VPS:

```sh
cd /opt/agentack
install -m 600 deploy/prod.env.example .env
nano .env
```

In the editor, replace the four placeholders (each contains `<`) and leave everything else
as it is:

- `AGENTACK_API_BASE_URL`: the value of `$AP_API`.
- `AGENTACK_SITES_BASE_URL`: the value of `$AP_SITES`.
- `CLOUDFLARED_VERSION`: a release tag from
  https://github.com/cloudflare/cloudflared/releases (the same tag exists on Docker Hub as
  `cloudflare/cloudflared:` plus the tag). Never `latest`.
- `TUNNEL_TOKEN`: the token from step b.

Check it without printing the token:

```sh
stat -c '%a %U' .env
grep -c '<' .env
awk -F= '$1 == "TUNNEL_TOKEN" { print length($2) }' .env
grep -E '^(COMPOSE_FILE|AGENTACK_API_BASE_URL|AGENTACK_SITES_BASE_URL|CLOUDFLARED_VERSION)=' .env
```

Expected: mode `600` and owner `root`, then `0` (no placeholder left), then the token's
length, then four lines:

```text
600 root
0
(the token's length: a number over 100)
COMPOSE_FILE=docker-compose.yml:deploy/docker-compose.prod.yml
AGENTACK_API_BASE_URL=(the value of $AP_API)
AGENTACK_SITES_BASE_URL=(the value of $AP_SITES)
CLOUDFLARED_VERSION=(the tag you chose)
```

## f. Review the merged configuration

`docker compose config` prints the token it interpolates. A `TUNNEL_TOKEN` set in the
shell wins over `.env`, so these commands print `dummy` instead. Never run plain
`docker compose config` here, and never paste config output that came from the real
token.

VPS, in `/opt/agentack`:

```sh
TUNNEL_TOKEN=dummy docker compose config --services
TUNNEL_TOKEN=dummy docker compose config | grep -c -E 'published|host_ip'
TUNNEL_TOKEN=dummy docker compose config | grep -c 'TUNNEL_TOKEN: dummy'
TUNNEL_TOKEN=dummy docker compose config
docker compose pull cloudflared
```

Expected:

1. Three service names: `api`, `cloudflared`, `sites` (in any order).
2. `0`: nothing is published on the host.
3. `1`: the dummy token is what gets printed.
4. The full configuration. Read it: `api` and `sites` have no `ports:`; `cloudflared` has
   `image: cloudflare/cloudflared:` plus your tag, `TUNNEL_TOKEN: dummy`, the network
   `agentack_net` only, `read_only: true`, `cap_drop:` with `- ALL`, no ports and no
   volumes.
5. `cloudflared Pulled`.

## g. Start

VPS, in `/opt/agentack`:

```sh
docker compose up -d --build --wait
docker compose ps
docker compose logs --tail 20 cloudflared
```

Expected:

1. The image build, then a ✔ line per container, all ending in `Healthy`:
   `agentack-api-1`, `agentack-sites-1` and `agentack-cloudflared-1`. cloudflared
   has no healthcheck, so for it `Healthy` only means it was running when Compose looked;
   item 3 is what shows the tunnel works.
2. Three rows, all `Up`, api and sites `(healthy)`. The PORTS column shows
   `8000-8001/tcp` for both api and sites (the image's two exposed ports, not published:
   no `0.0.0.0:`, `[::]:` or `127.0.0.1:` and no `->`), and nothing for cloudflared.
3. Log lines containing `Registered tunnel connection`, usually four (`connIndex=0` to
   `3`). The dashboard now shows the tunnel as healthy.

If cloudflared keeps restarting or its log mentions a read-only file system, the first
thing to remove is the `read_only: true` line under `cloudflared` in
`/opt/agentack/deploy/docker-compose.prod.yml`. Remove only that line, run
`docker compose up -d --wait`, and report it, so the committed override gets the same
change (the next re-ship would bring the line back).

cloudflared reaches Cloudflare outbound on port 7844 (QUIC over UDP, falling back to
HTTP/2 over TCP). If no connection registers within a couple of minutes, don't change the
firewall: roll back (step k) and report.

## h. Verify through the public URLs

Mac:

```sh
curl -fsS "$AP_API/v1/healthz"
curl -fsS "$AP_SITES/healthz"
curl -sI "$AP_API/dashboard"
```

Expected: `{"status":"ok"}` twice (zsh adds a `%` after output with no final newline),
then headers including `HTTP/2 200`, `server: cloudflare`,
`content-security-policy: default-src 'none'; …` and `x-frame-options: DENY`.

In the browser:

1. The sites home page, `$AP_SITES/`: its curl example posts to `$AP_API/v1/sites`, and
   its dashboard link goes to `$AP_API/dashboard`.
2. The API home page, `$AP_API/`: its Base URL is `$AP_API`.
3. The dashboard, `$AP_API/dashboard`: the sign-in form.

Create a key for yourself. VPS, in `/opt/agentack`:

```sh
docker compose exec -T api agentack create-key --name owner
```

Expected (the key is shown only this once):

```text
Created key 1 (owner).
This is the only time the key is shown. Store it now:
ap_…
```

Browser flow: sign in to the dashboard with that key ("You have 0 sites."), publish a
folder that has an `index.html`, open the published URL (`https://<slug>.$AP_ZONE/` after
step l3, `$AP_SITES/s/…/` before it), copy its URL,
update it from a folder, delete it, and sign out.

Then the demo, from the Mac. Set both URLs explicitly: otherwise `demo.sh` reads them from
the Mac's own `.env`, which points at localhost. `demo.sh` splits `CREATE_KEY_CMD` on
spaces and runs the words without a shell. For cleanup it runs the words before
`create-key`, then `revoke-key <id>`. ssh joins the remaining words and the VPS shell runs
them, so the `&&` takes effect on the server. `BatchMode=yes` makes ssh fail instead of
asking for a password (key-based login is needed).

```sh
AGENTACK_API_BASE_URL=$AP_API AGENTACK_SITES_BASE_URL=$AP_SITES CREATE_KEY_CMD="ssh -o BatchMode=yes $AP_HOST cd /opt/agentack && docker compose exec -T api agentack create-key --name demo" ./examples/demo.sh
```

The cleanup then runs, on the VPS:
`cd /opt/agentack && docker compose exec -T api agentack revoke-key <id>`.

Expected:

```text
using API=(the value of $AP_API) (env) SITES=(the value of $AP_SITES) (env)
…
All 29 checks passed: site … was published, served, updated and deleted.
The demo key is revoked on exit.
cleanup: revoked demo key 2
```

## i. Baseline after

Mac:

```sh
ssh "$AP_HOST" "WATCH_URL='$AP_WATCH' WATCH_ZONE='$AP_ZONE' bash -s" < deploy/baseline.sh > ~/agentack-deploy/baseline-after.txt
diff ~/agentack-deploy/baseline-before.txt ~/agentack-deploy/baseline-after.txt
```

Expected differences, and only these:

- the numbers in `free -m` and `df -h`;
- the container uptimes (the other apps' may only have grown; a smaller one means a
  restart);
- new lines for `agentack-api-1`, `agentack-cloudflared-1` and `agentack-sites-1`,
  the network `agentack_net`, the volume `agentack_agentack_data`, the images
  `agentack:local` and `cloudflare/cloudflared` with your tag (and `python 3.12-slim`
  and `ghcr.io/astral-sh/uv 0.11.21` if they weren't there before);
- in `ls -la /opt`, the `total` line, the `.` line's time and link count, and a new
  `agentack` line.

Everything else must be identical: every line of the other apps (containers with their
image, status and ports, networks, volumes and images), the listening sockets (`ss -ltn`,
with the momentary Recv-Q column blanked as `-`: AgenTack opens none), the watched URL's
line, the nameservers and the versions. If another app's line changed or a new listening
socket appeared, roll back (step k) and report.

## j. Updating later

Mac: merge the change into `main` on GitHub.

VPS. If the change touches the database (a migration, new tables or columns), take a
backup first (see "Backup and restore" below). Then:

```sh
cd /opt/agentack
git log --oneline -1
git pull --ff-only
docker compose up -d --build --wait
docker compose ps
docker image prune -f --filter label=org.agentack.app=agentack
```

Write down the commit the first line prints: it is what a rollback returns to. The
first update after step d2 runs `git checkout -- .` instead of `git pull --ff-only`, to
replace the archive's files with `main`.

Expected: `git pull` lists the changed files; api, sites and purger rebuilt, recreated
and Healthy; the prune prints `deleted:` lines for this app's old builds, or
`Total reclaimed space: 0B` when there were none. It removes only untagged images with
this app's label, never another app's images or the image in use. Builds from before
the label was added have no label: remove those once by hand with
`docker image ls --filter dangling=true` and `docker image rm <id>`, after checking each
is an old `agentack:local` build.
Then the `curl` checks of step h, or all of them at once from the Mac:
`make smoke AGENTACK_API_BASE_URL=$AP_API AGENTACK_SITES_BASE_URL=$AP_SITES`. If `git pull --ff-only` refuses, a tracked file was
edited on the server: show it with `git status --short` and `git diff`, and don't
discard it before you know what it is. To retry a failed `up`, run only
`docker compose up -d --build --wait`.

### Backup and restore

The data (database, sites, trial markers) lives in the volume
`agentack_agentack_data`, not in git. The backup stops the two writers (api and
purger) for a few seconds; published sites stay online.

VPS:

```sh
cd /opt/agentack
docker compose stop api purger
docker run --rm --user 0 --entrypoint sh -v agentack_agentack_data:/data:ro -v /root:/backup agentack:local -c 'tar --numeric-owner -czf /backup/agentack-data-$(date +%F).tgz -C /data .'
docker compose start api purger
ls -lh /root/agentack-data-*.tgz
tar -tzf /root/agentack-data-$(date +%F).tgz | grep -E '^\./(agentpages\.db|sites/$|slugs/$)'
```

Expected: api and purger `Stopped`, then `Started` (api Healthy), one `.tgz` per backup
day, and the three lines `./agentpages.db`, `./sites/`, `./slugs/`. The archive holds
keys' hashes and kept-key emails: keep it private, and delete old ones.

Mac, to keep a copy off the server:

```sh
scp "$AP_HOST":/root/agentack-data-YYYY-MM-DD.tgz ~/agentack-deploy/
```

Restore (replaces everything in the volume with the archive), VPS:

```sh
cd /opt/agentack
docker compose stop api sites purger
docker run --rm --user 0 --entrypoint sh -v agentack_agentack_data:/data -v /root:/backup agentack:local -c 'find /data -mindepth 1 -delete && tar --numeric-owner -xzf /backup/agentack-data-YYYY-MM-DD.tgz -C /data'
docker compose up -d --wait
```

Restore with the code version the backup was taken with (see "Rolling back an update"
below): an older version can't read a database that a newer one has migrated.

To move cloudflared to a newer release, VPS:

```sh
cd /opt/agentack
OLD_CF=$(sed -n 's/^CLOUDFLARED_VERSION=//p' .env)
nano .env
docker compose pull cloudflared
docker compose up -d --wait
docker compose logs --tail 20 cloudflared
docker image rm "cloudflare/cloudflared:$OLD_CF"
```

In the editor, change only `CLOUDFLARED_VERSION` to the new release tag. Expected:
`cloudflared Pulled`, the container recreated, new `Registered tunnel connection` lines,
then `Untagged` lines for the old tag.

### Free trial keys

"Try it free" on the sites home page is off until the Turnstile keys are set. To turn it
on, first ship a version that has it (the steps above), then:

1. Cloudflare dashboard → **Turnstile** → **Add widget**. Widget name: `AgenTack`.
   **Hostnames**: add the sites hostname only (the host part of `$AP_SITES`). **Widget
   Mode**: **Invisible**. Pre-clearance: **No**. Create it, then keep the page open: it
   shows the **Site Key** and the **Secret Key**.
2. VPS:

   ```sh
   cd /opt/agentack
   openssl rand -hex 32
   nano .env
   ```

   A `.env` made from an older `deploy/prod.env.example` lacks the trial lines: copy the
   block that starts at `# Free trial keys` from `deploy/prod.env.example` to the end of
   `.env`. Then fill in `TURNSTILE_SITE_KEY` (the Site Key), `TURNSTILE_SECRET_KEY` (the
   Secret Key) and `IP_HASH_SALT` (the line `openssl` printed), and keep
   `AGENTACK_CLIENT_IP_HEADER=CF-Connecting-IP`. Never paste these values anywhere else.
3. VPS:

   ```sh
   docker compose up -d --wait
   awk -F= '$1 ~ /^(TURNSTILE_SECRET_KEY|IP_HASH_SALT)$/ { print $1, length($2) }' .env
   ```

   Expected: api and sites recreated and Healthy, then each secret's name with a
   non-zero length (never the value).
4. Mac: open `$AP_SITES/` in a browser, choose **Get a free 1-hour key**, and run the curl
   command it shows. The reply has a `url` that opens the new site.

The `purger` service deletes the sites of expired trial keys every `PURGE_INTERVAL_SECONDS`
(300). It starts with `docker compose up -d`, has no ports and logs counts only. VPS:

```sh
cd /opt/agentack
docker compose logs --tail 50 purger
docker compose exec api agentack purge-expired --dry-run
docker compose exec api agentack purge-expired
```

The first shows its recent runs (a line only when something was purged), the second lists
what would be deleted now without deleting it, the third runs one purge by hand. To pause
it, `docker compose stop purger`; to resume, `docker compose start purger`. A later
`docker compose up -d` starts it again too. While it is paused, expired keys stay unusable
but their sites stay live.

### Admin page

The operator pages at `$AP_API/admin`: the overview (the same numbers as `trial-stats`, as
charts, plus disk use and a 14-day table), and lists with search, filters and paging of
every site (`/admin/sites`), the trial sites by expiry and the recently purged ones
(`/admin/temporary`), every key with its email if it has one (`/admin/keys`), the held and
renamed names (`/admin/names`) and the admin log (`/admin/log`). No keys, hashes or IP
hashes are ever shown. The detail pages have a "Danger zone" with the operator commands
(delete a site, revoke, upgrade or delete a key, release a name, revoke all trial keys):
each asks for the password again and writes a line in the admin log, as the CLI commands
do. To turn it on, VPS:

```sh
cd /opt/agentack
openssl rand -base64 24
nano .env
docker compose up -d --wait
```

Put the generated value in `.env` as `ADMIN_PASSWORD=…` (at least 16 characters; keep it
in your password manager, never in a chat or screenshot). Expected: the api container is
recreated and Healthy, and `$AP_API/admin` shows a sign-in form. Empty the value and run
the same `up` to turn the page off again (`/admin` becomes a 404). Five wrong passwords
from one IP, at the sign-in or on an action, lock that IP out for 15 minutes; a restart of
the api signs everyone out.

To see times in your own time zone, add `AGENTACK_ADMIN_TIMEZONE=Europe/Berlin` (any IANA
name) to `.env` and run the same `up`. Expected: the pages say "Times in Europe/Berlin time,
UTC in brackets" and show times like `2026-12-02 12:30 (11:30 UTC)`. A misspelt name stops
the api at startup (`docker compose logs api` names the setting); fix it and run `up` again.
Stored times, the CLI, the purger and the admin log stay UTC.

Behind Cloudflare, also turn off Email Obfuscation for the admin pages, or every email on
`/admin/keys` shows as `[email protected]`: Cloudflare swaps addresses for a script that
decodes them, and the admin CSP allows no scripts. In the dashboard of the product zone:
**Rules → Configuration Rules → Create rule**, name it `Email for Admin`, Custom filter
expression, Field `URI Path`, Operator `starts with`, Value `/admin` (the preview reads
`(starts_with(http.request.uri.path, "/admin"))`), then under the settings **+ Add**
Email Obfuscation with its toggle **Off**, and Deploy. Expected: after a hard reload, the
Keys page shows full email addresses; every other page keeps Email Obfuscation on.

### Abuse reports

If someone reports a trial site (phishing, malware, spam), take the site's name from the URL
(the first label of `https://<name>.<zone>/`, or the part after `/s/` in an old link).

In the browser (admin page on): open `$AP_API/admin/sites?q=NAME`, then the site. Its page
shows the owner key; under Danger zone, **Delete this site…**, check the name and address on
the confirmation page, enter the admin password, **Delete the site**. Expected: the result
page says "Done: delete-site" and the address answers 404. To stop the key too, open it
(the Owner key link) and use **Revoke this key…** the same way. Both lines are on
`$AP_API/admin/log`.

The CLI does the same (and writes the same log lines), VPS:

```sh
cd /opt/agentack
docker compose exec api agentack site-info NAME
docker compose exec api agentack delete-site NAME --yes
docker compose exec api agentack revoke-key KEY_ID
```

`site-info` shows the owning key's id and kind; `delete-site` removes the site and its
files at once (the URL becomes a plain 404) and prints the `revoke-key` line to stop that
key. The deleted site's name stays unavailable to every key, its owner's too, for 90 days, so
nobody can reuse the reported address (nor the site's earlier names, if it was renamed; their
redirects end at once); `agentack release-name NAME` frees a name early
(only when you mean to hand it to someone else; in the browser: the name's page under
`$AP_API/admin/names`, **Release this name now…**). If trial keys are being abused at scale,
stop them all, in the browser from `$AP_API/admin/temporary`, **Revoke all valid trial keys…**,
or:

```sh
docker compose exec api agentack trial-disable --yes
```

That revokes every valid trial key and shows all their sites as expired immediately; the
purger deletes the files on its next run. New keys are still handed out until you empty
`TURNSTILE_SECRET_KEY` and `TURNSTILE_SITE_KEY` in `.env` and run `docker compose up -d`.
Set `AGENTACK_ABUSE_EMAIL` in `.env` to show a "Report abuse" link in every trial
banner.

### Kept keys ("Keep it")

Kept keys come with an email address (personal data, unverified). VPS:

```sh
cd /opt/agentack
docker compose exec api agentack list-kept
docker compose exec api agentack upgrade-key KEY_ID
docker compose exec api agentack delete-key KEY_ID --yes
```

`list-kept` shows each kept key's id, email, when it was kept and its site count; never
paste its output anywhere public. `upgrade-key` lifts the trial restrictions (scripts,
forms, file types, limits, noindex) from a kept key and its sites: only after you have
checked who the person is. `delete-key` removes a key, all its sites and its email, for a
deletion request.

### Internal key endpoint (sign-in from agentack-mcp)

The hosted agentack-mcp signs people in with an email magic link and then calls
`http://api:8002/internal/v1/accounts/key` on `agentack_net` (README, "Internal key
endpoint"). Port 8002 is never published and never added to the tunnel. To turn it on,
first ship a version that has it (step j), then, VPS:

```sh
cd /opt/agentack
openssl rand -hex 32
nano .env
docker compose up -d --wait
awk -F= '$1 == "AGENTACK_INTERNAL_SECRET" { print $1, length($2) }' .env
docker compose logs --tail 20 api | grep -E 'internal key endpoint'
```

A `.env` made from an older `deploy/prod.env.example` lacks the lines: copy the block
that starts at `# The internal key endpoint` from it. Put the generated value in
`AGENTACK_INTERNAL_SECRET` (and the same value in agentack-mcp's `.env`, its
`docs/DEPLOY.md`). Expected: api recreated and Healthy, `AGENTACK_INTERNAL_SECRET 64`,
then `internal key endpoint on port 8002`. Check that nothing new listens on the host:
`ss -ltn` is unchanged, and `docker compose ps` shows no `->` for api.

Each sign-in for an email that already has a key rotates it: the old key stops working
and its sites move to the new one. `list-kept` shows account keys like kept ones. To turn
the endpoint off, empty the secret and run `docker compose up -d --wait`; agentack-mcp
sign-ins then fail at the last step, while raw keys keep working.

To see how trial keys are used (counts only), VPS:

```sh
docker compose exec api agentack trial-stats
```

To turn trial keys off again, empty `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY` in
`.env` and run `docker compose up -d --wait`. Existing trial keys keep working until they
expire.

### Build with AI (the /build page)

The AI site builder runs in the separate agentack-agents service (its own repository,
container and `docs/DEPLOY.md`); AgenTack only needs its public address. Build tokens
(`POST /v1/build-tokens`) and `account_id` on `GET /v1/account` work as soon as a version
that has them is shipped (step j), with nothing to set. To turn on the page, first deploy
agentack-agents and check that its address answers, then, VPS:

```sh
cd /opt/agentack
nano .env
docker compose up -d --wait
grep -E '^AGENTACK_BUILD_(URL|PROVIDERS)=' .env
curl -sS -o /dev/null -w '%{http_code}\n' "$AP_API/build"
curl -sSI "$AP_API/build" | grep -i '^content-security-policy'
curl -sS "$AP_API/privacy" | grep -c 'id="builder"'
```

A `.env` made from an older `deploy/prod.env.example` lacks the lines: copy the block that
starts at `# Build with AI` from it. Set `AGENTACK_BUILD_URL` to the build service's public
address (e.g. `https://build.example.com`, no trailing query) and `AGENTACK_BUILD_PROVIDERS`
to the providers it really uses (e.g. `Google (Gemini) and OpenRouter`). Expected: api
recreated and Healthy, the two lines, then `200`, a CSP whose `connect-src` is
`'self' https://build.example.com` (your address's origin), whose `frame-src` is that origin
and the sites (`https://*.example.com` with `AGENTACK_SITES_DOMAIN`, else the sites host),
and whose `img-src` has `blob:`, and `1`. A malformed address
stops the api at startup (`docker compose logs api` names the setting); fix it and run `up`
again. In a browser: the header shows "Build with AI", and `/build` signed out shows the
sign-in card; signed in, a short request ("a one-page site for a bakery") shows the steps,
a draft in the preview beside the chat, the summary, then a link and the live site in the
preview, and the site appears on `/dashboard`. A vague request ("a website for my bakery")
shows question cards first. If the preview stays blank while the chat shows steps, the
browser console names the cause: a `frame-src` CSP error means `AGENTACK_BUILD_URL` or the
sites settings don't match the addresses the service sends; a `frame-ancestors` error from
the build service means its `AGENT_ALLOWED_ORIGIN` isn't this origin.

The build service allows CORS from exactly one origin, its `AGENT_ALLOWED_ORIGIN`: set it to
the origin of `$AP_API` (no path, no trailing slash) in agentack-agents' `.env` (its
`deploy/RUNBOOK.md`). The API the page uses is in docs/DESIGN.md "Build with AI". If `/build` shows
"Could not reach the builder", open the browser's console: a CORS or CSP error there points
at the build service's CORS settings or at a mistyped `AGENTACK_BUILD_URL`.

The Privacy page changes while the setting is on. If that should count as a new version of
the policy (accounts asked to agree again at their next email sign-in), bump
`LEGAL_VERSION` in `app/legal.py` in the release that turns it on.

To stop every build token of one account at once, revoke or delete its key (Admin page, or
`agentack revoke-key KEY_ID`); its tokens stop on the next request. To turn the page off,
empty `AGENTACK_BUILD_URL` and run `docker compose up -d --wait`: `/build` becomes a 404
and the links go away. Tokens already given out still work until they expire (at most an
hour); expired ones are deleted by the purger.

## k. Rollback

### Rolling back an update

Fastest, if the problem is the free trial: turn trial keys off at once with
`docker compose exec -T api agentack trial-disable --yes` (it revokes every trial key,
and their sites show the expired page), and stop new ones by emptying the two Turnstile
keys in `.env`, then `docker compose up -d --wait`.

To go back to the previous code, VPS (the commit step j wrote down):

```sh
cd /opt/agentack
git checkout <previous-commit>
docker compose up -d --build --wait
docker compose ps
```

If the bad version migrated or damaged the database, restore the backup taken before the
update (see "Backup and restore"), with the old code checked out. When the fix is on
`main`, return with `git checkout main && git pull --ff-only` and step j's `up`.

### Removing AgenTack

VPS, in `/opt/agentack`. Keep the data:

```sh
docker compose down
```

Or, only when the AgenTack data (sites and keys) should go too, run this instead. It is
the only place `down -v` is ever used:

```sh
docker compose down -v
```

Expected: the three `agentack-…` containers and the network `agentack_net` Removed
(and, with `-v`, the volume `agentack_agentack_data`). Without `-v` the volume stays;
to delete it later, run `docker volume rm agentack_agentack_data`.

Remove the AgenTack images by name. Without `-f`, Docker refuses to remove an image
that any container still uses, so this can't affect another app:

```sh
CF_TAG=$(sed -n 's/^CLOUDFLARED_VERSION=//p' .env)
docker image rm agentack:local "cloudflare/cloudflared:$CF_TAG"
```

Remove `python:3.12-slim` and `ghcr.io/astral-sh/uv:0.11.21` the same way only if the
before-baseline didn't list them and no other app has been rebuilt since. If an update
left old AgenTack images behind (`<none>` rows from AgenTack rebuilds, or older
`cloudflare/cloudflared` tags), remove those by ID or name the same way. Never remove an
image only because the before-baseline doesn't list it: another app may have added it. The
BuildKit build cache stays: clearing it needs a prune, which is never run here.

In the Cloudflare dashboard:

1. **Zero Trust** → **Networks** → **Tunnels** → `agentack` → delete it (it is inactive
   once its connector is down).
2. **DNS** → **Records** for the zone `$AP_ZONE`: delete the CNAME records
   `<api-hostname>` and `<sites-hostname>` if they are still there.

Last, VPS (this also deletes `.env` and the token in it):

```sh
cd /
rm -rf /opt/agentack
```

Mac:

```sh
rm -f /tmp/agentack.tgz
```

Then run step i again and diff against the before-baseline: only the free and df numbers,
the uptimes and the `/opt` `total` and `.` lines may differ (plus any volume or images you
chose to keep). Nothing else on the server changes.

## l. Sharing with a reviewer

VPS, in `/opt/agentack`:

```sh
docker compose exec -T api agentack create-key --name reviewer
```

Expected:

```text
Created key 3 (reviewer).
This is the only time the key is shown. Store it now:
ap_…
```

Share the key privately (a password manager share or a one-time secret link, never a
public channel, an email subject or a ticket), together with the dashboard URL,
`$AP_API/dashboard`.

After the review, list the keys:

```sh
docker compose exec -T api agentack list-keys
```

Expected: a table with `ID  NAME  CREATED_AT  REVOKED_AT`; the reviewer's row shows `-`
under REVOKED_AT. Note its ID. The next block assumes 3: change it to that ID before you
run it.

```sh
docker compose exec -T api agentack revoke-key 3
```

Expected: `Revoked key 3 (reviewer).` If it says `was already revoked` or names another
key, the ID was wrong: run `list-keys` again. Sites the reviewer published stay online
after the revoke but can't be managed any more; delete them with the key first if they
should go.

## l2. Serving the product from the brand hostname

Use this to move the home page, docs and dashboard to the plain product hostname (for
example `<brand-hostname>`, with no `-api` in it) when that hostname today only redirects
somewhere. Every public link the app prints (canonical tags, sitemap, robots.txt, the docs,
the curl examples, the trial form's CSP) comes from `AGENTACK_API_BASE_URL`, so the move is
configuration only. The old API hostname keeps working, so existing keys, agents and MCP
configs don't break.

1. Cloudflare → **Rules** → **Redirect Rules** (or **Page Rules**): turn off the rule that
   redirects `<brand-hostname>` to the sites hostname. Check that nothing else redirects it.
2. Cloudflare → **Zero Trust** → **Networks** → **Tunnels** → `agentack` → **Public
   hostnames**: add `<brand-hostname>` → HTTP → `api:8000`. Keep the existing
   `<api-hostname>` entry. If a DNS record for `<brand-hostname>` already exists, the
   dashboard asks to replace it with the tunnel's CNAME; allow it.
3. On the VPS, in `/opt/agentack/.env`, set
   `AGENTACK_API_BASE_URL=https://<brand-hostname>` and restart both apps (the sites app
   reads it too, for its canonical link and the trial form):

   ```bash
   docker compose up -d --force-recreate api sites
   ```

4. Check from the Mac (`$AP_BRAND` is `https://<brand-hostname>`):

   ```bash
   curl -sS -o /dev/null -w '%{http_code} %{redirect_url}\n' "$AP_BRAND/"
   curl -sS "$AP_BRAND/" | grep -o '<link rel="canonical"[^>]*>'
   curl -sS "$AP_SITES/" | grep -o '<link rel="canonical"[^>]*>'
   curl -sS "$AP_BRAND/sitemap.xml" | head -5
   ```

   Expected: `200` with no redirect, and both canonical links and the sitemap name
   `https://<brand-hostname>/`.
5. Optional, after a few days: a Cloudflare Redirect Rule sending page views on the old
   API hostname to the brand hostname, limited to `GET` page paths. Never redirect
   `/v1/*`, `/mcp*` or `/internal/*`: clients don't resend a POST body after a 301, so
   agents would break. Example expression:
   `http.host eq "<api-hostname>" and http.request.method eq "GET" and http.request.uri.path in {"/" "/docs" "/dashboard"}`
   → 301 to `concat("https://<brand-hostname>", http.request.uri.path)`.
6. Search Console: add `<brand-hostname>` as a property and submit its `/sitemap.xml`.

## l3. Serving users' sites from their own subdomains

Moves every site from `$AP_SITES/s/<slug>/` to `https://<slug>.<zone>/` (README "Site
addresses"). Old links keep working: the sites hostname answers them with a 301. The code
ships first with `AGENTACK_SITES_DOMAIN` empty, which changes nothing; this section then
turns it on. Below, `<zone>` is `$AP_ZONE` and `<sites-hostname>` the host part of
`$AP_SITES`.

1. Cloudflare → the zone → **DNS** → **Records** → **Add record**: type `CNAME`, name `*`,
   target `<tunnel id>.cfargotunnel.com`, proxy status **Proxied**. The DNS page shows
   tunnel records only as `Tunnel` → `agentack`, so take the tunnel ID (36 characters)
   from **Zero Trust** → **Networks** → **Tunnels** → `agentack`. Once saved, the row shows
   `Tunnel` → `agentack` like the others; a plain `CNAME` to `cfargotunnel.com` means the
   ID is missing. Specific records (the apex, `www`, the sites, API and MCP hostnames)
   still win over the wildcard in DNS.
2. **Zero Trust** → **Networks** → **Tunnels** → `agentack` → **Public hostnames**
   (published application routes) → **Add**: subdomain `*`, domain `<zone>`, path empty,
   service type **HTTP**, URL `sites:8001`. Check that the domain is the sites zone (the
   form offers every zone of the account), and leave **HTTP Host Header** (additional
   settings) empty: the sites server reads the host to find the site. The tunnel checks
   its routes from the top and the first match wins, so the wildcard must be the **last**
   route, below every specific
   hostname of the zone (the apex, `www`, `<sites-hostname>`, the API and MCP hostnames).
   Move it down if the dashboard placed it higher. The dashboard doesn't create a DNS
   record for a wildcard route; step 1 did.
3. Certificate: **SSL/TLS** → **Edge Certificates**: the Universal certificate's hosts
   must list `*.<zone>` as well as `<zone>` (it covers one level below the zone, which is
   exactly `<slug>.<zone>`). Check from the Mac:

   ```sh
   openssl s_client -connect "k3vq7m2xw4tpa5re.$AP_ZONE:443" -servername "k3vq7m2xw4tpa5re.$AP_ZONE" </dev/null 2>/dev/null | openssl x509 -noout -text | grep -A1 'Subject Alternative Name'
   curl -sS -o /dev/null -w '%{http_code}\n' "https://k3vq7m2xw4tpa5re.$AP_ZONE/"
   curl -sS -o /dev/null -w '%{http_code}\n' "$AP_SITES/"
   curl -sS -o /dev/null -w '%{http_code}\n' "$AP_API/v1/healthz"
   curl -sS -o /dev/null -w '%{http_code}\n' "$AP_MCP"
   ```

   Expected: `DNS:*.<zone>` among the names (macOS's LibreSSL has no `-ext`, hence
   `-text`); `200` three times (with the setting still empty, the sites server ignores the
   hostname and answers its home page), which proves the wildcard reaches the sites
   service without taking over the specific hostnames; and `405` from MCP, whose route the
   wildcard must not take over either (`make smoke` can't tell: it passes any status below
   500). A TLS error means the certificate doesn't cover the name yet: wait a few minutes.
   `404` from the first line means the tunnel has no wildcard route; `530` or `403`, a
   wrong DNS target.
4. On the VPS, in `/opt/agentack/.env`, set `AGENTACK_SITES_DOMAIN=<zone>` (a `.env` from
   before the setting has no such line: add it) and recreate both apps (both read it: the
   API for the URLs it returns, the sites server to route). The first command must print
   nothing (no setting twice), the second exactly one line:

   ```bash
   grep -oE '^[A-Z_]+=' .env | sort | uniq -d
   grep -n '^AGENTACK_SITES_DOMAIN=' .env
   docker compose up -d --force-recreate --wait api sites
   ```

5. Check from the Mac: publish a site (dashboard or API) and open the `url` it returns,
   `https://<slug>.<zone>/`; its old address `$AP_SITES/s/<slug>/` answers `301` with
   `Location: https://<slug>.<zone>/`; `https://k3vq7m2xw4tpa5re.$AP_ZONE/` (no such site)
   is now the plain 404.

To undo: remove the line from `.env` and recreate both apps; sites are under `/s/` again
(addresses handed out meanwhile stop working until it is turned back on).

## l4. Moving the product to its own domain

After step l3 the product and users' sites share one domain. This moves the product (home
page, docs, dashboard, sign-in, API) and the MCP server to a domain of their own,
`<product-domain>`, and leaves users' sites where they are, on `<sites-domain>` (README
"Site addresses"). The sites home page and `/guest` move to the apex of `<sites-domain>`,
so its `<sites-hostname>` goes away. Configuration only, about a minute of errors on the
product during steps 4 and 5.

The old product, sites and MCP addresses stop working: this is the version for a
deployment without users yet. With users, keep the old API hostname routed to `api:8000`
and send only its page views on (step l2, point 5), and keep the old MCP hostname.

1. Buy `<product-domain>` in the same Cloudflare account as the tunnel. A domain bought
   elsewhere comes with the registrar's records (parking A and `www`, mail forwarding MX
   and SPF): delete them in its **DNS** → **Records**. A route can't take a name that
   already has a record; a `522` from the new name is that parking record.
2. **Zero Trust** → **Networks** → **Tunnels** → `agentack` → routes → **Add route**
   (published application), each with the domain `<product-domain>` (check the dropdown):
   subdomain empty → `http://api:8000`; subdomain `mcp` → the service URL of the current
   MCP route (the MCP app's container, e.g. `http://agentack-mcp:8080`, never a
   hostname). Both get DNS records of type `Tunnel` automatically. Order doesn't matter
   for them: `*.<sites-domain>` matches only the sites zone.
3. The MCP app refuses hosts it doesn't know (`421`, `Invalid Host header`). In its own
   `.env` (its `docs/DEPLOY.md`), put `mcp.<product-domain>` first in `MCP_ALLOWED_HOSTS`,
   keep the old MCP hostname there until step 5, set `MCP_PUBLIC_URL` to
   `https://mcp.<product-domain>`, and recreate it with
   `docker compose up -d --force-recreate --wait` in its directory. Mac check, `200` then
   `405`:

   ```sh
   curl -sS -o /dev/null -w '%{http_code}\n' "https://<product-domain>/v1/healthz"
   curl -sS -o /dev/null -w '%{http_code}\n' "https://mcp.<product-domain>/mcp"
   ```

4. VPS, in `/opt/agentack/.env`: change these three lines in place (don't add copies), and
   check that no setting appears twice (the first command prints nothing) before
   recreating both apps:

   ```
   AGENTACK_API_BASE_URL=https://<product-domain>
   AGENTACK_SITES_BASE_URL=https://<sites-domain>
   AGENTACK_MCP_URL=https://mcp.<product-domain>/mcp
   ```

   ```sh
   cd /opt/agentack
   grep -oE '^[A-Z_]+=' .env | sort | uniq -d
   grep -nE '^(AGENTACK_API_BASE_URL|AGENTACK_SITES_BASE_URL|AGENTACK_MCP_URL|AGENTACK_SITES_DOMAIN)=' .env
   docker compose up -d --force-recreate --wait api sites
   ```

   `AGENTACK_SITES_DOMAIN` stays `<sites-domain>`. Sign-in mail keeps its sender
   (`AGENTACK_MAIL_FROM`) until the mail provider has verified `<product-domain>`.
5. Tunnel routes: change the `<sites-domain>` route's service from `http://api:8000` to
   `http://sites:8001`, and delete the `<sites-hostname>` route (its DNS record goes with
   it). Once no client uses the old MCP hostname, delete its route too and drop it from
   `MCP_ALLOWED_HOSTS`. Keep `*.<sites-domain>` the last route of its zone.
6. **Turnstile** → the `AgenTack` widget → **Hostnames**: `<sites-domain>` (it covers its
   subdomains; `/guest` now lives on the apex). Save.
7. Mac: in `deploy/local/vars.zsh`, set `AP_API`, `AP_SITES` and `AP_MCP` to the new URLs
   (`AP_ZONE` stays `<sites-domain>`), and `AGENTACK_MCP_URL` in the local `.env`, then:

   ```sh
   source deploy/local/vars.zsh
   for u in "$AP_API/" "$AP_API/agents/docs" "$AP_API/v1/healthz" "$AP_SITES/" "$AP_SITES/healthz" "$AP_MCP"; do curl -sS -o /dev/null -w "%{http_code}  $u\n" "$u"; done
   make smoke AGENTACK_API_BASE_URL=$AP_API AGENTACK_SITES_BASE_URL=$AP_SITES
   ```

   Expected: `200` five times and `405` for MCP; every smoke check `PASS`. An old link
   `$AP_SITES/s/<slug>/` answers `301` to `https://<slug>.<sites-domain>/`.
8. Afterwards: sign in again at `<product-domain>` (sign-in cookies belong to one host;
   keys and sites stay), point MCP clients at the new MCP URL, redirect
   `www.<product-domain>` to the apex (a proxied `AAAA www` → `100::` and a Redirect Rule),
   and add `<product-domain>` to Search Console with its `/sitemap.xml`. Keep the
   `<sites-domain>` property too: submit its own `https://<sites-domain>/sitemap.xml` (the
   sites home page alone), and watch its Security issues report for users' sites.
9. Old product pages: Google knows them at `https://<sites-domain>/<path>`, now 404s.
   On `<sites-domain>`, add a Redirect Rule (Single Redirect, custom filter expression) for
   `starts_with(http.request.uri.path, "/agents/")` and the old page paths (`/about`,
   `/privacy`, `/terms`, `/connect`, `/login`, `/dashboard`, `/docs`, `/llms.txt` and the
   guides), never `/`, `/guest`, `/s/*`, `/robots.txt` or `/sitemap.xml`, which are the
   sites host's own: dynamic, `concat("https://<product-domain>", http.request.uri.path)`,
   `301`, preserve the query string. In GA4, list both domains under the Google tag's
   **Configure your domains**, so a visit that crosses them stays one session.

## l5. The page for developers on its own host, the people's pages on the bare domain

After step l4 the sites home (the page for developers and agents) is the bare
`<sites-domain>`. This moves it to `agents.<sites-domain>` and gives the bare domain the
people's pages (README "Site addresses"), each with its own sitemap. Ship the code first
(step j); `agent` and `agents` are reserved site names from that version on.

1. **Zero Trust** → **Networks** → **Tunnels** → `agentack` → routes → **Add route**:
   subdomain `agents`, domain `<sites-domain>`, service `http://sites:8001`. Move it
   **above** `*.<sites-domain>`. The bare `<sites-domain>` route stays on `sites:8001`.
2. Redirect Rule of step l4, point 9: take `"/llms.txt"` out of its path list (the bare
   domain now has its own). Its other paths don't clash with the people's pages.
3. VPS, in `/opt/agentack/.env`, change the line in place (no second copy):

   ```
   AGENTACK_SITES_BASE_URL=https://agents.<sites-domain>
   ```

   ```sh
   cd /opt/agentack
   grep -oE '^[A-Z_]+=' .env | sort | uniq -d
   docker compose up -d --force-recreate --wait api sites
   ```

   The first command must print nothing.
4. Mac: set `AP_SITES` in `deploy/local/vars.zsh` to the new URL, then (a query string
   skips a browser's cached copy of an older robots.txt or sitemap):

   ```sh
   source deploy/local/vars.zsh
   for u in "https://$AP_ZONE/?x=1" "https://$AP_ZONE/from-chatgpt" "https://$AP_ZONE/sitemap.xml?x=1" "https://$AP_ZONE/llms.txt?x=1" "$AP_SITES/" "$AP_SITES/sitemap.xml?x=1" "$AP_SITES/guest"; do curl -sS -o /dev/null -w "%{http_code}  $u\n" "$u"; done
   make smoke AGENTACK_API_BASE_URL=$AP_API AGENTACK_SITES_BASE_URL=$AP_SITES
   ```

   Expected: `200` seven times; every smoke check `PASS`. The guides show the MCP setup
   only when the sites container has `AGENTACK_MCP_URL` (docker-compose.yml passes it):

   ```sh
   curl -sS "https://$AP_ZONE/from-claude?x=1" | grep -c "claude mcp add"
   ```

   Expected: `1` or more. `0` means the sites container has no MCP URL: check `.env`.
5. Search Console, the `<sites-domain>` property: keep `https://<sites-domain>/sitemap.xml`
   (it now lists the people's pages) and add `https://agents.<sites-domain>/sitemap.xml`.
   Request indexing for the bare domain's home page. Turnstile needs no change: a hostname
   covers its subdomains.

## m. Watching the free trial (first week: daily; then weekly)

The admin page (see "Admin page") shows most of this at a glance. VPS, in
`/opt/agentack`. None of these print keys or emails.

```sh
docker compose exec -T api agentack trial-stats
docker compose logs --since 24h purger | grep -E 'purge:|ERROR|Traceback'
docker compose logs --since 24h api | grep -E 'POST /v1/trial-keys ' | grep -oE '" [0-9]{3}' | sort | uniq -c
df -h /
docker run --rm -v agentack_agentack_data:/data:ro --entrypoint du agentack:local -sh /data
```

What to look for:

- **trial-stats:** keys per day and the keep rate are the demand signal. Many keys with 0
  publishes, or one key at its limits, is someone probing; many rejections of one reason
  (`script`, `redirect`, `credentials`) is someone trying to host what trials forbid.
- **Purger:** a `purge:` line every `PURGE_INTERVAL_SECONDS` and `0 failures`. No lines,
  or failures, means expired sites stay online: check `docker compose ps`.
- **Key requests:** `201` is a key handed out, `429` the per-IP limit. `trial-stats` doesn't
  count `429`s; this line does. Many `429`s is a script, and Turnstile should be stopping it.
- **Disk:** `df` keeps its usual headroom, and `/data` grows with sites, not without bound.
- **Abuse inbox** (`AGENTACK_ABUSE_EMAIL`): answer and act on reports the same day (see
  "Abuse reports").
- **Reputation:** check the sites hostname in Google's Safe Browsing site status page and,
  if the zone is in Google Search Console, its Security issues report. A flag there hurts
  every site on the hostname: find the slug, `delete-site`, and `trial-disable --yes` if it
  keeps happening.

## Troubleshooting

- **A command works on the Mac but not on the VPS, or the other way round:** `$AP_API`,
  `$AP_SITES` and keys read with `read -rs` exist only in the Mac terminal where you set
  them; `docker compose …` runs only on the VPS, inside `/opt/agentack`. An HTML
  `405 Not Allowed` from `curl` means the URL points at another app, not AgenTack.
- **`invalid API key` for a key in the right format:** the key isn't in this server's
  database (a local or revoked key). `key_expired` is the expired case.
- **CLI commands take ids, not keys:** `delete-key`, `revoke-key` and `upgrade-key` want the
  number from `site-info` or `list-kept`. Never paste a key into a command line or a
  screenshot.

- **A Cloudflare error page (502, 1033) at the public URLs:** cloudflared is not
  connected, or can't reach the services. Check `docker compose ps` and
  `docker compose logs --tail 50 cloudflared`, and that the hostnames point at
  `http://api:8000` and `http://sites:8001` (HTTP, not HTTPS).
- **curl or `demo.sh` gets 403 or a challenge page while the browser works:** a Cloudflare
  security feature for the zone (such as Bot Fight Mode) is challenging scripted clients.
- **The dashboard's script doesn't run and the browser console shows CSP errors:** a
  Cloudflare feature that injects scripts into pages (such as Rocket Loader) is on for the
  zone; the dashboard's strict CSP blocks injected scripts. Turn that feature off for the
  zone, after checking that nothing else on it relies on the feature.

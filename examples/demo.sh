#!/usr/bin/env bash
# AgenTack end-to-end demo: health, web pages, key, publish, serve, list, update,
# negative checks, delete. Every check (29 in all) prints PASS or FAIL, and the script stops
# at the first FAIL. On exit, success or not, it deletes the demo site and revokes the demo
# key.
#
#   ./examples/demo.sh                                                          # docker compose
#   CREATE_KEY_CMD="uv run agentack create-key --name demo" ./examples/demo.sh   # local
#
# The script first changes to the repo root, so it works from any directory. Relative paths
# inside CREATE_KEY_CMD are relative to the repo root.
#
# Base URLs, each resolved as: the environment variable if set and non-empty, else the last
# assignment in the repo root's .env, else the default. An empty value counts as unset.
#   AGENTACK_API_BASE_URL    default http://localhost:8000
#   AGENTACK_SITES_BASE_URL  default http://localhost:8001
# Only these two keys are read from .env, as KEY=value at the very start of a line (no
# `export`). A trailing CR, surrounding whitespace and one pair of matching quotes are
# stripped; inline comments are not supported. The file is never sourced or evaluated, and
# nothing from it is printed except the two URLs. Trailing slashes are removed.
#
# Other settings (environment only):
#   CREATE_KEY_CMD             default "docker compose exec -T api agentack create-key --name demo"
#                              The revoke command is the same command with "create-key ..."
#                              replaced by "revoke-key <id>".
#   HEALTH_TIMEOUT             default 30: seconds to wait for each service's health check
#                              to return HTTP 200 (retried every second)
set -euo pipefail
cd -- "$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/.."

CREATE_KEY_CMD="${CREATE_KEY_CMD:-docker compose exec -T api agentack create-key --name demo}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-30}"
API=""
SITES=""

WORK=""
KEY=""
KEY_ID=""
SITE_ID=""
CHECKS=0
REVOKE_CMD=()

pass() {
  CHECKS=$((CHECKS + 1))
  printf 'PASS  %s\n' "$1"
}

fail() {
  printf 'FAIL  %s\n' "$1" >&2
  exit 1
}

# expect LABEL WANT GOT: compare two HTTP status codes.
expect() {
  if [[ $3 == "$2" ]]; then pass "$1"; else fail "$1 (expected HTTP $2, got $3)"; fi
}

# req METHOD URL [curl args...]: print the HTTP status; body in $WORK/body, headers in $WORK/headers.
req() {
  local method=$1 url=$2
  shift 2
  curl -sS -o "$WORK/body" -D "$WORK/headers" -w '%{http_code}' -X "$method" "$@" "$url"
}

# env_file_value KEY: the value of the last KEY=... line in ./.env, cleaned up; prints
# nothing if there is no .env or no such line. Reads only lines that start with "KEY=".
env_file_value() {
  local line value
  [[ -f .env ]] || return 0
  line=$(grep -E "^$1=" .env 2>/dev/null | tail -n 1) || true
  [[ -n $line ]] || return 0
  value=${line#*=}
  value=${value%$'\r'}
  while [[ $value == [[:space:]]* ]]; do value=${value#?}; done
  while [[ $value == *[[:space:]] ]]; do value=${value%?}; done
  if ((${#value} >= 2)); then
    case $value in
      \"*\")
        value=${value#\"}
        value=${value%\"}
        ;;
      \'*\')
        value=${value#\'}
        value=${value%\'}
        ;;
    esac
  fi
  printf '%s' "$value"
}

# resolve_url NAME DEFAULT: set RESOLVED (no trailing slash) and RESOLVED_FROM
# (env, .env or default).
resolve_url() {
  # $1 is an AGENTACK_* name; its pre-rename AGENTPAGES_* name is read when it is unset.
  local old=AGENTPAGES_${1#AGENTACK_}
  local value=${!1:-${!old:-}}
  RESOLVED_FROM=env
  if [[ -z $value ]]; then
    value=$(env_file_value "$1")
    [[ -n $value ]] || value=$(env_file_value "$old")
    RESOLVED_FROM=.env
  fi
  if [[ -z $value ]]; then
    value=$2
    RESOLVED_FROM=default
  fi
  while [[ $value == */ ]]; do value=${value%/}; done
  RESOLVED=$value
}

# wait_healthy URL LABEL: retry every second until URL returns HTTP 200, or FAIL after
# HEALTH_TIMEOUT seconds.
wait_healthy() {
  local url=$1 label=$2 code deadline
  deadline=$((SECONDS + HEALTH_TIMEOUT))
  while :; do
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "$url") || code=000
    if [[ $code == 200 ]]; then
      pass "$label"
      return 0
    fi
    if ((SECONDS >= deadline)); then
      fail "$label: no HTTP 200 from $url within ${HEALTH_TIMEOUT}s (last status: $code). Check: docker compose ps / docker compose logs"
    fi
    sleep 1
  done
}

# json_str FIELD / json_num FIELD: the first "FIELD" value in the last response body.
# The API returns compact JSON, so plain string matching is enough (no jq needed).
json_str() {
  local body pattern rest
  body=$(<"$WORK/body")
  pattern="\"$1\":\""
  [[ $body == *"$pattern"* ]] || return 1
  rest=${body#*"$pattern"}
  printf '%s' "${rest%%\"*}"
}

json_num() {
  local body pattern rest
  body=$(<"$WORK/body")
  pattern="\"$1\":"
  [[ $body == *"$pattern"* ]] || return 1
  rest=${body#*"$pattern"}
  printf '%s' "${rest%%[!0-9]*}"
}

body_has() {
  [[ $(<"$WORK/body") == *"$1"* ]]
}

# html_escape TEXT: TEXT as the pages write it (Python's html.escape).
html_escape() {
  printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' -e 's/"/\&quot;/g' -e "s/'/\&#x27;/g"
}

header_has() {
  grep -qi "^$1" "$WORK/headers"
}

# revoke_cmd_from CMD...: everything before "create-key", then "revoke-key".
revoke_cmd_from() {
  REVOKE_CMD=()
  local word
  for word in "$@"; do
    if [[ $word == create-key ]]; then
      REVOKE_CMD+=(revoke-key)
      return 0
    fi
    REVOKE_CMD+=("$word")
  done
  return 1
}

# parse_key_output TEXT: set KEY and KEY_ID from "agentack create-key" output.
parse_key_output() {
  local line
  KEY=""
  KEY_ID=""
  while IFS= read -r line; do
    line=${line%$'\r'}
    if [[ $line =~ ^Created\ key\ ([0-9]+)\  ]]; then KEY_ID=${BASH_REMATCH[1]}; fi
    if [[ $line =~ ^ap_[A-Za-z0-9_-]{43}$ ]]; then KEY=$line; fi
  done <<<"$1"
  [[ -n $KEY && -n $KEY_ID ]]
}

cleanup() {
  local status=$?
  if [[ -n $SITE_ID && -n $KEY ]]; then
    if curl -sS -o /dev/null -X DELETE -H "@$WORK/auth" "$API/v1/sites/$SITE_ID"; then
      echo "cleanup: deleted demo site $SITE_ID"
    fi
  fi
  if [[ -n $KEY_ID ]]; then
    if "${REVOKE_CMD[@]}" "$KEY_ID" >/dev/null 2>&1; then
      echo "cleanup: revoked demo key $KEY_ID"
    else
      echo "cleanup: could not revoke key $KEY_ID; run: ${REVOKE_CMD[*]} $KEY_ID" >&2
    fi
  fi
  if [[ -n $WORK ]]; then rm -rf "$WORK"; fi
  exit "$status"
}

main() {
  local code out url slug create_cmd api_html
  WORK=$(mktemp -d "${TMPDIR:-/tmp}/agentack-demo.XXXXXX")
  trap cleanup EXIT

  read -r -a create_cmd <<<"$CREATE_KEY_CMD"
  revoke_cmd_from "${create_cmd[@]}" || fail "CREATE_KEY_CMD must contain 'create-key': $CREATE_KEY_CMD"
  [[ $HEALTH_TIMEOUT =~ ^[0-9]+$ ]] || fail "HEALTH_TIMEOUT must be a whole number of seconds: $HEALTH_TIMEOUT"

  local api_from sites_from
  resolve_url AGENTACK_API_BASE_URL http://localhost:8000
  API=$RESOLVED api_from=$RESOLVED_FROM
  resolve_url AGENTACK_SITES_BASE_URL http://localhost:8001
  SITES=$RESOLVED sites_from=$RESOLVED_FROM
  echo "using API=$API ($api_from) SITES=$SITES ($sites_from)"

  echo "== 1. health"
  wait_healthy "$API/v1/healthz" "API /v1/healthz"
  wait_healthy "$SITES/healthz" "sites /healthz"

  echo "== 2. web pages"
  code=$(req GET "$SITES/")
  if [[ $code == 200 ]] && header_has "content-type: text/html"; then
    pass "sites / is an HTML page"
  else
    fail "sites / is an HTML page (HTTP $code)"
  fi
  # Both home pages show the API base URL the servers were started with; these two checks
  # catch a server whose AGENTACK_API_BASE_URL differs from the one this script uses.
  api_html=$(html_escape "$API")
  if body_has "href=\"$api_html/dashboard\""; then
    pass "sites / links to the dashboard at $API/dashboard"
  else
    fail "sites / links to the dashboard at $API/dashboard (the sites server has another AGENTACK_API_BASE_URL; after changing .env, run docker compose up -d again)"
  fi
  code=$(req GET "$API/")
  if [[ $code == 200 ]] && body_has "Base URL: <code>$api_html</code>"; then
    pass "API / shows the base URL $API"
  else
    fail "API / shows the base URL $API (HTTP $code; the API server may have another AGENTACK_API_BASE_URL)"
  fi
  code=$(req GET "$SITES/s/aaaaaaaaaaaaaaaa/missing.html")
  if [[ $code == 404 ]] && header_has "content-type: text/html"; then
    pass "a sites miss is an HTML 404"
  else
    fail "a sites miss is an HTML 404 (HTTP $code)"
  fi
  code=$(req GET "$API/dashboard")
  if [[ $code == 200 ]] && header_has "content-security-policy: default-src 'none'"; then
    pass "API /dashboard is served with its CSP"
  else
    fail "API /dashboard is served with its CSP (HTTP $code)"
  fi
  code=$(req GET "$API/docs")
  expect "API /docs is still 404" 404 "$code"

  echo "== 3. create a key"
  out=$("${create_cmd[@]}" 2>&1) || fail "create a key with: $CREATE_KEY_CMD"
  parse_key_output "$out" || fail "parse the key and its id from the create-key output"
  (umask 077 && printf 'Authorization: Bearer %s\n' "$KEY" >"$WORK/auth")
  pass "created key $KEY_ID (${KEY:0:6}...)"

  echo "== 4. publish a 2-file site"
  code=$(req POST "$API/v1/sites" -H "@$WORK/auth" -H 'Content-Type: application/json' --data-binary \
    '{"files":[{"path":"index.html","content":"<!doctype html><title>AgenTack demo</title><link rel=\"stylesheet\" href=\"style.css\"><h1>Hello from AgenTack v1</h1>"},{"path":"style.css","content":"h1 { color: teal; }"}]}')
  expect "POST /v1/sites" 201 "$code"
  SITE_ID=$(json_str id) || fail "site id in the response"
  slug=$(json_str slug) || fail "slug in the response"
  url=$(json_str url) || fail "url in the response"
  pass "site $SITE_ID published at $url"

  echo "== 5. fetch the served page"
  code=$(req GET "$url")
  expect "GET the page" 200 "$code"
  if body_has "Hello from AgenTack v1"; then pass "page content"; else fail "page content"; fi
  if header_has "content-security-policy: sandbox allow-scripts allow-forms allow-popups"; then
    pass "CSP sandbox header"
  else
    fail "CSP sandbox header"
  fi
  code=$(req GET "${url}style.css")
  expect "GET style.css" 200 "$code"

  echo "== 6. list and get"
  code=$(req GET "$API/v1/sites" -H "@$WORK/auth")
  expect "GET /v1/sites" 200 "$code"
  if body_has "\"id\":\"$SITE_ID\""; then pass "the site is listed"; else fail "the site is listed"; fi
  code=$(req GET "$API/v1/sites/$SITE_ID" -H "@$WORK/auth")
  expect "GET /v1/sites/{id}" 200 "$code"
  if [[ $(json_num version) == 1 ]] && body_has '"path":"style.css"'; then
    pass "version 1 with both files"
  else
    fail "version 1 with both files"
  fi

  echo "== 7. update"
  code=$(req PUT "$API/v1/sites/$SITE_ID" -H "@$WORK/auth" -H 'Content-Type: application/json' --data-binary \
    '{"files":[{"path":"index.html","content":"<!doctype html><title>AgenTack demo</title><h1>Hello from AgenTack v2</h1>"}]}')
  expect "PUT /v1/sites/{id}" 200 "$code"
  if [[ $(json_num version) == 2 ]]; then pass "version is 2"; else fail "version is 2"; fi
  code=$(req GET "$url")
  if [[ $code == 200 ]] && body_has "Hello from AgenTack v2"; then pass "new content is served"; else fail "new content is served"; fi
  code=$(req GET "${url}style.css")
  expect "removed style.css is gone" 404 "$code"

  echo "== 8. negative checks"
  code=$(req POST "$API/v1/sites" -H 'Content-Type: application/json' --data-binary \
    '{"files":[{"path":"index.html","content":"x"}]}')
  expect "no key -> 401" 401 "$code"
  code=$(req POST "$API/v1/sites" -H "@$WORK/auth" -H 'Content-Type: application/json' --data-binary \
    '{"files":[{"path":"index.html","content":"x"},{"path":"../x.html","content":"x"}]}')
  expect "traversal path -> 422" 422 "$code"
  if body_has '"path_invalid"'; then pass "error code path_invalid"; else fail "error code path_invalid"; fi
  code=$(req POST "$API/v1/sites" -H "@$WORK/auth" -H 'Content-Type: application/json' --data-binary \
    '{"files":[{"path":"index.html","content":"x"},{"path":"tool.exe","content":"x"}]}')
  expect ".exe -> 415" 415 "$code"

  echo "== 9. delete"
  code=$(req DELETE "$API/v1/sites/$SITE_ID" -H "@$WORK/auth")
  expect "DELETE /v1/sites/{id}" 204 "$code"
  SITE_ID=""
  code=$(req GET "$url")
  expect "served URL is gone" 404 "$code"

  echo "== 10. summary"
  printf 'All %d checks passed: site %s was published, served, updated and deleted.\n' "$CHECKS" "$slug"
  echo "The demo key is revoked on exit."
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  main "$@"
fi

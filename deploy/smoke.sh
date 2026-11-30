#!/usr/bin/env bash
# AgenTack smoke check: is a running AgenTack (local or production) up, and does it use the
# URLs its settings name? READ-ONLY: it sends GET requests only, needs no key and creates
# nothing. The full end-to-end check that publishes a site is examples/demo.sh.
#
#   make smoke                                                   # the URLs in .env
#   make smoke AGENTACK_API_BASE_URL=https://api.example.com \
#              AGENTACK_SITES_BASE_URL=https://sites.example.com # another deployment
#
# URLs, each from the environment (`make` exports .env): the AGENTACK_* name, else its
# pre-rename AGENTPAGES_* name, else the default.
#   AGENTACK_API_BASE_URL    default http://localhost:8000
#   AGENTACK_SITES_BASE_URL  default http://localhost:8001
#   AGENTACK_MCP_URL         optional: also check that the MCP endpoint answers
#
# Every check prints PASS or FAIL; all of them run, and the exit code is 1 if any failed.
# Nothing but the URLs and HTTP status codes is printed.
set -uo pipefail

# setting NAME DEFAULT: $AGENTACK_NAME, else $AGENTPAGES_NAME, else DEFAULT.
setting() {
  local new="AGENTACK_$1" old="AGENTPAGES_$1"
  local value="${!new:-${!old:-$2}}"
  printf '%s' "${value%/}"
}

API=$(setting API_BASE_URL http://localhost:8000)
SITES=$(setting SITES_BASE_URL http://localhost:8001)
MCP=$(setting MCP_URL "")
TIMEOUT="${SMOKE_TIMEOUT:-10}"
FAILED=0
BODY=$(mktemp "${TMPDIR:-/tmp}/agentack-smoke.XXXXXX") || exit 1
trap 'rm -f "$BODY"' EXIT

pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; FAILED=1; }

# status URL: GET it, print the HTTP status (000 if unreachable); the body goes to $BODY.
status() {
  local code
  code=$(curl -sS -o "$BODY" -w '%{http_code}' --max-time "$TIMEOUT" "$1" 2>/dev/null)
  printf '%s' "${code:-000}"
}

# expect_200 LABEL URL [TEXT]: HTTP 200, and the body contains TEXT if given.
expect_200() {
  local code
  code=$(status "$2")
  if [[ $code != 200 ]]; then
    fail "$1 ($2: HTTP $code)"
  elif [[ -n ${3:-} ]] && ! grep -qF -- "$3" "$BODY"; then
    fail "$1 ($2: HTTP 200, but the page doesn't mention $3)"
  else
    pass "$1"
  fi
}

printf 'API    %s\nSites  %s\n' "$API" "$SITES"
[[ -n $MCP ]] && printf 'MCP    %s\n' "$MCP"
echo

expect_200 "API health" "$API/v1/healthz" '"status":"ok"'
expect_200 "Sites health" "$SITES/healthz"
expect_200 "API home page" "$API/"
expect_200 "API docs page" "$API/docs"
expect_200 "Sites home page" "$SITES/"
# The server's own AGENTACK_API_BASE_URL is written into robots.txt: this fails when the
# server was started with a different API URL than the one checked here.
expect_200 "API base URL matches the server's setting" "$API/robots.txt" "Sitemap: $API/sitemap.xml"

if [[ -n $MCP ]]; then
  expect_200 "MCP URL is shown on the API home page" "$API/" "$MCP"
  # Without a key the MCP refuses (401) or wants a POST (405/406); any answer below 500 means
  # it is up and reachable.
  code=$(status "$MCP")
  if [[ $code =~ ^[1-4][0-9][0-9]$ ]]; then pass "MCP endpoint answers (HTTP $code)"; else fail "MCP endpoint ($MCP: HTTP $code)"; fi
fi

echo
if (( FAILED )); then echo "Smoke check FAILED"; exit 1; fi
echo "Smoke check passed"

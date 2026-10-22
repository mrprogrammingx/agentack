#!/usr/bin/env bash
# AgentPages VPS baseline: a READ-ONLY snapshot of the shared server, taken before and
# after the deploy and diffed (deploy/RUNBOOK.md). Run it from the Mac over ssh:
#
#   ssh "$AP_HOST" "WATCH_URL='$AP_WATCH' WATCH_ZONE='$AP_ZONE' bash -s" < deploy/baseline.sh
#
# Optional, from the environment: WATCH_URL, another app's URL whose first response line
# must not change, and WATCH_ZONE, a domain whose nameservers are listed. Neither is ever
# written into this file.
#
# It needs no sudo, writes nothing, runs no docker inspect and prints no environment
# variables. Every command reads stdin from /dev/null, because the script itself arrives on
# stdin. A command that fails prints its error, and the script goes on.
#
# Lines that stay the same from run to run are sorted, so a diff shows only real changes.
# Expected differences between the two runs: free and df numbers, the uptimes in
# "container uptimes", the new agentpages containers, network, volume, images and /opt
# entry, and the total and . lines of ls -la /opt.
set -u

section() {
  printf '\n== %s\n' "$1"
}

# run CMD...: CMD with stdin from /dev/null and its errors in the output.
run() {
  "$@" </dev/null 2>&1 || printf '(exit %s: %s)\n' "$?" "$*"
}

# sorted CMD...: like run, but the output's lines sorted.
sorted() {
  run "$@" | LC_ALL=C sort
}

section "docker and compose versions"
run docker version --format 'client {{.Client.Version}}, server {{.Server.Version}}'
run docker compose version
run docker info --format 'docker root dir: {{.DockerRootDir}}'

section "memory (free -m)"
run free -m

section "disk (df -h /opt /var/lib/docker)"
run df -h /opt /var/lib/docker

section "running containers: name, image, status without uptime, ports"
# Status keeps health and exit codes but drops durations ("Up 3 hours (healthy)" is
# printed as "Up (healthy)"), so these lines only change when something really changed.
run docker ps --format '{{.Names}}	{{.Image}}	{{.Status}}	{{.Ports}}' |
  awk -F'\t' 'BEGIN { OFS = "\t" } NF >= 3 {
    sub(/^Up [^(]*\(/, "Up (", $3); sub(/^Up [^(]*$/, "Up", $3); sub(/ [^()]* ago$/, "", $3)
  } { print }' | LC_ALL=C sort

section "container uptimes (these change between runs; another app's uptime must only grow)"
sorted docker ps --format '{{.Names}}	{{.Status}}'

section "docker networks: name, driver, scope"
sorted docker network ls --format '{{.Name}}	{{.Driver}}	{{.Scope}}'

section "docker volumes: driver, name"
sorted docker volume ls --format '{{.Driver}}	{{.Name}}'

section "docker images: repository, tag, id"
sorted docker image ls --format '{{.Repository}}	{{.Tag}}	{{.ID}}'

section "ls -la /opt"
run ls -la /opt

section "listening TCP sockets (ss -ltn, Recv-Q shown as -)"
# Recv-Q is the accept queue at that instant, so it is blanked; awk also evens the spacing.
run ss -ltn | awk '$1 == "LISTEN" { $2 = "-" } { print }' | LC_ALL=C sort

section 'watched URL (first line of curl -sSI $WATCH_URL)'
if [ -z "${WATCH_URL:-}" ]; then
  echo "(not set)"
elif command -v curl >/dev/null 2>&1; then
  curl -sSI --max-time 10 "$WATCH_URL" </dev/null 2>&1 | head -n 1 | tr -d '\r'
else
  echo "curl is not installed"
fi

section 'nameservers (dig +short NS $WATCH_ZONE)'
if [ -z "${WATCH_ZONE:-}" ]; then
  echo "(not set)"
elif command -v dig >/dev/null 2>&1; then
  sorted dig +short NS "$WATCH_ZONE"
else
  echo "dig is not installed; run dig +short NS for the zone on the Mac instead"
fi

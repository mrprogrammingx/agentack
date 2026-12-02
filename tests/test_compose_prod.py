"""deploy/: the production override publishes no host ports and adds a hardened cloudflared
on agentack_net only; the env example holds placeholders only; the baseline script is
read-only; and no tunnel token or other secret ever reaches the repo.

Parsed by indentation like test_compose.py, with no YAML library.
"""

import itertools
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from helpers import yaml_block, yaml_code, yaml_keys, yaml_values

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
OVERRIDE_FILE = DEPLOY / "docker-compose.prod.yml"
OVERRIDE = OVERRIDE_FILE.read_text(encoding="utf-8").splitlines()
ENV_EXAMPLE = DEPLOY / "prod.env.example"
BASELINE = DEPLOY / "baseline.sh"
# Gitignored, one real name per line: hostnames, the domain, other apps on the server.
PRIVATE_TERMS = DEPLOY / "local" / "private-terms.txt"
REQUIRED_FORM = re.compile(r"^\$\{([A-Z][A-Z0-9_]*):\?[^}]+\}$")

# A tunnel token or similar secret written out as a value (not ${...}, not a <placeholder>).
TOKEN_LITERAL = re.compile(r"TUNNEL_TOKEN\s*[:=]\s*[\"']?([A-Za-z0-9][^\s\"'`]*)")
TOKEN_SHAPES = [
    re.compile(r"eyJ[A-Za-z0-9+/_-]{20,}"),  # base64 of JSON: Cloudflare tunnel tokens, JWTs
    re.compile(r"\bap_[A-Za-z0-9_-]{43}\b"),  # AgenTack API keys
    re.compile(r"\bap_trial_[A-Za-z0-9_-]{43}\b"),  # AgenTack trial keys
    re.compile(r"\b0x4AAAAAAA[A-Za-z0-9_-]{6,}"),  # real Turnstile site and secret keys
    re.compile(r"--token[\s=]+[A-Za-z0-9]"),  # the dashboard's `tunnel run --token <token>`
]
LONG_RUN = re.compile(r"[A-Za-z0-9+/=_-]{40,}")

# Every command baseline.sh may run: docker by its subcommand, anything else by name.
BASELINE_COMMANDS = {
    "docker version",
    "docker compose version",
    "docker info",
    "docker ps",
    "docker network ls",
    "docker volume ls",
    "docker image ls",
    "free",
    "df",
    "ls",
    "ss",
    "dig",
    "curl",
    "awk",
    "sort",
    "head",
    "tr",
    "printf",
    "echo",
    "command",
    "set",
    "section",  # the script's own heading printer
}
# Words that only wrap or group commands: the script's own run/sorted helpers and shell syntax.
BASELINE_WRAPPERS = {"run", "sorted", "if", "then", "elif", "else", "fi", "{", "}", "LC_ALL=C", "''"}

HARDENED_SETTINGS = {
    "image",
    "command",
    "environment",
    "networks",
    "depends_on",
    "restart",
    "init",
    "read_only",
    "cap_drop",
    "security_opt",
    "mem_limit",
    "memswap_limit",
    "pids_limit",
    "logging",
}


def _service(name: str) -> list[str]:
    return yaml_block(yaml_block(OVERRIDE, "services", 0), name, 2)


def _cloudflared() -> dict[str, str]:
    return yaml_values(_service("cloudflared"), 4)


def _code_lines(path: Path) -> list[str]:
    return [code for code in map(yaml_code, path.read_text(encoding="utf-8").splitlines()) if code]


def _env_example() -> dict[str, str]:
    entries = {}
    for line in _code_lines(ENV_EXAMPLE):
        key, sep, value = line.partition("=")
        assert sep and re.fullmatch(r"[A-Z][A-Z0-9_]*", key), line
        assert key not in entries, key
        entries[key] = value
    return entries


def _repo_files() -> list[Path]:
    """Every file git would commit: tracked, plus untracked and not ignored."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not on PATH")
    listed = subprocess.run(
        [git, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if listed.returncode != 0:
        pytest.skip("not a git work tree")
    return [path for path in (ROOT / name for name in listed.stdout.decode().split("\0") if name) if path.is_file()]


def test_override_adds_only_cloudflared_and_no_networks_or_volumes():
    assert yaml_keys(OVERRIDE, 0) == {"services"}
    assert yaml_keys(yaml_block(OVERRIDE, "services", 0), 2) == {"api", "sites", "cloudflared"}


@pytest.mark.parametrize("service", ["api", "sites"])
def test_override_resets_ports_and_changes_nothing_else(service):
    assert [yaml_code(line) for line in _service(service) if yaml_code(line)] == ["    ports: !reset []"]


def test_cloudflared_publishes_no_ports_and_mounts_no_volumes():
    keys = yaml_keys(_service("cloudflared"), 4)
    assert not keys & {"ports", "expose", "volumes", "volumes_from", "env_file", "build", "secrets", "configs"}


def test_cloudflared_has_exactly_the_hardened_settings():
    cloudflared = _cloudflared()
    assert set(cloudflared) == HARDENED_SETTINGS
    assert cloudflared["command"] == '["tunnel", "--no-autoupdate", "run"]'
    assert cloudflared["cap_drop"] == "[ALL]"
    assert cloudflared["security_opt"] == "[no-new-privileges:true]"
    assert cloudflared["mem_limit"] == cloudflared["memswap_limit"] == "128m"
    assert cloudflared["pids_limit"] == "64"
    assert cloudflared["read_only"] == cloudflared["init"] == "true"
    assert cloudflared["restart"] == "unless-stopped"
    logging = yaml_block(_service("cloudflared"), "logging", 4)
    assert yaml_values(logging, 6) == {"driver": "json-file", "options": ""}
    assert yaml_values(yaml_block(logging, "options", 6), 8) == {"max-size": "10m", "max-file": '"3"'}
    depends_on = yaml_block(_service("cloudflared"), "depends_on", 4)
    assert yaml_keys(depends_on, 6) == {"api", "sites"}
    for service in ("api", "sites"):
        assert yaml_values(yaml_block(depends_on, service, 6), 8) == {"condition": "service_healthy"}


def test_cloudflared_joins_agentack_net_only():
    assert _cloudflared()["networks"] == "[agentack_net]"


def test_cloudflared_image_is_a_required_pinned_tag_never_latest():
    repo, _, tag = _cloudflared()["image"].partition(":")
    assert repo == "cloudflare/cloudflared"
    match = REQUIRED_FORM.match(tag)
    assert match is not None and match[1] == "CLOUDFLARED_VERSION", tag
    for path in (ROOT / "docker-compose.yml", OVERRIDE_FILE, ENV_EXAMPLE):
        assert not [line for line in _code_lines(path) if re.search(r"\blatest\b", line)], path


def test_tunnel_token_comes_from_env_in_the_required_form():
    env = yaml_values(yaml_block(_service("cloudflared"), "environment", 4), 6)
    assert set(env) == {"TUNNEL_TOKEN"}
    match = REQUIRED_FORM.match(env["TUNNEL_TOKEN"])
    assert match is not None and match[1] == "TUNNEL_TOKEN", env


def test_tunnel_token_never_has_a_literal_value_in_the_repo():
    # The only value ever written out is the runbook's review placeholder, dummy; and no
    # file anywhere holds something shaped like a tunnel token or an API key.
    found = []
    for path in _repo_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        name = path.relative_to(ROOT).as_posix()
        found += [(name, m[1]) for m in TOKEN_LITERAL.finditer(text) if m[1] != "dummy"]
        found += [(name, shape.pattern) for shape in TOKEN_SHAPES if shape.search(text)]
    assert found == []


def test_prod_env_example_has_placeholders_only():
    env = _env_example()
    assert list(env) == [
        "COMPOSE_FILE",
        "AGENTACK_API_BASE_URL",
        "AGENTACK_SITES_BASE_URL",
        "AGENTACK_SITES_DOMAIN",
        "CLOUDFLARED_VERSION",
        "TUNNEL_TOKEN",
        "TURNSTILE_SITE_KEY",
        "TURNSTILE_SECRET_KEY",
        "IP_HASH_SALT",
        "TRIAL_KEY_TTL_MINUTES",
        "TRIAL_KEYS_PER_IP_PER_DAY",
        "PURGE_INTERVAL_SECONDS",
        "AGENTACK_ABUSE_EMAIL",
        "TRIAL_MAX_SITES",
        "TRIAL_MAX_FILES",
        "TRIAL_MAX_SITE_BYTES",
        "TRIAL_MAX_FILE_BYTES",
        "TRIAL_MAX_UPDATES",
        "AGENTACK_KEEP_ENABLED",
        "AGENTACK_CONTACT_EMAIL",
        "AGENTACK_CLIENT_IP_HEADER",
        "ADMIN_PASSWORD",
        "AGENTACK_GA_ID",
        "AGENTACK_CLARITY_ID",
        "AGENTACK_PRIVACY_URL",
        "AGENTACK_OPERATOR_NAME",
        "AGENTACK_OPERATOR_COUNTRY",
        "AGENTACK_OPERATOR_ADDRESS",
        "AGENTACK_INDEX_USER_SITES",
        "AGENTACK_MCP_URL",
        "AGENTACK_BUILD_URL",
        "AGENTACK_BUILD_PROVIDERS",
        "AGENTACK_INTERNAL_SECRET",
        "AGENTACK_INTERNAL_PORT",
        "AGENTACK_RESEND_API_KEY",
        "AGENTACK_MAIL_FROM",
    ]
    # Trial keys are optional: their secrets are left empty here, never filled in.
    assert env["TURNSTILE_SITE_KEY"] == env["TURNSTILE_SECRET_KEY"] == env["IP_HASH_SALT"] == env["ADMIN_PASSWORD"] == ""
    assert (env["TRIAL_KEY_TTL_MINUTES"], env["TRIAL_KEYS_PER_IP_PER_DAY"], env["PURGE_INTERVAL_SECONDS"]) == ("60", "3", "300")
    assert env["AGENTACK_CLIENT_IP_HEADER"] == "CF-Connecting-IP"
    assert env["AGENTACK_GA_ID"] == env["AGENTACK_CLARITY_ID"] == env["AGENTACK_PRIVACY_URL"] == ""
    assert env["AGENTACK_MCP_URL"] == ""  # optional; the real hostname is set only on the server
    assert env["AGENTACK_BUILD_URL"] == env["AGENTACK_BUILD_PROVIDERS"] == ""  # likewise
    # A secret, generated on the server; never filled in here.
    assert env["AGENTACK_INTERNAL_SECRET"] == "" and env["AGENTACK_INTERNAL_PORT"] == "8002"
    assert env["AGENTACK_RESEND_API_KEY"] == env["AGENTACK_MAIL_FROM"] == ""
    assert env["COMPOSE_FILE"] == "docker-compose.yml:deploy/docker-compose.prod.yml"
    for path in env["COMPOSE_FILE"].split(":"):
        assert (ROOT / path).is_file(), path
    placeholders = ["AGENTACK_API_BASE_URL", "AGENTACK_SITES_BASE_URL", "CLOUDFLARED_VERSION", "TUNNEL_TOKEN"]
    for name in placeholders[:2]:
        # A placeholder hostname only: no path, no trailing slash.
        assert re.fullmatch(r"https://<[^<>/]+>", env[name]), name
    for name in placeholders[2:]:
        assert re.fullmatch(r"<[^<>]+>", env[name]), name
        assert "latest" not in env[name], name
    # The runbook's check on the filled-in .env is `grep -c '<' .env` printing 0, so "<"
    # appears in these four placeholders and nowhere else in the file.
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if "<" in line] == [f"{name}={env[name]}" for name in placeholders]


def test_no_token_shaped_strings_under_deploy():
    # Files git would commit only: a gitignored local deploy/.env or editor file is skipped.
    for path in sorted(p for p in _repo_files() if p.is_relative_to(DEPLOY)):
        text = path.read_text(encoding="utf-8", errors="replace")
        for shape in TOKEN_SHAPES:
            assert shape.search(text) is None, path
        for run in LONG_RUN.findall(text):
            # Long runs mixing digits, lower and upper case look like keys, not words or paths.
            assert not all(re.search(c, run) for c in ("[0-9]", "[a-z]", "[A-Z]")), (path, run)


def test_prod_env_example_is_not_gitignored_and_deploy_local_is():
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not on PATH")

    def ignored(path: str) -> int:
        # --no-index: judge by .gitignore alone, even for a tracked file.
        return subprocess.run([git, "check-ignore", "-q", "--no-index", path], cwd=ROOT, check=False).returncode

    status = ignored("deploy/prod.env.example")
    if status == 128:
        pytest.skip("not a git work tree")
    assert status == 1
    assert ignored("deploy/.env.production") == 0  # the check itself works: .env.* is ignored
    assert ignored("deploy/local/private-terms.txt") == 0
    assert ignored("deploy/local/vars.zsh") == 0


def _files_with_private_terms() -> list[str]:
    terms = [line.strip().lower() for line in PRIVATE_TERMS.read_text(encoding="utf-8").splitlines() if line.strip()]
    hits = []
    for path in _repo_files():
        name = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace").lower()
        if any(term in text or term in name.lower() for term in terms):
            hits.append(name)
    return hits


def test_no_private_term_in_any_file_git_would_commit():
    # The terms live only in the gitignored list, and a failure names only the files, never
    # the matching line or term, so the report can't leak them either.
    if not PRIVATE_TERMS.is_file():
        pytest.skip("deploy/local/private-terms.txt is not on this machine")
    assert _files_with_private_terms() == []


def test_baseline_script_is_read_only():
    script = "\n".join(_code_lines(BASELINE))
    for word in ("sudo", "inspect", "printenv", "prune", "system(", "$(", "`", "&&"):
        assert word not in script, word
    # Output goes to stdout only: no redirection into a file.
    assert ">" not in re.sub(r"2>&1|>/dev/null|>=", "", script)
    # Quoted text, scanned left to right like the shell does: single-quoted programs (awk)
    # can't pipe to or read from other commands either.
    quoted_text = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"")
    for quoted in quoted_text.findall(script):
        assert not quoted.startswith("'") or ("|" not in quoted and "getline" not in quoted), quoted
    # Every simple command, pipeline stages included, is on the allowlist. Quoted text
    # (format strings, the awk program, section titles) is data, not commands.
    unquoted = quoted_text.sub("''", script)
    unquoted = re.sub(r"2>&1|[<>]/dev/null", "", unquoted)
    for segment in re.split(r"\|\|?|&|;|\n", unquoted):
        words = list(itertools.dropwhile(lambda w: w in BASELINE_WRAPPERS, segment.split()))
        # Function definitions and [ ... ] tests run nothing.
        if not words or re.fullmatch(r"[a-z]+\(\)", words[0]) or (words[0] == "[" and words[-1] == "]"):
            continue
        leading = words[: 3 if words[0] == "docker" else 1]
        command = " ".join(itertools.takewhile(lambda w: re.fullmatch(r"[a-z]+", w), leading))
        assert command in BASELINE_COMMANDS, segment
        assert command != "set" or words[1:] == ["-u"], segment
        assert command != "command" or words[1] == "-v", segment
        assert command != "sort" or not re.search(r"\s-(?:[A-Za-z]*o|-output)", segment), segment
        assert command != "ss" or not re.search(r"\s-(?:[A-Za-z]*K|-kill)", segment), segment
        # curl only reads: no output file, upload, request body or other method.
        assert command != "curl" or not re.search(r"\s-(?:[A-Za-z]*[oOTdFX]|-output|-remote-name|-upload|-data|-request)", segment), segment
    bash = shutil.which("bash")
    if bash is not None:
        assert subprocess.run([bash, "-n", str(BASELINE)], check=False).returncode == 0

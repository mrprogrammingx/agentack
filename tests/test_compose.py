"""docker-compose.yml: both services get the public base URLs their pages link to, and the
sites service gets nothing else (no keys, no secrets, no env_file).

Parsed by indentation, not with a YAML library: the file is ours and its layout is fixed.
"""

import re
from pathlib import Path

import pytest
from helpers import yaml_block, yaml_code, yaml_indent, yaml_keys

from app.config import load_settings

COMPOSE = Path(__file__).resolve().parent.parent / "docker-compose.yml"
LINES = COMPOSE.read_text(encoding="utf-8").splitlines()
ENV_LINE = re.compile(r"^([A-Z][A-Z0-9_]*): (\S.*)$")


def interp(name: str, default: str) -> str:
    """How the file interpolates a setting from .env."""
    return f"${{{name}:-{default}}}"


def _service(name: str) -> list[str]:
    return yaml_block(yaml_block(LINES, "services", 0), name, 2)


def _environment(name: str) -> dict[str, str]:
    env = {}
    for line in yaml_block(_service(name), "environment", 4):
        code = yaml_code(line)
        if not code:
            continue
        # Mapping form only: a "- KEY=value" list entry would slip past the checks below.
        match = ENV_LINE.match(code.strip())
        assert match is not None and yaml_indent(line) == 6, line
        env[match[1]] = match[2]
    return env


@pytest.mark.parametrize("service", ["api", "sites"])
def test_service_gets_both_public_base_urls_from_env_with_the_app_defaults(service, monkeypatch):
    monkeypatch.delenv("AGENTACK_API_BASE_URL", raising=False)
    monkeypatch.delenv("AGENTACK_SITES_BASE_URL", raising=False)
    defaults = load_settings()
    env = _environment(service)
    for name, default in [
        ("AGENTACK_API_BASE_URL", defaults.api_base_url),
        ("AGENTACK_SITES_BASE_URL", defaults.sites_base_url),
        ("AGENTACK_SITES_DOMAIN", defaults.sites_domain),
    ]:
        assert env.get(name) == interp(name, default), (service, name, env.get(name))


def test_sites_service_environment_is_only_the_data_dir_base_urls_and_public_trial_settings():
    env = _environment("sites")
    assert set(env) == {
        "AGENTACK_DATA_DIR",
        "AGENTACK_API_BASE_URL",
        "AGENTACK_SITES_BASE_URL",
        "AGENTACK_SITES_DOMAIN",
        "TURNSTILE_SITE_KEY",
        "TRIAL_KEY_TTL_MINUTES",
        "AGENTACK_ABUSE_EMAIL",
        "TRIAL_MAX_SITES",
        "TRIAL_MAX_FILES",
        "TRIAL_MAX_SITE_BYTES",
        "TRIAL_MAX_FILE_BYTES",
        "TRIAL_KEYS_PER_IP_PER_DAY",
        "AGENTACK_KEEP_ENABLED",
        "AGENTACK_CONTACT_EMAIL",
        "AGENTACK_OPERATOR_NAME",
        "AGENTACK_GA_ID",
        "AGENTACK_CLARITY_ID",
        "AGENTACK_PRIVACY_URL",
        "AGENTACK_INDEX_USER_SITES",
        "AGENTACK_MCP_URL",
    }
    assert env["AGENTACK_DATA_DIR"] == "/data"


def test_the_mcp_url_reaches_api_and_sites_alike():
    # The sites server's people's pages show the MCP setup only when it has the URL; a
    # sites service without it silently shows the fallback (the bug this pins).
    for service in ("api", "sites"):
        assert _environment(service)["AGENTACK_MCP_URL"] == interp("AGENTACK_MCP_URL", ""), service


TRIAL_ENV = {
    # name: (services that get it, default in compose, matching the app's default)
    "TURNSTILE_SITE_KEY": ({"sites"}, ""),
    "TURNSTILE_SECRET_KEY": ({"api"}, ""),
    "IP_HASH_SALT": ({"api"}, ""),
    "TRIAL_KEY_TTL_MINUTES": ({"api", "sites"}, "60"),
    "TRIAL_KEYS_PER_IP_PER_DAY": ({"api", "sites"}, "3"),
    "AGENTACK_CLIENT_IP_HEADER": ({"api"}, ""),
    "AGENTACK_ABUSE_EMAIL": ({"api", "sites"}, ""),
    "TRIAL_MAX_SITES": ({"api", "sites"}, "3"),
    "TRIAL_MAX_FILES": ({"api", "sites"}, "20"),
    "TRIAL_MAX_SITE_BYTES": ({"api", "sites"}, "2097152"),
    "TRIAL_MAX_FILE_BYTES": ({"api", "sites"}, "524288"),
    "TRIAL_MAX_UPDATES": ({"api"}, "10"),
    "AGENTACK_KEEP_ENABLED": ({"api", "sites"}, "true"),
    "AGENTACK_CONTACT_EMAIL": ({"api", "sites"}, ""),
    "ADMIN_PASSWORD": ({"api"}, ""),
    "AGENTACK_ADMIN_TIMEZONE": ({"api"}, ""),
    "AGENTACK_INTERNAL_SECRET": ({"api"}, ""),
    "AGENTACK_INTERNAL_PORT": ({"api"}, "8002"),
    "AGENTACK_RESEND_API_KEY": ({"api"}, ""),
    "AGENTACK_MAIL_FROM": ({"api"}, ""),
    # Build with AI (API only: the /build page, its CSP and /privacy).
    "AGENTACK_BUILD_URL": ({"api"}, ""),
    "AGENTACK_BUILD_PROVIDERS": ({"api"}, ""),
    # Who runs AgenTack (the About, Privacy and Terms pages; the footer).
    "AGENTACK_OPERATOR_NAME": ({"api", "sites"}, ""),
    "AGENTACK_OPERATOR_COUNTRY": ({"api"}, ""),
    "AGENTACK_OPERATOR_ADDRESS": ({"api"}, ""),
    # "Meet the founder" on /about (API only).
    "AGENTACK_FOUNDER_NAME": ({"api"}, ""),
    "AGENTACK_FOUNDER_ROLE": ({"api"}, ""),
    "AGENTACK_FOUNDER_BIO": ({"api"}, ""),
    "AGENTACK_FOUNDER_LINKS": ({"api"}, ""),
    "AGENTACK_FOUNDER_PHOTO": ({"api"}, ""),
}


@pytest.mark.parametrize("name", sorted(TRIAL_ENV))
def test_trial_settings_come_from_env_and_secrets_never_reach_sites(name):
    services, default = TRIAL_ENV[name]
    for service in ("api", "sites"):
        env = _environment(service)
        if service not in services:
            assert name not in env, (service, name)
            continue
        # Interpolated from .env, never a literal value in the file.
        assert env[name] == interp(name, default), (service, name, env.get(name))


def test_no_env_file_and_no_shared_environment():
    # The sites service merges the shared x-service block, so that block must add nothing.
    assert "env_file" not in yaml_keys(_service("sites"), 4)
    assert "env_file" not in yaml_keys(_service("api"), 4)
    shared = yaml_block(LINES, "x-service", 0)
    assert not {"env_file", "environment"} & yaml_keys(shared, 2)
    assert [line for line in LINES if "env_file" in yaml_code(line)] == []


def test_purger_is_one_service_with_no_ports_no_secrets_and_the_data_volume():
    purger = _service("purger")
    keys = yaml_keys(purger, 4)
    assert "ports" not in keys and "env_file" not in keys
    assert any('"agentack", "purge-expired", "--loop"' in line for line in purger)
    assert _environment("purger") == {
        "AGENTACK_DATA_DIR": "/data",
        "PURGE_INTERVAL_SECONDS": "${PURGE_INTERVAL_SECONDS:-300}",
    }
    assert any("agentack_data:/data" in yaml_code(line) for line in purger)
    # Exactly one runner: no other service runs the purge.
    assert sum("purge-expired" in yaml_code(line) for line in LINES) == 1


def test_analytics_settings_reach_api_and_sites_empty_by_default():
    for service in ("api", "sites"):
        env = _environment(service)
        for name in ("AGENTACK_GA_ID", "AGENTACK_CLARITY_ID", "AGENTACK_PRIVACY_URL"):
            assert env[name] == interp(name, "")
        assert env["AGENTACK_INDEX_USER_SITES"] == interp("AGENTACK_INDEX_USER_SITES", "false")


def test_api_runs_the_launcher_and_never_publishes_the_internal_port():
    api = _service("api")
    assert any('"python", "-m", "app.api.serve"' in yaml_code(line) for line in api)
    ports = [yaml_code(line).strip() for line in yaml_block(api, "ports", 4) if yaml_code(line).strip()]
    assert ports == ['- "127.0.0.1:' + interp("AGENTACK_API_PORT", "8000") + ':8000"']
    assert not any("8002" in yaml_code(line) or "INTERNAL_PORT}" in yaml_code(line) for line in yaml_block(api, "ports", 4))

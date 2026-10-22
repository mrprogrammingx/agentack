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
DEFAULT_FORM = re.compile(r"^\$\{([A-Z][A-Z0-9_]*):-(\S+)\}$")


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
    monkeypatch.delenv("AGENTPAGES_API_BASE_URL", raising=False)
    monkeypatch.delenv("AGENTPAGES_SITES_BASE_URL", raising=False)
    defaults = load_settings()
    env = _environment(service)
    for name, default in [
        ("AGENTPAGES_API_BASE_URL", defaults.api_base_url),
        ("AGENTPAGES_SITES_BASE_URL", defaults.sites_base_url),
    ]:
        match = DEFAULT_FORM.match(env.get(name, ""))
        assert match is not None, (service, name, env.get(name))
        assert match[1] == name
        assert match[2] == default


def test_sites_service_environment_is_only_the_data_dir_and_base_urls():
    env = _environment("sites")
    assert set(env) == {"AGENTPAGES_DATA_DIR", "AGENTPAGES_API_BASE_URL", "AGENTPAGES_SITES_BASE_URL"}
    assert env["AGENTPAGES_DATA_DIR"] == "/data"


def test_no_env_file_and_no_shared_environment():
    # The sites service merges the shared x-service block, so that block must add nothing.
    assert "env_file" not in yaml_keys(_service("sites"), 4)
    assert "env_file" not in yaml_keys(_service("api"), 4)
    shared = yaml_block(LINES, "x-service", 0)
    assert not {"env_file", "environment"} & yaml_keys(shared, 2)
    assert [line for line in LINES if "env_file" in yaml_code(line)] == []

"""Fixtures: a per-test data dir, API and sites clients on it, and key helpers.

Every test gets its own AGENTPAGES_DATA_DIR under tmp_path; nothing touches ./data.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from helpers import run_cli
from starlette.testclient import TestClient

from app import config
from app.api.main import create_app as create_api
from app.sites.main import create_app as create_sites
from app.storage import db


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[config.Settings]:
    for name in (
        "AGENTPAGES_API_BASE_URL",
        "AGENTPAGES_SITES_BASE_URL",
        "AGENTPAGES_CLIENT_IP_HEADER",
        "TURNSTILE_SITE_KEY",
        "TURNSTILE_SECRET_KEY",
        "TRIAL_KEY_TTL_MINUTES",
        "TRIAL_KEYS_PER_IP_PER_DAY",
        "IP_HASH_SALT",
        "ADMIN_PASSWORD",
        "AGENTPAGES_GA_ID",
        "AGENTPAGES_CLARITY_ID",
        "AGENTPAGES_PRIVACY_URL",
        "AGENTPAGES_INDEX_USER_SITES",
        "AGENTPAGES_MCP_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENTPAGES_DATA_DIR", str(tmp_path / "data"))
    config.get_settings.cache_clear()
    yield config.get_settings()
    config.get_settings.cache_clear()


@pytest.fixture
def data_dir(settings: config.Settings) -> Path:
    return settings.data_dir


@pytest.fixture
def api(settings: config.Settings) -> Iterator[TestClient]:
    # The context manager runs the lifespan, so startup recovery runs.
    with TestClient(create_api(settings), base_url="http://localhost:8000", raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def sites(settings: config.Settings) -> Iterator[TestClient]:
    with TestClient(create_sites(settings), base_url="http://localhost:8001", raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def restart_api(settings: config.Settings) -> Callable[[], None]:
    """Run one more API startup (and so startup recovery) on the same data dir."""

    def restart() -> None:
        with TestClient(create_api(settings)):
            pass

    return restart


@pytest.fixture
def make_key(settings: config.Settings) -> Callable[..., str]:
    """Create a key through the real CLI and return the plaintext key."""

    def make(name: str = "k") -> str:
        code, out, err = run_cli("create-key", "--name", name)
        assert code == 0, err
        return out.strip().splitlines()[-1]

    return make


def key_id_of(data_dir: Path, key: str) -> int:
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        return int(conn.execute("SELECT id FROM keys WHERE key_hash = ?", (db.hash_key(key),)).fetchone()["id"])


@pytest.fixture
def revoke_key(settings: config.Settings) -> Callable[[str], None]:
    """Revoke a key through the real CLI."""

    def revoke(key: str) -> None:
        code, _, err = run_cli("revoke-key", str(key_id_of(settings.data_dir, key)))
        assert code == 0, err

    return revoke

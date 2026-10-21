"""Settings read from the AGENTPAGES_* environment variables.

Defaults match .env.example. Each process loads its settings once, and the data dir
is resolved at that moment, so later symlink tricks can't move it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    api_host: str
    api_port: int
    sites_host: str
    sites_port: int
    api_base_url: str
    sites_base_url: str


def _env(name: str, default: str) -> str:
    value = os.environ.get(name, "")
    return value if value else default


def _env_int(name: str, default: int) -> int:
    raw = _env(name, str(default))
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def load_settings() -> Settings:
    return Settings(
        data_dir=Path(_env("AGENTPAGES_DATA_DIR", "./data")).expanduser().resolve(),
        api_host=_env("AGENTPAGES_API_HOST", "127.0.0.1"),
        api_port=_env_int("AGENTPAGES_API_PORT", 8000),
        sites_host=_env("AGENTPAGES_SITES_HOST", "127.0.0.1"),
        sites_port=_env_int("AGENTPAGES_SITES_PORT", 8001),
        api_base_url=_env("AGENTPAGES_API_BASE_URL", "http://localhost:8000").rstrip("/"),
        sites_base_url=_env("AGENTPAGES_SITES_BASE_URL", "http://localhost:8001").rstrip("/"),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()

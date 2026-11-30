"""Settings use the AGENTACK_* names only: the pre-rename AGENTPAGES_* names are ignored."""

from app.config import load_settings


def test_old_agentpages_names_are_ignored(monkeypatch):
    monkeypatch.setenv("AGENTPAGES_API_BASE_URL", "https://old.example.com")
    monkeypatch.setenv("AGENTPAGES_GITHUB_URL", "https://github.example/repo")
    settings = load_settings()
    assert settings.api_base_url == "http://localhost:8000"
    assert settings.github_url == ""


def test_new_name_is_read(monkeypatch):
    monkeypatch.setenv("AGENTACK_API_BASE_URL", "https://new.example.com/")
    assert load_settings().api_base_url == "https://new.example.com"

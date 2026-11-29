"""Settings were renamed from AGENTPAGES_* to AGENTACK_*; an existing .env with the old
names must keep working, and the new name wins when both are set."""

from app.config import load_settings


def test_old_agentpages_names_are_still_read(monkeypatch):
    monkeypatch.delenv("AGENTACK_API_BASE_URL", raising=False)
    monkeypatch.setenv("AGENTPAGES_API_BASE_URL", "https://old.example.com/")
    assert load_settings().api_base_url == "https://old.example.com"


def test_new_agentack_name_wins_over_the_old_one(monkeypatch):
    monkeypatch.setenv("AGENTPAGES_API_BASE_URL", "https://old.example.com")
    monkeypatch.setenv("AGENTACK_API_BASE_URL", "https://new.example.com")
    assert load_settings().api_base_url == "https://new.example.com"


def test_an_empty_new_name_falls_back_to_the_old_one(monkeypatch):
    monkeypatch.setenv("AGENTACK_GITHUB_URL", "")
    monkeypatch.setenv("AGENTPAGES_GITHUB_URL", "https://github.example/repo")
    assert load_settings().github_url == "https://github.example/repo"

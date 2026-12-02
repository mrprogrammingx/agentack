"""AGENTACK_ADMIN_TIMEZONE: admin pages show times in the operator's zone; storage stays UTC."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from helpers import create_site
from starlette.testclient import TestClient
from test_admin import IP, PASSWORD, admin_api, admin_settings, login, signed_in  # noqa: F401 (fixtures)
from test_trial_keys import (  # noqa: F401 (fixtures)
    SALT,
    START,
    FakeClock,
    clock,
    fake_turnstile,
    trial_key,
    trial_settings,
)

from app import config
from app.api import admin_views
from app.api.main import create_app as create_api

ROOT = Path(__file__).resolve().parents[1]
BERLIN = "Europe/Berlin"


@pytest.fixture
def berlin_api(admin_settings, clock, fake_turnstile):
    app = create_api(replace(admin_settings, admin_timezone=BERLIN), clock=clock, turnstile=fake_turnstile)
    with TestClient(app, base_url="http://localhost:8000", raise_server_exceptions=False) as client:
        yield client


# The setting


def test_empty_means_utc(monkeypatch, settings):
    monkeypatch.delenv("AGENTACK_ADMIN_TIMEZONE", raising=False)
    assert config.load_settings().admin_timezone == ""
    assert config.load_zone("") is UTC


def test_env_variable(monkeypatch, settings):
    monkeypatch.setenv("AGENTACK_ADMIN_TIMEZONE", f"  {BERLIN} ")
    assert config.load_settings().admin_timezone == BERLIN


@pytest.mark.parametrize("bad", ["Mars/Olympus", "Europe/Berlinn", "../etc/passwd", "UTC+2", "Europe/"])
def test_unknown_zone_stops_the_start(monkeypatch, settings, admin_settings, bad):
    monkeypatch.setenv("AGENTACK_ADMIN_TIMEZONE", bad)
    with pytest.raises(ValueError, match="AGENTACK_ADMIN_TIMEZONE must be an IANA time zone name"):
        config.load_settings()
    with pytest.raises(ValueError, match="AGENTACK_ADMIN_TIMEZONE"):
        create_api(replace(admin_settings, admin_timezone=bad))
    # Even with /admin off: a typo is caught at the start, not when the page is turned on.
    with pytest.raises(ValueError, match="AGENTACK_ADMIN_TIMEZONE"):
        create_api(replace(admin_settings, admin_password="", admin_timezone=bad))


def test_zone_data_ships_with_the_app():
    """The image's Python gets zone data from the tzdata package (the slim image may have
    none), and the build fails if a zone can't load."""
    assert '"tzdata"' in (ROOT / "pyproject.toml").read_text()
    assert 'name = "tzdata"' in (ROOT / "uv.lock").read_text()
    dockerfile = (ROOT / "Dockerfile").read_text()
    final = dockerfile[dockerfile.rindex("FROM python"):]
    check = "RUN python -c \"import zoneinfo; zoneinfo.ZoneInfo('Europe/Berlin')\""
    assert check in final and final.index("COPY --from=builder /app/.venv") < final.index(check)
    assert final.index("ENV PATH=/app/.venv/bin") < final.index(check)  # the venv's Python, with tzdata
    import tzdata  # noqa: F401  (installed from the lock, like in the image)

    assert ZoneInfo(BERLIN).key == BERLIN


# Display


def test_clock_text_utc_and_zone():
    moment = datetime(2026, 12, 2, 11, 30, tzinfo=UTC)
    assert admin_views.clock_text(moment, moment) == "2026-12-02 11:30 UTC"
    berlin_now = moment.astimezone(ZoneInfo(BERLIN))
    assert admin_views.clock_text(moment, berlin_now) == "2026-12-02 12:30 (11:30 UTC)"
    assert admin_views.zone_name(berlin_now) == BERLIN and admin_views.zone_name(moment) == ""


def test_near_midnight_the_dates_differ():
    late = datetime(2026, 12, 2, 23, 30, tzinfo=UTC)
    berlin_now = late.astimezone(ZoneInfo(BERLIN))
    assert admin_views.clock_text(late, berlin_now) == "2026-12-03 00:30 (2026-12-02 23:30 UTC)"
    east = late.astimezone(ZoneInfo("America/New_York"))
    early = datetime(2026, 12, 3, 2, 0, tzinfo=UTC)
    assert admin_views.clock_text(early, east) == "2026-12-02 21:00 (2026-12-03 02:00 UTC)"


def test_when_keeps_utc_in_the_time_element():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC).astimezone(ZoneInfo(BERLIN))
    html = admin_views.when("2026-12-02T11:30:00Z", now)
    assert html == ('<time datetime="2026-12-02T11:30:00Z">2026-12-02 12:30 (11:30 UTC)</time>'
                    ' <span class="hint">30 min ago</span>')


def test_pages_in_utc_by_default(admin_api, make_key):
    create_site(admin_api, make_key())
    signed_in(admin_api)
    for path in ("/admin", "/admin/sites", "/admin/keys", "/admin/temporary", "/admin/names", "/admin/log"):
        page = admin_api.get(path).text
        assert "Times in UTC, as of 2026-11-27 12:00 UTC" in page, path
    assert "<time datetime=\"2026-11-27T12:00:00Z\">2026-11-27 12:00 UTC</time>" in admin_api.get("/admin/sites").text


def test_pages_in_the_zone(berlin_api, make_key):
    site = create_site(berlin_api, make_key())
    signed_in(berlin_api)
    for path in ("/admin", "/admin/sites", "/admin/keys", "/admin/keys/1", f"/admin/sites/{site['id']}",
                 "/admin/temporary", "/admin/names", "/admin/log"):
        page = berlin_api.get(path).text
        assert "Times in Europe/Berlin time, UTC in brackets, as of 2026-11-27 13:00 (12:00 UTC)" in page, path
        assert "Times in UTC" not in page
    page = berlin_api.get("/admin/sites").text
    assert '<time datetime="2026-11-27T12:00:00Z">2026-11-27 13:00 (12:00 UTC)</time>' in page


def test_per_day_table_stays_in_utc_days(admin_settings, fake_turnstile):
    # 23:30 UTC on the 27th is 00:30 on the 28th in Berlin: the key still counts on the 27th.
    late = FakeClock(datetime(2026, 11, 27, 23, 30, tzinfo=UTC))
    settings = replace(admin_settings, admin_timezone=BERLIN)
    with TestClient(create_api(settings, clock=late, turnstile=fake_turnstile), base_url="http://localhost:8000") as client:
        trial_key(client)
        page = signed_in(client).get("/admin").text
    assert "Per day, last 14 days (UTC days)" in page and "Trial keys per day (UTC days)" in page
    assert re.search(r"<tr><td>2026-11-27</td><td>1</td>", page)
    assert "<tr><td>2026-11-28</td>" not in page
    assert "2026-11-28 00:30 (2026-11-27 23:30 UTC)" in page  # the "as of" line is local


def test_filters_and_storage_stay_utc(berlin_api, make_key, clock):
    site = create_site(berlin_api, make_key())
    from contextlib import closing

    from app.storage import db

    with closing(db.connect(berlin_api.app.state.service.layout.db_path)) as conn:
        assert conn.execute("SELECT created_at FROM sites WHERE id = ?", (site["id"],)).fetchone()[0] == "2026-11-27T12:00:00Z"
    # A trial key that expires at 13:00 UTC is "expired" at 13:00 UTC, whatever the display zone.
    trial_key(berlin_api)
    clock.advance(hours=1)
    signed_in(berlin_api)
    page = berlin_api.get("/admin/keys", params={"state": "expired"}).text
    assert 'href="/admin/keys/2"' in page

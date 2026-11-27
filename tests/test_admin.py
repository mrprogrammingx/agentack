"""/admin: the read-only stats page behind ADMIN_PASSWORD."""

from __future__ import annotations

from dataclasses import replace

import pytest
from helpers import auth, create_site, site_payload
from starlette.testclient import TestClient
from test_trial_keys import (  # noqa: F401 (fixtures)
    SALT,
    FakeClock,
    clock,
    fake_turnstile,
    get_trial_key,
    trial_settings,
)

from app.api import admin
from app.api.main import create_app as create_api

PASSWORD = "correct-horse-battery-staple-42"
IP = {"CF-Connecting-IP": "198.51.100.9"}


@pytest.fixture
def admin_settings(trial_settings):
    return replace(trial_settings, admin_password=PASSWORD)


@pytest.fixture
def admin_api(admin_settings, clock, fake_turnstile):
    app = create_api(admin_settings, clock=clock, turnstile=fake_turnstile)
    with TestClient(app, base_url="http://localhost:8000", raise_server_exceptions=False) as client:
        yield client


def login(client, password=PASSWORD, headers=IP):
    return client.post(
        "/admin/login",
        content=f"password={password}",
        headers={**headers, "Content-Type": "application/x-www-form-urlencoded"},
        follow_redirects=False,
    )


def signed_in(client) -> TestClient:
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    return client


# Off unless configured


def test_no_password_means_no_admin(trial_settings, clock, fake_turnstile):
    with TestClient(create_api(trial_settings, clock=clock, turnstile=fake_turnstile)) as client:
        for r in (client.get("/admin"), login(client), client.post("/admin/logout")):
            assert r.status_code == 404
            assert r.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("password", ["1234", "x" * 15])
def test_short_password_refuses_to_start(trial_settings, password):
    with pytest.raises(ValueError, match="at least 16"):
        create_api(replace(trial_settings, admin_password=password))


def test_env_variable(monkeypatch, settings):
    from app import config

    monkeypatch.setenv("ADMIN_PASSWORD", f"  {PASSWORD}  ")
    assert config.load_settings().admin_password == PASSWORD


# Signing in


def test_login_page_then_stats(admin_api):
    page = admin_api.get("/admin")
    assert page.status_code == 200
    assert 'name="password"' in page.text and "Trial keys per day" not in page.text
    r = login(admin_api)
    assert r.status_code == 303
    cookie = r.headers["set-cookie"]
    for part in ("ap_admin=", "Path=/admin", "HttpOnly", "SameSite=Strict", "Max-Age=43200"):
        assert part in cookie
    assert "Secure" not in cookie  # http://localhost in tests
    stats = admin_api.get("/admin")
    assert stats.status_code == 200 and "Trial keys per day" in stats.text and 'name="password"' not in stats.text


def test_secure_cookie_on_https(admin_settings, clock, fake_turnstile):
    app = create_api(replace(admin_settings, api_base_url="https://api.example.org"), clock=clock, turnstile=fake_turnstile)
    with TestClient(app, base_url="https://api.example.org") as client:
        assert "; Secure" in login(client).headers["set-cookie"]


def test_wrong_password(admin_api):
    r = login(admin_api, "wrong-password-wrong-password")
    assert r.status_code == 401 and "Wrong password." in r.text
    assert "set-cookie" not in r.headers
    assert 'name="password"' in admin_api.get("/admin").text


def test_rate_limit_per_ip(admin_api, clock):
    for _ in range(admin.MAX_FAILURES):
        assert login(admin_api, "nope").status_code == 401
    blocked = login(admin_api)  # even the right password
    assert blocked.status_code == 429 and "Too many wrong passwords" in blocked.text
    assert "set-cookie" not in blocked.headers
    # Another visitor is not affected.
    assert login(admin_api, headers={"CF-Connecting-IP": "203.0.113.50"}).status_code == 303
    clock.advance(minutes=15, seconds=1)
    assert login(admin_api).status_code == 303


def test_success_clears_failures(admin_api):
    for _ in range(admin.MAX_FAILURES - 1):
        login(admin_api, "nope")
    assert login(admin_api).status_code == 303
    for _ in range(admin.MAX_FAILURES - 1):
        assert login(admin_api, "nope").status_code == 401


def test_session_expires(admin_api, clock):
    signed_in(admin_api)
    clock.advance(hours=11, minutes=59)
    assert "Trial keys per day" in admin_api.get("/admin").text
    clock.advance(minutes=2)
    assert 'name="password"' in admin_api.get("/admin").text


@pytest.mark.parametrize("cookie", ["", "abc", "9999999999.deadbeef", "9999999999."])
def test_forged_cookies_are_refused(admin_api, cookie):
    admin_api.cookies.set("ap_admin", cookie)
    assert 'name="password"' in admin_api.get("/admin").text


def test_cookie_from_another_process_is_refused(admin_settings, clock, fake_turnstile, admin_api):
    cookie = login(admin_api).headers["set-cookie"].split(";")[0].split("=", 1)[1]
    with TestClient(create_api(admin_settings, clock=clock, turnstile=fake_turnstile)) as other:
        other.cookies.set("ap_admin", cookie)
        assert 'name="password"' in other.get("/admin").text


def test_logout(admin_api):
    signed_in(admin_api)
    r = admin_api.post("/admin/logout", follow_redirects=False)
    assert r.status_code == 303 and "Max-Age=0" in r.headers["set-cookie"]
    assert 'name="password"' in admin_api.get("/admin").text


def test_cross_origin_posts_are_refused(admin_api):
    r = login(admin_api, headers={**IP, "Origin": "https://evil.example"})
    assert r.status_code == 403 and "set-cookie" not in r.headers
    signed_in(admin_api)
    assert admin_api.post("/admin/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert login(admin_api, headers={**IP, "Origin": "http://localhost:8000"}).status_code == 303
    # "null" is what a no-referrer page or a sandboxed frame sends: refused too.
    assert login(admin_api, headers={**IP, "Origin": "null"}).status_code == 403


def test_referrer_policy_lets_the_form_send_its_origin(admin_api):
    assert admin_api.get("/admin").headers["referrer-policy"] == "same-origin"


def test_large_form_is_refused(admin_api):
    r = admin_api.post("/admin/login", content="password=" + "x" * 2000, headers={**IP, "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413


def test_password_with_special_characters(admin_settings, clock, fake_turnstile):
    special = "a+b/c=d&e%f g" + "z" * 10
    app = create_api(replace(admin_settings, admin_password=special), clock=clock, turnstile=fake_turnstile)
    from urllib.parse import urlencode

    with TestClient(app) as client:
        r = client.post("/admin/login", content=urlencode({"password": special}),
                        headers={"Content-Type": "application/x-www-form-urlencoded"}, follow_redirects=False)
        assert r.status_code == 303


# Headers and content


def test_headers_on_every_admin_response(admin_api):
    responses = [admin_api.get("/admin"), login(admin_api, "nope"), admin_api.head("/admin")]
    signed_in(admin_api)
    responses.append(admin_api.get("/admin"))
    for r in responses:
        assert r.headers["x-robots-tag"] == "noindex, nofollow"
        assert r.headers["cache-control"] == "no-store"
        assert "script-src 'none'" in r.headers["content-security-policy"]
        assert "form-action 'self'" in r.headers["content-security-policy"]
        assert r.headers["x-frame-options"] == "DENY"
        assert "<script" not in r.text and " style=" not in r.text


def test_numbers_on_the_page(admin_api, make_key):
    standard = make_key()
    create_site(admin_api, standard)
    trial = get_trial_key(admin_api).json()["key"]
    create_site(admin_api, trial)
    rejected = admin_api.post("/v1/sites", headers=auth(trial), json=site_payload(**{"index.html": "<script>1</script>"}))
    assert rejected.status_code == 422
    page = signed_in(admin_api).get("/admin").text
    assert '<span class="stat-value">1</span> <span class="stat-label">trial keys, last 24 h</span>' in page
    assert '<span class="stat-value">1 / 1</span> <span class="stat-label">standard keys (active / all)</span>' in page
    assert "sites: 1 standard, 0 kept, 1 trial" in page
    assert ">script</text>" in page  # the rejection reason in the chart
    assert "100%" in page or "0%" in page
    assert "disk used" in page and "AgentPages data" in page


def test_no_secrets_on_the_page(admin_api, make_key, data_dir):
    standard = make_key()
    trial = get_trial_key(admin_api).json()["key"]
    page = signed_in(admin_api).get("/admin").text
    for secret in (standard, trial, PASSWORD, SALT, "198.51.100.9", "203.0.113.7", str(data_dir)):
        assert secret not in page


def test_empty_database(admin_api):
    page = signed_in(admin_api).get("/admin").text
    assert "No trial keys yet." in page and "No rejected uploads." in page and "never" in page


def test_per_day_chart_has_14_days(admin_api):
    page = signed_in(admin_api).get("/admin").text
    assert page.count('class="chart-bar"') >= 14

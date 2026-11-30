"""Analytics (GA4 + Clarity): only on the two home pages and /dashboard (GA4 only), never
on users' sites. All ids and the privacy URL come from settings; these are fake values."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import asgi_get, auth, create_site
from test_keep import keep
from test_trial_keys import (  # noqa: F401 (fixtures)
    clock,
    fake_turnstile,
    trial_key,
    trial_settings,
)

from app.api.main import create_app as create_api
from app.api.pages import PAGE_CSP
from app.sites.main import SECURITY_HEADERS, TRIAL_CSP
from app.sites.main import create_app as create_sites
from app.ui import ANALYTICS_JS_BYTES
from app.ui.pages import SITES_404, SITES_EXPIRED

GA = "G-TEST000000"
CLARITY = "testclarity"
PRIVACY = "https://example.test/privacy/"
OTHER_PRODUCT_IDS = ("G-T0G4NJLZD9", "xxak9he4pz")
ANALYTICS_MARKERS = ("googletagmanager", "clarity", "analytics.js", "gtag")
GA_HOSTS = ("https://www.googletagmanager.com", "https://*.google-analytics.com")
CLARITY_HOSTS = ("https://*.clarity.ms", "https://c.bing.com")
UI = Path(__file__).resolve().parent.parent / "app" / "ui"
PAGE = "<!doctype html><title>t</title><h1>hello</h1>"

# Every event name and the only parameter values allowed.
EVENTS = {
    "trial_key_click",
    "trial_key_created",
    "trial_key_error",
    "read_api_click",
    "open_dashboard_click",
    "dashboard_sign_in",
}
REASONS = {"rate_limited", "bot_check_failed", "invalid", "other"}


@pytest.fixture
def on(trial_settings):  # noqa: F811
    return replace(trial_settings, ga_id=GA, clarity_id=CLARITY, privacy_url=PRIVACY)


@pytest.fixture
def api_on(on, clock, fake_turnstile):  # noqa: F811
    with TestClient(
        create_api(on, clock=clock, turnstile=fake_turnstile), base_url="http://localhost:8000"
    ) as client:
        yield client


@pytest.fixture
def sites_on(on, clock):  # noqa: F811
    return create_sites(on, clock=clock)


@pytest.fixture
def sites_off(trial_settings, clock):  # noqa: F811
    return create_sites(trial_settings, clock=clock)


def directives(csp: str) -> dict[str, str]:
    return {part.split(" ", 1)[0]: part.split(" ", 1)[1] if " " in part else "" for part in csp.split("; ")}


def mask_ids(page: str) -> set[str]:
    return set(re.findall(r'<[a-z]+ [^>]*\bid="([^"]+)" data-clarity-mask="True"', page))


# 1, 7: the loader and the Privacy link


def test_both_home_pages_load_analytics_and_link_privacy(api_on, sites_on):
    for page in (api_on.get("/").text, asgi_get(sites_on, "/").body.decode()):
        assert f'<script src="/static/analytics.js" data-ga-id="{GA}" data-clarity-id="{CLARITY}" defer></script>' in page
        # AGENTACK_PRIVACY_URL still wins as the footer's Privacy link (one footer, no second one).
        assert f'<a href="{PRIVACY}">Privacy</a>' in page and page.count("<footer") == 1
        assert page.index("/static/analytics.js") > page.index("</main>")  # end of <body>
        body = re.search(r"<body[^>]*>", page).group(0)
        assert "ga-only" not in body  # Clarity allowed


def test_analytics_js_is_served_on_both_hosts(api_on, sites_on):
    r = api_on.get("/static/analytics.js")
    assert r.status_code == 200 and r.content == ANALYTICS_JS_BYTES
    assert r.headers["content-type"].startswith("text/javascript")
    s = asgi_get(sites_on, "/static/analytics.js")
    assert s.status == 200 and s.body == ANALYTICS_JS_BYTES


def test_nothing_when_unset(api, sites):
    for page in (api.get("/").text, api.get("/dashboard").text, sites.get("/").text):
        # data-clarity-mask attributes stay (harmless); nothing loads anything.
        assert not any(m in page for m in ("googletagmanager", "clarity.ms", "data-clarity-id", "analytics.js", "gtag"))
        assert "data-analytics" not in page
        # Without AGENTACK_PRIVACY_URL the footer's Privacy link is AgenTack's own page.
        assert page.count("<footer") == 1 and re.search(r'<a href="(?:http://localhost:8000)?/privacy">Privacy</a>', page)
    assert api.get("/static/analytics.js").status_code == 404
    assert sites.get("/static/analytics.js").status_code == 404
    # Policies stay exactly as they were.
    assert api.get("/").headers["content-security-policy"] == PAGE_CSP
    assert api.get("/dashboard").headers["content-security-policy"] == PAGE_CSP
    assert sites.get("/").headers["content-security-policy"] == SECURITY_HEADERS["Content-Security-Policy"]


def test_analytics_js_has_no_ids_and_never_the_other_products():
    text = ANALYTICS_JS_BYTES.decode()
    assert not re.search(r"G-[A-Z0-9]{6,}", text)
    for page_source in [text, *(p.read_text() for p in UI.iterdir() if p.suffix in (".js", ".py", ".css"))]:
        for other in OTHER_PRODUCT_IDS:
            assert other not in page_source
    assert 'getAttribute("data-ga-id")' in text and 'getAttribute("data-clarity-id")' in text
    assert 'dataset.analytics === "ga-only"' in text
    assert "localhost" in text and "testserver" in text
    assert "preventDefault(" not in text and not re.search(r"\bawait\b", text)


def test_configured_ids_appear_and_other_products_never_do(api_on, sites_on):
    for page in (api_on.get("/").text, api_on.get("/dashboard").text, asgi_get(sites_on, "/").body.decode()):
        assert GA in page
        for other in OTHER_PRODUCT_IDS:
            assert other not in page


def test_settings_reject_malformed_ids(monkeypatch, settings):
    from app import config

    for name, bad in (
        ("AGENTACK_GA_ID", 'G-1"><script>'),
        ("AGENTACK_CLARITY_ID", "ABC DEF"),
        ("AGENTACK_PRIVACY_URL", "javascript:alert(1)"),
    ):
        monkeypatch.setenv(name, bad)
        with pytest.raises(ValueError, match=name):
            config.load_settings()
        monkeypatch.delenv(name)


# 2: masks on the home page


def test_home_page_masks_every_key_and_email_element(sites_on):
    page = asgi_get(sites_on, "/").body.decode()
    assert {
        "trial-key",
        "trial-copy-key",
        "trial-curl",
        "trial-copy-curl",
        "trial-dashboard",
        "keep-open",
    } <= mask_ids(page)
    assert '<pre data-clarity-mask="True" aria-labelledby="trial-curl-title">' in page


# 3: the dashboard: GA4 only, everything with a key masked


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/dashboard", '<body class="ag-home ag-app" data-analytics="ga-only">'),
        ("/agents/dashboard", '<body data-analytics="ga-only">'),
    ],
)
def test_dashboard_is_ga_only_and_masks_keys(api_on, path, body):
    r = api_on.get(path)
    page = r.text
    assert body in page
    assert f'<script src="/static/analytics.js" data-ga-id="{GA}" defer></script>' in page
    assert "data-clarity-id" not in page and CLARITY not in page
    assert {"signin-form", "api-key", "status", "error", "sites", "site-list", "publish-result", "keep-row"} <= mask_ids(page)
    csp = directives(r.headers["content-security-policy"])
    for host in GA_HOSTS:
        assert host in csp["script-src"] + csp["connect-src"]
    assert "clarity.ms" not in r.headers["content-security-policy"]
    assert "c.bing.com" not in r.headers["content-security-policy"]


# 4: never on users' sites


def _assert_clean(response, csp: str) -> None:
    body = response.body.decode("utf-8", "replace").lower()
    assert not any(marker in body for marker in ANALYTICS_MARKERS), body[:200]
    assert dict(response.headers)["content-security-policy"] == csp


def test_users_sites_never_get_analytics(api_on, sites_on, sites_off, make_key, data_dir, clock):  # noqa: F811
    standard = create_site(
        api_on, make_key(), **{"index.html": PAGE, "a.css": "p{}", "a.js": "1", "a.json": "{}", "a.txt": "t"}
    )
    trial = trial_key(api_on)
    trial_site = create_site(api_on, trial, **{"index.html": PAGE})
    sandbox = SECURITY_HEADERS["Content-Security-Policy"]
    assert sandbox == "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox"

    for app in (sites_on, sites_off):
        for rel in ("", "index.html", "a.css", "a.js", "a.json", "a.txt"):
            _assert_clean(asgi_get(app, f"/s/{standard['slug']}/{rel}"), sandbox)
        missing = asgi_get(app, f"/s/{standard['slug']}/nope.html")
        assert missing.status == 404 and missing.body == SITES_404
        _assert_clean(missing, sandbox)
        _assert_clean(asgi_get(app, "/s/zzzzzzzzzzzzzzzz/"), sandbox)
        _assert_clean(asgi_get(app, "/s/"), sandbox)
        _assert_clean(asgi_get(app, f"/s/{standard['slug']}/", method="POST"), sandbox)  # 405
        _assert_clean(asgi_get(app, "/nowhere"), sandbox)
        _assert_clean(asgi_get(app, f"/s/{trial_site['slug']}/"), TRIAL_CSP)

    # A kept site.
    kept = keep(api_on, trial)
    assert kept.status_code == 201
    for app in (sites_on, sites_off):
        _assert_clean(asgi_get(app, f"/s/{trial_site['slug']}/"), TRIAL_CSP)

    # The expired page.
    other = create_site(api_on, trial_key(api_on, ip="198.51.100.9"), **{"index.html": PAGE})
    clock.advance(minutes=24 * 60)
    for app in (sites_on, sites_off):
        expired = asgi_get(app, f"/s/{other['slug']}/")
        assert expired.body == SITES_EXPIRED
        _assert_clean(expired, sandbox)


def test_static_error_pages_have_no_analytics():
    from app.ui import pages

    for page in (pages.SITES_404, pages.SITES_405, pages.SITES_500, pages.SITES_EXPIRED):
        assert not any(marker in page.decode().lower() for marker in ANALYTICS_MARKERS)


# 5: CSP on the analytics pages


def test_home_page_csp_adds_analytics_hosts_and_keeps_turnstile(sites_on, sites_off):
    on = asgi_get(sites_on, "/").headers["content-security-policy"]
    off = asgi_get(sites_off, "/").headers["content-security-policy"]
    d = directives(on)
    assert "https://challenges.cloudflare.com" in d["script-src"] and d["frame-src"] == "https://challenges.cloudflare.com"
    assert d["script-src"] == "'self' https://challenges.cloudflare.com https://www.googletagmanager.com https://*.clarity.ms https://c.bing.com"
    for host in (*GA_HOSTS, "https://*.google.com", *CLARITY_HOSTS):
        assert host in d["connect-src"]
    for host in (*GA_HOSTS, *CLARITY_HOSTS):
        assert host in d["img-src"]
    assert "unsafe-inline" not in on and "unsafe-eval" not in on and "nonce-" not in on
    # Everything that was there before is still there.
    for name, value in directives(off).items():
        assert d[name].startswith(value)


def test_home_page_without_trial_still_leaves_the_sandbox_for_analytics(settings, clock):  # noqa: F811
    app = create_sites(replace(settings, ga_id=GA, clarity_id=CLARITY), clock=clock)
    csp = asgi_get(app, "/").headers["content-security-policy"]
    assert "sandbox" not in csp and "challenges.cloudflare.com" not in csp
    assert "https://www.googletagmanager.com" in directives(csp)["script-src"]


def test_api_page_csp_adds_analytics_hosts(api_on):
    csp = api_on.get("/").headers["content-security-policy"]
    d = directives(csp)
    assert d["script-src"] == "'self' https://www.googletagmanager.com https://*.clarity.ms https://c.bing.com"
    for host in (*GA_HOSTS, "https://*.google.com", *CLARITY_HOSTS):
        assert host in d["connect-src"]
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    # Other API responses keep the old policy.
    assert api_on.get("/ui.css").headers["content-security-policy"] == PAGE_CSP
    assert api_on.get("/dashboard.js").headers["content-security-policy"] == PAGE_CSP


# 6: events only ever carry fixed names and enum values


def _calls(source: str) -> list[str]:
    return re.findall(r"\b(?:track|send|apTrack)\(([^()]*(?:\([^()]*\))?[^()]*)\)", source)


def test_every_event_is_a_fixed_name_with_an_enum_reason():
    home = (UI / "home.js").read_text()
    names = re.findall(r'\btrack\("([a-z_]+)"(?:,\s*(.*?))?\);', home)
    assert {n for n, _ in names} == {
        "trial_key_click",
        "trial_key_created",
        "trial_key_error",
    }
    for name, arg in names:
        assert name in EVENTS
        if arg:
            literal = re.fullmatch(r'"([a-z_]+)"', arg.strip())
            assert literal and literal.group(1) in REASONS or arg.strip() in (
                "outcome.reason",
                "errorReason(response.status, body, true)",
            ), arg
    # errorReason and requestKey's reason only ever produce enum strings.
    produced = set(re.findall(r'return "([a-z_]+)";', home.split("function errorReason", 1)[1].split("\n  }\n", 1)[0]))
    assert produced <= REASONS
    assert set(re.findall(r'reason: "([a-z_]+)"', home)) <= REASONS

    # Every call site of the low-level senders: only the generic helper and fixed names.
    assert re.findall(r"\bsend\(([^)]*)\)", home) == ["name, reason ? { reason: reason } : {}"]
    dashboard = (UI / "dashboard.js").read_text()
    assert re.findall(r"\btrack\(([^)]*)\)", dashboard) == ['"dashboard_sign_in"']

    analytics = ANALYTICS_JS_BYTES.decode()
    link_events = set(re.findall(r"(\w+): 1", analytics))
    assert link_events == {"read_api_click", "open_dashboard_click"}
    assert "window.apTrack(name)" in analytics


def test_no_secret_variable_reaches_an_event():
    for source in ((UI / "home.js").read_text(), (UI / "dashboard.js").read_text()):
        for args in re.findall(r"\b(?:track|send)\(([^)]*)\)", source):
            lowered = re.sub(r'"[a-z_]+"', '""', args).lower()
            for word in ("key", "email", "slug", "url", "href", "prefix", "message", "body.error", "trial", "id"):
                assert word not in lowered.replace("reason", ""), args


def test_rendered_pages_never_put_a_key_or_email_in_a_tracking_call(api_on, sites_on, make_key):
    key = make_key()
    email = "person@example.org"
    pages = [api_on.get("/").text, api_on.get("/dashboard").text, asgi_get(sites_on, "/").body.decode()]
    for page in pages:
        tracked = re.findall(r'data-track="([^"]*)"', page)
        assert set(tracked) <= {"read_api_click", "open_dashboard_click"}
        assert "apTrack(" not in page and "<script>" not in page  # no inline script at all
        assert key not in page and email not in page
    assert re.findall(r'data-track="([^"]*)"', pages[0]) and re.findall(r'data-track="([^"]*)"', pages[2])
    # The kept-key output and the API key never sit inside a data-track element.
    home = pages[2]
    for match in re.finditer(r"<a [^>]*data-track=[^>]*>", home):
        assert "trial-key" not in match.group(0) and "key=" not in match.group(0)
    # The data the API hands back with a key never reaches analytics: no analytics code reads it.
    r = api_on.get("/v1/sites", headers=auth(key))
    assert r.status_code == 200

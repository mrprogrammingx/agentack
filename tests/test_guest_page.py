"""The sites server's light /guest page: the hop behind the people's "Try as a guest". It
runs the bot check and makes the free key with /guest.js, then goes back to /dashboard."""

from __future__ import annotations

import base64
import hashlib
import re

from helpers import asgi_get
from test_trial_keys import SALT, clock, trial_settings, trial_sites  # noqa: F401 (fixtures)

from app.ui import GUEST_JS_BYTES


def test_the_guest_page_is_light_and_waits_with_the_moving_logo(trial_sites):
    r = asgi_get(trial_sites.app, "/guest")
    assert r.status == 200 and r.headers["content-type"] == "text/html; charset=utf-8"
    text = r.body.decode()
    assert '<main id="guest" class="is-waiting" data-api="http://localhost:8000" data-sitekey="site-key-for-tests">' in text
    assert '<svg class="mark" viewBox="0 0 1240 360" role="img" aria-label="AgenTack">' in text
    assert ">Setting up your guest account…</p>" in text
    assert '<button type="button" id="guest-retry" hidden>Try again</button>' in text
    assert '<script src="/guest.js" defer></script>' in text
    # The motion is CSS only, and still for people who ask for less motion.
    assert "@keyframes" in text and "prefers-reduced-motion: reduce" in text
    assert '<meta name="robots" content="noindex">' in text


def test_the_guest_page_csp_allows_its_script_turnstile_and_the_api_only(trial_sites):
    r = asgi_get(trial_sites.app, "/guest")
    csp = r.headers["content-security-policy"]
    assert "sandbox" not in csp
    directives = dict(part.strip().split(" ", 1) for part in csp.split(";"))
    assert directives["default-src"] == "'none'"
    assert directives["script-src"] == "'self' https://challenges.cloudflare.com"
    assert directives["frame-src"] == "https://challenges.cloudflare.com"
    assert directives["connect-src"] == "http://localhost:8000"
    assert directives["frame-ancestors"] == "'none'"
    [style] = re.findall(rb"<style>(.*?)</style>", r.body, flags=re.S)
    assert directives["style-src"] == "'sha256-" + base64.b64encode(hashlib.sha256(style).digest()).decode() + "'"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"


def test_the_guest_script_is_served(trial_sites):
    r = asgi_get(trial_sites.app, "/guest.js")
    assert r.status == 200 and r.headers["content-type"] == "text/javascript; charset=utf-8"
    assert r.body == GUEST_JS_BYTES


def test_without_free_keys_there_is_no_guest_page(sites):
    for path in ("/guest", "/guest.js"):
        assert asgi_get(sites.app, path).status == 404, path


def test_the_guest_script_hands_the_key_to_the_people_dashboard_and_never_stores_it():
    source = GUEST_JS_BYTES.decode()
    for banned in ("localStorage", "sessionStorage", "document.cookie", "innerHTML", "eval(", "?key="):
        assert banned not in source, banned
    assert 'location.replace(api + "/dashboard" + next + "#key=" + encodeURIComponent(outcome.key))' in source
    # From /build's card only the fixed "?next=build" goes along, never anything from the address.
    assert 'get("next") === "build" ? "?next=build" : ""' in source
    assert 'credentials: "omit"' in source and 'referrerPolicy: "no-referrer"' in source

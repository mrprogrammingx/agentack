"""/pricing, /security and /.well-known/security.txt on the product host: every number from
the settings and the API's limits, no prices or plan names, the email step only with a
contact address, and an RFC 9116 security.txt only with an abuse address, its Expires
computed at startup."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from helpers import parse_page
from test_trial_keys import clock, fake_turnstile, trial_settings  # noqa: F401 (fixtures)

from app.api.main import create_app as create_api
from app.api.service import MAX_FILES, MAX_SITES_PER_KEY
from app.names import RELEASE_DAYS
from app.sites.main import SECURITY_HEADERS
from app.trial_rules import NOT_ALLOWED
from app.ui.pages import APEX_KEEP_PATH
from app.ui.seo import SECURITY_TXT_DAYS

API = "http://localhost:8000"


def client(s, clock, fake_turnstile):
    return TestClient(create_api(s, clock=clock, turnstile=fake_turnstile), base_url=API)


def text(html: str) -> str:
    html = re.sub(r"<script.*?</script>", " ", html, flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def ld(page: str) -> list[dict]:
    return [json.loads(b) for a, b in parse_page(page).scripts if a.get("type") == "application/ld+json"]


@pytest.fixture
def operator(trial_settings):
    return replace(trial_settings, contact_email="hello@example.org", abuse_email="abuse@example.org")


# Pricing


def test_pricing_quotes_the_settings_and_the_limits(operator, clock, fake_turnstile):
    s = replace(operator, trial_key_ttl_minutes=90, trial_max_sites=7, trial_max_files=11, trial_keys_per_ip_per_day=2)
    with client(s, clock, fake_turnstile) as c:
        r = c.get("/pricing")
    assert r.status_code == 200
    page = r.text
    t = text(page)
    assert "stay online for 90 minutes" in t and "Up to 7 sites, 11 files" in t and "Up to 2 guest keys a day" in t
    assert f"Up to {MAX_SITES_PER_KEY} sites of up to {MAX_FILES} files" in t
    assert all(word in t for word in NOT_ALLOWED)
    # No prices or plan names: nothing priced in any currency.
    assert not re.search(r"[$€£]\s?\d|\d\s?(USD|EUR|GBP)|per month|/mo\b", t)
    assert not re.search(r"\b(Pro|Premium|Starter|Business|Enterprise) plan\b", t)
    # The email step, with the contact address.
    assert 'href="mailto:hello@example.org"' in page and "upgrades the account by hand" in t
    blocks = ld(page)
    assert [b["@type"] for b in blocks] == ["WebPage", "FAQPage"]
    shown = re.findall(r"<h3>(.*?)</h3>\n<p>(.*?)</p>", page.split('id="questions"', 1)[1])
    assert len(shown) == len(blocks[1]["mainEntity"]) >= 5
    assert "Review" not in json.dumps(blocks) and "Rating" not in json.dumps(blocks)


def test_pricing_without_a_contact_address_has_no_email_step(trial_settings, clock, fake_turnstile):
    with client(replace(trial_settings, contact_email="", abuse_email=""), clock, fake_turnstile) as c:
        page = c.get("/pricing").text
    assert "mailto:" not in page and "Email " not in text(page)
    assert "set up by AgenTack's operator by hand" in text(page).replace("&#x27;", "'")


def test_pricing_without_guest_keys_promises_nothing_free(settings, clock, fake_turnstile):
    with client(settings, clock, fake_turnstile) as c:
        page = c.get("/pricing").text
    t = text(page)
    assert "Free" not in re.search(r"<title>(.*?)</title>", page).group(1)
    assert "guest" not in t.lower() and ">Free<" not in page and "With a full account" in t


def test_pricing_links_the_keep_page_only_where_it_exists(operator, clock, fake_turnstile):
    split = replace(operator, api_base_url="https://app.example.org", sites_base_url="https://agents.example.com",
                    sites_domain="example.com")
    with TestClient(create_api(split, clock=clock, turnstile=fake_turnstile), base_url="https://app.example.org") as c:
        assert f'href="https://example.com{APEX_KEEP_PATH}"' in c.get("/pricing").text
    with client(operator, clock, fake_turnstile) as c:  # localhost: no bare domain, no keep page
        assert APEX_KEEP_PATH not in c.get("/pricing").text


# Security


def test_security_states_what_the_code_enforces(operator, clock, fake_turnstile):
    assert SECURITY_HEADERS["Content-Security-Policy"].startswith("sandbox ")
    with client(operator, clock, fake_turnstile) as c:
        r = c.get("/security")
    assert r.status_code == 200
    page = r.text
    t = text(page)
    assert "<code>sandbox</code> Content Security Policy" in page and "SHA-256" in t and "__Host-" in t
    assert f"held for {RELEASE_DAYS} days" in t and all(word in t for word in NOT_ALLOWED)
    assert 'href="mailto:abuse@example.org"' in page and 'href="/.well-known/security.txt"' in page
    assert [b["@type"] for b in ld(page)] == ["WebPage", "FAQPage"]


def test_security_without_an_abuse_address_points_to_about(settings, clock, fake_turnstile):
    with client(replace(settings, abuse_email="", contact_email=""), clock, fake_turnstile) as c:
        page = c.get("/security").text
    assert "mailto:" not in page and "security.txt" not in page and 'href="/about"' in page


@pytest.mark.parametrize("path", ["/pricing", "/security"])
def test_the_new_pages_are_in_the_footer_sitemap_and_llms_txt(operator, clock, fake_turnstile, path):
    with client(operator, clock, fake_turnstile) as c:
        assert f"<loc>{API}{path}</loc>" in c.get("/sitemap.xml").text
        assert f"({API}{path})" in c.get("/llms.txt").text
        footer = re.search(r'<footer class="site-footer">.*?</footer>', c.get("/").text, re.S).group(0)
        assert f'<a href="{path}">' in footer
        assert f'<link rel="canonical" href="{API}{path}">' in c.get(path).text


# security.txt


def test_security_txt_follows_rfc_9116(operator, clock, fake_turnstile):
    with client(operator, clock, fake_turnstile) as c:
        r = c.get("/.well-known/security.txt")
        head = c.head("/.well-known/security.txt")
    assert r.status_code == 200 and r.headers["content-type"] == "text/plain; charset=utf-8"
    assert head.status_code == 200 and head.content == b""
    fields = dict(line.split(": ", 1) for line in r.text.strip().splitlines())
    assert fields["Contact"] == "mailto:abuse@example.org"
    assert fields["Canonical"] == f"{API}/.well-known/security.txt"
    assert fields["Policy"] == f"{API}/security" and fields["Preferred-Languages"] == "en"
    # Expires: computed from the clock at startup, in the future and under a year ahead.
    expires = datetime.strptime(fields["Expires"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    now = clock()
    assert expires == (now + timedelta(days=SECURITY_TXT_DAYS)).replace(microsecond=0)
    assert now < expires < now + timedelta(days=365)
    assert r.text.endswith("\n") and "\r" not in r.text


def test_security_txt_moves_with_the_clock(operator, fake_turnstile):
    later = datetime(2031, 5, 6, 7, 8, 9, tzinfo=UTC)
    with client(operator, lambda: later, fake_turnstile) as c:
        assert f"Expires: {(later + timedelta(days=SECURITY_TXT_DAYS)):%Y-%m-%dT%H:%M:%SZ}\n" in c.get(
            "/.well-known/security.txt"
        ).text


def test_no_security_txt_without_an_abuse_address(trial_settings, clock, fake_turnstile):
    # contact_email alone isn't enough: the file's contact is the abuse address.
    with client(replace(trial_settings, abuse_email="", contact_email="hello@example.org"), clock, fake_turnstile) as c:
        assert c.get("/.well-known/security.txt").status_code == 404

"""/pricing, /security and /.well-known/security.txt on the product host: every number from
the settings and the API's limits, no prices or plan names, the email step only with a
contact address, and an RFC 9116 security.txt only with an abuse address, its Expires
computed at startup."""

from __future__ import annotations

import html
import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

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


def _cards(page: str) -> dict[str, str]:
    """Each plan card's HTML, by plan key."""
    return dict(re.findall(r'<li class="pr-card pr-(\w+)"[^>]*>(.*?)\n</li>\n', page, re.S))


def _prices(card: str, which: str) -> list[str]:
    """The card's price as read: amount and "per ..." words, for .pr-m (monthly) or .pr-a."""
    return [f"{a} {b}" for a, b in re.findall(
        rf'<p class="pr-price(?: {which})?"><span class="pr-amount">(.*?)</span> <span class="pr-per">(.*?)</span>', card)]


def test_pricing_shows_three_plans_with_monthly_and_annual_prices(operator, clock, fake_turnstile):
    s = replace(operator, trial_max_sites=3, trial_max_files=20)
    with client(s, clock, fake_turnstile) as c:
        r = c.get("/pricing")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=300"
    page = r.text
    cards = _cards(page)
    assert list(cards) == ["free", "pro", "scale"]
    assert _prices(cards["free"], "x") == ["$0 forever"]
    assert _prices(cards["pro"], "pr-m") == ["$9 / mo"]
    assert _prices(cards["pro"], "pr-a") == ["$7 / mo, billed yearly"]
    assert _prices(cards["scale"], "pr-m") == ["$19 / mo"]
    assert _prices(cards["scale"], "pr-a") == ["$15 / mo, billed yearly"]
    # Both switch states are in the page; Monthly is the one checked without any script.
    assert '<input type="radio" name="billing" id="billing-monthly" value="monthly" checked>' in page
    assert '<input type="radio" name="billing" id="billing-annual" value="annual">' in page
    assert '<span class="pr-save">Save 20%</span>' in page and 'class="pr-tag">Most popular<' in cards["pro"]
    assert "2 months free" not in page and "two months free" not in page.lower()
    # The cards' copy, word for word. Free's and Pro's numbers are the limits the server
    # enforces (kept keys get the trial limits, standard keys the API's).
    def lines(card: str) -> list[str]:
        return [html.unescape(text(x)) for x in re.findall(r'<p class="pr-(?:for|inc)">(.*?)</p>|<li>(.*?)</li>', card) for x in x if x]

    assert lines(cards["free"]) == [
        "Trying the platform & permanent static sites", "What's included:", "Sign up with email",
        "Up to 3 sites (2 MB each, 20 files/site)", "Static HTML & CSS", "Permanent hosting & no demo bar",
        "Rename & replace sites keeping URL"]
    assert lines(cards["pro"]) == [
        "Interactive sites, forms & full API access", "Everything in Free, plus:",
        f"Up to {MAX_SITES_PER_KEY} sites (5 MiB each, {MAX_FILES} files/site)", "JavaScript, forms, SVGs & iframes",
        "Full API file type support"]
    assert lines(cards["scale"]) == [
        "Multi-site projects & heavy workflows", "Everything in Pro, plus:",
        "Up to 30 sites (25 MiB each, 250 files/site)", "Custom domains & higher rate limits", "Priority support"]
    # No checkout: nothing to buy or pay on the page.
    t = text(page)
    assert not re.search(r"\b(Buy now|Buy|Pay now|card number)\b", t, re.I)
    assert "<form" not in page.split("<main", 1)[1].split("</main>", 1)[0]


def test_pricing_buttons_link_to_the_sign_in_with_the_plan(operator, clock, fake_turnstile):
    with client(operator, clock, fake_turnstile) as c:
        cards = _cards(c.get("/pricing").text)
    links = {k: re.findall(r'<a class="pr-btn( pr-[ma])?" href="(.*?)">(.*?)</a>', v) for k, v in cards.items()}
    assert links["free"] == [("", "/login", "Start free")]
    assert links["pro"] == [(" pr-m", "/login?plan=pro", "Choose Pro"),
                            (" pr-a", "/login?plan=pro&amp;billing=annual", "Choose Pro")]
    assert links["scale"] == [(" pr-m", "/login?plan=scale", "Choose Scale"),
                              (" pr-a", "/login?plan=scale&amp;billing=annual", "Choose Scale")]


def test_pricing_switch_is_css_only_and_monthly_without_it():
    """The annual prices and links are hidden unless :has() sees Annual checked; the monthly
    ones are hidden only then. So with no script (and no :has()), monthly is what shows."""
    css = (Path(__file__).parent.parent / "app" / "ui" / "ui.css").read_text()
    assert re.search(r"\n\.pr-card \.pr-a \{\n  display: none;\n\}", css)
    assert ".pr-plans:has(#billing-annual:checked) .pr-a {" in css
    assert ".pr-plans:has(#billing-annual:checked) .pr-m {\n  display: none;" in css
    assert not re.search(r"\n\.pr-m \{\n  display: none", css)


def test_pricing_description_names_the_guest_trial_and_custom_plans(operator, clock, fake_turnstile):
    s = replace(operator, trial_key_ttl_minutes=90)
    with client(s, clock, fake_turnstile) as c:
        page = c.get("/pricing").text
    notes = text(page.split('class="pr-notes"', 1)[1].split("</div>", 1)[0])
    assert "Publish as a guest with no sign-up: guest sites stay online for 90 minutes." in notes
    assert "Keep them by adding your email" in notes
    assert "Need more than Scale? Contact us at hello@example.org" in notes
    assert 'href="mailto:hello@example.org"' in page
    assert "guest" not in "".join(_cards(page)).lower() and "custom" not in "".join(_cards(page)).lower()


def test_pricing_json_ld_offers_match_the_cards_and_the_faq(operator, clock, fake_turnstile):
    with client(operator, clock, fake_turnstile) as c:
        page = c.get("/pricing").text
    blocks = ld(page)
    assert [b["@type"] for b in blocks] == ["WebPage", "FAQPage", "Product", "BreadcrumbList"]
    offers = blocks[2]["offers"]
    assert [(o["name"], o["price"], o["priceCurrency"]) for o in offers] == [
        ("Free", "0", "USD"), ("Pro", "9", "USD"), ("Scale", "19", "USD")]
    yearly = {o["name"]: [p["price"] for p in o["priceSpecification"] if p["billingDuration"] == "P1Y"] for o in offers}
    assert yearly == {"Free": [], "Pro": ["84"], "Scale": ["180"]}
    shown = re.findall(r"<h3>(.*?)</h3>\n<p>(.*?)</p>", page.split('id="questions"', 1)[1])
    assert len(shown) == len(blocks[1]["mainEntity"]) >= 6
    answers = " ".join(q["acceptedAnswer"]["text"] for q in blocks[1]["mainEntity"])
    assert "$9 a month, or $84 a year ($7 a month)" in answers
    assert "$19 a month, or $180 a year ($15 a month)" in answers and "Paying yearly saves you 20%." in answers
    assert "7.50" not in page and "15.83" not in page and "$90" not in page and "$190" not in page
    assert "no online checkout yet" in answers and "takes no payment details" in answers
    assert "Review" not in json.dumps(blocks) and "Rating" not in json.dumps(blocks)


def test_pricing_has_no_inline_script_or_style_and_nothing_off_site(operator, clock, fake_turnstile):
    with client(operator, clock, fake_turnstile) as c:
        page = c.get("/pricing").text
    scripts = [tag for tag in re.findall(r"<script\b[^>]*>", page) if "ld+json" not in tag]
    assert len(scripts) == 1 and 'src="/header.js' in scripts[0]
    assert [tag for tag in re.findall(r"<script\b[^>]*>", page) if "ld+json" not in tag and "/header.js" not in tag] == []
    assert "<style" not in page and not re.search(r"\sstyle=", page) and not re.search(r"\son\w+=", page)
    for url in re.findall(r'(?:href|src)="(https?:[^"]*)"', page):
        # Absolute links only to this server (canonical, og:url) or schema.org's vocabulary.
        assert url.startswith(operator.api_base_url) or url.startswith("https://schema.org"), url


def test_pricing_without_a_contact_address_leaves_the_address_out(trial_settings, clock, fake_turnstile):
    with client(replace(trial_settings, contact_email="", abuse_email=""), clock, fake_turnstile) as c:
        page = c.get("/pricing").text
    assert "mailto:" not in page
    assert "Need more than Scale? Contact us." in text(page)


def test_pricing_without_guest_keys_still_shows_the_plans(settings, clock, fake_turnstile):
    with client(settings, clock, fake_turnstile) as c:
        page = c.get("/pricing").text
    assert list(_cards(page)) == ["free", "pro", "scale"]
    assert "guest" not in text(page).lower()


def test_pricing_links_the_keep_page_only_where_it_exists(operator, clock, fake_turnstile):
    split = replace(operator, api_base_url="https://app.example.org", sites_base_url="https://agents.example.com",
                    sites_domain="example.com")
    with TestClient(create_api(split, clock=clock, turnstile=fake_turnstile), base_url="https://app.example.org") as c:
        assert f'href="https://example.com{APEX_KEEP_PATH}">Keep them by adding your email</a>' in c.get("/pricing").text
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
    assert [b["@type"] for b in ld(page)] == ["WebPage", "FAQPage", "BreadcrumbList"]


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

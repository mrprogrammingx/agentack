"""About, Privacy Policy and Terms of Service, the one footer, and the "I agree" step.

The operator values here are placeholders ("Example Operator", "Exampleland"); everything
identifying comes from settings on the server."""

from __future__ import annotations

import re
from contextlib import closing
from dataclasses import replace

import pytest
from helpers import BROWSER_BASE_URL, SITE_MODES, asgi_get, create_site, error_code, parse_page
from starlette.testclient import TestClient
from test_email_login import FakeMailer
from test_keep import ask_keep, confirm, existing_account
from test_trial_keys import SALT, clock, db_rows, fake_turnstile, trial_key, trial_settings  # noqa: F401 (fixtures)

from app.api.main import create_app as create_api
from app.api.pages import PAGE_HEADERS, PUBLIC_PAGE_CACHE
from app.legal import LEGAL_VERSION, Legal, accepted
from app.sites.main import create_app as create_sites
from app.storage import db
from app.ui import HEADER_JS_URL
from app.ui.pages import APEX_GUIDES, FOOTER_GUIDES, GUIDE_PATHS, site_footer

API = "http://localhost:8000"
SITES = "http://localhost:8001"
SAME = {"Origin": API}
ME = "me@example.org"
OPERATOR = {
    "operator_name": "Example Operator",
    "operator_country": "Exampleland",
    "operator_address": "1 Example Street, Example City",
    "contact_email": "hello@example.org",
    "abuse_email": "abuse@example.org",
}
LEGAL_PATHS = ("/about", "/privacy", "/terms")
FOOTER = re.compile(r'<footer class="site-footer">.*?</footer>', re.S)


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


def full(trial_settings, **extra):
    """Free keys, email sign-in, analytics (GA4 + Clarity) and the MCP URL on."""
    return replace(
        trial_settings, ga_id="G-TEST000000", clarity_id="testclarity", mcp_url="https://mcp.example.com/mcp", **extra
    )


@pytest.fixture(params=[True, False], ids=["operator", "no-operator"])
def legal_api(request, trial_settings, clock, fake_turnstile, mailer):
    s = full(trial_settings, **(OPERATOR if request.param else {}))
    app = create_api(s, clock=clock, turnstile=fake_turnstile, mailer=mailer)
    with TestClient(app, base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as client:
        client.operator = request.param
        yield client


@pytest.fixture
def operator_api(trial_settings, clock, fake_turnstile, mailer):
    app = create_api(full(trial_settings, **OPERATOR), clock=clock, turnstile=fake_turnstile, mailer=mailer)
    with TestClient(app, base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as client:
        yield client


def text_of(page: str) -> str:
    body = page.split("<main>", 1)[1].split("</main>", 1)[0]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", body)).replace("&amp;", "&")


# The three pages


@pytest.mark.parametrize("path", LEGAL_PATHS)
def test_each_page_has_one_h1_the_header_the_footer_and_no_script(legal_api, path):
    r = legal_api.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    page = r.text
    assert page.count("<h1") == 1
    assert page.count('<header class="ag-header">') == 1 and page.count('<footer class="site-footer">') == 1
    assert '<body class="ag-home ag-app">' in page
    # No JavaScript but the header's sign-in state (/header.js), no analytics. JSON-LD (data,
    # never run) only on /about: its BreadcrumbList.
    ld = page.count('<script type="application/ld+json">')
    assert ld == (1 if path == "/about" else 0), (path, ld)
    assert page.count("<script") - ld == 1 and f'<script src="{HEADER_JS_URL}"></script>' in page and "analytics.js" not in page
    # Nothing from other sites: every href/src is this origin, a mailto or the page's own URL.
    for tag, attrs in parse_page(page).tags:
        for name in ("href", "src", "srcset", "action"):
            value = attrs.get(name)
            if value is None:
                continue
            ok = (value.startswith("/") and not value.startswith("//")) or value.startswith("mailto:") or value.startswith(API + "/")
            assert ok, (path, tag, name, value)
    for value in re.findall(r'content="(https?://[^"]+)"', page):
        assert value.startswith(API + "/"), value
    # The same CSP and cache as the other public people's pages.
    home = legal_api.get("/")
    assert r.headers["content-security-policy"] == home.headers["content-security-policy"]
    assert r.headers["cache-control"] == PUBLIC_PAGE_CACHE == home.headers["cache-control"]
    for name in ("X-Content-Type-Options", "Referrer-Policy", "X-Frame-Options"):
        assert r.headers[name] == PAGE_HEADERS[name]
    assert legal_api.head(path).content == b""
    assert legal_api.post(path).status_code == 405


@pytest.mark.parametrize(
    "path, title, description",
    [
        ("/about", "About AgenTack: Why We Make and Host Websites With AI", "AgenTack makes and hosts websites"),
        ("/privacy", "AgenTack Privacy Policy: What We Collect and Why", "What AgenTack collects"),
        ("/terms", "AgenTack Terms of Service: Accounts, Content and Limits", "The rules for using AgenTack"),
    ],
)
def test_each_page_has_its_own_title_description_and_canonical(api, path, title, description):
    page = api.get(path).text
    assert f"<title>{title}</title>" in page
    assert re.search(rf'<meta name="description" content="{re.escape(description)}', page)
    assert f'<link rel="canonical" href="{API}{path}">' in page


def test_about_says_who_runs_it_from_settings(legal_api):
    text = text_of(legal_api.get("/about").text)
    if legal_api.operator:
        assert "AgenTack is run by Example Operator, based in Exampleland." in text
        assert 'href="mailto:hello@example.org"' in legal_api.get("/about").text
    else:
        assert "AgenTack is run by its operator." in text and "based in" not in text and "mailto:" not in text
    for line in (
        "Your agent writes the page, AgenTack puts it online, and you get the link.",
        "Every site runs in its own sandbox",
        "Sign-in links and keys are stored only as hashes",
        "There are no ads, and visitor data isn’t sold.",
        "Analytics run only on AgenTack’s own pages, never on the sites people publish.",
        "AgenTack is new and in active development.",
    ):
        assert line in text, line
    page = legal_api.get("/about").text
    assert 'href="/privacy">Privacy Policy</a>' in page and 'href="/terms">Terms of Service</a>' in page
    # No invented numbers: no digits in the page text at all (the footer's year is outside <main>).
    assert not re.search(r"\d", text), text


def test_privacy_names_every_processor_and_the_real_retention_values(trial_settings, clock, fake_turnstile, mailer):
    s = full(trial_settings, **OPERATOR, trial_key_ttl_minutes=90, purge_interval_seconds=600)
    with TestClient(create_api(s, clock=clock, turnstile=fake_turnstile, mailer=mailer), base_url=BROWSER_BASE_URL) as client:
        page = client.get("/privacy").text
    text = text_of(page)
    for processor in ("Cloudflare", "Turnstile", "Resend", "Google", "Microsoft", "Our hosting provider"):
        assert processor in text, processor
    assert "Google Analytics 4" in text and "Microsoft Clarity" in text
    # Who is responsible: name, country, address and contact, from settings.
    assert "AgenTack is run by Example Operator, based in Exampleland, who is responsible" in text
    assert "Postal address: 1 Example Street, Example City" in text
    assert 'href="mailto:hello@example.org"' in page
    # The numbers come from the settings and constants that enforce them.
    assert "removed 90 minutes after the guest account is made unless you keep them" in text
    assert "The cleanup runs about every 10 minutes." in text
    assert "each works once, for 15 minutes" in text and "they work for 15 minutes, once" in text
    assert "__Host-agentack_session" in text and "It lasts 30 days and is renewed" in text
    assert "__Host-agentack_signin" in text and "It lasts 1 hour" in text
    assert "deleted after about 1 day" in text and "For 30 days the address then says the site has expired" in text
    assert "Sessions: 30 days from their last use" in text
    # Analytics: where it runs, and where it never does.
    assert "the home page, Connect, the API docs and the sites home page" in text
    assert "The dashboards get Google Analytics page views only, never Clarity." in text
    assert "The sites people publish never get analytics from AgenTack." in text
    assert "masked" in text
    # Who can see an email address: the operator, on the admin page (app/api/admin_views.py).
    assert "AgenTack’s administrators can see your email address in a protected admin area" in text
    # Rights, public sites, children, changes.
    for words in ("ask for a copy", "correct or delete", "object", "data protection authority",
                  "There is no self-service account deletion yet", "Anyone with a site’s link can see it.",
                  "not for children under 16", "Last updated"):
        assert words in text, words
    assert f'<time datetime="{LEGAL_VERSION}">' in page
    assert "This page describes how AgenTack works today. If anything here is unclear, contact us." in text


def test_privacy_without_analytics_or_operator_names_no_analytics_provider(trial_settings, clock, fake_turnstile):
    with TestClient(create_api(trial_settings, clock=clock, turnstile=fake_turnstile), base_url=BROWSER_BASE_URL) as client:
        text = text_of(client.get("/privacy").text)
    assert "Google" not in text and "Microsoft" not in text and "Clarity" not in text
    assert "AgenTack’s pages run no analytics" in text
    assert "AgenTack is run by its operator, who is responsible" in text and "Postal address" not in text
    assert "Cloudflare" in text and "Resend" in text


def test_terms_use_the_free_plan_limits_and_the_country_from_settings(trial_settings, clock, fake_turnstile):
    s = replace(
        trial_settings, **OPERATOR, trial_max_sites=4, trial_max_files=7, trial_max_site_bytes=3 * 1024 * 1024,
        trial_max_file_bytes=256 * 1024, trial_max_updates=12, trial_key_ttl_minutes=120,
    )
    with TestClient(create_api(s, clock=clock, turnstile=fake_turnstile), base_url=BROWSER_BASE_URL) as client:
        page = client.get("/terms").text
    text = text_of(page)
    assert "up to 4 sites, 7 files and 3 MB per site (256 KB per file), and 12 site updates in all" in text
    assert "Guest sites are removed after 2 hours" in text and "These limits may change" in text
    assert "JavaScript, forms, password fields, redirects, iframes or SVG files" in text
    assert "These Terms are governed by the laws of Exampleland." in text
    assert 'href="mailto:abuse@example.org"' in page
    for words in ("at least 16", "allowed to accept these Terms for it", "What you publish stays yours",
                  "phishing", "malware", "scams", "illegal content", "copyright", "remove sites or suspend accounts",
                  "“as is”", "not liable for indirect losses", "You can stop using AgenTack at any time",
                  "Using AgenTack after that notice means you accept", "Last updated"):
        assert words in text, words
    assert "This page describes how AgenTack works today. If anything here is unclear, contact us." in text
    assert "certif" not in text.lower()


def test_terms_without_a_country_still_read_well(api):
    text = text_of(api.get("/terms").text)
    assert "governed by the laws of the country where AgenTack’s operator is based" in text
    assert "AgenTack is run by its operator." in text


def test_settings_are_escaped(settings):
    s = replace(settings, operator_name='<b>Op</b> & "Co"', operator_country="<i>X</i>")
    with TestClient(create_api(s), base_url=BROWSER_BASE_URL) as client:
        for path in LEGAL_PATHS:
            page = client.get(path).text
            assert "<b>Op</b>" not in page and "<i>X</i>" not in page


# The footer


def test_the_footer_links_and_names_the_operator():
    legal = Legal(operator_name="Example Operator", contact_email="hello@example.org")
    footer = site_footer(legal, year=2031)
    assert [m for m in re.findall(r'<a href="([^"]+)"', footer)] == [
        "/personal-website", "/cv-portfolio", "/publish-ai-website",
        "/pricing", "/security", "/about", "/terms", "/privacy", "mailto:hello@example.org", "/agents/docs",
    ]
    # Labeled groups, the guides first; no apex, so no "Publish from your AI tool" group.
    assert re.findall(r'<p class="footer-label" id="footer-(\w+)">([^<]+)</p>', footer) == [
        ("guides", "Guides"), ("about", "AgenTack"),
    ]
    assert ('<nav class="footer-group" aria-labelledby="footer-guides">\n<p class="footer-label" id="footer-guides">Guides</p>\n'
            '<ul class="footer-links">\n<li><a href="/personal-website">Personal website with AI</a></li>\n'
            '<li><a href="/cv-portfolio">CV to portfolio</a></li>\n'
            '<li><a href="/publish-ai-website">Ways to publish an AI website</a></li>\n</ul>\n</nav>') in footer
    assert '<a href="/agents/docs" data-audience="developers">For developers</a>' in footer
    assert '<p class="footer-copy">© 2031 AgenTack · Example Operator</p>' in footer
    bare = site_footer(Legal(), year=2031)
    assert "Contact" not in bare and "mailto:" not in bare and '<p class="footer-copy">© 2031 AgenTack</p>' in bare
    assert '<a href="/privacy">Privacy</a>' in bare
    # Absolute links for the sites home page.
    absolute = site_footer(Legal(), base=API + "/")
    assert f'<a href="{API}/about">About</a>' in absolute and f'<a href="{API}/privacy">Privacy</a>' in absolute
    assert f'<a href="{API}/personal-website">Personal website with AI</a>' in absolute


def test_the_footer_groups_the_bare_domains_guides_under_their_own_label():
    # With an apex, its guides get a group of their own between the product's guides and the
    # links about AgenTack, so nine guide links never run together on one wrapping row.
    footer = site_footer(Legal(), base=API, apex="https://example.com", year=2031)
    labels = re.findall(r'<p class="footer-label" id="footer-(\w+)">([^<]+)</p>', footer)
    assert labels == [("guides", "Guides"), ("tools", "Publish from your AI tool"), ("about", "AgenTack")]
    tools = re.search(r'aria-labelledby="footer-tools">(.*?)</nav>', footer, re.S).group(1)
    assert re.findall(r'<a href="([^"]+)">', tools) == [f"https://example.com{path}" for path, _ in APEX_GUIDES]
    assert footer.count('<nav class="footer-group"') == 3 and footer.count("<footer") == 1


def test_the_footer_lists_every_guide_in_order():
    # A new guide added to GUIDE_PATHS must get a footer link too (and the other way round).
    assert tuple(path for path, _ in FOOTER_GUIDES) == GUIDE_PATHS
    assert all(label.strip() for _, label in FOOTER_GUIDES)


def test_the_footer_is_on_every_peoples_and_agent_page(operator_api, trial_settings, clock):
    paths = ("/", "/login", "/dashboard", "/connect", "/about", "/privacy", "/terms", "/agents/docs",
             "/agents/login", "/agents/dashboard")
    for path in paths:
        page = operator_api.get(path).text
        footers = FOOTER.findall(page)
        assert len(footers) == 1, path
        assert "Example Operator" in footers[0] and 'href="mailto:hello@example.org">Contact</a>' in footers[0], path
        assert 'href="/cv-portfolio">CV to portfolio</a>' in footers[0], path
    # The session-cookie variant of /dashboard, and the email sign-in notice pages.
    assert len(FOOTER.findall(operator_api.get("/dashboard", headers={"Cookie": "__Host-agentack_session=x"}).text)) == 1
    notice = operator_api.get("/auth/verify?token=nope")
    assert notice.status_code == 400 and len(FOOTER.findall(notice.text)) == 1
    # The sites home page links to the API host.
    sites_home = asgi_get(create_sites(full(trial_settings, **OPERATOR), clock=clock), "/").body.decode()
    (footer,) = FOOTER.findall(sites_home)
    assert f'<a href="{API}/about">About</a>' in footer and f'<a href="{API}/terms">Terms</a>' in footer


@SITE_MODES
def test_users_sites_never_get_the_footer(settings, make_key):
    s = replace(settings, **OPERATOR)
    key = make_key()
    with TestClient(create_api(s), base_url=BROWSER_BASE_URL) as client:
        site = create_site(client, key)
    with TestClient(create_sites(s), base_url=SITES) as sites:
        page = sites.get(site["url"])
        assert page.status_code == 200
        assert "site-footer" not in page.text and "Example Operator" not in page.text and "/privacy" not in page.text
        # The sites server's own error pages inline the stylesheet, but carry no footer either.
        missing = sites.get(f"{site['url']}nope.html")
        assert missing.status_code == 404 and "<footer" not in missing.text


def test_the_footer_css_stacks_its_groups_on_phones():
    from app.ui import UI_CSS

    css = UI_CSS.split("The one footer", 1)[1]
    groups = re.search(r"\.footer-groups \{(.*?)\}", css, re.S).group(1)
    # Columns that fill the width and drop to one on narrow screens, with no media query.
    assert "grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));" in groups
    assert "list-style: none;" in re.search(r"\.footer-links \{(.*?)\}", css, re.S).group(1)


# "I agree": the forms, the guest line and the agent line


def test_the_sign_in_and_keep_forms_have_a_required_box(operator_api):
    page = operator_api.get("/login").text
    form = page.split('<form id="email-form"', 1)[1].split("</form>", 1)[0]
    assert '<input id="email-terms" type="checkbox" required aria-describedby="email-terms-error">' in form
    assert (
        '<label for="email-terms">I agree to the <a href="/terms" target="_blank" rel="noopener">Terms of Service</a> '
        'and <a href="/privacy" target="_blank" rel="noopener">Privacy Policy</a></label>'
    ) in form
    assert '<p id="email-terms-error" class="error terms-error" role="alert"></p>' in form
    assert form.index("email-terms") < form.index('id="email-submit"')
    keep = page.split('<form id="keep-form"', 1)[1].split("</form>", 1)[0]
    assert '<input id="keep-terms" type="checkbox" required' in keep and keep.index("keep-terms") < keep.index("keep-send")


def test_the_guest_line_is_right_under_try_as_a_guest(operator_api):
    page = operator_api.get("/login").text
    button = '<a class="button guest-button" id="guest" href="http://localhost:8001/guest">Try as a guest</a>\n'
    line = (
        '<p class="hint guest-terms">Trying as a guest means you agree to the <a href="/terms">Terms</a> and '
        '<a href="/privacy">Privacy Policy</a>.</p>\n'
    )
    assert button + line in page


def test_the_agent_pages_say_using_means_agreeing_and_keep_the_key_form_as_it_was(operator_api):
    line = (
        '<p class="hint agree-line">Using AgenTack means you agree to the <a href="/terms">Terms</a> and '
        '<a href="/privacy">Privacy Policy</a>.</p>'
    )
    docs, agents = operator_api.get("/agents/docs").text, operator_api.get("/agents/login").text
    assert line in docs and line in agents
    signin = agents.split('<form id="signin-form"', 1)[1].split("</form>", 1)[0]
    assert "terms" not in signin and 'type="checkbox" checked' in signin  # only "Keep this key", as before


# "I agree": the server


@pytest.fixture
def web(trial_settings, clock, fake_turnstile, mailer):
    app = create_api(trial_settings, clock=clock, turnstile=fake_turnstile, mailer=mailer)
    with TestClient(app, base_url=BROWSER_BASE_URL, raise_server_exceptions=False) as client:
        yield client


def ask(client, terms, email=ME):
    body = {"email": email} if terms is ... else {"email": email, "accepted_terms": terms}
    return client.post("/auth/email", json=body, headers={**SAME, "CF-Connecting-IP": "203.0.113.7"})


@pytest.mark.parametrize("terms", [..., None, False, "", "yes", "2000-01-01", 1, "true"])
def test_sign_in_without_the_agreement_is_refused(web, mailer, data_dir, terms):
    r = ask(web, terms)
    assert r.status_code in (400, 422), r.text
    if terms in (..., None, False, "", "yes", "2000-01-01", "true"):
        assert (r.status_code, error_code(r)) == (400, "terms_not_accepted")
        assert "Terms of Service and Privacy Policy" in r.json()["error"]["message"]
    assert mailer.sent == [] and db_rows(data_dir, "SELECT * FROM login_links") == []


@pytest.mark.parametrize("terms", [..., False, "2000-01-01"])
def test_keep_without_the_agreement_is_refused(web, mailer, terms):
    r = ask_keep(web, trial_key(web), terms=None if terms is ... else terms)
    assert (r.status_code, error_code(r)) == (400, "terms_not_accepted")
    assert mailer.sent == []


def test_the_agreement_is_stored_on_the_account_with_its_time(web, mailer, data_dir, clock):
    asked_at = db.iso(clock())
    assert ask(web, True).status_code == 202
    (link,) = db_rows(data_dir, "SELECT terms_version, terms_accepted_at FROM login_links")
    assert tuple(link) == (LEGAL_VERSION, asked_at)
    clock.advance(minutes=5)
    assert confirm(web, mailer).status_code == 303
    (row,) = db_rows(data_dir, "SELECT terms_version, terms_accepted_at FROM keys WHERE email = ?", ME)
    assert tuple(row) == (LEGAL_VERSION, asked_at)


def test_the_version_string_counts_as_agreeing(web, mailer, data_dir):
    assert ask(web, LEGAL_VERSION).status_code == 202
    assert confirm(web, mailer).status_code == 303
    assert db_rows(data_dir, "SELECT terms_version FROM keys WHERE email = ?", ME)[0]["terms_version"] == LEGAL_VERSION


def test_keeping_stores_the_agreement_on_the_account(web, mailer, data_dir):
    guest = trial_key(web)
    create_site(web, guest)
    assert ask_keep(web, guest).status_code == 202
    assert confirm(web, mailer).status_code == 303
    (row,) = db_rows(data_dir, "SELECT terms_version, terms_accepted_at FROM keys WHERE email = ? AND revoked_at IS NULL", ME)
    assert row["terms_version"] == LEGAL_VERSION and row["terms_accepted_at"]


def test_an_older_agreement_is_replaced_and_a_newer_one_never_downgraded(web, mailer, data_dir):
    existing_account(data_dir)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.execute("UPDATE keys SET terms_version = '2000-01-01', terms_accepted_at = '2000-01-01T00:00:00Z'")
    assert ask(web, True).status_code == 202 and confirm(web, mailer).status_code == 303
    assert db_rows(data_dir, "SELECT terms_version FROM keys WHERE email = ?", ME)[0]["terms_version"] == LEGAL_VERSION
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.execute("UPDATE keys SET terms_version = '2999-01-01', terms_accepted_at = 'later'")
        db.begin(conn)
        db.record_terms(conn, 1, LEGAL_VERSION, "now")
        db.commit(conn)
    assert tuple(db_rows(data_dir, "SELECT terms_version, terms_accepted_at FROM keys")[0]) == ("2999-01-01", "later")


def test_accepted_takes_true_or_the_current_version_only():
    assert accepted(True) and accepted(LEGAL_VERSION)
    for value in (None, False, 1, "true", "", "2000-01-01", [True]):
        assert not accepted(value), value


def test_old_databases_get_the_new_columns(settings, data_dir):
    data_dir.mkdir(parents=True)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        conn.executescript(
            "CREATE TABLE keys (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE,"
            " created_at TEXT NOT NULL, revoked_at TEXT);"
            "CREATE TABLE sites (id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE, key_id INTEGER NOT NULL REFERENCES keys(id),"
            " version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
            "CREATE TABLE login_links (token_hash TEXT PRIMARY KEY, email TEXT NOT NULL, email_hash TEXT NOT NULL,"
            " ip_hash TEXT NOT NULL, browser_hash TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,"
            " used_at TEXT);"
        )
        conn.execute("INSERT INTO keys (name, key_hash, created_at) VALUES ('old', 'h', '2026-10-01T00:00:00Z')")
    with TestClient(create_api(settings)):
        pass
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        keys = {r["name"] for r in conn.execute("PRAGMA table_info(keys)")}
        links = {r["name"] for r in conn.execute("PRAGMA table_info(login_links)")}
        row = conn.execute("SELECT name, terms_version, terms_accepted_at FROM keys").fetchone()
    assert {"terms_version", "terms_accepted_at"} <= keys and {"terms_version", "terms_accepted_at"} <= links
    assert tuple(row) == ("old", None, None)


def test_a_rotated_account_key_keeps_its_agreement(api, data_dir):
    existing_account(data_dir)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        db.record_terms(conn, 1, LEGAL_VERSION, "2026-12-01T10:00:00Z")
        new_id, _, _ = db.rotate_account_key(conn, 1, db.hash_key(db.generate_key(db.KIND_KEPT)), "2026-12-02T00:00:00Z")
        db.commit(conn)
    row = db_rows(data_dir, "SELECT terms_version, terms_accepted_at FROM keys WHERE id = ?", new_id)[0]
    assert tuple(row) == (LEGAL_VERSION, "2026-12-01T10:00:00Z")


def test_the_sitemap_lists_the_three_pages(api):
    sitemap = api.get("/sitemap.xml").text
    for path in LEGAL_PATHS:
        assert f"<loc>{API}{path}</loc>" in sitemap
        assert api.get(path).status_code == 200

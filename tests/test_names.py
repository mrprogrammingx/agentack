"""Site names (README "Site names"): the format, the filter, the names the server picks, the
API (POST /v1/sites "name", GET /v1/names/{name}), released names, the sites server's
routing and the operator CLI."""

from __future__ import annotations

import re
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from conftest import key_id_of
from helpers import SITE_MODES, asgi_get, auth, create_site, error_code, run_cli, site_at, site_payload

from app import names
from app.api import service as service_module
from app.name_words import ADJECTIVES, NOUNS
from app.storage import db
from app.storage.layout import MARKER_DIRNAMES, RESERVED_LABELS, Layout

READABLE = re.compile(r"[a-z]+-[a-z]+-[1-9][0-9]{3}")


def publish(api, key, name=None, **files):
    body = site_payload(**files)
    if name is not None:
        body["name"] = name
    return api.post("/v1/sites", headers=auth(key), json=body)


def page(title):
    return {"index.html": f"<!doctype html><title>{title}</title><h1>Heading</h1>"}


def trial_key(data_dir, kind=db.KIND_TRIAL):
    key = db.generate_key(kind)
    expires = "2999-01-01T00:00:00Z" if kind == db.KIND_TRIAL else None
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        db.create_key(conn, kind, db.hash_key(key), db.utc_now(), kind=kind, expires_at=expires)
        db.commit(conn)
    return key


# 1. The format


@pytest.mark.parametrize(
    "name",
    ["abc", "my-site", "us-developer-site", "a1b", "site-2026", "a" * 30, "k3vq7m2xw4tpa5re", "x9-y8-z7"],
)
def test_valid_names(name):
    assert names.is_name(name) and names.is_site_label(name)
    assert names.normalize(f"  {name.upper()}\t") == name


@pytest.mark.parametrize(
    "raw",
    [
        "", "ab", "a" * 31, "1abc", "-abc", "abc-", "ab--cd", "xn--bcher-kva", "my site", "my_site",
        "my.site", "my/site", "café", "Kelvin",  # the Kelvin sign lowercases to an ASCII k
        "ﬁle-notes", "é" * 3,
    ],
)
def test_invalid_names_are_refused_never_fixed(raw):
    assert names.normalize(raw) is None


def test_old_slugs_stay_valid_labels_and_reserved_ones_never_are():
    assert names.is_site_label("k3vq7m2xw4tpa5re") and names.OLD_SLUG_RE.fullmatch("k3vq7m2xw4tpa5re")
    assert names.is_site_label("2222222222222222")  # an old slug may start with a digit
    for label in RESERVED_LABELS:
        assert names.is_name(label) and not names.is_site_label(label)
        assert names.is_blocked(label)


def test_every_marker_directory_is_reserved():
    assert MARKER_DIRNAMES <= RESERVED_LABELS
    assert {"www", "api", "mcp", "sites", "admin", "app", "mail", "static", "status", "send", "rsend"} <= RESERVED_LABELS


def test_the_layout_refuses_reserved_and_invalid_names(tmp_path):
    layout = Layout(tmp_path)
    for bad in ("trial", "expired", "www", "a--b", "ab", "../x"):
        with pytest.raises(ValueError):
            layout.slug_file(bad)
        assert layout.read_slug(bad) is None
    assert layout.slug_file("my-site") == tmp_path / "slugs" / "my-site"


# 2. The filter


@pytest.mark.parametrize(
    "name",
    [
        "cock", "c0ck", "my-cock", "a-s-s", "the-rapist", "fuck-you", "dickhead-club", "big-shit",
        "paypal", "pay-pal", "p4ypal", "paypal-login", "my-g00gle-site", "office365", "claude-ai",
        "anthropic-news", "agentack-help", "sign-in-now", "secure-wallet", "verify-account", "ups",
        "ups-tracking", "irs-refund", "gov-tax-refund", "online-banking", "bank", "scheisse-blog",
        "putain-de-site", "mierda", "koskesh", "metamask-help", "helpdesk-team",
        # Phishing words block as whole words or runs of them, and brands block anywhere.
        "my-account", "log-in-here", "pass-word", "bank-login", "apple-support", "paypalsecurity",
        "agentack-official", "googleupdate", "acc0unt-recovery",
    ],
)
def test_blocked_names(name):
    assert names.is_blocked(name)


@pytest.mark.parametrize(
    "name",
    [
        "classroom-notes", "assistant-guide", "upsilon-math", "scunthorpe-fc", "cockpit-tours",
        "therapist-notes", "basement-band", "specialist-care", "socialist-history", "montenegro-trip",
        "peacocks", "raccoons", "hedge-trimming", "thorny-roses", "twinkle-star", "pineapple-cake",
        "girl-on-fire", "hot-chicken", "riverbank", "office-hours", "unique-gifts", "sussex-walks",
        "us-developer-site", "metadata-notes", "first-steps", "laws-of-motion", "bite-size",
        # Phishing words inside an ordinary word, and the words that only matter with a brand.
        "accountant-portfolio", "cybersecurity-blog", "daily-updates", "customer-support-guide",
        "official-fan-club", "wallets-and-bags", "applepie-recipes", "pineapple-farm",
        "passwordless-auth-notes", "policeman-history", "banker-memoir",
    ],
)
def test_ordinary_names_pass(name):
    assert not names.is_blocked(name)


def test_every_adjective_noun_pair_passes_the_filter():
    assert 100 <= len(ADJECTIVES) <= 200 and 100 <= len(NOUNS) <= 200
    assert len(set(ADJECTIVES)) == len(ADJECTIVES) and len(set(NOUNS)) == len(NOUNS)
    for word in ADJECTIVES + NOUNS:
        assert re.fullmatch(r"[a-z]+", word), word
    blocked = [f"{a}-{n}" for a in ADJECTIVES for n in NOUNS if names.is_blocked(f"{a}-{n}")]
    assert blocked == []
    longest = max(map(len, ADJECTIVES)) + max(map(len, NOUNS)) + len("--1234")
    assert longest <= names.NAME_MAX


def test_random_names_are_readable_and_valid():
    for _ in range(200):
        name = names.random_name()
        assert READABLE.fullmatch(name) and names.is_site_label(name)


def test_the_vendored_list_keeps_its_attribution():
    head = names.BLOCKLIST.read_text(encoding="utf-8")[:2000]
    assert "List of Dirty, Naughty, Obscene, and Otherwise Bad Words" in head
    assert "CC BY 4.0" in head and "creativecommons.org/licenses/by/4.0" in head


# 3. Names from a page


@pytest.mark.parametrize(
    ("html", "name"),
    [
        ("<title>My Portfolio</title>", "my-portfolio"),
        ("<title>  Ünïcode Café — Amir’s Notes &amp; Things </title>", "unicode-cafe-amirs-notes"),
        ("<title>Straße &lt;3</title>", "strasse-3"),
        ("<title>2026 Annual Report</title>", "annual-report"),
        ("<html><body><h1>Hello <b>World</b></h1></body></html>", "hello-world"),
        ("<title>!!!</title><h1>Fallback Heading</h1>", "fallback-heading"),
        ("<title>A very long title that goes on and on forever</title>", "a-very-long-title-that-goes-on"),
        ("<title>" + "x" * 40 + "</title>", "x" * 30),
        ("<title>日本語</title>", None),
        ("<p>no title</p>", None),
        ("", None),
    ],
)
def test_names_from_a_page(html, name):
    assert names.from_html(html.encode()) == name


def test_numbered_names_stay_within_the_limit():
    long = "abcdefghij-abcdefghij-abcdefgh"
    assert len(long) == 30
    numbered = names.numbered(long)
    assert numbered[0] == long and numbered[1] == "abcdefghij-abcdefghij-2" and len(numbered) == 9
    assert all(len(n) <= 30 and names.is_name(n) for n in numbered)


# 4. POST /v1/sites with a name


@SITE_MODES
def test_a_chosen_name_is_the_sites_address(api, sites, make_key, settings):
    key = make_key()
    r = publish(api, key, "  My-Portfolio ")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["slug"] == "my-portfolio"
    assert body["url"] == site_at(settings, "my-portfolio")
    assert set(body) == {"id", "slug", "url", "version"}
    assert api.get(f"/v1/sites/{body['id']}", headers=auth(key)).json()["slug"] == "my-portfolio"
    assert asgi_get(sites.app, body["url"]).status == 200


@pytest.mark.parametrize("raw", ["my site", "ab", "a" * 31, "café", "-x-", 7, ["a"]])
def test_an_invalid_name_is_a_400_before_anything_is_written(api, make_key, data_dir, raw):
    key = make_key()
    r = publish(api, key, raw)
    if isinstance(raw, str):
        assert (r.status_code, error_code(r)) == (400, "name_invalid")
        assert "3 to 30 characters" in r.json()["error"]["message"]
    else:
        assert (r.status_code, error_code(r)) == (422, "validation_error")
    assert list((data_dir / "sites").iterdir()) == []


def test_an_empty_or_null_name_lets_the_server_pick(api, make_key):
    key = make_key()
    for raw in ("", "   ", None):
        body = site_payload(**page("Picked For Me"))
        body["name"] = raw
        r = api.post("/v1/sites", headers=auth(key), json=body)
        assert r.status_code == 201, r.text
    slugs = sorted(s["slug"] for s in api.get("/v1/sites", headers=auth(key)).json()["sites"])
    assert slugs == ["picked-for-me", "picked-for-me-2", "picked-for-me-3"]


def test_unavailable_names_all_get_one_answer(api, make_key, data_dir):
    key, other = make_key(), make_key("other")
    taken = create_site(api, other, **page("Taken Name"))["slug"]
    gone = publish(api, other, "gone-site").json()
    api.delete(f"/v1/sites/{gone['id']}", headers=auth(other))
    answers = set()
    for name in (taken, "www", "trial", "paypal-login", "my-cock", "gone-site"):
        r = publish(api, key, name)
        assert (r.status_code, error_code(r)) == (409, "name_unavailable"), name
        answers.add(r.text)
    # Taken, reserved, filtered and released look the same: nothing to learn from the reply.
    assert len(answers) == 1
    assert len(list((data_dir / "sites").iterdir())) == 1


def test_put_does_not_take_a_name(api, make_key):
    key = make_key()
    site = create_site(api, key)
    body = site_payload()
    body["name"] = "new-name"
    r = api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=body)
    assert (r.status_code, error_code(r)) == (422, "validation_error")


def test_trial_keys_cant_choose_and_get_random_names(api, data_dir):
    key = trial_key(data_dir)
    r = publish(api, key, "my-trial-site", **page("Nice Title"))
    assert (r.status_code, error_code(r)) == (403, "name_not_allowed")
    r = publish(api, key, None, **page("Nice Title"))
    assert r.status_code == 201, r.text
    assert READABLE.fullmatch(r.json()["slug"])


def test_kept_keys_can_choose_a_name(api, data_dir):
    key = trial_key(data_dir, db.KIND_KEPT)
    assert publish(api, key, "kept-site").json()["slug"] == "kept-site"
    assert create_site(api, key, **page("Kept Title"))["slug"] == "kept-title"


# 5. Default names


def test_default_names_come_from_the_title_then_numbers_then_random(api, make_key):
    key, other = make_key(), make_key("other")
    assert create_site(api, key, **page("Hello World"))["slug"] == "hello-world"
    assert create_site(api, other, **page("Hello World"))["slug"] == "hello-world-2"
    assert create_site(api, key, **{"index.html": "<h1>From The Heading</h1>"})["slug"] == "from-the-heading"
    assert READABLE.fullmatch(create_site(api, key, **{"index.html": "<p>nothing</p>"})["slug"])
    # A blocked title never gives a name, numbered or not.
    assert READABLE.fullmatch(create_site(api, key, **page("PayPal Login"))["slug"])


def test_after_nine_numbers_the_name_is_random(api, make_key):
    keys = [make_key(f"k{i}") for i in range(3)]
    made = [create_site(api, keys[i // 4], **page("Busy Title"))["slug"] for i in range(10)]
    assert made[:9] == ["busy-title"] + [f"busy-title-{n}" for n in range(2, 10)]
    assert READABLE.fullmatch(made[9])


def test_random_names_fall_back_to_an_old_slug(api, make_key, monkeypatch):
    key = make_key()
    first = publish(api, key, "always-the-same").json()
    assert first["slug"] == "always-the-same"
    monkeypatch.setattr(names, "random_name", lambda: "always-the-same")
    slug = create_site(api, key, **{"index.html": "<p>no title</p>"})["slug"]
    assert names.OLD_SLUG_RE.fullmatch(slug)


def test_two_requests_for_one_name_get_it_once(api, make_key):
    key = make_key()
    service = api.app.state.service
    key_id = service.authenticate(key)
    files = service_module.parse_upload(b'{"files":[{"path":"index.html","content":"hi"}]}')
    results = []

    def attempt():
        try:
            results.append(service.create_site(key_id, files, "race-name")["slug"])
        except Exception as exc:  # the loser's 409
            results.append(getattr(exc, "code", repr(exc)))

    threads = [threading.Thread(target=attempt) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["name_unavailable"] * 5 + ["race-name"]


# 6. Released names


def test_a_deleted_sites_name_is_held_for_90_days_except_for_its_key(api, make_key, data_dir):
    key, other = make_key(), make_key("other")
    site = publish(api, key, "held-name").json()
    assert api.delete(f"/v1/sites/{site['id']}", headers=auth(key)).status_code == 204
    assert publish(api, other, "held-name").status_code == 409
    service = api.app.state.service
    service.clock = lambda: datetime.now(UTC) + timedelta(days=89)
    assert publish(api, other, "held-name").status_code == 409
    # The key that let it go can take it back.
    again = publish(api, key, "held-name")
    assert again.status_code == 201
    api.delete(f"/v1/sites/{again.json()['id']}", headers=auth(key))
    service.clock = lambda: datetime.now(UTC) + timedelta(days=89 + 91)
    assert publish(api, other, "held-name").status_code == 201
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM released_names WHERE name = 'held-name'").fetchone()["n"] == 0


def test_old_slugs_and_purged_names_are_released_too(api, make_key, data_dir):
    key = make_key()
    site = create_site(api, key)
    api.delete(f"/v1/sites/{site['id']}", headers=auth(key))
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        row = conn.execute("SELECT key_id FROM released_names WHERE name = ?", (site["slug"],)).fetchone()
    assert row["key_id"] == key_id_of(data_dir, key)


def test_operators_can_release_a_name_early(api, make_key):
    key, other = make_key(), make_key("other")
    site = publish(api, key, "early-name").json()
    assert run_cli("release-name", "early-name")[0] == 1  # still live
    api.delete(f"/v1/sites/{site['id']}", headers=auth(key))
    code, out, err = run_cli("release-name", "Early-Name")
    assert (code, err) == (0, "") and out == "Released 'early-name': any key can take it now.\n"
    assert key not in out
    assert run_cli("release-name", "early-name")[1] == "'early-name' was not held; any key can already take it.\n"
    assert run_cli("release-name", "www")[0] == 1
    assert publish(api, other, "early-name").status_code == 201


def test_an_operators_abuse_delete_holds_the_name_from_its_owner_too(api, make_key, data_dir):
    # Otherwise the same key could put the same site back at the same address at once.
    key, other = make_key(), make_key("other")
    publish(api, key, "abuse-name")
    assert run_cli("delete-site", "abuse-name", "--yes")[0] == 0
    assert publish(api, key, "abuse-name").status_code == 409
    assert publish(api, other, "abuse-name").status_code == 409
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        assert conn.execute("SELECT key_id FROM released_names WHERE name = 'abuse-name'").fetchone()["key_id"] is None
    service = api.app.state.service
    service.clock = lambda: datetime.now(UTC) + timedelta(days=91)
    assert publish(api, key, "abuse-name").status_code == 201


def test_a_pointer_without_a_row_keeps_its_name(api, make_key, data_dir):
    key = make_key()
    (data_dir / "slugs" / "orphan-name").write_text("11111111-1111-4111-8111-111111111111")
    (data_dir / "slugs" / "expired").mkdir(exist_ok=True)
    (data_dir / "slugs" / "expired" / "purged-name").write_text("")
    assert publish(api, key, "orphan-name").status_code == 409
    assert publish(api, key, "purged-name").status_code == 409


def test_released_names_follow_the_account_to_its_new_key(api, make_key, data_dir):
    key = make_key()
    site = publish(api, key, "moving-name").json()
    api.delete(f"/v1/sites/{site['id']}", headers=auth(key))
    old_id = key_id_of(data_dir, key)
    with closing(db.connect(data_dir / "agentpages.db")) as conn:
        db.begin(conn)
        new_id, _, _ = db.rotate_account_key(conn, old_id, db.hash_key(db.generate_key()), db.utc_now())
        db.commit(conn)
        assert conn.execute("SELECT key_id FROM released_names WHERE name = 'moving-name'").fetchone()["key_id"] == new_id


# 7. GET /v1/names/{name}


def test_name_checks(api, make_key):
    key, other = make_key(), make_key("other")
    create_site(api, other, **page("Taken Here"))
    r = api.get("/v1/names/Free-Name", headers=auth(key))
    assert (r.status_code, r.json()) == (200, {"name": "free-name", "available": True})
    r = api.get("/v1/names/taken-here", headers=auth(key))
    assert r.json() == {"name": "taken-here", "available": False, "suggestion": "taken-here-2"}
    r = api.get("/v1/names/paypal-login", headers=auth(key))
    body = r.json()
    assert body["available"] is False and READABLE.fullmatch(body["suggestion"])
    assert set(body) == {"name", "available", "suggestion"}
    r = api.get("/v1/names/my%20site", headers=auth(key))
    assert (r.status_code, error_code(r)) == (400, "name_invalid")
    assert api.get("/v1/names/free-name").status_code == 401


def test_name_checks_need_a_key_that_may_choose(api, data_dir):
    r = api.get("/v1/names/free-name", headers=auth(trial_key(data_dir)))
    assert (r.status_code, error_code(r)) == (403, "name_not_allowed")


def test_name_checks_are_rate_limited_per_key(api, make_key):
    key, other = make_key(), make_key("other")
    for _ in range(30):
        assert api.get("/v1/names/some-name", headers=auth(key)).status_code == 200
    r = api.get("/v1/names/some-name", headers=auth(key))
    assert (r.status_code, error_code(r)) == (429, "rate_limited")
    assert 1 <= int(r.headers["retry-after"]) <= 60
    assert api.get("/v1/names/some-name", headers=auth(other)).status_code == 200


def test_the_limit_frees_up_after_a_minute():
    from app.api.routes import PerKeyLimit

    now = [0.0]
    limit = PerKeyLimit(2, 60.0, clock=lambda: now[0])
    assert limit.hit(1) is None and limit.hit(1) is None
    assert limit.hit(1) == 60.0
    now[0] = 59.5
    assert limit.hit(1) == pytest.approx(0.5)
    now[0] = 60.0
    assert limit.hit(1) is None


# 8. The sites server


SUB = pytest.mark.parametrize("sites_mode", ["subdomain"], indirect=True)


@SUB
def test_names_and_old_slugs_route_by_host(api, sites, make_key, data_dir):
    key = make_key()
    named = publish(api, key, "new-style").json()
    old = publish(api, key, "k3vq7m2xw4tpa5re").json()
    for slug in (named["slug"], old["slug"]):
        r = asgi_get(sites.app, "/", headers={"Host": f"{slug}.localhost:8001"})
        assert r.status == 200
        r = asgi_get(sites.app, "/", headers={"Host": f"{slug.upper()}.LOCALHOST:8001"})
        assert r.status == 200
    assert asgi_get(sites.app, "/", headers={"Host": "a.new-style.localhost:8001"}).status == 404
    r = asgi_get(sites.app, "http://localhost:8001/s/new-style/page?q=1")
    assert (r.status, r.headers["location"]) == (301, "http://new-style.localhost:8001/page?q=1")


@SUB
def test_reserved_labels_never_route_even_with_a_pointer(api, sites, make_key, data_dir):
    site = create_site(api, make_key())
    for label in ("www", "status", "send"):
        (data_dir / "slugs" / label).write_text(site["id"])
        assert asgi_get(sites.app, "/", headers={"Host": f"{label}.localhost:8001"}).status == 404
        assert asgi_get(sites.app, f"http://localhost:8001/s/{label}/").status == 404
    for label in ("trial", "expired"):
        assert asgi_get(sites.app, "/", headers={"Host": f"{label}.localhost:8001"}).status == 404


@SUB
def test_the_dashboard_shows_addresses_in_the_sites_mode(api):
    for path in ("/agents/login", "/login"):
        assert 'data-address="http://&lt;slug&gt;.localhost:8001/"' in api.get(path).text


def test_names_are_served_under_s_in_path_mode(api, sites, make_key):
    site = publish(api, make_key(), "path-style").json()
    assert site["url"] == "http://localhost:8001/s/path-style/"
    assert asgi_get(sites.app, site["url"]).status == 200
    assert asgi_get(sites.app, "/s/path-style").status == 308
    assert asgi_get(sites.app, "/s/trial/").status == 404


def test_named_sites_survive_a_restart(api, sites, make_key, data_dir, restart_api):
    site = publish(api, make_key(), "stays-put").json()
    (data_dir / "slugs" / "stays-put").unlink()
    restart_api()
    assert (data_dir / "slugs" / "stays-put").read_text() == site["id"]
    assert asgi_get(sites.app, site["url"]).status == 200


# 9. The CLI


def test_site_info_and_delete_site_take_names(api, make_key):
    key = make_key()
    publish(api, key, "cli-name")
    code, out, _ = run_cli("site-info", "CLI-Name")
    assert code == 0 and "(name cli-name)" in out and key not in out
    assert run_cli("site-info", "no-such-site")[0] == 1
    assert run_cli("site-info", "trial")[0] == 1
    code, out, _ = run_cli("delete-site", "cli-name", "--yes")
    assert code == 0 and "(name cli-name)" in out

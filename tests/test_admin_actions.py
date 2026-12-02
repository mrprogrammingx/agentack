"""/admin actions: every operator command from the browser, with its CLI twin side by side.

Each action: signed out, wrong Origin, missing or wrong token, the confirmation page, wrong
password (counted toward the lockout), the confirmed path, a replay, and its log line.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import auth, create_site, run_cli
from starlette.testclient import TestClient
from test_admin import IP, PASSWORD, admin_api, admin_settings, login, signed_in  # noqa: F401 (fixtures)
from test_trial_keys import (  # noqa: F401 (fixtures)
    SALT,
    START,
    clock,
    fake_turnstile,
    trial_key,
    trial_settings,
)

from app import cli
from app.api import admin, admin_actions
from app.api.main import create_app as create_api
from app.storage import db

ACTIONS = list(admin_actions.ACTIONS)
EMAIL = "person@example.com"
EVIL = {"Origin": "https://evil.example"}


@pytest.fixture(autouse=True)
def cli_on_fake_clock(monkeypatch, clock):
    """The CLI builds its own service on the real clock; give it the test's clock, so both
    sides of a comparison see the same time (and trial keys are still valid)."""
    real = cli._purge_service

    def on_fake_clock():
        service = real()
        service.clock = clock
        return service

    monkeypatch.setattr(cli, "_purge_service", on_fake_clock)


def service(client):
    return client.app.state.service


def connect(client):
    return closing(db.connect(service(client).layout.db_path))


def rows(client, sql: str, *args) -> list[sqlite3.Row]:
    with connect(client) as conn:
        return conn.execute(sql, args).fetchall()


def key_id_of(client, key: str) -> int:
    with connect(client) as conn:
        return int(conn.execute("SELECT id FROM keys WHERE key_hash = ?", (db.hash_key(key),)).fetchone()["id"])


def kept_key(client, email: str = EMAIL) -> tuple[str, int]:
    key = db.generate_key(db.KIND_KEPT)
    with connect(client) as conn:
        db.begin(conn)
        key_id = db.create_account_key(conn, db.hash_key(key), email, db.iso(START))
        db.commit(conn)
    return key, key_id


def log_lines(client) -> list[sqlite3.Row]:
    return rows(client, "SELECT * FROM admin_log ORDER BY id")


# Setting up one item per action. Each returns (item, a check that the action happened).


def setup(client, action: str, make_key) -> tuple[str, object]:
    if action == "delete-site":
        site = create_site(client, make_key())
        return site["id"], lambda: not rows(client, "SELECT 1 FROM sites WHERE id = ?", site["id"])
    if action in ("revoke-key", "delete-key"):
        key = make_key()
        create_site(client, key)
        key_id = key_id_of(client, key)
        if action == "revoke-key":
            return str(key_id), lambda: rows(client, "SELECT revoked_at FROM keys WHERE id = ?", key_id)[0][0] is not None
        return str(key_id), lambda: not rows(client, "SELECT 1 FROM keys WHERE id = ?", key_id)
    if action == "upgrade-key":
        _, key_id = kept_key(client)
        return str(key_id), lambda: rows(client, "SELECT kind FROM keys WHERE id = ?", key_id)[0][0] == "standard"
    if action == "release-name":
        key = make_key()
        site = create_site(client, key)
        assert client.delete(f"/v1/sites/{site['id']}", headers=auth(key)).status_code == 204
        return site["slug"], lambda: not rows(client, "SELECT 1 FROM released_names WHERE name = ?", site["slug"])
    assert action == "trial-disable"
    create_site(client, trial_key(client))
    return "all", lambda: rows(client, "SELECT revoked_at FROM keys WHERE kind = 'trial'")[0][0] is not None


def start(client, action: str, item: str, headers=None):
    return client.post(f"/admin/act/{action}/{item}", headers=headers or {})


def token_of(page: str) -> str:
    match = re.search(r'name="token" value="([^"]+)"', page)
    assert match, "no token on the page"
    return match.group(1)


def confirm(client, action: str, item: str, token: str, password: str = PASSWORD, headers=None):
    from urllib.parse import urlencode

    return client.post(
        f"/admin/act/{action}/{item}/confirm",
        content=urlencode({"token": token, "password": password}),
        headers={**IP, "Content-Type": "application/x-www-form-urlencoded", **(headers or {})},
        follow_redirects=False,
    )


def run(client, action: str, item: str):
    page = start(client, action, item)
    assert page.status_code == 200, page.text
    return confirm(client, action, item, token_of(page.text))


# Off unless configured; signed in only


@pytest.mark.parametrize("action", ACTIONS)
def test_no_actions_without_a_password(trial_settings, clock, fake_turnstile, action):
    with TestClient(create_api(trial_settings, clock=clock, turnstile=fake_turnstile)) as client:
        for path in (f"/admin/act/{action}/all", f"/admin/act/{action}/1/confirm"):
            assert client.post(path).status_code == 404


@pytest.mark.parametrize("action", ACTIONS)
def test_signed_out_does_nothing(admin_api, make_key, action):
    item, happened = setup(admin_api, action, make_key)
    signed_in(admin_api)
    token = token_of(start(admin_api, action, item).text)
    admin_api.cookies.clear()
    for r in (start(admin_api, action, item), confirm(admin_api, action, item, token)):
        assert r.status_code == 200 and 'name="password"' in r.text and 'action="/admin/login"' in r.text
    assert not happened() and not log_lines(admin_api)


@pytest.mark.parametrize("action", ACTIONS)
def test_wrong_origin_does_nothing(admin_api, make_key, action):
    item, happened = setup(admin_api, action, make_key)
    signed_in(admin_api)
    assert start(admin_api, action, item, headers=EVIL).status_code == 403
    token = token_of(start(admin_api, action, item).text)
    r = confirm(admin_api, action, item, token, headers=EVIL)
    assert r.status_code == 403 and not happened() and not log_lines(admin_api)


@pytest.mark.parametrize("action", ACTIONS)
def test_missing_or_wrong_token_does_nothing(admin_api, make_key, action):
    item, happened = setup(admin_api, action, make_key)
    signed_in(admin_api)
    good = token_of(start(admin_api, action, item).text)
    nonce, _, sig = good.partition(".")
    other_action = next(a for a in ACTIONS if a != action)
    bad = ["", "x", nonce, f"{nonce}.{'0' * 64}", f"other.{sig}",
           admin.AdminAuth.action_token(admin_api.app.state.admin, "forged", other_action, item)]
    for token in bad:
        r = confirm(admin_api, action, item, token)
        assert r.status_code == 403 and "Nothing changed" in r.text
    assert not happened()
    lines = log_lines(admin_api)
    assert len(lines) == len(bad) and {line["result"] for line in lines} == {"refused"}
    assert {line["detail"] for line in lines} == {"missing or invalid form token"}


def test_token_is_bound_to_the_session_and_the_item(admin_api, make_key, clock):
    key = make_key()
    a = create_site(admin_api, key)
    b = create_site(admin_api, key)
    signed_in(admin_api)
    token = token_of(start(admin_api, "delete-site", a["id"]).text)
    assert confirm(admin_api, "delete-site", b["id"], token).status_code == 403  # another site
    assert confirm(admin_api, "revoke-key", str(key_id_of(admin_api, key)), token).status_code == 403
    clock.advance(seconds=1)
    signed_in(admin_api)  # a new session (a later expiry): the old form is no longer valid
    assert confirm(admin_api, "delete-site", a["id"], token).status_code == 403
    assert len(rows(admin_api, "SELECT 1 FROM sites")) == 2


@pytest.mark.parametrize("action", ACTIONS)
def test_confirmation_page_changes_nothing(admin_api, make_key, action):
    item, happened = setup(admin_api, action, make_key)
    page = signed_in(admin_api).post(f"/admin/act/{action}/{item}")
    assert page.status_code == 200
    text = page.text
    assert "Nothing has changed yet." in text and "This can’t be undone." in text
    assert text.index(">Cancel</a>") < text.index('<button type="submit" class="danger">')  # Cancel first
    assert 'name="password"' in text and 'type="password"' in text
    assert "no-store" == page.headers["cache-control"] and "<script" not in text
    assert not happened() and not log_lines(admin_api)


def test_confirmation_pages_name_the_item(admin_api, make_key):
    key = make_key("owner-label")
    site = create_site(admin_api, key)
    signed_in(admin_api)
    page = start(admin_api, "delete-site", site["id"]).text
    assert f"Delete site {site['slug']}?" in page and site["url"] in page and "owner-label" in page
    assert "held from every key for 90 days" in page
    page = start(admin_api, "revoke-key", str(key_id_of(admin_api, key))).text
    assert "Revoke key 1?" in page and "Its 1 sites stay live" in page
    page = start(admin_api, "delete-key", str(key_id_of(admin_api, key))).text
    assert "Delete key 1 and its 1 sites?" in page


def test_trial_disable_page_says_new_keys_are_still_issued(admin_api):
    create_site(admin_api, trial_key(admin_api))
    page = signed_in(admin_api).post("/admin/act/trial-disable/all").text
    assert "Revokes the 1 trial keys still valid now and shows their 1 sites as expired" in page
    assert "New visitors can still get trial keys." in page
    assert "<code>TURNSTILE_SECRET_KEY</code> is emptied in <code>.env</code> and the api is restarted" in page


@pytest.mark.parametrize("action", ACTIONS)
def test_wrong_password_does_nothing_and_counts_toward_the_lockout(admin_api, make_key, action):
    item, happened = setup(admin_api, action, make_key)
    signed_in(admin_api)
    for _ in range(admin.MAX_FAILURES):
        token = token_of(start(admin_api, action, item).text)
        r = confirm(admin_api, action, item, token, password="wrong-password-wrong")
        assert r.status_code == 401 and "Wrong password. Nothing changed." in r.text
    # Locked out now: even the right password does nothing, here and at the sign-in.
    token = token_of(start(admin_api, action, item).text)
    r = confirm(admin_api, action, item, token)
    assert r.status_code == 429 and "Too many wrong passwords" in r.text
    assert login(admin_api).status_code == 429
    assert not happened()
    details = [line["detail"] for line in log_lines(admin_api)]
    assert details == ["wrong password"] * admin.MAX_FAILURES + ["too many wrong passwords"]


def test_login_failures_count_toward_the_action_lockout(admin_api, make_key):
    site = create_site(admin_api, make_key())
    signed_in(admin_api)
    token = token_of(start(admin_api, "delete-site", site["id"]).text)
    for _ in range(admin.MAX_FAILURES):
        login(admin_api, "nope")
    assert confirm(admin_api, "delete-site", site["id"], token).status_code == 429
    assert rows(admin_api, "SELECT 1 FROM sites")


@pytest.mark.parametrize("action", ACTIONS)
def test_confirmed_then_replayed(admin_api, make_key, action):
    item, happened = setup(admin_api, action, make_key)
    signed_in(admin_api)
    token = token_of(start(admin_api, action, item).text)
    r = confirm(admin_api, action, item, token)
    assert r.status_code == 303 and re.fullmatch(r"/admin/log/\d+", r.headers["location"])
    assert happened()
    result = admin_api.get(r.headers["location"])
    assert result.status_code == 200 and f"<h1>Done: {action}</h1>" in result.text
    lines = log_lines(admin_api)
    assert [(line["source"], line["action"], line["result"]) for line in lines] == [("admin page", action, "done")]
    nonce = token.partition(".")[0]
    assert lines[0]["nonce_hash"] == hashlib.sha256(nonce.encode()).hexdigest()
    # The same form again: no second action, no second line, "already done".
    again = confirm(admin_api, action, item, token)
    assert again.status_code == 303 and again.headers["location"] == r.headers["location"] + "?again=1"
    assert "Already done" in admin_api.get(again.headers["location"]).text
    assert len(log_lines(admin_api)) == 1


@pytest.mark.parametrize("action", ACTIONS)
def test_no_secret_in_the_log(admin_api, make_key, action, data_dir):
    item, _ = setup(admin_api, action, make_key)
    signed_in(admin_api)
    cookie = admin_api.cookies.get("ap_admin")
    token = token_of(start(admin_api, action, item).text)
    confirm(admin_api, action, item, token, password="wrong-password-wrong")
    token = token_of(start(admin_api, action, item).text)
    confirm(admin_api, action, item, token)
    secrets = [PASSWORD, "wrong-password-wrong", cookie, token, token.partition(".")[0], SALT, IP["CF-Connecting-IP"],
               "203.0.113.7", EMAIL, str(data_dir)]
    with connect(admin_api) as conn:
        secrets += [r[0] for r in conn.execute("SELECT key_hash FROM keys")]
    dump = "\n".join(str(tuple(line)) for line in log_lines(admin_api))
    for secret in secrets:
        assert secret not in dump, secret
    for page in (admin_api.get("/admin/log").text, admin_api.get(f"/admin/log/{log_lines(admin_api)[-1]['id']}").text):
        for secret in secrets[:-1]:
            assert secret not in page


# The same result as the CLI, side by side


def site_state(client, site_id: str, slug: str) -> dict:
    layout = service(client).layout
    released = rows(client, "SELECT released_at, key_id, moved_site FROM released_names WHERE name = ?", slug)
    return {
        "site_row": bool(rows(client, "SELECT 1 FROM sites WHERE id = ?", site_id)),
        "renames": len(rows(client, "SELECT 1 FROM site_renames WHERE site_id = ?", site_id)),
        "released": tuple(released[0]) if released else None,
        "slug_file": (layout.slugs_dir / slug).exists(),
        "site_dir": (layout.sites_dir / site_id).exists(),
        "trial_marker": layout.read_trial(slug),
        "expired_marker": layout.is_expired(slug),
        "moved_files": sorted(layout.moved_names()),
    }


def key_state(client, key_id: int) -> dict:
    row = rows(client, "SELECT kind, revoked_at, email, kept_at FROM keys WHERE id = ?", key_id)
    return {"row": tuple(row[0]) if row else None,
            "sites": len(rows(client, "SELECT 1 FROM sites WHERE key_id = ?", key_id))}


def last_log(client) -> tuple:
    line = log_lines(client)[-1]
    return line["source"], line["action"], line["result"], line["at"]


def test_delete_site_same_as_cli(admin_api, make_key):
    key = make_key()
    a = create_site(admin_api, key, **{"index.html": "<title>Site one</title>"})
    b = create_site(admin_api, key, **{"index.html": "<title>Site two</title>"})
    admin_api.patch(f"/v1/sites/{a['id']}", headers=auth(key), json={"name": "site-one-new"})
    admin_api.patch(f"/v1/sites/{b['id']}", headers=auth(key), json={"name": "site-two-new"})
    signed_in(admin_api)
    assert run(admin_api, "delete-site", a["id"]).status_code == 303
    web = site_state(admin_api, a["id"], "site-one-new")
    web_log = last_log(admin_api)
    code, out, _ = run_cli("delete-site", "site-two-new", "--yes")
    assert code == 0 and f"Deleted site {b['id']} (name site-two-new) of key 1." in out
    terminal = site_state(admin_api, b["id"], "site-two-new")
    assert web["released"][1] is None and web["released"] == terminal["released"]  # held from everyone
    assert {k: v for k, v in web.items() if k != "moved_files"} == {k: v for k, v in terminal.items() if k != "moved_files"}
    assert web["moved_files"] == ["site-two"] and terminal["moved_files"] == []  # each delete dropped its redirect
    old = rows(admin_api, "SELECT name, key_id, moved_site FROM released_names WHERE name IN (?, ?)", a["slug"], b["slug"])
    assert [tuple(r)[1:] for r in old] == [(None, None), (None, None)]
    assert web_log[1:] == last_log(admin_api)[1:] and (web_log[0], last_log(admin_api)[0]) == ("admin page", "cli")


@pytest.mark.parametrize("action", ["revoke-key", "delete-key"])
def test_key_actions_same_as_cli(admin_api, make_key, action):
    keys = [make_key("a"), make_key("b")]
    sites = [create_site(admin_api, k) for k in keys]
    ids = [key_id_of(admin_api, k) for k in keys]
    signed_in(admin_api)
    assert run(admin_api, action, str(ids[0])).status_code == 303
    web, web_log = key_state(admin_api, ids[0]), last_log(admin_api)
    args = [action, str(ids[1])] + (["--yes"] if action == "delete-key" else [])
    assert run_cli(*args)[0] == 0
    assert web == key_state(admin_api, ids[1])
    assert web_log[1:] == last_log(admin_api)[1:]

    def own(state: dict, key_id: int) -> dict:  # "held for its own key", whatever the id
        released = state["released"]
        return {**state, "released": released and (released[0], released[1] == key_id, released[2])}

    assert own(site_state(admin_api, sites[0]["id"], sites[0]["slug"]), ids[0]) == \
        own(site_state(admin_api, sites[1]["id"], sites[1]["slug"]), ids[1])


def test_upgrade_key_same_as_cli(admin_api):
    pair = [kept_key(admin_api, f"p{n}@example.com") for n in (1, 2)]
    sites = [create_site(admin_api, key) for key, _ in pair]
    signed_in(admin_api)
    assert run(admin_api, "upgrade-key", str(pair[0][1])).status_code == 303
    code, out, _ = run_cli("upgrade-key", str(pair[1][1]))
    assert code == 0 and "is now a standard key" in out
    a, b = key_state(admin_api, pair[0][1]), key_state(admin_api, pair[1][1])
    assert a["row"][0] == b["row"][0] == "standard" and a["row"][1:2] == b["row"][1:2]
    layout = service(admin_api).layout
    assert layout.read_trial(sites[0]["slug"]) is None and layout.read_trial(sites[1]["slug"]) is None
    assert [line["action"] for line in log_lines(admin_api)] == ["upgrade-key", "upgrade-key"]


def test_release_name_same_as_cli(admin_api, make_key):
    key = make_key()
    names = []
    for title in ("Name one", "Name two"):
        site = create_site(admin_api, key, **{"index.html": f"<title>{title}</title>"})
        assert run_cli("delete-site", site["slug"], "--yes")[0] == 0
        names.append(site["slug"])
    signed_in(admin_api)
    assert run(admin_api, "release-name", names[0]).status_code == 303
    code, out, _ = run_cli("release-name", names[1])
    assert code == 0 and "Released" in out
    for name in names:
        assert not rows(admin_api, "SELECT 1 FROM released_names WHERE name = ?", name)
    assert [line["action"] for line in log_lines(admin_api)][-2:] == ["release-name", "release-name"]
    assert [line["source"] for line in log_lines(admin_api)][-2:] == ["admin page", "cli"]


def test_trial_disable_same_as_cli(admin_api, clock):
    first = create_site(admin_api, trial_key(admin_api, ip="203.0.113.1"))
    signed_in(admin_api)
    assert run(admin_api, "trial-disable", "all").status_code == 303
    web = rows(admin_api, "SELECT revoked_at, expires_at FROM keys WHERE kind = 'trial'")
    clock.advance(seconds=1)
    second = create_site(admin_api, trial_key(admin_api, ip="203.0.113.2"))
    code, out, _ = run_cli("trial-disable", "--yes")
    assert code == 0 and out.startswith("Revoked 1 trial keys; 1 sites now show as expired.")
    both = rows(admin_api, "SELECT revoked_at, expires_at FROM keys WHERE kind = 'trial' ORDER BY id")
    assert tuple(web[0]) == tuple(both[0]) == (db.iso(START),) * 2
    assert both[1]["revoked_at"] == both[1]["expires_at"] == db.iso(clock())
    layout = service(admin_api).layout
    assert layout.read_trial(first["slug"]) == db.iso(START) and layout.read_trial(second["slug"]) == db.iso(clock())
    details = [line["detail"] for line in log_lines(admin_api)]
    assert details == ["revoked 1 trial keys; 1 sites now show as expired"] * 2


# Refusals by the rules, and items gone meanwhile


def test_item_deleted_meanwhile(admin_api, make_key):
    key = make_key()
    site = create_site(admin_api, key)
    signed_in(admin_api)
    token = token_of(start(admin_api, "delete-site", site["id"]).text)
    admin_api.delete(f"/v1/sites/{site['id']}", headers=auth(key))
    r = confirm(admin_api, "delete-site", site["id"], token)
    assert r.status_code == 303
    page = admin_api.get(r.headers["location"]).text
    assert "<h1>Refused: delete-site</h1>" in page and "deleted meanwhile" in page
    key_id = str(key_id_of(admin_api, key))
    token = token_of(start(admin_api, "delete-key", key_id).text)
    assert run_cli("delete-key", key_id, "--yes")[0] == 0
    page = admin_api.get(confirm(admin_api, "delete-key", key_id, token).headers["location"]).text
    assert "Refused: delete-key" in page and f"no key with id {key_id}" in page
    # Starting an action on an item that is gone: a plain "not found" page.
    assert start(admin_api, "delete-key", key_id).status_code == 404


def test_rule_refusals_show_no_form(admin_api, make_key):
    key = make_key()
    key_id = str(key_id_of(admin_api, key))
    site = create_site(admin_api, key)
    signed_in(admin_api)
    page = start(admin_api, "upgrade-key", key_id).text
    assert "Only kept keys can be upgraded" in page and 'name="token"' not in page
    assert run_cli("revoke-key", key_id)[0] == 0
    page = start(admin_api, "revoke-key", key_id).text
    assert "was already revoked" in page and 'name="token"' not in page
    page = start(admin_api, "release-name", site["slug"]).text
    assert "A live site is named" in page and 'name="token"' not in page


def test_upgrade_of_a_standard_key_is_refused_and_logged(admin_api, make_key):
    """A form made while the key was kept, sent after it changed: the service refuses."""
    _, key_id = kept_key(admin_api)
    signed_in(admin_api)
    token = token_of(start(admin_api, "upgrade-key", str(key_id)).text)
    assert run_cli("upgrade-key", str(key_id))[0] == 0
    r = confirm(admin_api, "upgrade-key", str(key_id), token)
    assert "is not a kept key" in admin_api.get(r.headers["location"]).text
    assert [line["result"] for line in log_lines(admin_api)] == ["done", "refused"]


@pytest.mark.parametrize("path", ["/admin/act/nope/1", "/admin/act/delete-site/not-a-uuid", "/admin/act/revoke-key/x",
                                  "/admin/act/release-name/WWW", "/admin/act/trial-disable/some"])
def test_unknown_actions_and_items(admin_api, path):
    r = signed_in(admin_api).post(path)
    assert r.status_code == 404 and not log_lines(admin_api)


def test_large_form_is_refused(admin_api, make_key):
    site = create_site(admin_api, make_key())
    signed_in(admin_api)
    r = admin_api.post(f"/admin/act/delete-site/{site['id']}/confirm", content="token=" + "x" * 2000,
                       headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413 and rows(admin_api, "SELECT 1 FROM sites")


# Buttons only on detail pages


def test_buttons_on_detail_pages_only(admin_api, make_key):
    key = make_key()
    site = create_site(admin_api, key)
    admin_api.delete(f"/v1/sites/{create_site(admin_api, key, **{'index.html': '<title>Gone</title>'})['id']}",
                     headers=auth(key))
    _, kept_id = kept_key(admin_api)
    signed_in(admin_api)
    key_id = key_id_of(admin_api, key)
    expect = {
        f"/admin/sites/{site['id']}": ["delete-site"],
        f"/admin/keys/{key_id}": ["revoke-key", "delete-key"],
        f"/admin/keys/{kept_id}": ["revoke-key", "upgrade-key", "delete-key"],
        "/admin/names/gone": ["release-name"],
        "/admin/temporary": ["trial-disable"],
    }
    for path, actions in expect.items():
        page = admin_api.get(path).text
        found = re.findall(r'action="/admin/act/([a-z-]+)/', page)
        assert found == actions, path
        assert "Danger zone" in page
    for path in ("/admin", "/admin/sites", "/admin/keys", "/admin/names", "/admin/log"):
        assert "/admin/act/" not in admin_api.get(path).text


# The log


def test_log_is_append_only(admin_api, make_key):
    run_cli("revoke-key", "999")
    with connect(admin_api) as conn:
        for sql in ("UPDATE admin_log SET detail = 'x'", "DELETE FROM admin_log"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute(sql)
    assert len(log_lines(admin_api)) == 1
    root = Path(__file__).resolve().parents[1] / "app"
    for path in root.rglob("*.py"):
        text = path.read_text()
        assert not re.search(r"UPDATE\s+admin_log|DELETE\s+FROM\s+admin_log|DROP\s+TABLE\s+admin_log", text), path


def test_cli_refusals_are_logged(admin_api):
    assert run_cli("revoke-key", "999")[0] == 1
    assert run_cli("delete-site", "no-such-site", "--yes")[0] == 1
    assert run_cli("release-name", "www")[0] == 1
    lines = log_lines(admin_api)
    assert [(line["source"], line["action"], line["result"]) for line in lines] == [
        ("cli", "revoke-key", "refused"), ("cli", "delete-site", "refused"), ("cli", "release-name", "refused")]
    assert lines[0]["key_id"] == 999 and lines[1]["site_name"] == "no-such-site"


def test_log_page(admin_api, make_key, monkeypatch):
    key = make_key()
    site = create_site(admin_api, key)
    gone = create_site(admin_api, key, **{"index.html": "<title>Gone soon</title>"})
    signed_in(admin_api)
    run(admin_api, "delete-site", gone["id"])
    run_cli("revoke-key", str(key_id_of(admin_api, key)))
    page = admin_api.get("/admin/log").text
    assert '<nav class="admin-nav"' in page and 'href="/admin/log" aria-current="page"' in page
    assert page.index("revoke-key") < page.index("delete-site</td>")  # newest first
    assert f'href="/admin/keys/{key_id_of(admin_api, key)}"' in page  # the key still exists
    assert f'href="/admin/sites/{gone["id"]}"' not in page and "site " + gone["slug"] in page  # gone: no link
    only = admin_api.get("/admin/log", params={"action": "delete-site"}).text
    assert "delete-site</td>" in only and "revoke-key</td>" not in only
    monkeypatch.setattr(admin_actions.v, "PAGE_SIZE", 1)
    assert "1–1 of 2" in admin_api.get("/admin/log").text and site["slug"]


def test_log_entry_404(admin_api):
    signed_in(admin_api)
    for raw in ("0", "999", "x"):
        assert admin_api.get(f"/admin/log/{raw}").status_code == 404


def test_name_page(admin_api, make_key):
    key = make_key()
    site = create_site(admin_api, key)
    signed_in(admin_api)
    page = admin_api.get(f"/admin/names/{site['slug']}").text
    assert "Live site" in page and "/admin/act/" not in page  # taken: no release button
    run_cli("delete-site", site["slug"], "--yes")
    page = admin_api.get(f"/admin/names/{site['slug'].upper()}").text
    assert "everyone (an operator delete)" in page and "release-name" in page
    assert admin_api.get("/admin/names/never-used-name").status_code == 404


def test_actions_need_the_session_of_this_process(admin_settings, clock, fake_turnstile, admin_api, make_key):
    site = create_site(admin_api, make_key())
    signed_in(admin_api)
    token = token_of(start(admin_api, "delete-site", site["id"]).text)
    cookie = admin_api.cookies.get("ap_admin")
    with TestClient(create_api(admin_settings, clock=clock, turnstile=fake_turnstile)) as other:
        other.cookies.set("ap_admin", cookie)
        r = confirm(other, "delete-site", site["id"], token)
        assert 'action="/admin/login"' in r.text
    assert rows(admin_api, "SELECT 1 FROM sites")


def test_with_another_ip_header(admin_settings, clock, fake_turnstile, make_key):
    app = create_api(replace(admin_settings, client_ip_header=""), clock=clock, turnstile=fake_turnstile)
    with TestClient(app, base_url="http://localhost:8000") as client:
        site = create_site(client, make_key())
        assert login(client, headers={}).status_code == 303
        assert run(client, "delete-site", site["id"]).status_code == 303

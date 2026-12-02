"""/admin actions: the browser way to run the operator CLI commands.

Each action is one SiteService.op_* method, the same one its CLI command calls, so the
rules (holds, hold_from_owner, file removal, limits) exist once and every run writes one
admin_log line, whichever side ran it.

The flow (app/api/admin.py has the routes and the checks):
1. A "Danger zone" button on the item's detail page POSTs to /admin/act/{action}/{item}.
   That only shows the confirmation page below: nothing changes.
2. The confirmation page names the item, says what will happen and that it can't be
   undone, and asks for ADMIN_PASSWORD again. Cancel is the first, default choice.
3. Its form carries a one-time token bound to the session, the action and the item. On
   POST /admin/act/{action}/{item}/confirm with that token and the right password, the
   action runs once; a replay of the same form only says "already done".
4. Then a 303 to /admin/log/{id}: the log line, which says what changed.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime

from app.api import admin_views as v
from app.api.service import OperatorResult, SiteService
from app.names import RELEASE_DAYS, is_site_label
from app.storage import db
from app.storage.layout import SITE_ID_RE

esc = html.escape
SOURCE = "admin page"
ALL = "all"

ACTIONS = v.ACTIONS
assert set(ACTIONS) == set(db.LOG_ACTIONS)


def valid_item(action: str, item: str) -> bool:
    """The item's form for its action (checked before any lookup)."""
    kind = ACTIONS[action][0]
    if kind == "site":
        return bool(SITE_ID_RE.fullmatch(item))
    if kind == "key":
        return item.isdigit() and 1 <= int(item) <= 2**63 - 1
    if kind == "name":
        return is_site_label(item)
    return item == ALL


# What each action would do to its item, for the confirmation page


@dataclass(frozen=True)
class Subject:
    heading: str          # "Delete site summer-party?"
    facts: list[tuple[str, str]]
    effect: str           # trusted markup
    confirm: str          # the confirm button's label
    back: str             # Cancel goes here
    blocked: str = ""     # set: the rule refuses it already; no form, just this


def _connect(service: SiteService):
    return closing(db.connect(service.layout.db_path))


def _site(service: SiteService, now: datetime, site_id: str) -> Subject | None:
    with _connect(service) as conn:
        row = db.admin_site(conn, site_id, service.hold_start())
    if row is None:
        return None
    count, total = v._site_files(service, row["id"], int(row["version"]))
    old = int(row["old_names"])
    effect = (
        f"<p>Unpublishes <strong>{esc(row['slug'])}</strong> now: its address answers a plain 404 (no "
        f"“expired” notice), and its {count} files ({v.size(total)}) are deleted.</p>\n"
        f"<p>The name is held from every key for {RELEASE_DAYS} days, its owner’s too, so the same site "
        "can’t come straight back at the same address (Release the name to free it earlier).</p>\n"
        + (f"<p>Its {old} old name{'s' if old != 1 else ''} stop redirecting; they stay held.</p>\n" if old else "")
        + f"<p>Its owner, key {int(row['key_id'])}, keeps working: revoke it too if it should stop.</p>\n"
    )
    return Subject(
        f"Delete site {row['slug']}?",
        [("Site", v._site_link(row["id"], row["slug"])), ("Address", v._address(service, row["slug"])),
         ("Kind and state", v._site_state(row, now)),
         ("Owner key", v._key_link(row["key_id"], f'{row["key_id"]}: {row["key_name"]} ({row["current_kind"]})')),
         ("Created", v.when(row["created_at"], now))],
        effect, "Delete the site", f"/admin/sites/{row['id']}",
    )


def _key(service: SiteService, now: datetime, action: str, raw: str) -> Subject | None:
    key_id = int(raw)
    with _connect(service) as conn:
        row = db.admin_key(conn, key_id)
    if row is None:
        return None
    caps = service.key_limits(row["kind"])
    sites = int(row["sites"])
    facts = [("Key", v._key_link(key_id, f"{key_id}: {row['name']}")), ("Kind and state", v._key_state(row, now)),
             ("Sites", v._used(sites, caps["sites"])), ("Created", v.when(row["created_at"], now))]
    back = f"/admin/keys/{key_id}"
    if action == "revoke-key":
        return Subject(
            f"Revoke key {key_id}?", facts,
            f"<p>Key {key_id} stops working at once, even in the middle of an upload. Its {sites} sites stay "
            "live, and its email (if any) stays. There is no un-revoke.</p>\n",
            "Revoke the key", back,
            blocked=f"Key {key_id} was already revoked at {row['revoked_at']}." if row["revoked_at"] else "",
        )
    if action == "upgrade-key":
        standard = service.key_limits(db.KIND_STANDARD)
        return Subject(
            f"Upgrade key {key_id} to a standard key?", facts,
            f"<p>Key {key_id} becomes a standard key: up to {standard['sites']} sites, no update limit, and "
            f"the normal upload rules. Its {sites} sites are served without the trial restrictions at once. "
            "There is no way back to a kept key.</p>\n",
            "Upgrade the key", back,
            blocked="" if row["kind"] == db.KIND_KEPT else f"Only kept keys can be upgraded; key {key_id} is a {row['kind']} key.",
        )
    return Subject(
        f"Delete key {key_id} and its {sites} sites?", facts,
        f"<p>Deletes all {sites} sites of key {key_id} with their files (their addresses answer a plain 404), "
        "then the key’s record and its email. The key stops working.</p>\n"
        f"<p>Each site’s name is held for {RELEASE_DAYS} days; key ids are never reused, so in practice from "
        "every key. Renamed sites’ old names stop redirecting.</p>\n",
        "Delete the key and its sites", back,
    )


def _name(service: SiteService, now: datetime, name: str) -> Subject | None:
    with _connect(service) as conn:
        row = db.released_name(conn, name)
        taken = db.name_taken(conn, name)
    expired = service.layout.is_expired(name)
    moved = service.layout.read_moved(name)
    if row is None and not expired and moved is None and not taken:
        return None
    goes = []
    if row is not None:
        goes.append(f"its hold (until {v.when(service.hold_end(row['released_at']), now)}) ends")
    if expired:
        goes.append("its “this demo site has expired” notice goes (a plain 404 instead)")
    if moved is not None:
        goes.append(f"its redirect to {esc(moved[0])} stops")
    return Subject(
        f"Release the name {name} now?",
        [("Name", f'<a href="/admin/names/{esc(name)}">{esc(name)}</a>')],
        f"<p>Any key can take <strong>{esc(name)}</strong> now: " + ", ".join(goes) + ".</p>\n",
        "Release the name", f"/admin/names/{name}",
        blocked=f"A live site is named {name}; delete it first." if taken else "",
    )


def _trials(service: SiteService, now: datetime) -> Subject:
    with _connect(service) as conn:
        keys, sites = db.count_valid_trial_keys(conn, db.iso(now))
    return Subject(
        "Revoke every valid trial key?",
        [("Valid trial keys now", str(keys)), ("Their sites", str(sites))],
        f"<p>Revokes the {keys} trial keys still valid now and shows their {sites} sites as expired at once; "
        "the purger deletes their files on its next run. Kept and standard keys are not touched.</p>\n"
        '<p class="error"><strong>New visitors can still get trial keys.</strong> That stops only when '
        "<code>TURNSTILE_SECRET_KEY</code> is emptied in <code>.env</code> and the api is restarted "
        "(deploy/RUNBOOK.md, “Abuse reports”).</p>\n",
        "Revoke all valid trial keys", "/admin/temporary",
    )


def subject(service: SiteService, now: datetime, action: str, item: str) -> Subject | None:
    """What the action would do to the item now, or None if the item doesn't exist."""
    kind = ACTIONS[action][0]
    if kind == "site":
        return _site(service, now, item)
    if kind == "key":
        return _key(service, now, action, item)
    if kind == "name":
        return _name(service, now, item)
    return _trials(service, now)


def confirm_body(service: SiteService, now: datetime, action: str, item: str, token: str,
                 error: str = "") -> str | None:
    s = subject(service, now, action, item)
    if s is None:
        return None
    note = f'<p class="error" role="alert">{esc(error)}</p>\n' if error else ""
    if s.blocked:
        form = (f'<p class="error" role="alert">{esc(s.blocked)} Nothing to do.</p>\n'
                f'<p><a class="button" href="{esc(s.back)}">Back</a></p>\n')
    else:
        form = (
            f'<form class="admin-confirm" method="post" action="/admin/act/{esc(action)}/{esc(item)}/confirm">\n'
            f'<input type="hidden" name="token" value="{esc(token)}">\n'
            '<label for="password">Admin password, to confirm</label>\n'
            '<input id="password" name="password" type="password" autocomplete="current-password" required>\n'
            f"{note}"
            '<div class="actions">\n'
            f'<a class="button" href="{esc(s.back)}" autofocus>Cancel</a>\n'
            f'<button type="submit" class="danger">{esc(s.confirm)}</button>\n'
            "</div>\n</form>\n"
        )
    return (
        '<section class="admin">\n'
        + v.head("Confirm", f"Nothing has changed yet. {v.times_hint(now)}.", "")
        + '<div class="card">\n'
        f"<h2>{esc(s.heading)}</h2>\n"
        + v.facts(s.facts)
        + s.effect
        + "<p><strong>This can’t be undone.</strong></p>\n"
        + form
        + "</div>\n</section>"
    )


# Running it


def run(service: SiteService, action: str, item: str, nonce_hash: str) -> OperatorResult:
    """The op_* method of the action's CLI command, from the admin page."""
    if action == "delete-site":
        with _connect(service) as conn:
            row = db.admin_site(conn, item, service.hold_start())
        if row is None:
            return service.log_refused(SOURCE, action, "missing", "no site with this id: it was deleted meanwhile",
                                       site_id=item)
        return service.op_delete_site(row["slug"], source=SOURCE, nonce_hash=nonce_hash)
    ops: dict[str, Callable[[], OperatorResult]] = {
        "revoke-key": lambda: service.op_revoke_key(int(item), source=SOURCE, nonce_hash=nonce_hash),
        "delete-key": lambda: service.op_delete_key(int(item), source=SOURCE, nonce_hash=nonce_hash),
        "upgrade-key": lambda: service.op_upgrade_key(int(item), source=SOURCE, nonce_hash=nonce_hash),
        "release-name": lambda: service.op_release_name(item, source=SOURCE, nonce_hash=nonce_hash),
        "trial-disable": lambda: service.op_disable_trials(source=SOURCE, nonce_hash=nonce_hash),
    }
    return ops[action]()


def log_item(action: str, item: str) -> dict[str, object]:
    """The log columns naming an item (for refusals before the action runs)."""
    kind = ACTIONS[action][0]
    if kind == "site":
        return {"site_id": item}
    if kind == "key":
        return {"key_id": int(item)}
    if kind == "name":
        return {"name": item}
    return {}

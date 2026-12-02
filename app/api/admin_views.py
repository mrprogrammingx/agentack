"""The /admin lists and detail pages: sites, temporary (trial) sites, keys and names.

Read-only. Every number comes from the DB (app/storage/db.py, admin_* queries) or the data
layout (app/storage/layout.py); every rule (limits, name holds, file sizes) comes from the
same SiteService methods the API and the CLI use, never a copy. Pages are plain HTML with
GET forms, so they work under the admin CSP, which allows no scripts at all.

Never shown: API keys, key hashes, IP hashes, session tokens, secrets. Emails appear only on
the key pages (README "Admin page"; the Privacy page says the operator can see them).
"""

from __future__ import annotations

import html
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from app.api.purge import MARKER_DAYS
from app.api.service import SiteService
from app.names import RELEASE_DAYS
from app.storage import db
from app.storage.layout import SITE_ID_RE

PAGE_SIZE = 50
MAX_PAGE = 10_000
MAX_QUERY = 80
MAX_FILES_SHOWN = 200
ISO = "%Y-%m-%dT%H:%M:%SZ"

SECTIONS = (
    ("/admin", "Overview"),
    ("/admin/sites", "Sites"),
    ("/admin/temporary", "Temporary sites"),
    ("/admin/keys", "Keys"),
    ("/admin/names", "Names"),
)

esc = html.escape


# Formatting


def size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def _parse(stamp: str) -> datetime | None:
    try:
        return datetime.strptime(stamp, ISO).replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def relative(moment: datetime, now: datetime) -> str:
    """"in 23 min", "3 h ago", "in 2 days"."""
    seconds = (moment - now).total_seconds()
    gap = abs(seconds)
    if gap < 60:
        return "now"
    if gap < 3600:
        words = f"{int(gap // 60)} min"
    elif gap < 48 * 3600:
        hours, minutes = int(gap // 3600), int(gap % 3600 // 60)
        words = f"{hours} h {minutes} min" if hours < 10 and minutes else f"{hours} h"
    else:
        words = f"{int(gap // 86400)} days"
    return f"in {words}" if seconds > 0 else f"{words} ago"


def when(stamp: str | None, now: datetime) -> str:
    """A UTC time with a relative hint, or a dash."""
    if not stamp:
        return '<span class="hint">–</span>'
    moment = _parse(stamp)
    if moment is None:
        return esc(stamp)
    return (
        f'<time datetime="{esc(stamp)}">{esc(stamp[:16].replace("T", " "))} UTC</time>'
        f' <span class="hint">{relative(moment, now)}</span>'
    )


def _when_ts(timestamp: float, now: datetime) -> str:
    return when(db.iso(datetime.fromtimestamp(timestamp, UTC)), now)


def _used(used: int, limit: int | None) -> str:
    return f"{used} / {limit}" if limit is not None else f"{used} <span class=\"hint\">(no limit)</span>"


def _badge(text: str, tone: str = "") -> str:
    return f'<span class="admin-badge{" admin-badge-" + tone if tone else ""}">{esc(text)}</span>'


def _site_link(site_id: str, slug: str) -> str:
    return f'<a href="/admin/sites/{esc(site_id)}">{esc(slug)}</a>'


def _key_link(key_id: int, label: str | None = None) -> str:
    return f'<a href="/admin/keys/{int(key_id)}">{esc(label or f"key {key_id}")}</a>'


def _address(service: SiteService, slug: str) -> str:
    url = service.site_url(slug)
    return f'<a href="{esc(url)}" rel="noreferrer">{esc(url)}</a>'


# Page parts


def head(title: str, hint: str, active: str) -> str:
    current = ' aria-current="page"'
    links = "".join(
        f'<a href="{path}"{current if path == active else ""}>{esc(label)}</a>' for path, label in SECTIONS
    )
    return (
        '<div class="admin-head">\n'
        f"<div><h1>{esc(title)}</h1>\n"
        f'<p class="hint">{hint}</p></div>\n'
        '<form method="post" action="/admin/logout"><button type="submit" class="secondary">Sign out</button></form>\n'
        "</div>\n"
        f'<nav class="admin-nav" aria-label="Admin sections">{links}</nav>\n'
    )


def table(headers: list[str], rows: list[list[str]], empty: str) -> str:
    """Cells are trusted markup: callers escape what they put in."""
    if not rows:
        return f'<p class="hint">{esc(empty)}</p>\n'
    head_row = "".join(f'<th scope="col">{esc(h)}</th>' for h in headers)
    body = "\n".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return (
        f'<div class="table-wrap"><table class="admin-table">\n<thead><tr>{head_row}</tr></thead>\n'
        f"<tbody>\n{body}\n</tbody></table></div>\n"
    )


def facts(items: list[tuple[str, str]]) -> str:
    return '<dl class="admin-facts">\n' + "\n".join(
        f"<dt>{esc(label)}</dt><dd>{value}</dd>" for label, value in items
    ) + "\n</dl>\n"


def _select(name: str, label: str, options: list[tuple[str, str]], current: str) -> str:
    opts = "".join(
        f'<option value="{esc(value)}"{" selected" if value == current else ""}>{esc(text)}</option>'
        for value, text in options
    )
    return f'<label>{esc(label)} <select name="{esc(name)}">{opts}</select></label>'


def filters(path: str, query: str, search_label: str, selects: list[str]) -> str:
    return (
        f'<form class="admin-filters" method="get" action="{esc(path)}">\n'
        f'<label>{esc(search_label)} <input type="search" name="q" value="{esc(query)}" maxlength="{MAX_QUERY}"></label>\n'
        + "\n".join(selects)
        + '\n<button type="submit">Apply</button>\n'
        f'<a href="{esc(path)}">Clear</a>\n'
        "</form>\n"
    )


def pager(path: str, params: dict[str, str], page: int, total: int, page_param: str = "page") -> str:
    pages = max(1, -(-total // PAGE_SIZE))
    first = (page - 1) * PAGE_SIZE + 1 if total else 0
    last = min(page * PAGE_SIZE, total)

    def link(n: int, text: str, rel: str) -> str:
        query = urlencode({**{k: v for k, v in params.items() if v}, page_param: str(n)})
        return f'<a href="{esc(path)}?{esc(query)}" rel="{rel}">{text}</a>'

    parts = [f"{first}–{last} of {total}"]
    if page > 1:
        parts.insert(0, link(page - 1, "← Previous", "prev"))
    if page < pages:
        parts.append(link(page + 1, "Next →", "next"))
    return f'<p class="admin-pager">{" · ".join(parts)}</p>\n'


# Request parameters: anything unexpected falls back to the default.


def param(params: Mapping[str, str], name: str, allowed: tuple[str, ...] | None = None) -> str:
    value = str(params.get(name, "")).strip()[:MAX_QUERY]
    if allowed is not None and value not in allowed:
        return ""
    return value


def page_number(params: Mapping[str, str], name: str = "page") -> int:
    raw = str(params.get(name, ""))
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= MAX_PAGE else 1


def _connect(service: SiteService):
    return closing(db.connect(service.layout.db_path))


# Sites


def _site_files(service: SiteService, site_id: str, version: int) -> tuple[int, int]:
    files = service.list_files(site_id, version)
    return len(files), sum(f["size"] for f in files)


def _site_state(row, now: datetime) -> str:
    """Badges for what is going on with a site (from its key and its old names)."""
    badges = [_badge(row["key_kind"], row["key_kind"])]
    stamp = db.iso(now)
    if row["revoked_at"]:
        badges.append(_badge("key revoked", "warn"))
    if row["key_kind"] == db.KIND_TRIAL and row["expires_at"] and row["expires_at"] <= stamp:
        badges.append(_badge("expired, waiting for the purge", "warn"))
    if row["old_names"]:
        badges.append(_badge(f"renamed ({row['old_names']} old name{'s' if row['old_names'] != 1 else ''})"))
    return " ".join(badges)


def _site_row(service: SiteService, row, now: datetime, *, with_key: bool = True) -> list[str]:
    count, total = _site_files(service, row["id"], int(row["version"]))
    cells = [
        _site_link(row["id"], row["slug"]),
        _address(service, row["slug"]),
        _site_state(row, now),
    ]
    if with_key:
        cells.append(_key_link(row["key_id"], f'{row["key_id"]} ({row["current_kind"]})'))
    cells += [
        str(row["version"]),
        f"{count} · {size(total)}",
        when(row["created_at"], now),
        when(row["updated_at"], now),
        when(row["expires_at"], now) if row["key_kind"] == db.KIND_TRIAL else '<span class="hint">–</span>',
    ]
    return cells


_SITE_HEADERS = ["Name", "Address", "Kind and state", "Owner key", "Version", "Files · size", "Created", "Updated",
                 "Trial expires"]


def sites_body(service: SiteService, now: datetime, params: Mapping[str, str]) -> str:
    q = param(params, "q")
    kind = param(params, "kind", db.KINDS)
    sort = param(params, "sort", tuple(db.SITE_SORTS)) or "updated"
    renamed = param(params, "renamed", ("1",))
    key = param(params, "key")
    key = key if key.isdigit() and int(key) <= 2**63 - 1 else ""
    page = page_number(params)
    with _connect(service) as conn:
        total, rows = db.admin_sites(
            conn, hold_start=service.hold_start(), q=q, kind=kind, renamed=bool(renamed),
            key_id=int(key) if key else None, sort=sort, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE,
        )
    selects = [
        _select("kind", "Kind", [("", "All kinds"), *((k, k) for k in db.KINDS)], kind),
        _select("renamed", "Renamed", [("", "Any"), ("1", "With old names")], renamed),
        _select("sort", "Sort", [("updated", "Last updated"), ("created", "Newest"), ("oldest", "Oldest"),
                                 ("name", "Name"), ("version", "Most versions")], sort),
    ]
    current = {"q": q, "kind": kind, "renamed": renamed, "key": key, "sort": sort}
    selects.insert(0, f'<label>Key id <input type="text" inputmode="numeric" name="key" value="{esc(key)}" '
                      'maxlength="19" size="8"></label>')
    return (
        '<section class="admin">\n'
        + head("Sites", f"Every live site. Times in UTC, as of {esc(db.iso(now))}.", "/admin/sites")
        + filters("/admin/sites", q, "Name or site id", selects)
        + table(_SITE_HEADERS, [_site_row(service, r, now) for r in rows], "No sites match.")
        + pager("/admin/sites", current, page, total)
        + '<p class="hint">Files and size are those of the live version, read from disk for the sites on '
        "this page; that is why the list can't be sorted by size. Purged trial sites are under "
        '<a href="/admin/temporary">Temporary sites</a>, deleted and renamed names under '
        '<a href="/admin/names">Names</a>.</p>\n'
        "</section>"
    )


def site_body(service: SiteService, now: datetime, site_id: str) -> str | None:
    if not SITE_ID_RE.fullmatch(site_id):
        return None
    hold_start = service.hold_start()
    with _connect(service) as conn:
        row = db.admin_site(conn, site_id, hold_start)
        if row is None:
            return None
        old = db.moved_from(conn, site_id, hold_start)
    files = service.list_files(row["id"], int(row["version"]))
    marker = service.layout.read_trial(row["slug"])
    layout_versions = service.layout.list_versions(row["id"])
    old_rows = []
    for r in old:
        moved = service.layout.read_moved(r["name"])
        redirect = (
            f'to {esc(moved[0])} until {when(moved[1], now)}' if moved else '<span class="hint">no redirect file</span>'
        )
        old_rows.append([esc(r["name"]), when(r["released_at"], now), when(service.hold_end(r["released_at"]), now), redirect])
    shown = files[:MAX_FILES_SHOWN]
    file_rows = [[f'<code>{esc(f["path"])}</code>', size(int(f["size"]))] for f in shown]
    more = (
        f'<p class="hint">Showing {len(shown)} of {len(files)} files.</p>\n' if len(files) > len(shown) else ""
    )
    marker_text = {
        None: "none (served as a standard site)",
        "kept": "kept (trial restrictions, no banner, no expiry)",
    }.get(marker, f"trial, expires {marker}" if marker else "")
    return (
        '<section class="admin">\n'
        + head(f"Site {row['slug']}", f"Site id <code>{esc(row['id'])}</code>. Times in UTC.", "/admin/sites")
        + facts([
            ("Address", _address(service, row["slug"])),
            ("Kind and state", _site_state(row, now)),
            ("Owner key", _key_link(row["key_id"], f'{row["key_id"]}: {row["key_name"]} ({row["current_kind"]})')),
            ("Live version", f'v{int(row["version"])} (versions on disk: {", ".join(f"v{v}" for v in layout_versions) or "none"})'),
            ("Files", f"{len(files)} · {size(sum(int(f['size']) for f in files))}"),
            ("Created", when(row["created_at"], now)),
            ("Updated", when(row["updated_at"], now)),
            ("Trial expires", when(row["expires_at"], now) if row["key_kind"] == db.KIND_TRIAL else "–"),
            ("Trial marker on disk", esc(marker_text)),
        ])
        + "<h2>Old names</h2>\n"
        + table(["Old name", "Renamed", "Hold ends", "Redirect"], old_rows, "Never renamed, or its old names' holds have ended.")
        + "<h2>Files</h2>\n"
        + table(["Path", "Size"], file_rows, "No files on disk for the live version.")
        + more
        + "</section>"
    )


# Temporary (trial) sites


def temporary_body(service: SiteService, now: datetime, params: Mapping[str, str]) -> str:
    page = page_number(params)
    purged_page = page_number(params, "ppage")
    limits = service.trial_limits
    caps = service.key_limits(db.KIND_TRIAL)
    with _connect(service) as conn:
        total, rows = db.admin_trial_sites(
            conn, hold_start=service.hold_start(), limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE
        )
    live = []
    for r in rows:
        expires = _parse(r["expires_at"]) if r["expires_at"] else None
        left = (
            _badge("expired, waiting for the purge", "warn") if expires and expires <= now
            else esc(relative(expires, now).removeprefix("in ")) if expires else "–"
        )
        live.append([
            _site_link(r["id"], r["slug"]),
            _address(service, r["slug"]),
            when(r["expires_at"], now),
            left,
            _key_link(r["key_id"]) + (" " + _badge("revoked", "warn") if r["revoked_at"] else ""),
            _used(int(r["key_sites"]), caps["sites"]),
            _used(int(r["update_count"]), caps["updates"]),
            when(r["created_at"], now),
        ])
    markers = service.layout.expired_entries()
    start = (purged_page - 1) * PAGE_SIZE
    purged = [
        [esc(name), _when_ts(stamp, now), _when_ts(stamp + MARKER_DAYS * 86400, now)]
        for name, stamp in markers[start:start + PAGE_SIZE]
    ]
    return (
        '<section class="admin">\n'
        + head("Temporary sites", f"Free trial sites, soonest expiry first. Times in UTC, as of {esc(db.iso(now))}.",
               "/admin/temporary")
        + f'<p class="hint">Every trial key may have {limits.max_sites} sites and {limits.max_updates} updates; each '
        f"site up to {limits.max_files} files, {size(limits.max_file_bytes)} per file and "
        f"{size(limits.max_site_bytes)} in all.</p>\n"
        + table(["Name", "Address", "Expires", "Time left", "Key", "Key's sites", "Key's updates", "Created"], live,
                "No trial sites live now.")
        + pager("/admin/temporary", {"ppage": str(purged_page) if purged_page > 1 else ""}, page, total)
        + "<h2>Recently purged</h2>\n"
        f'<p class="hint">Trial sites the purge deleted. Their address says “expired” for {MARKER_DAYS} days, '
        "then the marker is removed.</p>\n"
        + table(["Name", "Purged", "Marker removed"], purged, f"No trial site purged in the last {MARKER_DAYS} days.")
        + pager("/admin/temporary", {"page": str(page) if page > 1 else ""}, purged_page, len(markers), "ppage")
        + "</section>"
    )


# Keys


def _key_state(row, now: datetime) -> str:
    badges = [_badge(row["kind"], row["kind"])]
    if row["revoked_at"]:
        badges.append(_badge("revoked", "warn"))
    elif row["expires_at"] and row["expires_at"] <= db.iso(now):
        badges.append(_badge("expired", "warn"))
    else:
        badges.append(_badge("active", "ok"))
    if row["purged_at"]:
        badges.append(_badge("purged"))
    return " ".join(badges)


def _key_cells(service: SiteService, row, now: datetime) -> list[str]:
    caps = service.key_limits(row["kind"])
    return [
        _key_link(row["id"], str(row["id"])),
        esc(row["name"]),
        _key_state(row, now),
        esc(row["email"]) if row["email"] else '<span class="hint">–</span>',
        when(row["created_at"], now),
        when(row["expires_at"], now),
        when(row["revoked_at"], now),
        when(row["kept_at"], now),
        _used(int(row["sites"]), caps["sites"]),
        _used(int(row["update_count"]), caps["updates"]),
        str(int(row["publish_count"])),
    ]


_KEY_HEADERS = ["ID", "Name", "Kind and state", "Email", "Created", "Expires", "Revoked", "Kept", "Sites",
                "Updates", "Publishes"]


def keys_body(service: SiteService, now: datetime, params: Mapping[str, str]) -> str:
    q = param(params, "q")
    kind = param(params, "kind", db.KINDS)
    state = param(params, "state", db.KEY_STATES)
    sort = param(params, "sort", tuple(db.KEY_SORTS)) or "newest"
    page = page_number(params)
    with _connect(service) as conn:
        total, rows = db.admin_keys(
            conn, now=db.iso(now), q=q, kind=kind, state=state, sort=sort, limit=PAGE_SIZE,
            offset=(page - 1) * PAGE_SIZE,
        )
    selects = [
        _select("kind", "Kind", [("", "All kinds"), *((k, k) for k in db.KINDS)], kind),
        _select("state", "State", [("", "Any"), *((s, s) for s in db.KEY_STATES)], state),
        _select("sort", "Sort", [("newest", "Newest"), ("oldest", "Oldest"), ("expires", "Expires soonest"),
                                 ("publishes", "Most publishes"), ("updates", "Most updates"), ("name", "Name")], sort),
    ]
    current = {"q": q, "kind": kind, "state": state, "sort": sort}
    return (
        '<section class="admin">\n'
        + head("Keys", "Every API key: its record, never the key itself. Emails are personal data: "
               "use them only to answer or contact the person.", "/admin/keys")
        + filters("/admin/keys", q, "Key id, name or email", selects)
        + table(_KEY_HEADERS, [_key_cells(service, r, now) for r in rows], "No keys match.")
        + pager("/admin/keys", current, page, total)
        + '<p class="hint">Publishes count new sites, updates count new versions (a kept or rotated key carries '
        "the counts over). Sites and updates show the key's limits.</p>\n"
        "</section>"
    )


def key_body(service: SiteService, now: datetime, raw_id: str) -> str | None:
    if not raw_id.isdigit() or not 1 <= int(raw_id) <= 2**63 - 1:
        return None
    key_id = int(raw_id)
    hold_start = service.hold_start()
    with _connect(service) as conn:
        row = db.admin_key(conn, key_id)
        if row is None:
            return None
        sites = db.admin_key_sites(conn, key_id, hold_start)
    caps = service.key_limits(row["kind"])
    return (
        '<section class="admin">\n'
        + head(f"Key {key_id}", "The key's record, never the key itself. Times in UTC.", "/admin/keys")
        + facts([
            ("Name", esc(row["name"])),
            ("Kind and state", _key_state(row, now)),
            ("Email", esc(row["email"]) if row["email"] else "–"),
            ("Email verified", when(row["email_verified_at"], now)),
            ("Created", when(row["created_at"], now)),
            ("Expires", when(row["expires_at"], now)),
            ("Revoked", when(row["revoked_at"], now)),
            ("Kept", when(row["kept_at"], now)),
            ("Purged", when(row["purged_at"], now)),
            ("Sites", _used(int(row["sites"]), caps["sites"])),
            ("Updates", _used(int(row["update_count"]), caps["updates"])),
            ("Publishes", str(int(row["publish_count"]))),
        ])
        + f'<h2>Its sites</h2>\n<p class="hint"><a href="/admin/sites?key={key_id}">Open in the sites list</a></p>\n'
        + table([h for h in _SITE_HEADERS if h != "Owner key"],
                [_site_row(service, r, now, with_key=False) for r in sites], "This key has no sites.")
        + "</section>"
    )


# Names


def _name_cells(service: SiteService, row, now: datetime, hold_start: str) -> list[str]:
    held = row["released_at"] > hold_start
    if row["key_id"] is None:
        held_from = "everyone (an operator delete)"
    else:
        held_from = "everyone but " + _key_link(row["key_id"])
    if row["moved_site"] and row["moved_to"]:
        what = "renamed to " + _site_link(row["moved_site"], row["moved_to"])
        moved = service.layout.read_moved(row["name"])
        redirect = f"until {when(moved[1], now)}" if moved and held else '<span class="hint">none</span>'
    else:
        what = "deleted site" if not row["moved_site"] else "renamed site, since deleted"
        redirect = '<span class="hint">none</span>'
    return [
        esc(row["name"]),
        what,
        when(row["released_at"], now),
        when(service.hold_end(row["released_at"]), now),
        (_badge("held", "warn") + " from " + held_from) if held else _badge("free", "ok"),
        redirect,
    ]


_NAME_HEADERS = ["Name", "What happened", "Released", "Hold ends", "State", "Redirect"]


def names_body(service: SiteService, now: datetime, params: Mapping[str, str]) -> str:
    q = param(params, "q")
    state = param(params, "state", db.NAME_STATES)
    kind = param(params, "kind", db.NAME_KINDS)
    sort = param(params, "sort", tuple(db.NAME_SORTS)) or "newest"
    page = page_number(params)
    hold_start = service.hold_start()
    with _connect(service) as conn:
        total, rows = db.admin_names(
            conn, hold_start=hold_start, q=q, state=state, kind=kind, sort=sort, limit=PAGE_SIZE,
            offset=(page - 1) * PAGE_SIZE,
        )
        _, renames = db.admin_names(conn, hold_start=hold_start, kind="renamed", sort="newest", limit=10)
    selects = [
        _select("state", "State", [("", "Any"), ("held", "Held now"), ("over", "Hold ended")], state),
        _select("kind", "Kind", [("", "Any"), ("renamed", "Renamed"), ("deleted", "Deleted")], kind),
        _select("sort", "Sort", [("newest", "Newest"), ("oldest", "Oldest"), ("name", "Name")], sort),
    ]
    current = {"q": q, "state": state, "kind": kind, "sort": sort}
    return (
        '<section class="admin">\n'
        + head("Names", f"Names of deleted and renamed sites. A name is held for {RELEASE_DAYS} days: only the key that "
               "gave it up can take it back meanwhile (after an operator delete, nobody can).", "/admin/names")
        + "<h2>Latest renames</h2>\n"
        + table(_NAME_HEADERS, [_name_cells(service, r, now, hold_start) for r in renames], "No renames on record.")
        + "<h2>Released names</h2>\n"
        + filters("/admin/names", q, "Name", selects)
        + table(_NAME_HEADERS, [_name_cells(service, r, now, hold_start) for r in rows], "No names match.")
        + pager("/admin/names", current, page, total)
        + '<p class="hint">A name leaves this list when a site takes it again, or when the operator releases it early '
        "(<code>agentack release-name</code>).</p>\n"
        "</section>"
    )


def missing(what: str) -> str:
    return (
        '<section class="admin">\n'
        + head("Not found", f"No {esc(what)} with this id. It may have been deleted.", "")
        + "</section>"
    )

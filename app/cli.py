"""agentack CLI: create, list and revoke API keys, count how trial keys are used, and
purge the sites of expired trial keys.

It opens the SQLite DB directly, so it must run in the same OS and kernel as the API
(see "Auth" in DESIGN.md). If the DB doesn't exist yet, it creates it with the schema.
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta

from app.applog import show_app_logs
from app.config import get_settings
from app.storage import db
from app.names import RELEASE_DAYS, is_site_label
from app.storage.layout import Layout

logger = logging.getLogger("agentack.purge")


def _parse_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise argparse.ArgumentTypeError("name must not be empty")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in name):
        raise argparse.ArgumentTypeError("name must not contain control characters")
    return name


def _parse_key_id(value: str) -> int:
    try:
        key_id = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid key id: {value!r}") from None
    if not 1 <= key_id <= 2**63 - 1:  # SQLite INTEGER range
        raise argparse.ArgumentTypeError(f"invalid key id: {value!r}")
    return key_id


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentack", description="Manage AgenTack API keys.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    create = commands.add_parser("create-key", help="create a key and print it once")
    create.add_argument("--name", required=True, type=_parse_name, help="label for the key")

    commands.add_parser("list-keys", help="list keys (never prints keys or hashes)")

    revoke = commands.add_parser("revoke-key", help="revoke a key immediately")
    revoke.add_argument("key_id", type=_parse_key_id, metavar="KEY_ID", help="id shown by list-keys")

    stats = commands.add_parser(
        "trial-stats", help="count trial keys and what they published (counts only, no personal data)"
    )
    stats.add_argument("--json", action="store_true", help="print one JSON object")

    purge = commands.add_parser(
        "purge-expired", help="delete every site of every expired trial key, then mark the key purged"
    )
    mode = purge.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="only list what would be deleted")
    mode.add_argument(
        "--loop", action="store_true", help="run every PURGE_INTERVAL_SECONDS until stopped (the purger service)"
    )

    disable = commands.add_parser(
        "trial-disable", help="emergency stop: revoke every valid trial key and show its sites as expired now"
    )
    disable.add_argument("--yes", action="store_true", help="required: confirms the emergency stop")

    upgrade = commands.add_parser("upgrade-key", help="make a kept key standard (lifts the trial restrictions)")
    upgrade.add_argument("key_id", type=_parse_key_id, metavar="KEY_ID", help="id shown by list-kept")

    commands.add_parser("list-kept", help="kept keys with their email and site count (personal data)")

    delete_key = commands.add_parser("delete-key", help="delete a key, all its sites and its email")
    delete_key.add_argument("key_id", type=_parse_key_id, metavar="KEY_ID", help="id shown by list-keys")
    delete_key.add_argument("--yes", action="store_true", help="required: confirms the deletion")

    info = commands.add_parser("site-info", help="show which key owns a site (by name), for abuse reports")
    info.add_argument("slug", metavar="NAME", help=_NAME_HELP)

    delete = commands.add_parser("delete-site", help="delete any site by name, at once (abuse reports)")
    delete.add_argument("slug", metavar="NAME", help=_NAME_HELP)
    delete.add_argument("--yes", action="store_true", help="required: confirms the deletion")

    release = commands.add_parser(
        "release-name", help="let anyone take the name of a deleted site now, not after 90 days"
    )
    release.add_argument("name", metavar="NAME", help="the deleted site's name")
    return parser


# A site's name: an old 16-character slug or a chosen name (app/names.py).
_NAME_HELP = "the site's name (its address's first label, or the part after /s/)"


def _create_key(conn, name: str) -> int:
    key = db.generate_key()
    db.begin(conn)
    try:
        key_id = db.create_key(conn, name, db.hash_key(key), db.utc_now())
        db.commit(conn)
    except BaseException:
        db.rollback(conn)
        raise
    print(f"Created key {key_id} ({name}).")
    print("This is the only time the key is shown. Store it now:")
    print(key)
    return 0


def _list_keys(conn) -> int:
    rows = db.list_keys(conn)
    if not rows:
        print("No keys.")
        return 0
    table = [("ID", "NAME", "KIND", "CREATED_AT", "EXPIRES_AT", "REVOKED_AT")]
    table += [
        (str(r["id"]), r["name"], r["kind"], r["created_at"], r["expires_at"] or "-", r["revoked_at"] or "-")
        for r in rows
    ]
    widths = [max(len(row[i]) for row in table) for i in range(len(table[0]))]
    for row in table:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    return 0


def _revoke_key(conn, key_id: int) -> int:
    db.begin(conn)
    try:
        row = db.get_key(conn, key_id)
        if row is None:
            db.rollback(conn)
            print(f"error: no key with id {key_id}", file=sys.stderr)
            return 1
        if row["revoked_at"] is not None:
            db.rollback(conn)
            print(f"Key {key_id} was already revoked at {row['revoked_at']}.")
            return 0
        db.revoke_key(conn, key_id, db.utc_now())
        db.commit(conn)
    except BaseException:
        db.rollback(conn)
        raise
    print(f"Revoked key {key_id} ({row['name']}).")
    return 0


_STATS_LINES = db.TRIAL_STATS_LABELS


def _trial_stats(conn, as_json: bool) -> int:
    stats = db.trial_stats(conn, datetime.now(UTC))
    if as_json:
        print(json.dumps(stats, sort_keys=True))
        return 0
    width = max(len(label) for _, label in _STATS_LINES)
    for name, label in _STATS_LINES:
        print(f"{label.ljust(width)}  {stats[name]}")
    for prefix, total in (("rejected_", "rejected_total"), ("keep_rejected_", "keep_rejected_total")):
        for name in sorted(k for k in stats if k.startswith(prefix) and k != total):
            print(f"{(prefix.rstrip('_') + ': ' + name.removeprefix(prefix)).ljust(width)}  {stats[name]}")
    return 0


def _purge_service():
    from app.api.service import SiteService  # the API's delete code; imported only here

    settings = get_settings()
    return SiteService(Layout(settings.data_dir), settings.sites_base_url, sites_domain=settings.sites_domain)


def _purge_once(dry_run: bool) -> int:
    from app.api.purge import purge_expired

    report = purge_expired(_purge_service(), dry_run=dry_run)
    if dry_run:
        if not report.planned:
            print("Nothing to purge.")
        for key in report.planned:
            slugs = ", ".join(key.slugs) if key.slugs else "no sites"
            print(f"Would purge trial key {key.key_id} (expired {key.expires_at}): {slugs}")
        return 0
    print(
        f"Purged {report.keys_purged} trial keys, deleted {report.sites_deleted} sites, "
        f"freed {report.bytes_freed} bytes, {report.failures} failures."
    )
    return 1 if report.failures else 0


def _purge_loop(interval: int) -> int:
    from app.api.purge import purge_expired

    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    service = _purge_service()
    logger.info("purger: running every %d seconds", interval)
    while not stop.is_set():
        try:
            purge_expired(service)
        except Exception:
            logger.exception("purger: run failed; trying again next interval")
        stop.wait(interval)
    logger.info("purger: stopped")
    return 0


def _upgrade_key(key_id: int) -> int:
    try:
        sites = _purge_service().upgrade_key(key_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Key {key_id} is now a standard key; trial restrictions lifted from it and its {sites} sites.")
    return 0


def _list_kept(conn) -> int:
    rows = db.list_kept(conn)
    if not rows:
        print("No kept keys.")
        return 0
    table = [("ID", "EMAIL", "KEPT_AT", "SITES", "REVOKED_AT")]
    table += [(str(r["id"]), r["email"] or "-", r["kept_at"] or "-", str(r["sites"]), r["revoked_at"] or "-") for r in rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(table[0]))]
    for row in table:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    return 0


def _delete_key(key_id: int, yes: bool) -> int:
    if not yes:
        print(f"This deletes key {key_id}, all its sites and its email. Run again with --yes.", file=sys.stderr)
        return 2
    sites = _purge_service().delete_key(key_id)
    if sites is None:
        print(f"error: no key with id {key_id}", file=sys.stderr)
        return 1
    print(f"Deleted key {key_id}, its {sites} sites and its email.")
    return 0


def _trial_disable(yes: bool) -> int:
    if not yes:
        print("This revokes every valid trial key and takes their sites down. Run again with --yes.", file=sys.stderr)
        return 2
    keys, sites = _purge_service().disable_trials()
    print(f"Revoked {keys} trial keys; {sites} sites now show as expired. The purger deletes their files next run.")
    print("New trial keys are still issued until TURNSTILE_SECRET_KEY is emptied and the API restarted.")
    return 0


def _site_info(conn, slug: str) -> int:
    slug = slug.strip().lower()
    row = db.get_site_by_slug(conn, slug) if is_site_label(slug) else None
    if row is None:
        since = db.iso(datetime.now(UTC) - timedelta(days=RELEASE_DAYS))
        moved = db.moved_to(conn, slug, since) if is_site_label(slug) else None
        if moved is not None:
            # A renamed site's old name still redirects: the site is under its new name.
            print(f"error: no live site named {slug!r}; it was renamed to {moved['slug']!r}", file=sys.stderr)
        else:
            print(f"error: no live site named {slug!r}", file=sys.stderr)
        return 1
    print(f"Site {row['id']} (name {row['slug']}), created {row['created_at']}")
    print(f"Owned by key {row['key_id']} ({row['key_name']}), kind {row['current_kind']}")
    return 0


def _delete_site(slug: str, yes: bool) -> int:
    if not yes:
        print(f"This deletes site {slug!r} and its files at once. Run again with --yes.", file=sys.stderr)
        return 2
    slug = slug.strip().lower()
    row = _purge_service().operator_delete_site(slug) if is_site_label(slug) else None
    if row is None:
        print(f"error: no live site named {slug!r}", file=sys.stderr)
        return 1
    print(f"Deleted site {row['id']} (name {row['slug']}) of key {row['key_id']}.")
    print(f"To stop that key too: agentack revoke-key {row['key_id']}")
    return 0


def _release_name(conn, raw: str) -> int:
    name = raw.strip().lower()
    if not is_site_label(name):
        print(f"error: {name!r} can't name a site", file=sys.stderr)
        return 1
    if db.name_taken(conn, name):
        print(f"error: a live site is named {name!r}; delete it first (agentack delete-site)", file=sys.stderr)
        return 1
    if _purge_service().release_name_early(name):
        print(f"Released {name!r}: any key can take it now.")
    else:
        print(f"{name!r} was not held; any key can already take it.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    layout = Layout(get_settings().data_dir)
    layout.ensure_dirs()

    with closing(db.connect(layout.db_path)) as conn:
        db.init_schema(conn)
        if args.command == "create-key":
            return _create_key(conn, args.name)
        if args.command == "list-keys":
            return _list_keys(conn)
        if args.command == "trial-stats":
            return _trial_stats(conn, args.json)
        if args.command == "trial-disable":
            return _trial_disable(args.yes)
        if args.command == "upgrade-key":
            return _upgrade_key(args.key_id)
        if args.command == "list-kept":
            return _list_kept(conn)
        if args.command == "delete-key":
            return _delete_key(args.key_id, args.yes)
        if args.command == "site-info":
            return _site_info(conn, args.slug)
        if args.command == "delete-site":
            return _delete_site(args.slug, args.yes)
        if args.command == "release-name":
            return _release_name(conn, args.name)
        if args.command == "purge-expired":
            show_app_logs()
            if args.loop:
                return _purge_loop(get_settings().purge_interval_seconds)
            return _purge_once(args.dry_run)
        return _revoke_key(conn, args.key_id)


if __name__ == "__main__":
    sys.exit(main())

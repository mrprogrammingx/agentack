"""agentpages CLI: create, list and revoke API keys, count how trial keys are used, and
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
from datetime import UTC, datetime

from app.applog import show_app_logs
from app.config import get_settings
from app.storage import db
from app.storage.layout import Layout

logger = logging.getLogger("agentpages.purge")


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
    parser = argparse.ArgumentParser(prog="agentpages", description="Manage AgentPages API keys.")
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

    info = commands.add_parser("site-info", help="show which key owns a site (by slug), for abuse reports")
    info.add_argument("slug", metavar="SLUG", help="the part after /s/ in the site's URL")

    delete = commands.add_parser("delete-site", help="delete any site by slug, at once (abuse reports)")
    delete.add_argument("slug", metavar="SLUG", help="the part after /s/ in the site's URL")
    delete.add_argument("--yes", action="store_true", help="required: confirms the deletion")
    return parser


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


_STATS_LINES = (
    ("created", "Trial keys created"),
    ("created_24h", "  in the last 24 hours"),
    ("created_7d", "  in the last 7 days"),
    ("active_now", "Trial keys still valid now"),
    ("purged", "Expired trial keys purged"),
    ("published_any", "Trial keys that published at least 1 site"),
    ("publishes", "Sites published with trial keys"),
    ("publishes_per_key", "Publishes per trial key"),
    ("publishes_per_publishing_key", "Publishes per trial key that published"),
    ("max_publishes", "Most publishes by one trial key"),
    ("bucket_0", "Trial keys with 0 publishes"),
    ("bucket_1", "  with 1 publish"),
    ("bucket_2_3", "  with 2-3 publishes"),
    ("bucket_4_plus", "  with 4 or more"),
    ("live_trial_sites", "Trial sites live now"),
    ("rejected_total", "Trial uploads rejected"),
)


def _trial_stats(conn, as_json: bool) -> int:
    stats = db.trial_stats(conn, datetime.now(UTC))
    if as_json:
        print(json.dumps(stats, sort_keys=True))
        return 0
    width = max(len(label) for _, label in _STATS_LINES)
    for name, label in _STATS_LINES:
        print(f"{label.ljust(width)}  {stats[name]}")
    for name in sorted(k for k in stats if k.startswith("rejected_") and k != "rejected_total"):
        print(f"{('  ' + name.removeprefix('rejected_')).ljust(width)}  {stats[name]}")
    return 0


def _purge_service():
    from app.api.service import SiteService  # the API's delete code; imported only here

    settings = get_settings()
    return SiteService(Layout(settings.data_dir), settings.sites_base_url)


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


def _trial_disable(yes: bool) -> int:
    if not yes:
        print("This revokes every valid trial key and takes their sites down. Run again with --yes.", file=sys.stderr)
        return 2
    keys, sites = _purge_service().disable_trials()
    print(f"Revoked {keys} trial keys; {sites} sites now show as expired. The purger deletes their files next run.")
    print("New trial keys are still issued until TURNSTILE_SECRET_KEY is emptied and the API restarted.")
    return 0


def _site_info(conn, slug: str) -> int:
    row = db.get_site_by_slug(conn, slug)
    if row is None:
        print(f"error: no live site with slug {slug!r}", file=sys.stderr)
        return 1
    print(f"Site {row['id']} (slug {row['slug']}), created {row['created_at']}")
    print(f"Owned by key {row['key_id']} ({row['key_name']}), kind {row['current_kind']}")
    return 0


def _delete_site(slug: str, yes: bool) -> int:
    if not yes:
        print(f"This deletes site {slug!r} and its files at once. Run again with --yes.", file=sys.stderr)
        return 2
    row = _purge_service().operator_delete_site(slug)
    if row is None:
        print(f"error: no live site with slug {slug!r}", file=sys.stderr)
        return 1
    print(f"Deleted site {row['id']} (slug {row['slug']}) of key {row['key_id']}.")
    print(f"To stop that key too: agentpages revoke-key {row['key_id']}")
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
        if args.command == "site-info":
            return _site_info(conn, args.slug)
        if args.command == "delete-site":
            return _delete_site(args.slug, args.yes)
        if args.command == "purge-expired":
            show_app_logs()
            if args.loop:
                return _purge_loop(get_settings().purge_interval_seconds)
            return _purge_once(args.dry_run)
        return _revoke_key(conn, args.key_id)


if __name__ == "__main__":
    sys.exit(main())

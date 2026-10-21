"""agentpages CLI: create, list and revoke API keys.

It opens the SQLite DB directly, so it must run in the same OS and kernel as the API
(see "Auth" in DESIGN.md). It never creates the DB: the API does that on its first
startup, which is what lets startup recovery tell a fresh DB from an existing one.
"""

from __future__ import annotations

import argparse
import sys
from contextlib import closing

from app.config import get_settings
from app.storage import db
from app.storage.layout import Layout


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
    table = [("ID", "NAME", "CREATED_AT", "REVOKED_AT")]
    table += [(str(r["id"]), r["name"], r["created_at"], r["revoked_at"] or "-") for r in rows]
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


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    layout = Layout(get_settings().data_dir)
    if not layout.db_path.is_file():
        print(
            f"error: no database at {layout.db_path}. Start the API once to create it,"
            " and check AGENTPAGES_DATA_DIR.",
            file=sys.stderr,
        )
        return 1

    with closing(db.connect(layout.db_path)) as conn:
        db.init_schema(conn)
        if args.command == "create-key":
            return _create_key(conn, args.name)
        if args.command == "list-keys":
            return _list_keys(conn)
        return _revoke_key(conn, args.key_id)


if __name__ == "__main__":
    sys.exit(main())

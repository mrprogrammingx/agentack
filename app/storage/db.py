"""SQLite access for the API and the CLI. The sites server must never import this module.

Connections use isolation_level=None, so nothing is implicit: every write runs inside an
explicit BEGIN IMMEDIATE ... COMMIT.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

KEY_PREFIX = "ap_"
KEY_RE = re.compile(r"ap_[A-Za-z0-9_-]{43}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS keys (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    key_hash    TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    revoked_at  TEXT
);
CREATE TABLE IF NOT EXISTS sites (
    id          TEXT PRIMARY KEY,
    slug        TEXT NOT NULL UNIQUE,
    key_id      INTEGER NOT NULL REFERENCES keys(id),
    version     INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sites_key_id ON sites(key_id);
"""


def utc_now() -> str:
    """ISO-8601 UTC timestamp ending in Z, e.g. 2026-10-21T19:00:00Z."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("ascii")).hexdigest()


# Connections and transactions


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, isolation_level=None, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def begin(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE")


def commit(conn: sqlite3.Connection) -> None:
    conn.execute("COMMIT")


def rollback(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.execute("ROLLBACK")


# Keys


def create_key(conn: sqlite3.Connection, name: str, key_hash: str, now: str) -> int:
    cur = conn.execute(
        "INSERT INTO keys (name, key_hash, created_at) VALUES (?, ?, ?)",
        (name, key_hash, now),
    )
    return int(cur.lastrowid)


def list_keys(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, name, created_at, revoked_at FROM keys ORDER BY id").fetchall()


def get_key(conn: sqlite3.Connection, key_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, name, created_at, revoked_at FROM keys WHERE id = ?", (key_id,)
    ).fetchone()


def revoke_key(conn: sqlite3.Connection, key_id: int, now: str) -> None:
    conn.execute(
        "UPDATE keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now, key_id)
    )


def key_is_active(conn: sqlite3.Connection, key_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM keys WHERE id = ? AND revoked_at IS NULL", (key_id,)
    ).fetchone()
    return row is not None


def find_active_key_id(conn: sqlite3.Connection, key_hash: str) -> int | None:
    row = conn.execute(
        "SELECT id FROM keys WHERE key_hash = ? AND revoked_at IS NULL", (key_hash,)
    ).fetchone()
    return int(row["id"]) if row is not None else None


# Sites. Every per-site query a caller can reach filters by key_id.


def count_sites(conn: sqlite3.Connection, key_id: int) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM sites WHERE key_id = ?", (key_id,)).fetchone()
    return int(row["n"])


def insert_site(
    conn: sqlite3.Connection, site_id: str, slug: str, key_id: int, version: int, now: str
) -> None:
    conn.execute(
        "INSERT INTO sites (id, slug, key_id, version, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (site_id, slug, key_id, version, now, now),
    )


def get_site(conn: sqlite3.Connection, site_id: str, key_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sites WHERE id = ? AND key_id = ?", (site_id, key_id)
    ).fetchone()


def list_sites(conn: sqlite3.Connection, key_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM sites WHERE key_id = ? ORDER BY created_at, id", (key_id,)
    ).fetchall()


def all_sites(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every site, for startup recovery only."""
    return conn.execute("SELECT id, slug, version FROM sites").fetchall()


def set_site_version(conn: sqlite3.Connection, site_id: str, version: int, now: str) -> None:
    conn.execute(
        "UPDATE sites SET version = ?, updated_at = ? WHERE id = ?", (version, now, site_id)
    )


def delete_site(conn: sqlite3.Connection, site_id: str) -> None:
    conn.execute("DELETE FROM sites WHERE id = ?", (site_id,))

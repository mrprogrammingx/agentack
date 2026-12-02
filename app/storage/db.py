"""SQLite access for the API and the CLI. The sites server must never import this module.

Connections use isolation_level=None, so nothing is implicit: every write runs inside an
explicit BEGIN IMMEDIATE ... COMMIT.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

KEY_PREFIX = "ap_"
# Trial keys carry their own prefix so logs and support can tell them apart at a glance.
TRIAL_KEY_PREFIX = "ap_trial_"
KEPT_KEY_PREFIX = "ap_kept_"
KEY_RE = re.compile(r"ap_(?:trial_|kept_)?[A-Za-z0-9_-]{43}")
# Build tokens (README "Build tokens"): short-lived Bearer tokens for the AI site builder.
# Never an API key: KEY_RE can't match one (46 characters after "ap_", not 43).
BUILD_TOKEN_PREFIX = "ap_bt_"
BUILD_TOKEN_RE = re.compile(r"ap_bt_[A-Za-z0-9_-]{43}")
# GET /v1/account's "account_id": "acct_" and 22 random URL-safe characters (128 bits).
ACCOUNT_ID_PREFIX = "acct_"

KIND_STANDARD = "standard"
KIND_TRIAL = "trial"
# A trial key kept with an (unverified) email: no expiry, but every trial restriction.
KIND_KEPT = "kept"
# The kinds every trial restriction applies to: upload rules, the trial CSP, noindex.
RESTRICTED_KINDS = frozenset({KIND_TRIAL, KIND_KEPT})
_KINDS_SQL = "('standard', 'trial', 'kept')"

# Fresh databases get every column here. Databases made before a column existed get it
# from migrate(), which init_schema() runs after this script.
KEYS_DDL = """CREATE TABLE IF NOT EXISTS {name} (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    key_hash         TEXT NOT NULL UNIQUE,
    created_at       TEXT NOT NULL,
    revoked_at       TEXT,
    kind             TEXT NOT NULL DEFAULT 'standard' CHECK (kind IN ('standard', 'trial', 'kept')),
    expires_at       TEXT,
    created_ip_hash  TEXT,
    publish_count    INTEGER NOT NULL DEFAULT 0,
    purged_at        TEXT,
    update_count     INTEGER NOT NULL DEFAULT 0,
    email            TEXT,
    kept_at          TEXT,
    email_verified_at TEXT,
    terms_version    TEXT,
    terms_accepted_at TEXT,
    account_id       TEXT
)"""
SITES_DDL = """CREATE TABLE IF NOT EXISTS {name} (
    id          TEXT PRIMARY KEY,
    slug        TEXT NOT NULL UNIQUE,
    key_id      INTEGER NOT NULL REFERENCES keys(id),
    version     INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    key_kind    TEXT NOT NULL DEFAULT 'standard' CHECK (key_kind IN ('standard', 'trial', 'kept'))
)"""
KEYS_COLUMNS = (
    "id", "name", "key_hash", "created_at", "revoked_at", "kind", "expires_at", "created_ip_hash",
    "publish_count", "purged_at", "update_count", "email", "kept_at", "email_verified_at",
    "terms_version", "terms_accepted_at", "account_id",
)
SITES_COLUMNS = ("id", "slug", "key_id", "version", "created_at", "updated_at", "key_kind")

SCHEMA = (
    KEYS_DDL.format(name="keys") + ";\n" + SITES_DDL.format(name="sites") + ";\n" + """
CREATE INDEX IF NOT EXISTS sites_key_id ON sites(key_id);
CREATE TABLE IF NOT EXISTS trial_rejections (
    reason  TEXT PRIMARY KEY,
    count   INTEGER NOT NULL
);
-- Email sign-in for people (app/api/email_login.py). Links and sessions are stored only as
-- SHA-256 hashes of their random tokens. A link's email is blanked once it is used; the
-- salted email and IP hashes stay for the hourly limits.
CREATE TABLE IF NOT EXISTS login_links (
    token_hash    TEXT PRIMARY KEY,
    email         TEXT NOT NULL,
    email_hash    TEXT NOT NULL,
    ip_hash       TEXT NOT NULL,
    browser_hash  TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    used_at       TEXT,
    trial_key_id  INTEGER,
    terms_version TEXT,
    terms_accepted_at TEXT
);
CREATE INDEX IF NOT EXISTS login_links_email ON login_links(email_hash, created_at);
CREATE INDEX IF NOT EXISTS login_links_ip ON login_links(ip_hash, created_at);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash    TEXT PRIMARY KEY,
    email         TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    last_used_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_email ON sessions(email);
-- Names of deleted sites (README "Site names"): unavailable to every key but key_id until
-- released_at is RELEASE_DAYS old. Old 16-character slugs land here too, harmlessly. No
-- foreign key: the row outlives a deleted key, whose id is never reused (AUTOINCREMENT).
-- moved_site: the name was a site's before a rename (README "Renaming"); while it is held,
-- data/slugs/moved/{name} sends it to that site's current name.
CREATE TABLE IF NOT EXISTS released_names (
    name         TEXT PRIMARY KEY,
    released_at  TEXT NOT NULL,
    key_id       INTEGER,
    moved_site   TEXT
);
-- One row per rename, for the per-site daily limit. Rows older than a day are dropped at the
-- site's next rename, and all of a site's rows when it is deleted.
CREATE TABLE IF NOT EXISTS site_renames (
    site_id     TEXT NOT NULL,
    renamed_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS site_renames_site ON site_renames(site_id, renamed_at);
-- Operator actions (README "Admin page"): one line per action, from the admin page or the CLI.
-- Append-only: the triggers below refuse every UPDATE and DELETE, and no code path tries one.
-- Never a key, hash, IP, email, password or token: nonce_hash is the SHA-256 of a one-time
-- form token's random part, so a replayed admin form is recognised and does nothing twice.
-- Build tokens (README "Build tokens"): stored only as the SHA-256 of the token. They act
-- for an account, not a key: account_id is keys.account_id, so a token follows the account
-- through a key rotation and stops at once when no unrevoked key has that id any more.
CREATE TABLE IF NOT EXISTS build_tokens (
    token_hash  TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    revoked_at  TEXT
);
CREATE INDEX IF NOT EXISTS build_tokens_account ON build_tokens(account_id, created_at);
CREATE INDEX IF NOT EXISTS build_tokens_expiry ON build_tokens(expires_at);
CREATE TABLE IF NOT EXISTS admin_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('admin page', 'cli')),
    action      TEXT NOT NULL,
    result      TEXT NOT NULL CHECK (result IN ('done', 'refused')),
    detail      TEXT NOT NULL DEFAULT '',
    site_id     TEXT,
    site_name   TEXT,
    key_id      INTEGER,
    name        TEXT,
    nonce_hash  TEXT
);
CREATE INDEX IF NOT EXISTS admin_log_at ON admin_log(at);
CREATE INDEX IF NOT EXISTS admin_log_action ON admin_log(action, at);
CREATE UNIQUE INDEX IF NOT EXISTS admin_log_nonce_done ON admin_log(nonce_hash)
    WHERE nonce_hash IS NOT NULL AND result = 'done';
CREATE TRIGGER IF NOT EXISTS admin_log_no_update BEFORE UPDATE ON admin_log
BEGIN SELECT RAISE(ABORT, 'admin_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS admin_log_no_delete BEFORE DELETE ON admin_log
BEGIN SELECT RAISE(ABORT, 'admin_log is append-only'); END;
"""
)

# Columns added after the first release: (table, column, definition). ADD COLUMN gives
# existing rows the default, so keys made before trial keys existed stay standard keys
# with no expiry, and their sites stay standard sites.
_ADDED_COLUMNS = (
    ("keys", "kind", "TEXT NOT NULL DEFAULT 'standard' CHECK (kind IN ('standard', 'trial', 'kept'))"),
    ("keys", "expires_at", "TEXT"),
    ("keys", "created_ip_hash", "TEXT"),
    ("keys", "publish_count", "INTEGER NOT NULL DEFAULT 0"),
    ("keys", "purged_at", "TEXT"),
    ("keys", "update_count", "INTEGER NOT NULL DEFAULT 0"),
    ("keys", "email", "TEXT"),
    ("keys", "kept_at", "TEXT"),
    ("keys", "email_verified_at", "TEXT"),
    ("sites", "key_kind", "TEXT NOT NULL DEFAULT 'standard' CHECK (key_kind IN ('standard', 'trial', 'kept'))"),
    # A "Keep my sites" link (email_login.py) carries the trial key whose sites it moves.
    ("login_links", "trial_key_id", "INTEGER"),
    # The Terms and Privacy version a person agreed to, and when: asked with the sign-in or
    # keep link (login_links), stored on the account once the link is confirmed (keys).
    ("keys", "terms_version", "TEXT"),
    ("keys", "terms_accepted_at", "TEXT"),
    ("login_links", "terms_version", "TEXT"),
    ("login_links", "terms_accepted_at", "TEXT"),
    # Renames (README "Renaming"): the site an old name redirects to.
    ("released_names", "moved_site", "TEXT"),
    # GET /v1/account's stable account id (new_account_id). Older keys get one in migrate().
    ("keys", "account_id", "TEXT"),
)
# Indexes on added columns, created once the columns surely exist.
_INDEXES = """
CREATE INDEX IF NOT EXISTS keys_trial_ip ON keys(created_ip_hash, created_at) WHERE kind = 'trial';
CREATE INDEX IF NOT EXISTS sites_key_kind ON sites(key_kind);
CREATE INDEX IF NOT EXISTS keys_email ON keys(email) WHERE email IS NOT NULL;
CREATE INDEX IF NOT EXISTS released_names_moved ON released_names(moved_site) WHERE moved_site IS NOT NULL;
-- For /admin's sorted lists and per-day counts (admin_* below).
CREATE INDEX IF NOT EXISTS sites_created ON sites(created_at);
CREATE INDEX IF NOT EXISTS sites_updated ON sites(updated_at);
CREATE INDEX IF NOT EXISTS keys_created ON keys(created_at);
CREATE INDEX IF NOT EXISTS keys_trial_expiry ON keys(expires_at) WHERE kind = 'trial';
CREATE INDEX IF NOT EXISTS keys_kept_at ON keys(kept_at) WHERE kept_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS keys_purged_at ON keys(purged_at) WHERE purged_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS released_names_released ON released_names(released_at);
CREATE INDEX IF NOT EXISTS keys_account_id ON keys(account_id);
"""


def iso(moment: datetime) -> str:
    """ISO-8601 UTC timestamp ending in Z, e.g. 2026-10-21T19:00:00Z. Strings in this
    form sort in time order, so SQL compares them directly."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_now() -> str:
    return iso(datetime.now(UTC))


def generate_key(kind: str = KIND_STANDARD) -> str:
    prefix = {KIND_TRIAL: TRIAL_KEY_PREFIX, KIND_KEPT: KEPT_KEY_PREFIX}.get(kind, KEY_PREFIX)
    return prefix + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def new_account_id() -> str:
    """A fresh account id: random, so it says nothing about the key, its id or its email."""
    return ACCOUNT_ID_PREFIX + secrets.token_urlsafe(16)


def generate_build_token() -> str:
    return BUILD_TOKEN_PREFIX + secrets.token_urlsafe(32)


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
    migrate(conn)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _allows_kept(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    return row is not None and "'kept'" in row["sql"]


def _rebuild_for_kept(conn: sqlite3.Connection) -> None:
    """Widen the kind CHECKs to include 'kept'. SQLite can't alter a CHECK, so each table
    is copied into a new one and renamed (SQLite's documented 12-step procedure), all
    under one write lock, with foreign keys checked at the end."""
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        begin(conn)
        try:
            if _allows_kept(conn, "keys") and _allows_kept(conn, "sites"):
                rollback(conn)
                return
            for table, ddl, columns in (("keys", KEYS_DDL, KEYS_COLUMNS), ("sites", SITES_DDL, SITES_COLUMNS)):
                cols = ", ".join(columns)
                conn.execute(f"DROP TABLE IF EXISTS {table}_new")
                conn.execute(ddl.format(name=f"{table}_new"))
                conn.execute(f"INSERT INTO {table}_new ({cols}) SELECT {cols} FROM {table}")
                conn.execute(f"DROP TABLE {table}")
                conn.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
            conn.execute("CREATE INDEX IF NOT EXISTS sites_key_id ON sites(key_id)")
            if conn.execute("PRAGMA foreign_key_check").fetchall():
                raise sqlite3.IntegrityError("foreign key check failed while widening key kinds")
            commit(conn)
        except BaseException:
            rollback(conn)
            raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def migrate(conn: sqlite3.Connection) -> None:
    """Add any missing columns and indexes. Safe to run on every start, and from the API
    and the CLI at once: the check and the ALTERs share one write lock."""
    begin(conn)
    try:
        for table, column, definition in _ADDED_COLUMNS:
            if column not in _columns(conn, table):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        # Keys made before account ids existed: one each. Keys that share an email (an
        # account's old, rotated keys keep none) get the same id.
        _backfill_account_ids(conn)
        commit(conn)
    except BaseException:
        rollback(conn)
        raise
    # Tables made before 'kept' existed: rebuilt once (this drops their indexes).
    if not (_allows_kept(conn, "keys") and _allows_kept(conn, "sites")):
        _rebuild_for_kept(conn)
    begin(conn)
    try:
        for statement in filter(None, (part.strip() for part in _INDEXES.split(";"))):
            conn.execute(statement)
        commit(conn)
    except BaseException:
        rollback(conn)
        raise


def _backfill_account_ids(conn: sqlite3.Connection) -> None:
    by_email: dict[str, str] = {}
    for row in conn.execute("SELECT id, email FROM keys WHERE account_id IS NULL ORDER BY id").fetchall():
        email = row["email"]
        if email:
            account = by_email.get(email) or _email_account_id(conn, email) or new_account_id()
            by_email[email] = account
        else:
            account = new_account_id()
        conn.execute("UPDATE keys SET account_id = ? WHERE id = ?", (account, row["id"]))


def _email_account_id(conn: sqlite3.Connection, email: str) -> str | None:
    row = conn.execute(
        "SELECT account_id FROM keys WHERE email = ? AND account_id IS NOT NULL ORDER BY id LIMIT 1", (email,)
    ).fetchone()
    return row["account_id"] if row else None


def begin(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE")


def commit(conn: sqlite3.Connection) -> None:
    conn.execute("COMMIT")


def rollback(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.execute("ROLLBACK")


# Keys


def create_key(
    conn: sqlite3.Connection,
    name: str,
    key_hash: str,
    now: str,
    *,
    kind: str = KIND_STANDARD,
    expires_at: str | None = None,
    created_ip_hash: str | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO keys (name, key_hash, created_at, kind, expires_at, created_ip_hash, account_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (name, key_hash, now, kind, expires_at, created_ip_hash, new_account_id()),
    )
    return int(cur.lastrowid)


def account_id_of(conn: sqlite3.Connection, key_id: int) -> str | None:
    row = conn.execute("SELECT account_id FROM keys WHERE id = ?", (key_id,)).fetchone()
    return row["account_id"] if row else None


def list_keys(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, name, kind, created_at, expires_at, revoked_at FROM keys ORDER BY id"
    ).fetchall()


def get_key(conn: sqlite3.Connection, key_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, name, created_at, revoked_at FROM keys WHERE id = ?", (key_id,)
    ).fetchone()


def revoke_key(conn: sqlite3.Connection, key_id: int, now: str) -> None:
    conn.execute(
        "UPDATE keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now, key_id)
    )


def find_unrevoked_key(conn: sqlite3.Connection, key_hash: str) -> sqlite3.Row | None:
    """The key's id, kind and expiry, or None if it is unknown or revoked. Expiry is the
    caller's check, against its own clock."""
    return conn.execute(
        "SELECT id, kind, expires_at FROM keys WHERE key_hash = ? AND revoked_at IS NULL",
        (key_hash,),
    ).fetchone()


def get_unrevoked_key(conn: sqlite3.Connection, key_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, kind, expires_at, update_count FROM keys WHERE id = ? AND revoked_at IS NULL", (key_id,)
    ).fetchone()


def count_keys_with_email(conn: sqlite3.Connection, email: str) -> int:
    return int(conn.execute("SELECT COUNT(*) AS n FROM keys WHERE email = ?", (email,)).fetchone()["n"])


def move_trial_sites(conn: sqlite3.Connection, trial_id: int, account_id: int, account_kind: str, now: str) -> list[str]:
    """Inside the caller's write lock: a confirmed "Keep my sites". The trial key's sites
    move to the account's key (taking its kind), its counters are added to the account's
    (so the trial update limit isn't reset), the account is marked kept if it wasn't, and
    the trial key is revoked. Returns the moved slugs."""
    slugs = [row["slug"] for row in conn.execute("SELECT slug FROM sites WHERE key_id = ? ORDER BY created_at", (trial_id,))]
    conn.execute("UPDATE sites SET key_id = ?, key_kind = ? WHERE key_id = ?", (account_id, account_kind, trial_id))
    move_released_names(conn, trial_id, account_id)
    conn.execute(
        "UPDATE keys SET publish_count = publish_count + (SELECT publish_count FROM keys WHERE id = ?),"
        " update_count = update_count + (SELECT update_count FROM keys WHERE id = ?),"
        " kept_at = COALESCE(kept_at, ?) WHERE id = ?",
        (trial_id, trial_id, now, account_id),
    )
    revoke_key(conn, trial_id, now)
    return slugs


def keep_trial_key(conn: sqlite3.Connection, trial_id: int, key_hash: str, email: str, now: str) -> tuple[int, list[str]]:
    """Inside the caller's write lock: a new kept key with the email, the trial key's sites
    moved to it, the trial key revoked. Returns (new key id, moved slugs). The kept key gets
    no IP hash: only the trial daily limit reads one."""
    new_id = create_key(conn, "kept", key_hash, now, kind=KIND_KEPT)
    # The guest's account id carries on: the kept key is the same person's account.
    conn.execute(
        "UPDATE keys SET email = ?, kept_at = ?, account_id = (SELECT account_id FROM keys WHERE id = ?) WHERE id = ?",
        (email, now, trial_id, new_id),
    )
    slugs = [row["slug"] for row in conn.execute("SELECT slug FROM sites WHERE key_id = ? ORDER BY created_at", (trial_id,))]
    conn.execute("UPDATE sites SET key_id = ?, key_kind = 'kept' WHERE key_id = ?", (new_id, trial_id))
    move_released_names(conn, trial_id, new_id)
    revoke_key(conn, trial_id, now)
    return new_id, slugs


def active_keys_with_email(conn: sqlite3.Connection, email: str) -> list[sqlite3.Row]:
    """Unrevoked keys with this email (kept, or standard after upgrade-key)."""
    return conn.execute(
        "SELECT id, kind FROM keys WHERE email = ? AND revoked_at IS NULL ORDER BY id", (email,)
    ).fetchall()


def create_account_key(conn: sqlite3.Connection, key_hash: str, email: str, now: str) -> int:
    """Inside the caller's write lock: a new kept key for a verified email, with no sites."""
    key_id = create_key(conn, "account", key_hash, now, kind=KIND_KEPT)
    conn.execute("UPDATE keys SET email = ?, email_verified_at = ? WHERE id = ?", (email, now, key_id))
    return key_id


def record_terms(conn: sqlite3.Connection, key_id: int, version: str, accepted_at: str) -> None:
    """Inside the caller's write lock: the account agreed to the Terms and Privacy Policy of
    `version` at `accepted_at`. A newer or equal version replaces what is stored (with its
    time); an older one never does. Versions are ISO dates, so they compare as strings."""
    conn.execute(
        "UPDATE keys SET terms_version = ?, terms_accepted_at = ?"
        " WHERE id = ? AND (terms_version IS NULL OR terms_version <= ?)",
        (version, accepted_at, key_id, version),
    )


def rotate_account_key(conn: sqlite3.Connection, old_id: int, key_hash: str, now: str) -> tuple[int, str, list[str]]:
    """Inside the caller's write lock: a new key of the same kind replaces old_id. It takes
    over the name, the email, the keep record and the counters (so the trial update limit
    can't be reset by signing in again), the account id (so build tokens and GET /v1/account's
    account_id carry on), and every site; the old key is revoked and loses its email. Returns (new key id, kind, slugs)."""
    old = conn.execute(
        "SELECT name, kind, created_ip_hash, publish_count, update_count, email, kept_at,"
        " terms_version, terms_accepted_at, account_id FROM keys WHERE id = ?",
        (old_id,),
    ).fetchone()
    # Only the trial daily limit reads an IP hash, so only a trial key passes one on.
    ip_hash = old["created_ip_hash"] if old["kind"] == KIND_TRIAL else None
    new_id = create_key(conn, old["name"], key_hash, now, kind=old["kind"], created_ip_hash=ip_hash)
    conn.execute(
        "UPDATE keys SET email = ?, kept_at = ?, email_verified_at = ?, publish_count = ?, update_count = ?,"
        " terms_version = ?, terms_accepted_at = ?, account_id = COALESCE(?, account_id) WHERE id = ?",
        (
            old["email"], old["kept_at"], now, old["publish_count"], old["update_count"],
            old["terms_version"], old["terms_accepted_at"], old["account_id"], new_id,
        ),
    )
    slugs = [row["slug"] for row in conn.execute("SELECT slug FROM sites WHERE key_id = ? ORDER BY created_at, id", (old_id,))]
    conn.execute("UPDATE sites SET key_id = ? WHERE key_id = ?", (new_id, old_id))
    move_released_names(conn, old_id, new_id)
    revoke_key(conn, old_id, now)
    conn.execute("UPDATE keys SET email = NULL, kept_at = NULL WHERE id = ?", (old_id,))
    return new_id, old["kind"], slugs


# Build tokens (README "Build tokens"). Hashes only; the caller holds the write lock for writes.


def add_build_token(conn: sqlite3.Connection, token_hash: str, account_id: str, now: str, expires_at: str) -> None:
    conn.execute(
        "INSERT INTO build_tokens (token_hash, account_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (token_hash, account_id, now, expires_at),
    )


def build_tokens_since(conn: sqlite3.Connection, account_id: str, since: str) -> tuple[int, str | None]:
    """How many tokens the account was given after `since` (revoked ones count too), and
    when the oldest of them was."""
    row = conn.execute(
        "SELECT COUNT(*) AS n, MIN(created_at) AS oldest FROM build_tokens WHERE account_id = ? AND created_at > ?",
        (account_id, since),
    ).fetchone()
    return int(row["n"]), row["oldest"]


def build_token_key(conn: sqlite3.Connection, token_hash: str, now: str) -> sqlite3.Row | None:
    """The key a live (unexpired, unrevoked) build token acts as: the one unrevoked key with
    the token's account id. None when there is no such key (the account was revoked or
    deleted), or more than one (an ambiguous account, for the operator to resolve)."""
    token = conn.execute(
        "SELECT account_id FROM build_tokens WHERE token_hash = ? AND revoked_at IS NULL AND expires_at > ?",
        (token_hash, now),
    ).fetchone()
    if token is None:
        return None
    keys = conn.execute(
        "SELECT id, kind, expires_at FROM keys WHERE account_id = ? AND revoked_at IS NULL", (token["account_id"],)
    ).fetchall()
    return keys[0] if len(keys) == 1 else None


def revoke_build_tokens(conn: sqlite3.Connection, account_id: str, now: str) -> int:
    cur = conn.execute(
        "UPDATE build_tokens SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL AND expires_at > ?",
        (now, account_id, now),
    )
    return cur.rowcount


def delete_build_tokens_of(conn: sqlite3.Connection, account_id: str) -> None:
    conn.execute("DELETE FROM build_tokens WHERE account_id = ?", (account_id,))


def delete_expired_build_tokens(conn: sqlite3.Connection, now: str) -> int:
    """Expired tokens, revoked or not. A token lives an hour, so an expired one is past the
    hourly mint limit's window too."""
    return conn.execute("DELETE FROM build_tokens WHERE expires_at <= ?", (now,)).rowcount


def record_update(conn: sqlite3.Connection, key_id: int) -> None:
    conn.execute("UPDATE keys SET update_count = update_count + 1 WHERE id = ?", (key_id,))


def record_rejection(conn: sqlite3.Connection, reason: str) -> None:
    conn.execute(
        "INSERT INTO trial_rejections (reason, count) VALUES (?, 1)"
        " ON CONFLICT(reason) DO UPDATE SET count = count + 1",
        (reason,),
    )


def list_kept(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """For the operator CLI only: kept keys with their email and site count."""
    return conn.execute(
        "SELECT k.id, k.email, k.kept_at, k.revoked_at, COUNT(s.id) AS sites FROM keys k"
        " LEFT JOIN sites s ON s.key_id = k.id WHERE k.kind = 'kept' GROUP BY k.id ORDER BY k.id"
    ).fetchall()


def get_site_by_slug(conn: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    """For operators only (CLI): the site and its key, by slug."""
    return conn.execute(
        "SELECT s.id, s.slug, s.key_id, s.key_kind, s.created_at, k.name AS key_name, k.kind AS current_kind"
        " FROM sites s JOIN keys k ON k.id = s.key_id WHERE s.slug = ?",
        (slug,),
    ).fetchone()


def disable_trial_keys(conn: sqlite3.Connection, now: str) -> list[sqlite3.Row]:
    """Revoke every still-valid trial key and expire it now; returns their sites' slugs."""
    keys = [
        int(row["id"])
        for row in conn.execute(
            "SELECT id FROM keys WHERE kind = 'trial' AND revoked_at IS NULL AND expires_at > ?", (now,)
        )
    ]
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    conn.execute(f"UPDATE keys SET revoked_at = ?, expires_at = ? WHERE id IN ({marks})", (now, now, *keys))
    return conn.execute(f"SELECT key_id, slug FROM sites WHERE key_id IN ({marks})", keys).fetchall()


def get_key_state(conn: sqlite3.Connection, key_id: int) -> sqlite3.Row | None:
    """Kind, expiry and purge state of any key, revoked or not (for the purge)."""
    return conn.execute(
        "SELECT id, kind, expires_at, purged_at FROM keys WHERE id = ?", (key_id,)
    ).fetchone()


def purgeable_trial_keys(conn: sqlite3.Connection, now: str) -> list[sqlite3.Row]:
    """Trial keys past their expiry that are not purged yet. Decided by the key's current
    kind, so a key later turned into a standard key is never listed."""
    return conn.execute(
        "SELECT id, expires_at FROM keys"
        " WHERE kind = 'trial' AND expires_at IS NOT NULL AND expires_at <= ? AND purged_at IS NULL"
        " ORDER BY id",
        (now,),
    ).fetchall()


def mark_key_purged(conn: sqlite3.Connection, key_id: int, now: str) -> None:
    conn.execute(
        "UPDATE keys SET purged_at = ? WHERE id = ? AND kind = 'trial' AND purged_at IS NULL",
        (now, key_id),
    )


def clear_ip_hashes(conn: sqlite3.Connection, trial_before: str) -> int:
    """Forget hashed IPs nothing reads any more. Only the per-IP daily limit reads one, and
    only on trial keys: a trial key's goes once it was made before `trial_before`; any other
    kind's goes at once (kept keys made by the old keep flow, and account keys rotated before
    rotation stopped copying it, may still hold one). Counts, kind and purge state stay
    (trial-stats keeps counting the key). Returns how many rows changed."""
    cur = conn.execute(
        "UPDATE keys SET created_ip_hash = NULL"
        " WHERE created_ip_hash IS NOT NULL AND (kind <> 'trial' OR created_at < ?)",
        (trial_before,),
    )
    return cur.rowcount


def is_expired(row: sqlite3.Row, now: str) -> bool:
    return row["expires_at"] is not None and row["expires_at"] <= now


def trial_keys_since(conn: sqlite3.Connection, ip_hash: str, since: str) -> tuple[int, str | None]:
    """How many trial keys this IP hash made after `since`, and when the oldest of them was
    made (None if none)."""
    row = conn.execute(
        "SELECT COUNT(*) AS n, MIN(created_at) AS oldest FROM keys"
        " WHERE kind = 'trial' AND created_ip_hash = ? AND created_at > ?",
        (ip_hash, since),
    ).fetchone()
    return int(row["n"]), row["oldest"]


def record_publish(conn: sqlite3.Connection, key_id: int) -> None:
    conn.execute("UPDATE keys SET publish_count = publish_count + 1 WHERE id = ?", (key_id,))


def trial_stats(conn: sqlite3.Connection, now: datetime) -> dict[str, int | float]:
    """Counts only: no names, hashes or addresses."""
    day = iso(now - timedelta(days=1))
    week = iso(now - timedelta(days=7))
    stamp = iso(now)
    row = conn.execute(
        """
        SELECT
            COUNT(*)                                             AS created,
            COALESCE(SUM(created_at > ?), 0)                     AS created_24h,
            COALESCE(SUM(created_at > ?), 0)                     AS created_7d,
            COALESCE(SUM(expires_at > ? AND revoked_at IS NULL), 0) AS active_now,
            COALESCE(SUM(purged_at IS NOT NULL), 0)              AS purged,
            COALESCE(SUM(publish_count >= 1), 0)                 AS published_any,
            COALESCE(SUM(publish_count), 0)                      AS publishes,
            COALESCE(MAX(publish_count), 0)                      AS max_publishes,
            COALESCE(SUM(publish_count = 0), 0)                  AS bucket_0,
            COALESCE(SUM(publish_count = 1), 0)                  AS bucket_1,
            COALESCE(SUM(publish_count BETWEEN 2 AND 3), 0)      AS bucket_2_3,
            COALESCE(SUM(publish_count >= 4), 0)                 AS bucket_4_plus
        FROM keys WHERE kind = 'trial'
        """,
        (day, week, stamp),
    ).fetchone()
    live = conn.execute("SELECT COUNT(*) AS n FROM sites WHERE key_kind = 'trial'").fetchone()
    stats: dict[str, int | float] = {name: int(row[name]) for name in row.keys()}
    stats["live_trial_sites"] = int(live["n"])
    for reason, count in conn.execute("SELECT reason, count FROM trial_rejections ORDER BY reason"):
        if reason.startswith("keep:"):
            stats[f"keep_rejected_{reason.removeprefix('keep:')}"] = int(count)
        else:
            stats[f"rejected_{reason}"] = int(count)
    stats["rejected_total"] = sum(v for k, v in stats.items() if k.startswith("rejected_") and k != "rejected_total")
    keeps = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(kept_at > ?), 0) AS d, COALESCE(SUM(kept_at > ?), 0) AS w"
        " FROM keys WHERE kept_at IS NOT NULL",
        (day, week),
    ).fetchone()
    stats["keeps"], stats["keeps_24h"], stats["keeps_7d"] = int(keeps["n"]), int(keeps["d"]), int(keeps["w"])
    # Of the trial keys that published something, how many were kept.
    published = stats["published_any"]
    stats["keep_rate"] = round(stats["keeps"] / published, 3) if published else 0.0
    stats["keep_rejected_total"] = sum(v for k, v in stats.items() if k.startswith("keep_rejected_") and k != "keep_rejected_total")
    created = stats["created"]
    stats["publishes_per_key"] = round(stats["publishes"] / created, 2) if created else 0.0
    publishing = stats["published_any"]
    stats["publishes_per_publishing_key"] = round(stats["publishes"] / publishing, 2) if publishing else 0.0
    return stats


def admin_overview(conn: sqlite3.Connection, now: datetime, days: int = 14, hold_start: str = "") -> dict[str, object]:
    """For the /admin overview. Counts only, like trial_stats: no names, hashes, emails or
    addresses. hold_start: names released after it are still held (SiteService.hold_start)."""
    keys = {
        row["kind"]: {"all": int(row["n"]), "active": int(row["active"])}
        for row in conn.execute(
            "SELECT kind, COUNT(*) AS n,"
            " COALESCE(SUM(revoked_at IS NULL AND (expires_at IS NULL OR expires_at > ?)), 0) AS active"
            " FROM keys GROUP BY kind",
            (iso(now),),
        )
    }
    sites = {
        row["key_kind"]: int(row["n"])
        for row in conn.execute("SELECT key_kind, COUNT(*) AS n FROM sites GROUP BY key_kind")
    }
    first = (now - timedelta(days=days - 1)).date()
    since = first.isoformat()
    per_day: dict[str, dict[str, int]] = {
        (first + timedelta(days=i)).isoformat(): {name: 0 for name, _, _, _ in _PER_DAY} for i in range(days)
    }
    # "column >= 'YYYY-MM-DD'" (not substr) so each count can use its index.
    for name, table, column, where in _PER_DAY:
        for row in conn.execute(
            f"SELECT substr({column}, 1, 10) AS day, COUNT(*) AS n FROM {table}"
            f" WHERE ({where}) AND {column} >= ? GROUP BY day",
            (since,),
        ):
            if row["day"] in per_day:
                per_day[row["day"]][name] = int(row["n"])
    last_purge = conn.execute("SELECT MAX(purged_at) AS t FROM keys WHERE purged_at IS NOT NULL").fetchone()["t"]
    counts = conn.execute(
        "SELECT COALESCE(SUM(publish_count), 0) AS publishes, COALESCE(SUM(update_count), 0) AS updates FROM keys"
    ).fetchone()
    names = conn.execute(
        "SELECT COALESCE(SUM(released_at > ?), 0) AS held, COALESCE(SUM(released_at > ? AND moved_site IS NOT NULL), 0)"
        " AS redirects FROM released_names",
        (hold_start, hold_start),
    ).fetchone() if hold_start else None
    return {
        "keys": keys,
        "sites": sites,
        "per_day": per_day,
        "last_purge": last_purge,
        "publishes": int(counts["publishes"]),
        "updates": int(counts["updates"]),
        "names_held": int(names["held"]) if names else 0,
        "redirects": int(names["redirects"]) if names else 0,
    }


# admin_overview's per-day columns: (name, table, timestamp column, filter). Each counts rows
# by the day of that timestamp, so it counts what the DB still has: sites deleted since are
# not in "sites_created", and a site updated (version > 1) counts once, on the day of its last update.
_PER_DAY = (
    ("trials", "keys", "created_at", "kind = 'trial'"),
    ("keeps", "keys", "kept_at", "kept_at IS NOT NULL"),
    ("sites_created", "sites", "created_at", "1"),
    ("sites_updated", "sites", "updated_at", "version > 1"),
    ("purges", "keys", "purged_at", "purged_at IS NOT NULL"),
    ("renames", "released_names", "released_at", "moved_site IS NOT NULL"),
)


TRIAL_STATS_LABELS = (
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
    ("keeps", "Trials kept (Keep it)"),
    ("keeps_24h", "  in the last 24 hours"),
    ("keeps_7d", "  in the last 7 days"),
    ("keep_rate", "Keep rate (keeps / trials that published)"),
    ("keep_rejected_total", "Keeps rejected"),
)


# Sites. Every per-site query a caller can reach filters by key_id.


def count_sites(conn: sqlite3.Connection, key_id: int) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM sites WHERE key_id = ?", (key_id,)).fetchone()
    return int(row["n"])


def insert_site(
    conn: sqlite3.Connection,
    site_id: str,
    slug: str,
    key_id: int,
    version: int,
    now: str,
    key_kind: str = KIND_STANDARD,
) -> None:
    conn.execute(
        "INSERT INTO sites (id, slug, key_id, version, created_at, updated_at, key_kind)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (site_id, slug, key_id, version, now, now, key_kind),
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
    return conn.execute(
        "SELECT s.id, s.slug, s.version, k.kind, k.expires_at"
        " FROM sites s JOIN keys k ON k.id = s.key_id"
    ).fetchall()


def set_site_version(conn: sqlite3.Connection, site_id: str, version: int, now: str) -> None:
    conn.execute(
        "UPDATE sites SET version = ?, updated_at = ? WHERE id = ?", (version, now, site_id)
    )


def delete_site(conn: sqlite3.Connection, site_id: str) -> None:
    conn.execute("DELETE FROM sites WHERE id = ?", (site_id,))
    conn.execute("DELETE FROM site_renames WHERE site_id = ?", (site_id,))


# Site names (app/names.py). Taken: a site has it. Held: a site that had it was deleted less
# than RELEASE_DAYS ago, by another key.


def name_taken(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sites WHERE slug = ?", (name,)).fetchone() is not None


def name_held(conn: sqlite3.Connection, name: str, key_id: int, since: str) -> bool:
    """True if the name was released after `since` by a key other than key_id."""
    row = conn.execute(
        "SELECT 1 FROM released_names WHERE name = ? AND released_at > ? AND (key_id IS NULL OR key_id <> ?)",
        (name, since, key_id),
    ).fetchone()
    return row is not None


def release_name(
    conn: sqlite3.Connection, name: str, key_id: int | None, now: str, moved_site: str | None = None
) -> None:
    """Inside the caller's write lock: the site with this name is being deleted, or renamed
    (moved_site: its id). key_id may take it back early; None holds it from every key (an
    operator's abuse delete)."""
    conn.execute(
        "INSERT INTO released_names (name, released_at, key_id, moved_site) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(name) DO UPDATE SET released_at = excluded.released_at, key_id = excluded.key_id,"
        " moved_site = excluded.moved_site",
        (name, now, key_id, moved_site),
    )


def claim_name(conn: sqlite3.Connection, name: str) -> None:
    """Inside the caller's write lock: a new site takes the name, so it is no longer released."""
    conn.execute("DELETE FROM released_names WHERE name = ?", (name,))


def unrelease_name(conn: sqlite3.Connection, name: str) -> bool:
    """Operator only (agentack release-name): free a released name now. True if it was held."""
    return conn.execute("DELETE FROM released_names WHERE name = ?", (name,)).rowcount > 0


def move_released_names(conn: sqlite3.Connection, old_id: int, new_id: int) -> None:
    """Inside the caller's write lock: the names old_id released go with its sites to new_id,
    so the account can still take them back."""
    conn.execute("UPDATE released_names SET key_id = ? WHERE key_id = ?", (new_id, old_id))


# Renames (README "Renaming")


def rename_site(conn: sqlite3.Connection, site_id: str, name: str) -> None:
    """Inside the caller's write lock. sites.slug is UNIQUE, so a taken name fails here too."""
    conn.execute("UPDATE sites SET slug = ? WHERE id = ?", (name, site_id))


def renames_since(conn: sqlite3.Connection, site_id: str, since: str) -> tuple[int, str | None]:
    """How many times the site was renamed after `since`, and when the oldest of those was."""
    row = conn.execute(
        "SELECT COUNT(*) AS n, MIN(renamed_at) AS oldest FROM site_renames WHERE site_id = ? AND renamed_at > ?",
        (site_id, since),
    ).fetchone()
    return int(row["n"]), row["oldest"]


def record_rename(conn: sqlite3.Connection, site_id: str, now: str, forget_before: str) -> None:
    """Inside the caller's write lock: count this rename, and forget the site's renames from
    before forget_before (the limit only looks back one day)."""
    conn.execute("DELETE FROM site_renames WHERE site_id = ? AND renamed_at <= ?", (site_id, forget_before))
    conn.execute("INSERT INTO site_renames (site_id, renamed_at) VALUES (?, ?)", (site_id, now))


def moved_from(conn: sqlite3.Connection, site_id: str, since: str) -> list[sqlite3.Row]:
    """The site's old names still held (released after `since`): (name, released_at)."""
    return conn.execute(
        "SELECT name, released_at FROM released_names WHERE moved_site = ? AND released_at > ? ORDER BY name",
        (site_id, since),
    ).fetchall()


def all_moved(conn: sqlite3.Connection, since: str) -> list[sqlite3.Row]:
    """Every old name still held (released after `since`) of a site that still exists, with
    the site's current name: (name, released_at, slug). For startup recovery."""
    return conn.execute(
        "SELECT r.name, r.released_at, s.slug FROM released_names r JOIN sites s ON s.id = r.moved_site"
        " WHERE r.released_at > ? ORDER BY r.name",
        (since,),
    ).fetchall()


def forget_moves(conn: sqlite3.Connection, site_id: str, *, hold_from_owner: bool = False) -> list[str]:
    """Inside the caller's write lock: the site is being deleted, so its old names stop
    redirecting (their holds stay). hold_from_owner: they are held from its key too (an
    operator's abuse delete). Returns the names."""
    names = [row["name"] for row in conn.execute("SELECT name FROM released_names WHERE moved_site = ?", (site_id,))]
    if hold_from_owner:
        conn.execute("UPDATE released_names SET moved_site = NULL, key_id = NULL WHERE moved_site = ?", (site_id,))
    else:
        conn.execute("UPDATE released_names SET moved_site = NULL WHERE moved_site = ?", (site_id,))
    return names


def moved_to(conn: sqlite3.Connection, name: str, since: str) -> sqlite3.Row | None:
    """For operators (CLI): the site an old name moved to, if it is still held."""
    return conn.execute(
        "SELECT s.slug, r.released_at FROM released_names r JOIN sites s ON s.id = r.moved_site"
        " WHERE r.name = ? AND r.released_at > ?",
        (name, since),
    ).fetchone()


# Admin (read-only lists for /admin, app/api/admin_views.py). Every query names its columns,
# so key_hash and created_ip_hash can never reach a page, and every list is paged with
# LIMIT/OFFSET. Each returns (total matching rows, this page's rows).

KINDS = (KIND_STANDARD, KIND_KEPT, KIND_TRIAL)
_KEY_COLUMNS = (
    "k.id, k.name, k.kind, k.email, k.created_at, k.expires_at, k.revoked_at, k.kept_at, k.purged_at,"
    " k.email_verified_at, k.publish_count, k.update_count,"
    " (SELECT COUNT(*) FROM sites s WHERE s.key_id = k.id) AS sites"
)
_SITE_COLUMNS = (
    "s.id, s.slug, s.key_id, s.version, s.created_at, s.updated_at, s.key_kind,"
    " k.name AS key_name, k.kind AS current_kind, k.expires_at, k.revoked_at, k.update_count,"
    " (SELECT COUNT(*) FROM released_names r WHERE r.moved_site = s.id AND r.released_at > ?) AS old_names"
)
SITE_SORTS = {
    "updated": "s.updated_at DESC, s.id",
    "created": "s.created_at DESC, s.id",
    "oldest": "s.created_at, s.id",
    "name": "s.slug",
    "version": "s.version DESC, s.slug",
}
KEY_SORTS = {
    "newest": "k.id DESC",
    "oldest": "k.id",
    "expires": "k.expires_at IS NULL, k.expires_at, k.id",
    "publishes": "k.publish_count DESC, k.id DESC",
    "updates": "k.update_count DESC, k.id DESC",
    "name": "k.name, k.id",
}
KEY_STATES = ("active", "revoked", "expired", "purged")
NAME_SORTS = {"newest": "r.released_at DESC, r.name", "oldest": "r.released_at, r.name", "name": "r.name"}
NAME_STATES = ("held", "over")
NAME_KINDS = ("renamed", "deleted")


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _paged(conn: sqlite3.Connection, select: str, count_from: str, where: list[str], args: list, order: str,
           limit: int, offset: int, head_args: tuple = ()) -> tuple[int, list[sqlite3.Row]]:
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = int(conn.execute(f"SELECT COUNT(*) AS n FROM {count_from}{clause}", args).fetchone()["n"])
    rows = conn.execute(
        f"SELECT {select} FROM {count_from}{clause} ORDER BY {order} LIMIT ? OFFSET ?",
        (*head_args, *args, limit, offset),
    ).fetchall()
    return total, rows


def admin_sites(conn: sqlite3.Connection, *, hold_start: str, q: str = "", kind: str = "", renamed: bool = False,
                key_id: int | None = None, sort: str = "updated", limit: int = 50,
                offset: int = 0) -> tuple[int, list[sqlite3.Row]]:
    """Sites with their key, for /admin/sites. q: part of the name, or a site id."""
    where: list[str] = []
    args: list = []
    if q:
        where.append("(s.slug LIKE ? ESCAPE '\\' OR s.id = ?)")
        args += [_like(q), q]
    if key_id is not None:
        where.append("s.key_id = ?")
        args.append(key_id)
    if kind in KINDS:
        where.append("s.key_kind = ?")
        args.append(kind)
    if renamed:
        where.append("EXISTS (SELECT 1 FROM released_names r WHERE r.moved_site = s.id AND r.released_at > ?)")
        args.append(hold_start)
    return _paged(conn, _SITE_COLUMNS, "sites s JOIN keys k ON k.id = s.key_id", where, args,
                  SITE_SORTS.get(sort, SITE_SORTS["updated"]), limit, offset, (hold_start,))


def admin_site(conn: sqlite3.Connection, site_id: str, hold_start: str) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {_SITE_COLUMNS} FROM sites s JOIN keys k ON k.id = s.key_id WHERE s.id = ?", (hold_start, site_id)
    ).fetchone()


def admin_trial_sites(conn: sqlite3.Connection, *, hold_start: str, limit: int = 50,
                      offset: int = 0) -> tuple[int, list[sqlite3.Row]]:
    """Live trial sites, soonest expiry first, with their key's site count (for its limits)."""
    return _paged(
        conn, _SITE_COLUMNS + ", (SELECT COUNT(*) FROM sites o WHERE o.key_id = s.key_id) AS key_sites",
        "sites s JOIN keys k ON k.id = s.key_id", ["s.key_kind = 'trial'"], [],
        "k.expires_at IS NULL, k.expires_at, s.slug", limit, offset, (hold_start,),
    )


def admin_keys(conn: sqlite3.Connection, *, now: str, q: str = "", kind: str = "", state: str = "",
               sort: str = "newest", limit: int = 50, offset: int = 0) -> tuple[int, list[sqlite3.Row]]:
    """Keys for /admin/keys (never the key or its hash). q: an id, or part of the name or email."""
    where: list[str] = []
    args: list = []
    if q:
        where.append("(CAST(k.id AS TEXT) = ? OR k.name LIKE ? ESCAPE '\\' OR k.email LIKE ? ESCAPE '\\')")
        args += [q, _like(q), _like(q)]
    if kind in KINDS:
        where.append("k.kind = ?")
        args.append(kind)
    if state == "active":
        where.append("k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at > ?)")
        args.append(now)
    elif state == "revoked":
        where.append("k.revoked_at IS NOT NULL")
    elif state == "expired":
        where.append("k.revoked_at IS NULL AND k.expires_at IS NOT NULL AND k.expires_at <= ?")
        args.append(now)
    elif state == "purged":
        where.append("k.purged_at IS NOT NULL")
    return _paged(conn, _KEY_COLUMNS, "keys k", where, args, KEY_SORTS.get(sort, KEY_SORTS["newest"]), limit, offset)


def admin_key(conn: sqlite3.Connection, key_id: int) -> sqlite3.Row | None:
    return conn.execute(f"SELECT {_KEY_COLUMNS} FROM keys k WHERE k.id = ?", (key_id,)).fetchone()


def admin_key_sites(conn: sqlite3.Connection, key_id: int, hold_start: str, limit: int = 200) -> list[sqlite3.Row]:
    return conn.execute(
        f"SELECT {_SITE_COLUMNS} FROM sites s JOIN keys k ON k.id = s.key_id WHERE s.key_id = ?"
        " ORDER BY s.created_at, s.id LIMIT ?",
        (hold_start, key_id, limit),
    ).fetchall()


def admin_names(conn: sqlite3.Connection, *, hold_start: str, q: str = "", state: str = "", kind: str = "",
                sort: str = "newest", limit: int = 50, offset: int = 0) -> tuple[int, list[sqlite3.Row]]:
    """Released names (deleted or renamed sites') for /admin/names, with the site a renamed
    one points at. state "held": released after hold_start; "over": the hold has ended."""
    where: list[str] = []
    args: list = []
    if q:
        where.append("r.name LIKE ? ESCAPE '\\'")
        args.append(_like(q))
    if state == "held":
        where.append("r.released_at > ?")
        args.append(hold_start)
    elif state == "over":
        where.append("r.released_at <= ?")
        args.append(hold_start)
    if kind == "renamed":
        where.append("r.moved_site IS NOT NULL")
    elif kind == "deleted":
        where.append("r.moved_site IS NULL")
    return _paged(
        conn, "r.name, r.released_at, r.key_id, r.moved_site, s.slug AS moved_to",
        "released_names r LEFT JOIN sites s ON s.id = r.moved_site", where, args,
        NAME_SORTS.get(sort, NAME_SORTS["newest"]), limit, offset,
    )


# Admin log (append-only; see the admin_log table). Only INSERT and SELECT here.

LOG_SOURCES = ("admin page", "cli")
LOG_ACTIONS = ("delete-site", "revoke-key", "delete-key", "upgrade-key", "release-name", "trial-disable")


def add_log(conn: sqlite3.Connection, *, at: str, source: str, action: str, result: str, detail: str = "",
            site_id: str | None = None, site_name: str | None = None, key_id: int | None = None,
            name: str | None = None, nonce_hash: str | None = None) -> int:
    """One line in the admin log; returns its id. Works inside or outside a transaction."""
    cur = conn.execute(
        "INSERT INTO admin_log (at, source, action, result, detail, site_id, site_name, key_id, name, nonce_hash)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (at, source, action, result, detail, site_id, site_name, key_id, name, nonce_hash),
    )
    return int(cur.lastrowid)


_LOG_COLUMNS = "id, at, source, action, result, detail, site_id, site_name, key_id, name"


def get_log(conn: sqlite3.Connection, log_id: int) -> sqlite3.Row | None:
    return conn.execute(f"SELECT {_LOG_COLUMNS} FROM admin_log WHERE id = ?", (log_id,)).fetchone()


def log_done_with_nonce(conn: sqlite3.Connection, nonce_hash: str) -> sqlite3.Row | None:
    """The action a one-time admin token already completed, if any."""
    return conn.execute(
        f"SELECT {_LOG_COLUMNS} FROM admin_log WHERE nonce_hash = ? AND result = 'done'", (nonce_hash,)
    ).fetchone()


def admin_log(conn: sqlite3.Connection, *, action: str = "", limit: int = 50,
              offset: int = 0) -> tuple[int, list[sqlite3.Row]]:
    """Newest first, for /admin/log."""
    where = ["action = ?"] if action in LOG_ACTIONS else []
    args = [action] if where else []
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = int(conn.execute(f"SELECT COUNT(*) AS n FROM admin_log{clause}", args).fetchone()["n"])
    rows = conn.execute(
        f"SELECT {_LOG_COLUMNS} FROM admin_log{clause} ORDER BY at DESC, id DESC LIMIT ? OFFSET ?",
        (*args, limit, offset),
    ).fetchall()
    return total, rows


def count_valid_trial_keys(conn: sqlite3.Connection, now: str) -> tuple[int, int]:
    """Trial keys trial-disable would revoke now, and their sites."""
    row = conn.execute(
        "SELECT COUNT(*) AS keys, COALESCE(SUM((SELECT COUNT(*) FROM sites s WHERE s.key_id = k.id)), 0) AS sites"
        " FROM keys k WHERE k.kind = 'trial' AND k.revoked_at IS NULL AND k.expires_at > ?",
        (now,),
    ).fetchone()
    return int(row["keys"]), int(row["sites"])


def released_name(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    """For /admin/names/{name}: the released name with the site a renamed one points at."""
    return conn.execute(
        "SELECT r.name, r.released_at, r.key_id, r.moved_site, s.slug AS moved_to FROM released_names r"
        " LEFT JOIN sites s ON s.id = r.moved_site WHERE r.name = ?",
        (name,),
    ).fetchone()

"""Blocking site logic: upload validation, writes and reads. Routes call it through
run_in_threadpool.

Writes follow the step order in DESIGN.md ("Storage and versioning") literally: each one
holds a single BEGIN IMMEDIATE transaction across its file writes and pointer switch.
"""

from __future__ import annotations

import base64
import binascii
import errno
import json
import logging
import os
import secrets
import sqlite3
import stat
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app import names
from app.api.errors import (
    ApiError,
    key_expired,
    name_invalid,
    name_not_allowed,
    name_unavailable,
    site_not_found,
    unauthorized,
)
from app.api.schemas import CreateIn, RenameIn, UploadFileIn, UploadIn, describe
from app.storage import db, htmlscan, mime, paths
from app.trial_rules import TRIAL_EXTENSIONS, TrialLimits, rules_url, size_words
from app.siteurl import site_url
from app.storage.layout import (
    KEPT_MARKER,
    MARKER_DIRNAMES,
    RESERVED_LABELS,
    SITE_ID_RE,
    Layout,
    remove_entry,
    tree_size,
)

logger = logging.getLogger("agentack.api")

MAX_FILE_BYTES = 1024 * 1024
MAX_FILES = 100
MAX_SITES_PER_KEY = 10
# Build tokens (README "Build tokens"): how long one lives, and how many an account may get
# in any hour.
BUILD_TOKEN_MINUTES = 60
BUILD_TOKENS_PER_HOUR = 20


@dataclass(frozen=True)
class UploadFile:
    path: str
    data: bytes


# Readable random names tried before falling back to an old-style slug (new_slug), so making
# a site never fails because of names.
RANDOM_NAME_TRIES = 8
# PATCH /v1/sites/{id}: renames per site in any 24 hours (README "Renaming").
RENAMES_PER_DAY = names.RENAMES_PER_DAY


def new_slug() -> str:
    """16 random chars of [a-z2-7] (80 bits), never a reserved hostname label. Only the last
    fallback for a new site's name (SiteService._random_name)."""
    while True:
        slug = base64.b32encode(secrets.token_bytes(10)).decode().lower()
        if slug not in RESERVED_LABELS:
            return slug


# Upload validation, in the DESIGN.md check order after the body is read:
# JSON parse (400) → file count (422) → schema (422) → per file: path rules (422),
# extension (415), decode (400), size (413) → whole upload: collisions, index.html (422).


def _reject_constant(name: str) -> None:
    # json.loads accepts NaN, Infinity and -Infinity, which are not valid JSON.
    raise ValueError(f"invalid JSON constant {name}")


def parse_upload(raw: bytes) -> list[UploadFile]:
    """PUT /v1/sites/{id}: the files. A "name" field is refused like any unknown field."""
    return _parse(raw, UploadIn)[0]


def parse_create(raw: bytes) -> tuple[list[UploadFile], str | None]:
    """POST /v1/sites: the files, and the requested site name trimmed and lowercased (None:
    the server picks one). A name that breaks the format is a 400 here, before any write."""
    files, upload = _parse(raw, CreateIn)
    requested = upload.name
    if requested is None or not requested.strip():
        return files, None
    name = names.normalize(requested)
    if name is None:
        raise name_invalid()
    return files, name


def parse_rename(raw: bytes) -> str:
    """PATCH /v1/sites/{id}: the new name, trimmed and lowercased. Anything but {"name": "..."}
    is a 422; a name that breaks the format, a 400."""
    try:
        payload = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise ApiError(400, "bad_request", "request body is not valid JSON") from None
    try:
        body = RenameIn.model_validate(payload)
    except ValidationError as exc:
        raise ApiError(422, "validation_error", describe(exc)) from None
    name = names.normalize(body.name)
    if name is None:
        raise name_invalid()
    return name


def _parse(raw: bytes, model: type[UploadIn]) -> tuple[list[UploadFile], Any]:
    try:
        payload = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise ApiError(400, "bad_request", "request body is not valid JSON") from None
    # Count first: it bounds everything below to MAX_FILES entries.
    raw_files = payload.get("files") if isinstance(payload, dict) else None
    if isinstance(raw_files, list) and len(raw_files) > MAX_FILES:
        raise ApiError(422, "too_many_files", f"{len(raw_files)} files; the limit is {MAX_FILES}")
    try:
        upload = model.model_validate(payload)
    except ValidationError as exc:
        raise ApiError(422, "validation_error", describe(exc)) from None

    files: list[UploadFile] = []
    for item in upload.files:
        try:
            paths.validate_path(item.path)
        except paths.PathError as exc:
            raise ApiError(422, "path_invalid", str(exc)) from None
        try:
            paths.check_extension(item.path)
        except paths.ExtensionError as exc:
            raise ApiError(415, "unsupported_media_type", str(exc)) from None
        data = _decode(item)
        if len(data) > MAX_FILE_BYTES:
            raise ApiError(
                413,
                "payload_too_large",
                f"{item.path!r} is {len(data)} bytes; the limit is {MAX_FILE_BYTES} per file",
            )
        files.append(UploadFile(item.path, data))

    try:
        paths.check_collisions(f.path for f in files)
    except paths.PathError as exc:
        raise ApiError(422, "path_invalid", str(exc)) from None
    if not any(f.path == "index.html" for f in files):
        raise ApiError(422, "index_missing", "index.html is required at the root")
    return files, upload


def _decode(item: UploadFileIn) -> bytes:
    if item.encoding == "base64":
        try:
            return base64.b64decode(item.content, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError(400, "bad_request", f"content of {item.path!r} is not valid base64") from None
    try:
        return item.content.encode("utf-8")
    except UnicodeEncodeError:
        raise ApiError(400, "bad_request", f"content of {item.path!r} is not valid Unicode") from None


Clock = Callable[[], datetime]


# Upload rules for trial keys: limits, types and wording live in app.trial_rules, shared
# with the pages that explain them.
NOT_FOR_PERMANENT = "Permanent keys don't have this limit."
# A kept key is the visitor's "permanent" key, but it keeps the demo rules.
KEPT_SUFFIX = (
    "Kept keys keep the demo-site rules until the operator lifts them. This is checked "
    "on every request: if the user says the rules were lifted, send the request again "
    "instead of repeating this error."
)
# With AGENTACK_CONTACT_EMAIL set, the kept-key message also says whom to ask.
KEPT_SUFFIX_WITH_CONTACT = (
    "Kept keys keep the demo-site rules until the operator lifts them; to ask, email {contact}. "
    "This is checked on every request: if the user says the rules were lifted, send the "
    "request again instead of repeating this error."
)
# UTF-32 first: its little-endian BOM starts with the UTF-16 one.
_FOREIGN_BOMS = (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff", b"\xff\xfe", b"\xfe\xff")


class TrialRejected(Exception):
    """A trial upload breaks a rule. Raised under the write lock; turned into a 422 (and
    counted) by the caller once the transaction is rolled back."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.kind = db.KIND_TRIAL


_kib = size_words


def check_trial_files(files: list[UploadFile], limits: TrialLimits) -> None:
    """The content rules for trial uploads, in a fixed order. Raises TrialRejected."""
    if len(files) > limits.max_files:
        raise TrialRejected("too_many_files", f"trial sites can have at most {limits.max_files} files; this upload has {len(files)}.")
    for f in files:
        ext = mime.extension(f.path)
        if ext not in TRIAL_EXTENSIONS:
            allowed = ", ".join(f".{e}" for e in sorted(TRIAL_EXTENSIONS))
            raise TrialRejected("file_type", f"{f.path!r}: trial sites can only hold {allowed} files.")
        if len(f.data) > limits.max_file_bytes:
            raise TrialRejected("file_too_large", f"{f.path!r} is {len(f.data)} bytes; trial sites allow at most {_kib(limits.max_file_bytes)} per file.")
    total = sum(len(f.data) for f in files)
    if total > limits.max_site_bytes:
        raise TrialRejected("site_too_large", f"this upload is {total} bytes; trial sites allow at most {_kib(limits.max_site_bytes)} in all.")
    for f in files:
        if mime.extension(f.path) == "html":
            # The scanner reads bytes; a browser honours a BOM over the charset=utf-8
            # header. So trial HTML must be plain UTF-8 (a UTF-8 BOM is fine), or what the
            # scanner checks isn't what the browser shows.
            if f.data.startswith(_FOREIGN_BOMS):
                raise TrialRejected("encoding", f"{f.path!r}: pages on trial sites must be UTF-8; UTF-16 and UTF-32 aren't allowed.")
            try:
                f.data.decode("utf-8")
            except UnicodeDecodeError:
                raise TrialRejected("encoding", f"{f.path!r}: pages on trial sites must be valid UTF-8.") from None
            violations = htmlscan.scan(f.data).violations
            if violations:
                reason, message = violations[0]
                raise TrialRejected(reason, f"{f.path!r}: {message}.")


@dataclass(frozen=True)
class OperatorResult:
    """What an operator action (SiteService.op_*) did. message is one line for the operator,
    with no secret in it; reason is a short code when refused. log_id: its admin_log line."""

    done: bool
    message: str
    log_id: int
    reason: str = ""
    count: int = 0
    extra: int = 0
    key_id: int | None = None
    site_id: str | None = None
    name: str | None = None


class PurgeRefused(Exception):
    """The purge was asked to delete a site whose key is not an expired trial key."""


def system_clock() -> datetime:
    return datetime.now(UTC)


class SiteService:
    def __init__(
        self,
        layout: Layout,
        sites_base_url: str,
        clock: Clock = system_clock,
        trial_limits: TrialLimits = TrialLimits(),
        contact_email: str = "",
        sites_domain: str = "",
    ) -> None:
        self.layout = layout
        self.trial_limits = trial_limits
        # Shown where a key hits a limit only the operator can lift. Empty: not shown.
        self.contact_email = contact_email
        self.sites_base_url = sites_base_url.rstrip("/")
        # AGENTACK_SITES_DOMAIN: sites at <slug>.<domain>; empty: at <sites base URL>/s/<slug>/.
        self.sites_domain = sites_domain
        # Every timestamp and every expiry check reads this clock; tests swap it.
        self.clock = clock

    def now(self) -> str:
        return db.iso(self.clock())

    def _connect(self) -> closing[sqlite3.Connection]:
        return closing(db.connect(self.layout.db_path))

    def site_url(self, slug: str) -> str:
        return site_url(slug, self.sites_base_url, self.sites_domain)

    def _summary(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "slug": row["slug"],
            "url": self.site_url(row["slug"]),
            "version": row["version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _owned_site(conn: sqlite3.Connection, key_id: int, site_id: str) -> sqlite3.Row | None:
        if not SITE_ID_RE.fullmatch(site_id):
            return None
        return db.get_site(conn, site_id, key_id)

    def _require_active_key(self, conn: sqlite3.Connection, key_id: int) -> sqlite3.Row:
        # Auth ran before the body streamed; re-check under the lock so a key revoked or
        # expired mid-upload can't finish the write.
        row = db.get_unrevoked_key(conn, key_id)
        if row is None:
            raise unauthorized("invalid API key")
        if db.is_expired(row, self.now()):
            raise key_expired()
        return row

    # Auth and reads

    def authenticate(self, key: str) -> int:
        """The key's id. 401 for an unknown or revoked key, and for an expired one."""
        with self._connect() as conn:
            row = db.find_unrevoked_key(conn, db.hash_key(key))
        if row is None:
            raise unauthorized("invalid API key")
        if db.is_expired(row, self.now()):
            raise key_expired()
        return int(row["id"])

    def authenticate_build_token(self, token: str) -> int:
        """The id of the key a build token acts as: its account's one unrevoked key. 401 for
        an unknown, expired or revoked token, or an account that no longer has a key; the
        account key's own expiry (a guest's) still applies."""
        now = self.now()
        with self._connect() as conn:
            key = db.build_token_key(conn, db.hash_key(token), now)
        if key is None:
            raise unauthorized("invalid build token")
        if db.is_expired(key, now):
            raise key_expired()
        return int(key["id"])

    def mint_build_token(self, key_id: int) -> dict[str, Any]:
        """POST /v1/build-tokens: a new token for the key's account, BUILD_TOKEN_MINUTES long.
        At most BUILD_TOKENS_PER_HOUR per account per hour. Only its hash is stored."""
        token = db.generate_build_token()
        moment = self.clock()
        now = db.iso(moment)
        expires_at = db.iso(moment + timedelta(minutes=BUILD_TOKEN_MINUTES))
        with self._connect() as conn:
            db.begin(conn)
            try:
                key = self._require_active_key(conn, key_id)
                account_id = db.account_id_of(conn, int(key["id"]))
                used, oldest = db.build_tokens_since(conn, account_id, db.iso(moment - timedelta(hours=1)))
                if used >= BUILD_TOKENS_PER_HOUR:
                    db.rollback(conn)
                    raise self._build_token_limit(oldest, moment)
                db.add_build_token(conn, db.hash_key(token), account_id, now, expires_at)
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        return {"token": token, "expires_at": expires_at, "expires_in": BUILD_TOKEN_MINUTES * 60}

    @staticmethod
    def _build_token_limit(oldest: str | None, moment: datetime) -> ApiError:
        wait = 60
        if oldest is not None:
            freed = datetime.strptime(oldest, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) + timedelta(hours=1)
            wait = max(1, int((freed - moment).total_seconds()) + 1)
        return ApiError(
            429,
            "rate_limited",
            f"Too many build tokens; at most {BUILD_TOKENS_PER_HOUR} an hour. Try again later.",
            headers={"Retry-After": str(wait)},
        )

    def revoke_build_tokens(self, key_id: int) -> int:
        """DELETE /v1/build-tokens: every live token of the key's account stops now."""
        with self._connect() as conn:
            db.begin(conn)
            try:
                key = self._require_active_key(conn, key_id)
                count = db.revoke_build_tokens(conn, db.account_id_of(conn, int(key["id"])), self.now())
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        return count

    def delete_expired_build_tokens(self) -> int:
        """For the purger: forget every expired build token."""
        with self._connect() as conn:
            db.begin(conn)
            try:
                count = db.delete_expired_build_tokens(conn, self.now())
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        return count

    def require_site(self, key_id: int, site_id: str) -> None:
        """404 unless the site exists and belongs to key_id. Used before reading a body."""
        with self._connect() as conn:
            if self._owned_site(conn, key_id, site_id) is None:
                raise site_not_found()

    def account(self, key_id: int) -> dict[str, Any]:
        """What this key is, what it may do and how much of it is used: GET /v1/account.
        Counts and limits only; never the key, its name or its email."""
        with self._connect() as conn:
            key = db.get_unrevoked_key(conn, key_id)
            if key is None:
                raise unauthorized("invalid API key")
            sites = db.count_sites(conn, key_id)
            account_id = db.account_id_of(conn, key_id)
        kind = key["kind"]
        restricted = kind in db.RESTRICTED_KINDS
        limits = self.trial_limits
        caps = self.key_limits(kind)
        expires_in = None
        if key["expires_at"] is not None:
            deadline = datetime.strptime(key["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            expires_in = max(0, int((deadline - self.clock()).total_seconds()))
        result: dict[str, Any] = {
            # Opaque and stable: the same through a key rotation and a sign-in, never derived
            # from the key, its id or the email (db.new_account_id).
            "account_id": account_id,
            "kind": kind,
            "expires_at": key["expires_at"],
            # Seconds left by the server's clock, so a countdown on a device with a wrong
            # clock still ends on time. None for keys that never expire.
            "expires_in": expires_in,
            "sites": {"used": sites, "limit": caps["sites"]},
            "updates": {"used": int(key["update_count"]), "limit": caps["updates"]},
        }
        if restricted:
            result["uploads"] = {
                "max_files": limits.max_files,
                "max_file_bytes": limits.max_file_bytes,
                "max_site_bytes": limits.max_site_bytes,
                "file_types": sorted(TRIAL_EXTENSIONS),
                "rules": rules_url(self.sites_base_url),
            }
        else:
            result["uploads"] = {"max_files": MAX_FILES, "max_file_bytes": MAX_FILE_BYTES}
        result["next_step"] = self._next_step(kind, key["expires_at"])
        result["contact"] = self.contact_email or None
        return result

    def key_limits(self, kind: str) -> dict[str, int | None]:
        """How many sites a key of this kind may have, and how many updates (None: no
        limit). The one rule for GET /v1/account and /admin."""
        if kind in db.RESTRICTED_KINDS:
            return {"sites": self.trial_limits.max_sites, "updates": self.trial_limits.max_updates}
        return {"sites": MAX_SITES_PER_KEY, "updates": None}

    def _next_step(self, kind: str, expires_at: str | None) -> str | None:
        """One sentence for a person (or the agent relaying it) on how to get past the limits."""
        if kind == db.KIND_TRIAL:
            return (
                f"This free key and its sites expire at {expires_at}. To keep the sites, use "
                f"\"Keep it\" on {self.sites_base_url}/ before then."
            )
        if kind == db.KIND_KEPT:
            ask = f"email {self.contact_email}" if self.contact_email else "ask the operator of this server"
            return f"This key has the free-trial limits. To have them lifted, {ask}."
        return None

    def list_sites(self, key_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            rows = db.list_sites(conn, key_id)
        return {"sites": [self._summary(row) for row in rows]}

    def get_site(self, key_id: int, site_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = self._owned_site(conn, key_id, site_id)
        if row is None:
            raise site_not_found()
        summary = self._summary(row)
        return {
            "id": summary["id"],
            "slug": summary["slug"],
            "status": "live",
            "url": summary["url"],
            "version": summary["version"],
            "files": self.list_files(row["id"], row["version"]),
            "created_at": summary["created_at"],
            "updated_at": summary["updated_at"],
        }

    def list_files(self, site_id: str, version: int) -> list[dict[str, Any]]:
        version_dir = self.layout.version_dir(site_id, version)
        files = []
        for dirpath, _dirnames, filenames in os.walk(version_dir):
            for name in filenames:
                full = Path(dirpath, name)
                try:
                    st = full.lstat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    files.append({"path": full.relative_to(version_dir).as_posix(), "size": st.st_size})
        files.sort(key=lambda f: f["path"])
        return files

    # Writes

    def _trial_rule(self, call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return call()
        except TrialRejected as exc:
            # The write transaction is rolled back by now; count the reason on its own.
            self._count_rejection(exc.reason)
            if exc.kind != db.KIND_KEPT:
                suffix = NOT_FOR_PERMANENT
            elif self.contact_email:
                suffix = KEPT_SUFFIX_WITH_CONTACT.format(contact=self.contact_email)
            else:
                suffix = KEPT_SUFFIX
            raise ApiError(
                422, "trial_limit", f"{exc.message} {suffix}", docs=rules_url(self.sites_base_url)
            ) from None

    @staticmethod
    def _check_restricted(key: sqlite3.Row, check: Callable[[], None]) -> None:
        try:
            check()
        except TrialRejected as exc:
            exc.kind = key["kind"]
            raise

    def _check_create(self, conn: sqlite3.Connection, key_id: int, files: list[UploadFile]) -> None:
        limits = self.trial_limits
        used = db.count_sites(conn, key_id)
        if used >= limits.max_sites:
            raise TrialRejected(
                "site_limit",
                f"this key can have at most {limits.max_sites} sites and has {used}; delete one to publish another.",
            )
        check_trial_files(files, limits)

    def _check_replace(self, key: sqlite3.Row, files: list[UploadFile]) -> None:
        limits = self.trial_limits
        if key["update_count"] >= limits.max_updates:
            raise TrialRejected(
                "update_limit",
                f"this key can update its sites at most {limits.max_updates} times and has used all of them.",
            )
        check_trial_files(files, limits)

    def _count_rejection(self, reason: str) -> None:
        try:
            with self._connect() as conn:
                db.begin(conn)
                try:
                    db.record_rejection(conn, reason)
                    db.commit(conn)
                except BaseException:
                    db.rollback(conn)
                    raise
        except sqlite3.Error:
            logger.exception("could not count a rejected trial upload")

    def create_site(self, key_id: int, files: list[UploadFile], name: str | None = None) -> dict[str, Any]:
        """name: a requested name, already normalized (parse_create); None: picked here."""
        return self._trial_rule(lambda: self._create_site(key_id, files, name))

    def replace_site(self, key_id: int, site_id: str, files: list[UploadFile]) -> dict[str, Any]:
        return self._trial_rule(lambda: self._replace_site(key_id, site_id, files))

    def _create_site(self, key_id: int, files: list[UploadFile], name: str | None) -> dict[str, Any]:
        site_id = str(uuid.uuid4())
        with self._connect() as conn:
            # 1. Lock, then count inside the transaction so concurrent POSTs can't pass 10.
            db.begin(conn)
            try:
                key = self._require_active_key(conn, key_id)
                if name is not None and key["kind"] == db.KIND_TRIAL:
                    raise name_not_allowed()
                if key["kind"] in db.RESTRICTED_KINDS:
                    self._check_restricted(key, lambda: self._check_create(conn, key_id, files))
                if db.count_sites(conn, key_id) >= MAX_SITES_PER_KEY:
                    ask = f"; to have the limit raised, email {self.contact_email}" if self.contact_email else ""
                    raise ApiError(
                        422,
                        "site_limit_reached",
                        f"this key already owns {MAX_SITES_PER_KEY} sites; delete one to publish another{ask}",
                    )
                # The name is checked and taken under the same lock as the insert below, so
                # two requests can't both get it (sites.slug is UNIQUE as well).
                slug = self._pick_name(conn, key_id, key["kind"], name, files)
                # 2. Write v1/ fully, then current.
                self._write_version(site_id, 1, files)
                self.layout.write_current(site_id, 1)
                # 3. Insert the row and commit. The site records its key's kind, so trial
                # sites can be found (and later expired) without joining on keys.
                db.insert_site(conn, site_id, slug, key_id, 1, self.now(), key["kind"])
                db.claim_name(conn, slug)
                db.record_publish(conn, key_id)
                db.commit(conn)
            except BaseException:
                # Clean up while the lock is still held, then roll back.
                try:
                    self._cleanup(self.layout.site_dir(site_id))
                finally:
                    db.rollback(conn)
                raise
        # 4. The trial marker first, so a trial site is never served without its banner;
        # then writing the slug file publishes the site.
        self._sync_trial_marker(slug, key)
        self.layout.write_slug(slug, site_id)
        # The key took back one of its renamed sites' old names: that redirect ends (the
        # site's own pointer already wins over it).
        self._drop_moved(slug)
        if key["kind"] == db.KIND_TRIAL:
            logger.info("trial key %d published a site", key_id)
        return {"id": site_id, "slug": slug, "url": self.site_url(slug), "version": 1}

    def _replace_site(self, key_id: int, site_id: str, files: list[UploadFile]) -> dict[str, Any]:
        with self._connect() as conn:
            db.begin(conn)
            new_dir: Path | None = None
            try:
                # 1. Re-read the row under the lock; drop leftovers from a crashed PUT.
                key = self._require_active_key(conn, key_id)
                row = self._owned_site(conn, key_id, site_id)
                if row is None:
                    raise site_not_found()
                slug, n = row["slug"], row["version"]
                if key["kind"] in db.RESTRICTED_KINDS:
                    self._check_restricted(key, lambda: self._check_replace(key, files))
                # Refresh the marker from the key as it is now (before the switch).
                self._sync_trial_marker(slug, key)
                for k in self.layout.list_versions(site_id):
                    if k > n:
                        remove_entry(self.layout.version_dir(site_id, k))
                # 2. Write v{n+1}/ fully.
                new_dir = self.layout.version_dir(site_id, n + 1)
                self._write_version(site_id, n + 1, files)
                # 3. The atomic switch.
                self.layout.write_current(site_id, n + 1)
            except BaseException:
                # Clean up while the lock is still held, so the next PUT can't reuse v{n+1}
                # while it is being deleted. Then roll back.
                try:
                    if new_dir is not None:
                        self._cleanup(new_dir)
                finally:
                    db.rollback(conn)
                raise
            # 4. Record the new version and commit; on failure, switch back, then delete v{n+1}.
            try:
                db.set_site_version(conn, site_id, n + 1, self.now())
                db.record_update(conn, key_id)
                db.commit(conn)
            except BaseException:
                try:
                    # If the switch back failed, v{n+1} is still live: keep it.
                    if self._restore_current(site_id, n):
                        self._cleanup(new_dir)
                finally:
                    db.rollback(conn)
                raise
        # 5. After COMMIT, remove the previous version(s).
        for k in self.layout.list_versions(site_id):
            if k <= n:
                self._cleanup(self.layout.version_dir(site_id, k))
        return {"id": site_id, "slug": slug, "url": self.site_url(slug), "version": n + 1}

    def delete_site(self, key_id: int, site_id: str) -> None:
        self._delete(key_id, site_id, self._require_active_key, mark_expired=False)

    def purge_site(self, key_id: int, site_id: str) -> int:
        """Delete one site of an expired trial key (the scheduled purge), leaving the
        "this demo site has expired" marker. Returns the bytes freed."""
        return self._delete(key_id, site_id, self._require_purgeable_key, mark_expired=True)

    def _require_purgeable_key(self, conn: sqlite3.Connection, key_id: int) -> sqlite3.Row:
        # Re-checked under the write lock, from the key's current state: a standard key
        # (or a trial key turned standard by a later "Keep it") is never purged.
        row = db.get_key_state(conn, key_id)
        if row is None or row["kind"] != db.KIND_TRIAL:
            raise PurgeRefused(f"key {key_id} is not a trial key")
        if row["expires_at"] is None or row["expires_at"] > self.now():
            raise PurgeRefused(f"key {key_id} has not expired")
        return row

    def _delete(
        self, key_id: int, site_id: str, check_key: Callable[..., Any], *, mark_expired: bool, hold_from_owner: bool = False
    ) -> int:
        """The one delete path, for DELETE /v1/sites/{id} and for the purge. Returns the
        bytes of site files removed. hold_from_owner: the name is held from its own key too
        (an operator's abuse delete), not only from the others."""
        with self._connect() as conn:
            db.begin(conn)
            slug: str | None = None
            marked = False
            try:
                check_key(conn, key_id)
                row = self._owned_site(conn, key_id, site_id)
                if row is None:
                    raise site_not_found()
                if mark_expired:
                    self.layout.mark_expired(row["slug"])
                    marked = True
                # Removing the slug file unpublishes the site at once.
                self.layout.remove_slug(row["slug"])
                slug = row["slug"]
                db.delete_site(conn, site_id)
                # The name stays unavailable to other keys for RELEASE_DAYS, so nobody
                # else can put a site at an address people still have; after an abuse
                # delete, to its own key as well (no key_id: held from everyone).
                owner = None if hold_from_owner else int(row["key_id"])
                db.release_name(conn, slug, owner, self.now())
                # The site's old names (renames) stop redirecting; their holds stay.
                moved = db.forget_moves(conn, site_id, hold_from_owner=hold_from_owner)
                db.commit(conn)
            except BaseException:
                # Republish while the lock is still held, then roll back.
                try:
                    if slug is not None:
                        self._restore_slug(slug, site_id)
                    if marked:
                        self.layout.unmark_expired(row["slug"])
                finally:
                    db.rollback(conn)
                raise
        # The site is gone: no banner marker left behind (the purge's "expired" one stays).
        self._drop_trial_marker(row["slug"])
        for name in moved:
            self._drop_moved(name)
        site_dir = self.layout.site_dir(site_id)
        freed = tree_size(site_dir)
        self._cleanup(site_dir)
        return freed

    # Site names (app/names.py)

    def _name_free(self, conn: sqlite3.Connection, name: str, key_id: int) -> bool:
        """True if no site has the name and nobody else gave it up in the last RELEASE_DAYS.
        A pointer file or an expired-site marker without a site row (a lost DB, or a trial
        site purged before names were recorded) keeps the name too: writing it would take
        over that address."""
        if db.name_taken(conn, name):
            return False
        since = db.iso(self.clock() - timedelta(days=names.RELEASE_DAYS))
        if db.name_held(conn, name, key_id, since):
            return False
        return not (os.path.lexists(self.layout.slug_file(name)) or os.path.lexists(self.layout.expired_dir / name))

    def _usable(self, conn: sqlite3.Connection, name: str, key_id: int) -> bool:
        return not names.is_blocked(name) and self._name_free(conn, name, key_id)

    def _pick_name(
        self, conn: sqlite3.Connection, key_id: int, kind: str, chosen: str | None, files: list[UploadFile]
    ) -> str:
        """The new site's name: the chosen one (409 if it can't be had), else one from the
        page's <title> or first <h1> (then name-2 ... name-9 if it's taken), else a readable
        random one. Trial keys always get a random one."""
        if chosen is not None:
            if not self._usable(conn, chosen, key_id):
                raise name_unavailable()
            return chosen
        if kind != db.KIND_TRIAL:
            index = next((f.data for f in files if f.path == "index.html"), b"")
            base = names.from_html(index)
            if base is not None and not names.is_blocked(base):
                for candidate in names.numbered(base):
                    if self._usable(conn, candidate, key_id):
                        return candidate
        return self._random_name(conn, key_id)

    def _random_name(self, conn: sqlite3.Connection, key_id: int) -> str:
        for _ in range(RANDOM_NAME_TRIES):
            candidate = names.random_name()
            if self._usable(conn, candidate, key_id):
                return candidate
        while True:
            slug = new_slug()
            if self._name_free(conn, slug, key_id):
                return slug

    def check_name(self, key_id: int, requested: str) -> dict[str, Any]:
        """GET /v1/names/{name}: whether this key could create a site with the name now, and
        if not, one it could (name-2 ... name-9, else a random one). The same answer for a
        taken, reserved, filtered or recently released name."""
        name = names.normalize(requested)
        if name is None:
            raise name_invalid()
        with self._connect() as conn:
            key = db.get_unrevoked_key(conn, key_id)
            if key is None:
                raise unauthorized("invalid API key")
            if key["kind"] == db.KIND_TRIAL:
                raise name_not_allowed()
            if self._usable(conn, name, key_id):
                return {"name": name, "available": True}
            suggestion = next((c for c in names.numbered(name)[1:] if self._usable(conn, c, key_id)), None)
            if suggestion is None:
                suggestion = self._random_name(conn, key_id)
        return {"name": name, "available": False, "suggestion": suggestion}

    def release_name_early(self, name: str) -> bool:
        """Operator only (agentack release-name): anyone may take a released name now. Also
        drops its "this demo site has expired" marker, which holds the name too. True if
        either held it."""
        with self._connect() as conn:
            db.begin(conn)
            try:
                held = db.unrelease_name(conn, name)
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        marked = self.layout.is_expired(name)
        self.layout.unmark_expired(name)
        # A renamed site's old name stops redirecting once it is free.
        moved = self.layout.read_moved(name) is not None
        self._drop_moved(name)
        return held or marked or moved

    # Renames (README "Renaming")

    def hold_end(self, released_at: str) -> str:
        """When a name released at released_at becomes free: also the end of its redirect."""
        released = datetime.strptime(released_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        return db.iso(released + timedelta(days=names.RELEASE_DAYS))

    def hold_start(self) -> str:
        """Names released after this are still held."""
        return db.iso(self.clock() - timedelta(days=names.RELEASE_DAYS))

    def _drop_moved(self, name: str) -> None:
        try:
            self.layout.remove_moved(name)
        except OSError:
            logger.exception("could not remove the redirect of an old site name")

    def rename_site(self, key_id: int, site_id: str, name: str) -> dict[str, Any]:
        """PATCH /v1/sites/{id}: give the site a new name (already normalized: parse_rename).
        The same checks as a new site's name; free trial keys can't. The old name is held for
        this key like a deleted site's, and redirects (301) to the new one until that hold
        ends. Crash-safe in this order, each step undone if a later one fails before COMMIT,
        and repaired by startup recovery after it:

        1. the new name's trial or kept marker (or its removal), so a restricted site is
           never served without it; then its pointer: both names serve the site;
        2. the old name's redirect, which only answers once the old pointer is gone;
        3. one transaction: the site's new name, the old one released (held for this key,
           moved_site set), the rename counted;
        4. after COMMIT: the site's earlier old names point straight at the new one, then the
           old pointer and the old marker go.
        """
        with self._connect() as conn:
            db.begin(conn)
            wrote_new = wrote_moved = False
            try:
                key = self._require_active_key(conn, key_id)
                row = self._owned_site(conn, key_id, site_id)
                if row is None:
                    raise site_not_found()
                if key["kind"] == db.KIND_TRIAL:
                    raise name_not_allowed()
                old = row["slug"]
                if name == old:
                    db.rollback(conn)
                    return self._renamed(row, old)
                if not self._usable(conn, name, key_id):
                    raise name_unavailable()
                moment = self.clock()
                now, day_ago = db.iso(moment), db.iso(moment - timedelta(days=1))
                count, oldest = db.renames_since(conn, site_id, day_ago)
                if count >= RENAMES_PER_DAY:
                    raise self._rename_limit(oldest, moment)
                # 1.
                wrote_new = True
                self._sync_trial_marker(name, key)
                self.layout.write_slug(name, site_id)
                # 2.
                wrote_moved = True
                self.layout.write_moved(old, name, self.hold_end(now))
                # 3.
                db.rename_site(conn, site_id, name)
                db.claim_name(conn, name)
                db.release_name(conn, old, key_id, now, moved_site=site_id)
                db.record_rename(conn, site_id, now, day_ago)
                earlier = [(r["name"], r["released_at"]) for r in db.moved_from(conn, site_id, self.hold_start())]
                db.commit(conn)
            except BaseException:
                # Undo the files while the lock is still held, then roll back.
                try:
                    if wrote_moved:
                        self._drop_moved(old)
                    if wrote_new:
                        if self.layout.read_slug(name) == site_id:
                            self.layout.remove_slug(name)
                        self._drop_trial_marker(name)
                finally:
                    db.rollback(conn)
                raise
        # 4. The rename is done; a failure here only leaves files startup recovery tidies.
        try:
            for other, released_at in earlier:
                if other != old:
                    self.layout.write_moved(other, name, self.hold_end(released_at))
            self._drop_moved(name)
            self.layout.remove_slug(old)
            self._drop_trial_marker(old)
        except OSError:
            logger.exception("site %s: renamed, but its old pointer or redirects weren't updated", site_id)
        logger.info("site %s renamed", site_id)
        return self._renamed(row, name)

    def _renamed(self, row: sqlite3.Row, name: str) -> dict[str, Any]:
        return {"id": row["id"], "slug": name, "url": self.site_url(name), "version": row["version"]}

    @staticmethod
    def _rename_limit(oldest: str | None, moment: datetime) -> ApiError:
        wait = 60
        if oldest is not None:
            frees = datetime.strptime(oldest, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) + timedelta(days=1)
            wait = max(1, int((frees - moment).total_seconds()) + 1)
        return ApiError(
            429,
            "rate_limited",
            f"This site was renamed {RENAMES_PER_DAY} times in the last 24 hours; try again later.",
            headers={"Retry-After": str(wait)},
        )

    def prune_moved(self) -> int:
        """Remove redirect files whose hold has ended (the sites server already ignores them),
        and unreadable ones. Returns how many."""
        now = self.now()
        removed = 0
        for name in self.layout.moved_names():
            moved = self.layout.read_moved(name)
            if moved is None or moved[1] <= now:
                self._drop_moved(name)
                removed += 1
        return removed

    # Operator actions: the CLI and /admin both call the op_* methods, which hold every check
    # (the CLI used to make some of them itself), call the methods below, and write one
    # admin_log line, done or refused. The same action gives the same result from either.

    def _log(self, source: str, action: str, done: bool, detail: str, *, nonce_hash: str | None = None,
             site_id: str | None = None, site_name: str | None = None, key_id: int | None = None,
             name: str | None = None) -> int:
        with self._connect() as conn:
            return db.add_log(
                conn, at=self.now(), source=source, action=action, result="done" if done else "refused",
                detail=detail, site_id=site_id, site_name=site_name, key_id=key_id, name=name, nonce_hash=nonce_hash,
            )

    def log_refused(self, source: str, action: str, reason: str, message: str, **item: Any) -> OperatorResult:
        log_id = self._log(source, action, False, message, **item)  # a refusal never uses up a token
        return OperatorResult(False, message, log_id, reason=reason,
                              key_id=item.get("key_id"), site_id=item.get("site_id"),
                              name=item.get("name") or item.get("site_name"))

    def op_delete_site(self, raw_name: str, *, source: str, nonce_hash: str | None = None) -> OperatorResult:
        """agentack delete-site: any site, by name, at once (an abuse report)."""
        name = raw_name.strip().lower()
        row = self.operator_delete_site(name) if names.is_site_label(name) else None
        if row is None:
            return self.log_refused(source, "delete-site", "missing", f"no live site named {name!r}", site_name=name)
        detail = (f"deleted site {row['slug']} of key {row['key_id']}; its name is held from every key for "
                  f"{names.RELEASE_DAYS} days")
        log_id = self._log(source, "delete-site", True, detail, nonce_hash=nonce_hash, site_id=row["id"],
                           site_name=row["slug"], key_id=int(row["key_id"]))
        return OperatorResult(True, detail, log_id, key_id=int(row["key_id"]), site_id=row["id"], name=row["slug"])

    def op_revoke_key(self, key_id: int, *, source: str, nonce_hash: str | None = None) -> OperatorResult:
        """agentack revoke-key: the key stops working at once; its sites stay live."""
        with self._connect() as conn:
            db.begin(conn)
            try:
                row = db.get_key(conn, key_id)
                if row is None or row["revoked_at"] is not None:
                    db.rollback(conn)
                else:
                    db.revoke_key(conn, key_id, self.now())
                    db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        if row is None:
            return self.log_refused(source, "revoke-key", "missing", f"no key with id {key_id}", key_id=key_id)
        if row["revoked_at"] is not None:
            return self.log_refused(source, "revoke-key", "already",
                                f"key {key_id} was already revoked at {row['revoked_at']}", key_id=key_id)
        log_id = self._log(source, "revoke-key", True, f"revoked key {key_id}; its sites stay live",
                           nonce_hash=nonce_hash, key_id=key_id)
        return OperatorResult(True, f"revoked key {key_id}", log_id, key_id=key_id, name=row["name"])

    def op_delete_key(self, key_id: int, *, source: str, nonce_hash: str | None = None) -> OperatorResult:
        """agentack delete-key: every site of the key, then the key and its email."""
        try:
            sites = self.delete_key(key_id)
        except RuntimeError as exc:
            return self.log_refused(source, "delete-key", "busy", str(exc), key_id=key_id)
        if sites is None:
            return self.log_refused(source, "delete-key", "missing", f"no key with id {key_id}", key_id=key_id)
        detail = f"deleted key {key_id}, its {sites} sites and its email"
        log_id = self._log(source, "delete-key", True, detail, nonce_hash=nonce_hash, key_id=key_id)
        return OperatorResult(True, detail, log_id, count=sites, key_id=key_id)

    def op_upgrade_key(self, key_id: int, *, source: str, nonce_hash: str | None = None) -> OperatorResult:
        """agentack upgrade-key: a kept key becomes standard."""
        try:
            sites = self.upgrade_key(key_id)
        except ValueError as exc:
            return self.log_refused(source, "upgrade-key", "not_kept", str(exc), key_id=key_id)
        detail = f"key {key_id} is now a standard key; trial restrictions lifted from it and its {sites} sites"
        log_id = self._log(source, "upgrade-key", True, detail, nonce_hash=nonce_hash, key_id=key_id)
        return OperatorResult(True, detail, log_id, count=sites, key_id=key_id)

    def op_disable_trials(self, *, source: str, nonce_hash: str | None = None) -> OperatorResult:
        """agentack trial-disable: revoke every valid trial key, show its sites as expired now."""
        keys, sites = self.disable_trials()
        detail = f"revoked {keys} trial keys; {sites} sites now show as expired"
        log_id = self._log(source, "trial-disable", True, detail, nonce_hash=nonce_hash)
        return OperatorResult(True, detail, log_id, count=keys, extra=sites)

    def op_release_name(self, raw_name: str, *, source: str, nonce_hash: str | None = None) -> OperatorResult:
        """agentack release-name: anyone may take a held name now."""
        name = raw_name.strip().lower()
        if not names.is_site_label(name):
            return self.log_refused(source, "release-name", "invalid", f"{name!r} can't name a site", name=name[:64])
        with self._connect() as conn:
            taken = db.name_taken(conn, name)
        if taken:
            return self.log_refused(source, "release-name", "taken",
                                f"a live site is named {name!r}; delete it first", name=name)
        if not self.release_name_early(name):
            return self.log_refused(source, "release-name", "not_held",
                                f"{name!r} was not held; any key can already take it", name=name)
        detail = f"released {name!r}: any key can take it now"
        log_id = self._log(source, "release-name", True, detail, nonce_hash=nonce_hash, name=name)
        return OperatorResult(True, detail, log_id, name=name)


    def operator_delete_site(self, slug: str) -> sqlite3.Row | None:
        """Delete any site by slug, whatever its key (an abuse report). Same delete path as
        the API; the URL then gives the plain 404. The name is held for RELEASE_DAYS from
        every key, its owner's too, so the same site can't come straight back at the same
        address (agentack release-name frees it early). Returns the site's row, or None."""
        with self._connect() as conn:
            row = db.get_site_by_slug(conn, slug)
        if row is None:
            return None
        self._delete(int(row["key_id"]), row["id"], lambda conn, key_id: None, mark_expired=False, hold_from_owner=True)
        return row

    def upgrade_key(self, key_id: int) -> int:
        """Operator only: a kept key becomes standard, lifting every trial restriction from
        it and its sites. Returns the number of sites, or raises ValueError."""
        with self._connect() as conn:
            db.begin(conn)
            try:
                row = db.get_key_state(conn, key_id)
                if row is None or row["kind"] != db.KIND_KEPT:
                    raise ValueError(f"key {key_id} is not a kept key")
                conn.execute("UPDATE keys SET kind = 'standard' WHERE id = ?", (key_id,))
                slugs = [r["slug"] for r in db.list_sites(conn, key_id)]
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        for slug in slugs:
            self.layout.remove_trial(slug)
        return len(slugs)

    def delete_key(self, key_id: int) -> int | None:
        """Operator only (e.g. a deletion request): every site of the key, then the key row
        with its email. Returns the number of sites deleted, or None if there's no key."""
        with self._connect() as conn:
            if db.get_key_state(conn, key_id) is None:
                return None
            site_ids = [r["id"] for r in db.list_sites(conn, key_id)]
        for site_id in site_ids:
            self._delete(key_id, site_id, lambda conn, kid: None, mark_expired=False)
        with self._connect() as conn:
            db.begin(conn)
            try:
                if db.count_sites(conn, key_id):
                    raise RuntimeError(f"key {key_id} got a new site while being deleted; run it again")
                # Its build tokens go too (they would already stop: no key has the account id).
                account_id = db.account_id_of(conn, key_id)
                conn.execute("DELETE FROM keys WHERE id = ?", (key_id,))
                if account_id and not conn.execute(
                    "SELECT 1 FROM keys WHERE account_id = ? AND revoked_at IS NULL", (account_id,)
                ).fetchone():
                    db.delete_build_tokens_of(conn, account_id)
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        return len(site_ids)

    def disable_trials(self) -> tuple[int, int]:
        """Emergency stop: revoke every still-valid trial key, set its expiry to now, and
        point its sites' markers at now, so the sites server shows them as expired at once.
        The purger deletes the files on its next run. Returns (keys, sites)."""
        now = self.now()
        with self._connect() as conn:
            db.begin(conn)
            try:
                rows = db.disable_trial_keys(conn, now)
                keys = conn.execute(
                    "SELECT COUNT(*) AS n FROM keys WHERE kind = 'trial' AND revoked_at = ?", (now,)
                ).fetchone()["n"]
                for row in rows:
                    self.layout.write_trial(row["slug"], now)
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        return int(keys), len(rows)

    def prune_expired_markers(self, max_age_days: int = 30) -> int:
        """Remove slugs/expired/{slug} markers older than max_age_days. Returns how many."""
        cutoff = self.clock().timestamp() - max_age_days * 86400
        removed = 0
        try:
            entries = list(os.scandir(self.layout.expired_dir))
        except FileNotFoundError:
            return 0
        for entry in entries:
            try:
                if entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                    os.unlink(entry.path)
                    removed += 1
            except OSError:
                logger.exception("could not remove an old expired-site marker")
        return removed

    def _sync_trial_marker(self, slug: str, key: sqlite3.Row) -> None:
        """Trial key: write slugs/trial/{slug} with its expiry. Any other key: remove it."""
        if key["kind"] == db.KIND_TRIAL and key["expires_at"]:
            self.layout.write_trial(slug, key["expires_at"])
        elif key["kind"] == db.KIND_KEPT:
            self.layout.write_trial(slug, KEPT_MARKER)
        else:
            self.layout.remove_trial(slug)

    def _drop_trial_marker(self, slug: str) -> None:
        try:
            self.layout.remove_trial(slug)
        except OSError:
            logger.exception("could not remove the trial marker of a deleted site")

    def clear_old_ip_hashes(self, trial_max_age_days: int) -> int:
        """Forget the hashed IP of trial keys made more than trial_max_age_days ago, and of
        every other kind of key at once (only the trial daily limit reads one). Returns how many."""
        before = db.iso(self.clock() - timedelta(days=trial_max_age_days))
        with self._connect() as conn:
            db.begin(conn)
            try:
                cleared = db.clear_ip_hashes(conn, before)
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        return cleared

    def mark_key_purged(self, key_id: int) -> bool:
        """Mark an expired trial key purged once it owns no sites. The row stays, so
        trial-stats keeps counting it. False if it still owns sites or isn't purgeable."""
        with self._connect() as conn:
            db.begin(conn)
            try:
                try:
                    self._require_purgeable_key(conn, key_id)
                except PurgeRefused:
                    db.rollback(conn)
                    return False
                if db.count_sites(conn, key_id) > 0:
                    db.rollback(conn)
                    return False
                db.mark_key_purged(conn, key_id, self.now())
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise
        return True

    def _write_version(self, site_id: str, version: int, files: list[UploadFile]) -> None:
        version_dir = self.layout.version_dir(site_id, version)
        version_dir.mkdir(parents=True)
        for f in files:
            target = paths.resolve_inside(version_dir, f.path)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                # "x" never overwrites and never follows an existing symlink.
                with open(target, "xb") as out:
                    out.write(f.data)
            except OSError as exc:
                # A legal 1024-byte path can still exceed the OS limit on the absolute
                # path (1024 bytes on macOS). That is the client's path, not a 500.
                if exc.errno != errno.ENAMETOOLONG:
                    raise
                raise ApiError(422, "path_invalid", "path is too long for this server's filesystem") from None

    def _cleanup(self, path: Path) -> None:
        try:
            remove_entry(path)
        except OSError:
            logger.exception("could not remove %s", path)

    def _restore_current(self, site_id: str, version: int) -> bool:
        try:
            self.layout.write_current(site_id, version)
        except OSError:
            logger.exception("could not switch site %s back to v%d", site_id, version)
            return False
        return True

    def _restore_slug(self, slug: str, site_id: str) -> None:
        try:
            self.layout.write_slug(slug, site_id)
        except OSError:
            logger.exception("could not restore slug file for site %s", site_id)

    # Startup recovery

    def recover(self) -> None:
        """Make the pointer files match the DB, then log (never delete) any orphans.

        Startup is never destructive: nothing on disk can tell a lost DB from a crash.
        """
        self.layout.ensure_dirs()
        with self._connect() as conn:
            db.init_schema(conn)
            db.begin(conn)
            try:
                rows = db.all_sites(conn)
                for row in rows:
                    self._repair_pointers(row["id"], row["slug"], row["version"])
                    self._sync_trial_marker(row["slug"], row)
                self._drop_rename_leftovers({r["id"]: r["slug"] for r in rows})
                self._sync_moved(conn, {r["slug"] for r in rows})
                orphan_slugs = self._count_orphans(self.layout.slugs_dir, {r["slug"] for r in rows})
                orphan_sites = self._count_orphans(self.layout.sites_dir, {r["id"] for r in rows})
                if orphan_slugs or orphan_sites:
                    logger.warning(
                        "%d orphan entries in %s and %d in %s have no DB row; not deleting them",
                        orphan_slugs,
                        self.layout.slugs_dir,
                        orphan_sites,
                        self.layout.sites_dir,
                    )
                db.commit(conn)
            except BaseException:
                db.rollback(conn)
                raise

    def _repair_pointers(self, site_id: str, slug: str, version: int) -> None:
        if self.layout.read_current(site_id) != version:
            if not self.layout.version_dir(site_id, version).is_dir():
                logger.warning("site %s: folder v%d is missing", site_id, version)
            self.layout.site_dir(site_id).mkdir(parents=True, exist_ok=True)
            self.layout.write_current(site_id, version)
            logger.info("site %s: current set to v%d", site_id, version)
        if self.layout.read_slug(slug) != site_id:
            self.layout.write_slug(slug, site_id)
            logger.info("site %s: slug file rewritten", site_id)

    def _drop_rename_leftovers(self, names_by_id: dict[str, str]) -> None:
        """A rename cut short leaves a second pointer to a site: the new name's before COMMIT,
        the old name's after. Keep the one the DB names; remove the other and its marker.
        Pointers to sites the DB doesn't know stay (orphans: maybe a lost DB)."""
        known = set(names_by_id.values())
        for entry in os.scandir(self.layout.slugs_dir):
            name = entry.name
            if name in known or not names.is_site_label(name):
                continue
            site_id = self.layout.read_slug(name)
            if site_id is not None and site_id in names_by_id:
                self.layout.remove_slug(name)
                self.layout.remove_trial(name)
                logger.info("site %s: removed the pointer of a name it doesn't have", site_id)

    def _sync_moved(self, conn: sqlite3.Connection, live: set[str]) -> None:
        """Make slugs/moved/ match the DB: one redirect per held old name of a site that
        still exists, to its current name, ending with the hold. Every other file goes
        (expired, a rename cut short before COMMIT, a deleted site's)."""
        wanted = {
            r["name"]: (r["slug"], self.hold_end(r["released_at"]))
            for r in db.all_moved(conn, self.hold_start())
            if r["name"] not in live
        }
        for name, (target, until) in wanted.items():
            if self.layout.read_moved(name) != (target, until):
                self.layout.write_moved(name, target, until)
                logger.info("an old site name's redirect was rewritten")
            self.layout.remove_trial(name)
        for name in self.layout.moved_names():
            if name not in wanted:
                self._drop_moved(name)

    @staticmethod
    def _count_orphans(directory: Path, known: set[str]) -> int:
        # slugs/expired/ and slugs/trial/ hold markers, not sites.
        return sum(1 for entry in os.scandir(directory) if entry.name not in known and entry.name not in MARKER_DIRNAMES)

"""On-disk layout under the data dir, and the pointer-file format.

    data/slugs/{name}              the site id (name: an old slug or a chosen name, app/names.py)
    data/slugs/expired/{slug}      empty marker: a trial site that was purged
    data/slugs/trial/{slug}        a restricted site: "2026-11-27T13:00:00Z" (trial, with its key's
                                   expiry) or "kept" (kept key: restrictions, no banner, no expiry)
    data/slugs/moved/{old}         a renamed site's old name: "{new} 2027-03-01T13:00:00Z", the new
                                   name and the end of the old name's hold (README "Renaming")
    data/sites/{site_id}/current   "v{n}"
    data/sites/{site_id}/v{n}/...  the site's files

Shared by the API and the sites server, so it must never import app.storage.db.
The sites server only uses the read side; writers are for the API.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

# Every name below is checked with is_site_label (an old 16-character slug or a chosen
# name, never a reserved label) before it is joined to a path. RESERVED_LABELS lives in
# app/names.py and holds MARKER_DIRNAMES, so no site can be named like a marker directory.
from app.names import RESERVED_LABELS, is_site_label

SITE_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
VERSION_RE = re.compile(r"v[1-9][0-9]*")
# Inside slugs/, so the sites server (which mounts only slugs/ and sites/, read-only) can
# tell an expired demo site from any other miss. Reserved, so it can't name a site.
EXPIRED_DIRNAME = "expired"
# Live trial sites: the sites server adds the demo banner and noindex while this exists.
# A later "Keep it" (trial key turned standard) only has to remove the marker.
TRIAL_DIRNAME = "trial"
# A renamed site's old name: the sites server answers it with a 301 to the new name until the
# time in the file, the end of the old name's 90-day hold. The end is in the file, so the
# redirect can't outlive the hold even if nothing ever deletes the file.
MOVED_DIRNAME = "moved"
MARKER_DIRNAMES = frozenset({EXPIRED_DIRNAME, TRIAL_DIRNAME, MOVED_DIRNAME})
EXPIRES_AT_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_MOVED_RE = re.compile(r"[a-z0-9-]{3,30} " + EXPIRES_AT_RE.pattern)
KEPT_MARKER = "kept"
_MARKER_RE = re.compile(EXPIRES_AT_RE.pattern + "|" + KEPT_MARKER)

DB_FILENAME = "agentpages.db"
_POINTER_MAX_BYTES = 64


class Layout:
    def __init__(self, data_dir: Path) -> None:
        self.root = data_dir
        self.sites_dir = data_dir / "sites"
        self.slugs_dir = data_dir / "slugs"
        self.expired_dir = self.slugs_dir / EXPIRED_DIRNAME
        self.trial_dir = self.slugs_dir / TRIAL_DIRNAME
        self.moved_dir = self.slugs_dir / MOVED_DIRNAME
        self.db_path = data_dir / DB_FILENAME

    def ensure_dirs(self) -> None:
        self.sites_dir.mkdir(parents=True, exist_ok=True)
        self.slugs_dir.mkdir(parents=True, exist_ok=True)

    # Paths. Every name is validated before it is joined.

    def site_dir(self, site_id: str) -> Path:
        if not SITE_ID_RE.fullmatch(site_id):
            raise ValueError(f"invalid site id: {site_id!r}")
        return self.sites_dir / site_id

    def version_dir(self, site_id: str, version: int) -> Path:
        if version < 1:
            raise ValueError(f"invalid version: {version!r}")
        return self.site_dir(site_id) / f"v{version}"

    def current_file(self, site_id: str) -> Path:
        return self.site_dir(site_id) / "current"

    def slug_file(self, slug: str) -> Path:
        if not is_site_label(slug):
            raise ValueError(f"invalid site name: {slug!r}")
        return self.slugs_dir / slug

    # Pointer readers. Anything unexpected reads as None.

    def read_slug(self, slug: str) -> str | None:
        """The site id in slugs/{slug}, or None if missing or not a UUIDv4."""
        if not is_site_label(slug):
            return None
        return _read_pointer(self.slugs_dir / slug, SITE_ID_RE)

    def read_current(self, site_id: str) -> int | None:
        """The version in sites/{id}/current, or None if missing or malformed."""
        if not SITE_ID_RE.fullmatch(site_id):
            return None
        value = _read_pointer(self.current_file(site_id), VERSION_RE)
        return int(value[1:]) if value is not None else None

    # Pointer writers (API only).

    def write_slug(self, slug: str, site_id: str) -> None:
        if not SITE_ID_RE.fullmatch(site_id):
            raise ValueError(f"invalid site id: {site_id!r}")
        _atomic_write(self.slug_file(slug), site_id)

    def write_current(self, site_id: str, version: int) -> None:
        _atomic_write(self.current_file(site_id), self.version_dir(site_id, version).name)

    def remove_slug(self, slug: str) -> None:
        self.slug_file(slug).unlink(missing_ok=True)

    def mark_expired(self, slug: str) -> None:
        """Leave a marker so the sites server answers "this demo site has expired"."""
        if not is_site_label(slug):
            raise ValueError(f"invalid site name: {slug!r}")
        self.expired_dir.mkdir(exist_ok=True)
        _atomic_write(self.expired_dir / slug, "")

    def unmark_expired(self, slug: str) -> None:
        if is_site_label(slug):
            (self.expired_dir / slug).unlink(missing_ok=True)

    def write_trial(self, slug: str, expires_at: str) -> None:
        """expires_at for a trial site, or KEPT_MARKER for a kept one."""
        if not is_site_label(slug) or not _MARKER_RE.fullmatch(expires_at):
            raise ValueError("invalid trial marker")
        self.trial_dir.mkdir(exist_ok=True)
        _atomic_write(self.trial_dir / slug, expires_at)

    def remove_trial(self, slug: str) -> None:
        if is_site_label(slug):
            (self.trial_dir / slug).unlink(missing_ok=True)

    def read_trial(self, slug: str) -> str | None:
        """A restricted site's marker: its trial expiry, or KEPT_MARKER; None for every other
        site. One failed open for a standard site."""
        if not is_site_label(slug):
            return None
        return _read_pointer(self.trial_dir / slug, _MARKER_RE)

    def is_expired(self, slug: str) -> bool:
        """True for a purged trial site: a marker that is a regular file, and no live slug."""
        if not is_site_label(slug):
            return False
        try:
            st = os.lstat(self.expired_dir / slug)
        except OSError:
            return False
        return stat.S_ISREG(st.st_mode) and self.read_slug(slug) is None

    def expired_entries(self) -> list[tuple[str, float]]:
        """(name, when the marker was written) for every "expired" marker that is a regular
        file: the purged trial sites, newest first. For /admin. Markers older than the
        purge's MARKER_DAYS are removed, so this stays short."""
        found: list[tuple[str, float]] = []
        try:
            entries = list(os.scandir(self.expired_dir))
        except FileNotFoundError:
            return []
        for entry in entries:
            if not is_site_label(entry.name):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                found.append((entry.name, st.st_mtime))
        found.sort(key=lambda item: (-item[1], item[0]))
        return found

    # Renamed sites' old names

    def write_moved(self, name: str, target: str, until: str) -> None:
        """slugs/moved/{name}: name redirects to target until `until` (API only)."""
        if not (is_site_label(name) and is_site_label(target) and EXPIRES_AT_RE.fullmatch(until)):
            raise ValueError("invalid moved pointer")
        self.moved_dir.mkdir(exist_ok=True)
        _atomic_write(self.moved_dir / name, f"{target} {until}")

    def read_moved(self, name: str) -> tuple[str, str] | None:
        """(new name, end of the hold) for a renamed site's old name, or None. The caller
        compares the end with its clock; this never does."""
        if not is_site_label(name):
            return None
        text = _read_pointer(self.moved_dir / name, _MOVED_RE)
        if text is None:
            return None
        target, until = text.split(" ")
        return (target, until) if is_site_label(target) else None

    def remove_moved(self, name: str) -> None:
        if is_site_label(name):
            (self.moved_dir / name).unlink(missing_ok=True)

    def moved_names(self) -> list[str]:
        """Every name with a file in slugs/moved/ (valid or not), for recovery and the purge."""
        try:
            return [entry.name for entry in os.scandir(self.moved_dir) if is_site_label(entry.name)]
        except FileNotFoundError:
            return []

    def list_versions(self, site_id: str) -> list[int]:
        """Version numbers of the v{n} folders that exist for a site, ascending."""
        try:
            entries = list(os.scandir(self.site_dir(site_id)))
        except FileNotFoundError:
            return []
        versions = [
            int(entry.name[1:])
            for entry in entries
            if VERSION_RE.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False)
        ]
        return sorted(versions)


def tree_size(path: Path) -> int:
    """Bytes in the regular files under path, without following symlinks."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


def remove_entry(path: Path) -> None:
    """Delete a file, symlink or directory tree without following symlinks. Missing is fine."""
    try:
        if path.is_symlink() or not path.is_dir():
            path.unlink()
        else:
            shutil.rmtree(path)
    except FileNotFoundError:
        pass


def _read_pointer(path: Path, pattern: re.Pattern[str]) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        data = os.read(fd, _POINTER_MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > _POINTER_MAX_BYTES:
        return None
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return None
    return text if pattern.fullmatch(text) else None


def _atomic_write(path: Path, value: str) -> None:
    """Write value to a temp file in the same directory, then os.replace it into place."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            # mkstemp creates 0600; the sites server may run as another user.
            os.fchmod(f.fileno(), 0o644)
            f.write(value.encode("ascii"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise

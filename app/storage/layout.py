"""On-disk layout under the data dir, and the pointer-file format.

    data/slugs/{slug}              the site id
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
import tempfile
from pathlib import Path

SLUG_RE = re.compile(r"[a-z2-7]{16}")
SITE_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
VERSION_RE = re.compile(r"v[1-9][0-9]*")

DB_FILENAME = "agentpages.db"
_POINTER_MAX_BYTES = 64


class Layout:
    def __init__(self, data_dir: Path) -> None:
        self.root = data_dir
        self.sites_dir = data_dir / "sites"
        self.slugs_dir = data_dir / "slugs"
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
        if not SLUG_RE.fullmatch(slug):
            raise ValueError(f"invalid slug: {slug!r}")
        return self.slugs_dir / slug

    # Pointer readers. Anything unexpected reads as None.

    def read_slug(self, slug: str) -> str | None:
        """The site id in slugs/{slug}, or None if missing or not a UUIDv4."""
        if not SLUG_RE.fullmatch(slug):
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

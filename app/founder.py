"""The founder on /about ("Meet the founder") and in the Organization JSON-LD.

Stdlib only. Every name, role, bio, link and the photo come from the server's settings
(AGENTACK_FOUNDER_*); nothing identifying is written in the code. The photo is read once at
startup and served from memory at /about/founder.<ext>?v=<hash>, so it never needs a file
lookup by request path, and a new photo gets a new URL.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger("agentack.api")

PHOTO_PATH_PREFIX = "/about/founder"
PHOTO_MAX_BYTES = 500 * 1024
# The size the page reserves for the photo (CSS crops it into a circle, object-fit: cover).
PHOTO_SIZE = 160

NAME_MAX = 100
ROLE_MAX = 100
BIO_MAX = 2000
LINKS_MAX = 6

_LINK_RE = re.compile(r"https://[^\s\"'<>,]+")
# Known profile hosts get their site's name; any other link is labeled by its domain.
_SITE_NAMES = {
    "linkedin.com": "LinkedIn",
    "github.com": "GitHub",
    "x.com": "X",
    "twitter.com": "X",
    "gitlab.com": "GitLab",
    "youtube.com": "YouTube",
    "bsky.app": "Bluesky",
}


@dataclass(frozen=True)
class FounderPhoto:
    body: bytes
    media_type: str
    ext: str

    @property
    def version(self) -> str:
        return hashlib.sha256(self.body).hexdigest()[:12]

    @property
    def path(self) -> str:
        return f"{PHOTO_PATH_PREFIX}.{self.ext}"

    @property
    def url(self) -> str:
        """The site-relative URL with its version: a new photo gets a new URL."""
        return f"{self.path}?v={self.version}"


@dataclass(frozen=True)
class Founder:
    name: str
    role: str = ""
    # Paragraphs of plain text (escaped when shown).
    bio: tuple[str, ...] = ()
    links: tuple[str, ...] = ()
    photo: FounderPhoto | None = None

    @property
    def alt(self) -> str:
        return f"{self.name}, {self.role}" if self.role else self.name


def photo_type(body: bytes) -> tuple[str, str] | None:
    """(media type, extension) from the file's magic bytes: JPEG, PNG or WebP only."""
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if len(body) >= 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def load_photo(path: str) -> FounderPhoto | None:
    """The photo at path, or None with one warning (missing, unreadable, too big, or not a
    JPEG, PNG or WebP). Never raises: a bad photo must not stop the server."""
    if not path:
        return None
    try:
        with Path(path).open("rb") as f:
            body = f.read(PHOTO_MAX_BYTES + 1)
    except OSError as exc:
        logger.warning("founder photo not shown: cannot read AGENTACK_FOUNDER_PHOTO (%s)", exc.strerror or exc)
        return None
    if len(body) > PHOTO_MAX_BYTES:
        logger.warning("founder photo not shown: AGENTACK_FOUNDER_PHOTO is over %d KB", PHOTO_MAX_BYTES // 1024)
        return None
    kind = photo_type(body)
    if kind is None:
        logger.warning("founder photo not shown: AGENTACK_FOUNDER_PHOTO is not a JPEG, PNG or WebP image")
        return None
    return FounderPhoto(body, *kind)


def parse_bio(raw: str) -> tuple[str, ...]:
    """Paragraphs split on blank lines. A literal backslash-n (as written in a one-line .env
    value) counts as a newline. Whitespace inside a paragraph is collapsed."""
    text = raw.replace("\r\n", "\n").replace("\\n", "\n")
    return tuple(p for p in (" ".join(chunk.split()) for chunk in re.split(r"\n\s*\n", text)) if p)


def parse_links(raw: str, setting: str = "AGENTACK_FOUNDER_LINKS") -> tuple[str, ...]:
    """Comma-separated https URLs with a host. Anything else raises ValueError."""
    links = tuple(part.strip() for part in raw.split(",") if part.strip())
    if len(links) > LINKS_MAX:
        raise ValueError(f"{setting} takes at most {LINKS_MAX} links, got {len(links)}")
    for link in links:
        if not _LINK_RE.fullmatch(link) or not urlsplit(link).hostname:
            raise ValueError(f"{setting} must be comma-separated https:// URLs, got {link!r}")
    return links


def site_label(url: str) -> str:
    """"LinkedIn", "GitHub", "X"..., or the link's domain without www."""
    host = (urlsplit(url).hostname or "").lower()
    host = host.removeprefix("www.")
    for known, label in _SITE_NAMES.items():
        if host == known or host.endswith("." + known):
            return label
    return host


def from_settings(settings) -> Founder | None:
    """The founder from settings, with the photo read now; None without a name."""
    if not settings.founder_name:
        return None
    return Founder(
        name=settings.founder_name,
        role=settings.founder_role,
        bio=settings.founder_bio,
        links=settings.founder_links,
        photo=load_photo(settings.founder_photo),
    )

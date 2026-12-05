"""Extension → Content-Type table. Content-Type never comes from sniffing."""

from __future__ import annotations

CONTENT_TYPES: dict[str, str] = {
    "html": "text/html; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "svg": "image/svg+xml",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "avif": "image/avif",
    # Fonts and short videos, served as data (never run): the sites CSP already allows
    # font-src and media-src 'self'.
    "woff2": "font/woff2",
    "woff": "font/woff",
    "ttf": "font/ttf",
    "otf": "font/otf",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "ico": "image/x-icon",
    "txt": "text/plain; charset=utf-8",
    "json": "application/json",
}


def extension(path: str) -> str | None:
    """Lowercased suffix after the last "." of the last segment, or None if there is none."""
    name = path.rsplit("/", 1)[-1]
    _, dot, ext = name.rpartition(".")
    if not dot or not ext:
        return None
    return ext.lower()


def content_type(path: str) -> str | None:
    """Content-Type for an allowed extension, or None if the extension is not allowed."""
    ext = extension(path)
    return CONTENT_TYPES.get(ext) if ext is not None else None

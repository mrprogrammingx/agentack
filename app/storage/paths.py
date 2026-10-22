"""Upload-path validation, collision keys and safe resolving ("Path rules" in DESIGN.md).

Pure functions shared by the API and the sites server. No web framework imports here.
"""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from collections.abc import Iterable
from pathlib import Path

from app.storage import mime

MAX_SEGMENT_BYTES = 255
MAX_PATH_BYTES = 1024
_SHOW_CHARS = 120
# Backslash, and the control characters U+0000-U+001F and U+007F.
_FORBIDDEN_CHARS = re.compile(r"[\x00-\x1f\x7f\\]")


class PathError(ValueError):
    """The path breaks the path rules (API: 422 path_invalid; sites server: 404)."""


class ExtensionError(ValueError):
    """The file extension is not allowed (API: 415 unsupported_media_type)."""


def _show(path: str) -> str:
    """repr() of a path for error messages: escapes control characters, caps the length."""
    text = repr(path)
    return text if len(text) <= _SHOW_CHARS else text[:_SHOW_CHARS] + "..."


def validate_path(path: str) -> None:
    """Raise PathError unless path is a relative, normalized, visible, bounded path."""
    if not path:
        raise PathError("path is empty")
    if path.startswith("/"):
        raise PathError(f"absolute paths are not allowed: {_show(path)}")
    bad = _FORBIDDEN_CHARS.search(path)
    if bad is not None:
        if bad.group() == "\\":
            raise PathError(f"backslashes are not allowed: {_show(path)}")
        raise PathError(f"control characters are not allowed: {_show(path)}")
    try:
        encoded = path.encode("utf-8")
    except UnicodeEncodeError:
        raise PathError(f"path is not valid Unicode: {_show(path)}") from None
    if len(encoded) > MAX_PATH_BYTES:
        raise PathError(f"path is over {MAX_PATH_BYTES} UTF-8 bytes: {_show(path)}")
    for segment in path.split("/"):
        if not segment:
            raise PathError(f"empty segments are not allowed: {_show(path)}")
        if segment in (".", ".."):
            raise PathError(f"segment {segment!r} is not allowed: {_show(path)}")
        if segment.startswith("."):
            raise PathError(f"hidden segment {_show(segment)} is not allowed: {_show(path)}")
        if len(segment.encode("utf-8")) > MAX_SEGMENT_BYTES:
            raise PathError(f"a segment is over {MAX_SEGMENT_BYTES} UTF-8 bytes: {_show(path)}")


def check_extension(path: str) -> str:
    """Return the lowercased extension, or raise ExtensionError if it is not allowed."""
    ext = mime.extension(path)
    if ext is None:
        raise ExtensionError(f"files without an extension are not allowed: {_show(path)}")
    if ext not in mime.CONTENT_TYPES:
        raise ExtensionError(f"extension {_show(ext)} is not allowed: {_show(path)}")
    return ext


def collision_key(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


class _Node:
    """One path segment in the collision trie, keyed by its collision_key."""

    __slots__ = ("spelling", "parent", "children", "file")

    def __init__(self, spelling: str, parent: _Node | None) -> None:
        self.spelling = spelling
        self.parent = parent
        self.children: dict[str, _Node] | None = None  # set once it is a directory
        self.file: str | None = None  # the full path, once it is a file

    def prefix(self) -> str:
        parts = []
        node: _Node | None = self
        while node is not None:
            parts.append(node.spelling)
            node = node.parent
        return "/".join(reversed(parts))


def check_collisions(paths: Iterable[str]) -> None:
    """Raise PathError if two paths would collide on a case/normalization-insensitive disk.

    Collisions: two equal file keys, a file key equal to a directory key, or two directory
    prefixes with the same key but different spelling. Keys are taken per segment ("/" is
    untouched by NFC and casefold), and a trie keeps the check linear in the input size.
    """
    root: dict[str, _Node] = {}
    keys: dict[str, str] = {}  # segment -> collision_key(segment); short segments repeat a lot
    for path in paths:
        segments = path.split("/")
        level, parent = root, None
        for depth, segment in enumerate(segments):
            key = keys.get(segment)
            if key is None:
                key = keys[segment] = collision_key(segment)
            node = level.get(key)
            if node is None:
                node = level[key] = _Node(segment, parent)
            elif node.file is not None:
                if depth == len(segments) - 1:
                    raise PathError(f"{_show(path)} collides with {_show(node.file)}")
                raise PathError(f"file {_show(node.file)} collides with directory in {_show(path)}")
            elif depth < len(segments) - 1 and node.spelling != segment:
                prefix = "/".join(segments[: depth + 1])
                raise PathError(f"directory {_show(prefix)} collides with {_show(node.prefix())}")

            if depth == len(segments) - 1:
                if node.children is not None:
                    raise PathError(f"file {_show(path)} collides with directory {_show(node.prefix())}")
                node.file = path
            else:
                if node.children is None:
                    node.children = {}
                level, parent = node.children, node


def resolve_inside(base: Path, rel: str) -> Path:
    """Join a validated relative path onto base, which must already be resolved.

    Raises PathError if the result escapes base, or if any part of it is a symlink
    (its resolved form differs from the joined form).
    """
    joined = base.joinpath(*rel.split("/"))
    try:
        resolved = joined.resolve()
    except (OSError, RuntimeError):
        # Python 3.12 raises RuntimeError on a symlink loop, even in non-strict mode.
        raise PathError("path goes through a symlink") from None
    if not resolved.is_relative_to(base):
        raise PathError("path escapes the site folder")
    if resolved != joined:
        raise PathError("path goes through a symlink")
    # Python 3.13+ resolve() returns a looping symlink unchanged, so also lstat every
    # existing component below base.
    current = base
    for part in rel.split("/"):
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except FileNotFoundError:
            break  # nothing exists from here on, so there is nothing to follow
        except OSError:
            raise PathError("path goes through a symlink") from None
        if stat.S_ISLNK(mode):
            raise PathError("path goes through a symlink")
    return joined

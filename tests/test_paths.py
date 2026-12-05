"""Unit tests for app/storage/paths.py and app/storage/mime.py (pure functions)."""

import os

import pytest

from app.storage import mime, paths

VALID = [
    "index.html",
    "a/b/c.css",
    "é.html",
    "a b.html",
    "-_~!$&'()+,;=@.txt",
    "іndex.html",  # Cyrillic look-alike: a distinct, legal name
    "．．/x.html",  # fullwidth dots are not "."
    "a" * 250 + ".html",  # 255-byte segment
    "/".join(["a" * 200] * 5) + "/" + "b" * 14 + ".html",  # 1024-byte path
    "é" * 125 + ".html",  # 255 bytes of 2-byte chars
]

INVALID = [
    ("", "empty"),
    ("/index.html", "absolute"),
    ("a\\b.html", "backslash"),
    ("a\x00b.html", "control"),
    ("a\x1f.html", "control"),
    ("a\x7f.html", "control"),
    ("a\r.html", "control"),
    ("a//b.html", "empty segment"),
    ("a/", "empty segment"),
    ("./a.html", "'.'"),
    ("a/../b.html", "'..'"),
    ("..", "'..'"),
    (".hidden.html", "hidden"),
    ("a/.git/x.html", "hidden"),
    ("a" * 251 + ".html", "255"),
    ("/".join(["a" * 200] * 5) + "/" + "b" * 15 + ".html", "1024"),
    ("\ud800.html", "Unicode"),
]


@pytest.mark.parametrize("path", VALID)
def test_valid_paths(path):
    paths.validate_path(path)


@pytest.mark.parametrize(("path", "fragment"), INVALID)
def test_invalid_paths(path, fragment):
    with pytest.raises(paths.PathError, match=fragment):
        paths.validate_path(path)


def test_error_messages_escape_and_cap_the_path():
    with pytest.raises(paths.PathError) as exc:
        paths.validate_path("a\x00" + "b" * 2000)
    message = str(exc.value)
    assert "\x00" not in message and "\\x00" in message
    assert len(message) < 200


@pytest.mark.parametrize(("path", "ext"), [("a.html", "html"), ("A.HTML", "html"), ("x/y.Json", "json"), ("a.b.css", "css")])
def test_allowed_extensions(path, ext):
    assert paths.check_extension(path) == ext


@pytest.mark.parametrize("path", ["README", "a.", "a.exe", "a.html.bak", "a.htm", "dir.html/x"])
def test_disallowed_extensions(path):
    with pytest.raises(paths.ExtensionError):
        paths.check_extension(path)


@pytest.mark.parametrize(
    ("ext", "content_type"),
    [
        ("html", "text/html; charset=utf-8"),
        ("css", "text/css; charset=utf-8"),
        ("js", "text/javascript; charset=utf-8"),
        ("svg", "image/svg+xml"),
        ("png", "image/png"),
        ("jpg", "image/jpeg"),
        ("jpeg", "image/jpeg"),
        ("webp", "image/webp"),
        ("ico", "image/x-icon"),
        ("txt", "text/plain; charset=utf-8"),
        ("json", "application/json"),
    ],
)
def test_content_type_table(ext, content_type):
    assert mime.content_type(f"a/file.{ext}") == content_type
    assert mime.content_type(f"FILE.{ext.upper()}") == content_type


def test_content_type_unknown():
    assert mime.content_type("a.exe") is None
    assert mime.content_type("README") is None
    assert set(mime.CONTENT_TYPES) == {"html", "css", "js", "svg", "png", "jpg", "jpeg", "webp", "gif", "avif", "ico", "txt",
                                       "json", "woff2", "woff", "ttf", "otf", "mp4", "webm"}


@pytest.mark.parametrize(
    ("a", "b"),
    [("é.html", "é.html"), ("A.html", "a.html"), ("Straße.txt", "STRASSE.txt"), ("Å.txt", "å.txt")],
)
def test_collision_key_equal(a, b):
    assert paths.collision_key(a) == paths.collision_key(b)


def test_collision_key_distinct():
    assert paths.collision_key("index.html") != paths.collision_key("іndex.html")


@pytest.mark.parametrize(
    "files",
    [
        ["index.html", "a.html", "b/c.html", "b/d.html"],
        ["a/x.html", "a/y.html", "a/b/z.html"],
        ["x.js", "x.json"],
        ["A/x.html", "A/y.html"],
    ],
)
def test_no_collisions(files):
    paths.check_collisions(files)


@pytest.mark.parametrize(
    "files",
    [
        ["a.html", "a.html"],
        ["a.html", "A.html"],
        ["é.html", "é.html"],
        ["A/x.html", "a/y.html"],
        ["x.js", "x.js/a.html"],
        ["x.js/a.html", "X.JS"],
        ["a/b/c.html", "a/B/d.html"],
        ["é/x.html", "é/y.html"],
    ],
)
def test_collisions(files):
    with pytest.raises(paths.PathError):
        paths.check_collisions(files)


@pytest.fixture
def base(tmp_path):
    root = tmp_path.resolve() / "v1"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "a.html").write_text("a")
    return root


def test_resolve_inside_ok(base):
    assert paths.resolve_inside(base, "sub/a.html") == base / "sub" / "a.html"
    assert paths.resolve_inside(base, "new/file.html") == base / "new" / "file.html"


def test_resolve_inside_rejects_escape(base):
    with pytest.raises(paths.PathError, match="escapes"):
        paths.resolve_inside(base, "../outside.html")
    with pytest.raises(paths.PathError, match="escapes"):
        paths.resolve_inside(base, "sub/../../x.html")


def test_resolve_inside_rejects_symlinked_file(base, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    os.symlink(secret, base / "link.txt")
    with pytest.raises(paths.PathError):
        paths.resolve_inside(base, "link.txt")


def test_resolve_inside_rejects_symlink_within_the_base(base):
    os.symlink("sub/a.html", base / "alias.html")
    with pytest.raises(paths.PathError, match="symlink"):
        paths.resolve_inside(base, "alias.html")


def test_resolve_inside_rejects_symlinked_directory(base, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, base / "dir")
    with pytest.raises(paths.PathError):
        paths.resolve_inside(base, "dir/x.html")
    os.symlink(base / "sub", base / "inner")
    with pytest.raises(paths.PathError, match="symlink"):
        paths.resolve_inside(base, "inner/a.html")


def test_resolve_inside_rejects_symlink_loop(base):
    # Python 3.12 resolve() raises on a loop; 3.13+ returns it unchanged. Both must reject.
    os.symlink("loop.html", base / "loop.html")
    with pytest.raises(paths.PathError):
        paths.resolve_inside(base, "loop.html")
    os.symlink("loopdir", base / "loopdir")
    with pytest.raises(paths.PathError):
        paths.resolve_inside(base, "loopdir/x.html")

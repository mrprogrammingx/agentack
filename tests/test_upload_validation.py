"""Upload validation through the API: status AND error code for every rejection."""

import base64
import inspect
import json

import pytest
from helpers import auth, create_site, error_code

from app.storage import paths

MiB = 1024 * 1024
IDX = ("index.html", "x")


def body(*pairs, **extra):
    """{"files": [...]} from (path, content) or (path, content, encoding) tuples."""
    entries = []
    for pair in pairs:
        entry = {"path": pair[0], "content": pair[1]}
        if len(pair) == 3:
            entry["encoding"] = pair[2]
        entries.append(entry)
    return {"files": entries, **extra}


def nested(depth: int) -> bytes:
    return b'{"files":' + b"[" * depth + b"]" * depth + b"}"


REJECTED = [
    # Path rules (422 path_invalid)
    ("dotdot", body(IDX, ("../x.html", "x")), 422, "path_invalid"),
    ("absolute", body(IDX, ("/etc/passwd", "x")), 422, "path_invalid"),
    ("backslash traversal", body(IDX, ("a\\..\\b.html", "x")), 422, "path_invalid"),
    ("NUL", body(IDX, ("a\x00.html", "x")), 422, "path_invalid"),
    ("control 0x01", body(IDX, ("a\x01.html", "x")), 422, "path_invalid"),
    ("newline", body(IDX, ("a\n.html", "x")), 422, "path_invalid"),
    ("tab", body(IDX, ("a\t.html", "x")), 422, "path_invalid"),
    ("control 0x1f", body(IDX, ("a\x1f.html", "x")), 422, "path_invalid"),
    ("DEL 0x7f", body(IDX, ("a\x7f.html", "x")), 422, "path_invalid"),
    ("hidden file", body(IDX, (".env.txt", "x")), 422, "path_invalid"),
    ("hidden dir", body(IDX, ("a/.git/x.html", "x")), 422, "path_invalid"),
    ("empty segment", body(IDX, ("a//b.html", "x")), 422, "path_invalid"),
    ("trailing slash", body(IDX, ("a/", "x")), 422, "path_invalid"),
    ("empty path", body(IDX, ("", "x")), 422, "path_invalid"),
    ("dot segment", body(IDX, ("./a.html", "x")), 422, "path_invalid"),
    ("inner dot", body(IDX, ("a/./b.html", "x")), 422, "path_invalid"),
    ("inner dotdot", body(IDX, ("a/../b.html", "x")), 422, "path_invalid"),
    ("bare dot", body(IDX, (".", "x")), 422, "path_invalid"),
    ("bare dotdot", body(IDX, ("..", "x")), 422, "path_invalid"),
    ("256-byte segment", body(IDX, ("a" * 251 + ".html", "x")), 422, "path_invalid"),
    ("256-byte segment of 2-byte chars", body(IDX, ("é" * 125 + "a.html", "x")), 422, "path_invalid"),
    ("1025-byte path", body(IDX, ("/".join(["a" * 200] * 5) + "/" + "b" * 15 + ".html", "x")), 422, "path_invalid"),
    # Extensions (415)
    ("exe", body(IDX, ("tool.exe", "x")), 415, "unsupported_media_type"),
    ("no extension", body(IDX, ("README", "x")), 415, "unsupported_media_type"),
    ("trailing dot", body(IDX, ("a.html.", "x")), 415, "unsupported_media_type"),
    ("php", body(IDX, ("x.php", "x")), 415, "unsupported_media_type"),
    ("htm", body(IDX, ("a.htm", "x")), 415, "unsupported_media_type"),
    ("double extension", body(IDX, ("a.html.exe", "x")), 415, "unsupported_media_type"),
    # Base64 (400)
    ("b64 no padding", body(("index.html", "QQ", "base64")), 400, "bad_request"),
    ("b64 space", body(("index.html", "QU JD", "base64")), 400, "bad_request"),
    ("b64 newline", body(("index.html", "QUJD\nRA==", "base64")), 400, "bad_request"),
    ("b64 url-safe alphabet", body(("index.html", "-_8=", "base64")), 400, "bad_request"),
    ("b64 data after =", body(("index.html", "QQ==QQ==", "base64")), 400, "bad_request"),
    ("b64 non-ascii", body(("index.html", "QUJD€", "base64")), 400, "bad_request"),
    # Sizes
    ("over 1 MiB after base64 decode", body(IDX, ("big.png", base64.b64encode(b"a" * (MiB + 1)).decode(), "base64")), 413, "payload_too_large"),
    ("over 1 MiB utf8", body(IDX, ("big.txt", "x" * (MiB + 1))), 413, "payload_too_large"),
    ("over 1 MiB once utf8-encoded", body(IDX, ("big.txt", "é" * (MiB // 2 + 1))), 413, "payload_too_large"),
    ("101 files", body(IDX, *[(f"f{i}.txt", "") for i in range(100)]), 422, "too_many_files"),
    # index.html
    ("no index.html", body(("a.html", "x")), 422, "index_missing"),
    ("INDEX.HTML only", body(("INDEX.HTML", "x")), 422, "index_missing"),
    ("index.html only in a subfolder", body(("sub/index.html", "x")), 422, "index_missing"),
    ("no files", body(), 422, "index_missing"),
    # Collisions (422 path_invalid)
    ("NFC/NFD pair", body(IDX, ("é.html", "a"), ("é.html", "b")), 422, "path_invalid"),
    ("case pair", body(IDX, ("A.html", "a"), ("a.html", "b")), 422, "path_invalid"),
    ("case dirs", body(IDX, ("A/x.html", "a"), ("a/y.html", "b")), 422, "path_invalid"),
    ("file vs directory", body(IDX, ("x.js", "a"), ("x.js/a.html", "b")), 422, "path_invalid"),
    ("directory vs file", body(IDX, ("x.js/a.html", "a"), ("X.JS", "b")), 422, "path_invalid"),
    ("exact duplicate", body(IDX, ("a.html", "1"), ("a.html", "2")), 422, "path_invalid"),
    # JSON and schema
    ("invalid JSON", b"{nope", 400, "bad_request"),
    ("empty body", b"", 400, "bad_request"),
    ("NaN", b'{"files": NaN}', 400, "bad_request"),
    ("Infinity", b'{"files": Infinity}', 400, "bad_request"),
    ("-Infinity", b'{"files": -Infinity}', 400, "bad_request"),
    ("huge integer", b'{"files": ' + b"1" * 5000 + b"}", 400, "bad_request"),
    ("1000 nested arrays", nested(1000), 422, "validation_error"),
    ("100000 nested arrays", nested(100_000), 400, "bad_request"),
    ("unknown top-level field", body(IDX, x=1), 422, "validation_error"),
    ("unknown file field", {"files": [{"path": "index.html", "content": "x", "mode": "755"}]}, 422, "validation_error"),
    ("files null", {"files": None}, 422, "validation_error"),
    ("files object", {"files": {"path": "index.html"}}, 422, "validation_error"),
    ("files missing", {}, 422, "validation_error"),
    ("path int", {"files": [{"path": 1, "content": "x"}]}, 422, "validation_error"),
    ("content int", {"files": [{"path": "index.html", "content": 1}]}, 422, "validation_error"),
    ("content null", {"files": [{"path": "index.html", "content": None}]}, 422, "validation_error"),
    ("content missing", {"files": [{"path": "index.html"}]}, 422, "validation_error"),
    ("encoding UTF8", body(("index.html", "x", "UTF8")), 422, "validation_error"),
    ("encoding null", {"files": [{"path": "index.html", "content": "x", "encoding": None}]}, 422, "validation_error"),
    ("top-level array", b'["index.html"]', 422, "validation_error"),
    ("top-level string", b'"index.html"', 422, "validation_error"),
    ("lone surrogate in content", b'{"files":[{"path":"index.html","content":"a\\ud800b"}]}', 400, "bad_request"),
    ("lone surrogate in path", b'{"files":[{"path":"index.html","content":"x"},{"path":"\\ud800.html","content":"x"}]}', 422, "path_invalid"),
]

ACCEPTED = [
    ("exactly 1 MiB after decode", body(IDX, ("big.png", base64.b64encode(b"a" * MiB).decode(), "base64"))),
    ("100 files", body(IDX, *[(f"f{i}.txt", "") for i in range(99)])),
    ("255-byte segment", body(IDX, ("a" * 250 + ".html", "x"))),
    ("upper-case extension", body(IDX, ("A.HTML", "x"))),
    ("encoding omitted is utf8", {"files": [{"path": "index.html", "content": "x"}]}),
    ("empty base64 file", body(IDX, ("e.png", "", "base64"))),
    ("nested folders", body(IDX, ("a/b/c/d.css", "x"))),
]


@pytest.fixture
def send(api, make_key):
    key = make_key()
    site = create_site(api, key)

    def send(method, payload, headers=None):
        url = "/v1/sites" if method == "POST" else f"/v1/sites/{site['id']}"
        h = {**auth(key), "Content-Type": "application/json", **(headers or {})}
        # bytes and generators go as-is; anything else is JSON-encoded.
        content = payload if isinstance(payload, bytes) or inspect.isgenerator(payload) else json.dumps(payload).encode()
        return api.request(method, url, headers=h, content=content)

    return send


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize(("case", "payload", "status", "code"), REJECTED, ids=[c[0] for c in REJECTED])
def test_rejected(send, method, case, payload, status, code):
    r = send(method, payload)
    assert (r.status_code, error_code(r)) == (status, code), r.text


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize(("case", "payload"), ACCEPTED, ids=[c[0] for c in ACCEPTED])
def test_accepted(send, method, case, payload):
    r = send(method, payload)
    assert r.status_code == (201 if method == "POST" else 200), r.text


@pytest.mark.parametrize(
    ("content_type", "status"),
    [
        ("text/plain", 415),
        ("", 415),
        ("application/jsonx", 415),
        ("multipart/form-data", 415),
        ("application/json; charset=utf-8", 201),
        ("Application/JSON", 201),
    ],
)
def test_content_type(send, content_type, status):
    r = send("POST", body(IDX), headers={"Content-Type": content_type})
    assert r.status_code == status
    if status == 415:
        assert error_code(r) == "unsupported_media_type"


SIX_MIB = b'{"files":[{"path":"index.html","content":"' + b"a" * (6 * MiB) + b'"}]}'


def test_body_over_5_mib_with_content_length(send):
    r = send("POST", SIX_MIB)
    assert (r.status_code, error_code(r)) == (413, "payload_too_large")


def test_body_over_5_mib_chunked(send):
    # A generator body has no Content-Length, so the server must count the bytes.
    def chunks():
        for i in range(0, len(SIX_MIB), 64 * 1024):
            yield SIX_MIB[i : i + 64 * 1024]

    r = send("POST", chunks())
    assert "content-length" not in r.request.headers
    assert (r.status_code, error_code(r)) == (413, "payload_too_large")


def test_short_content_length_with_a_longer_body(api, make_key):
    # The declared length is not trusted: the real bytes are counted.
    key = make_key()
    r = api.post(
        "/v1/sites",
        headers={**auth(key), "Content-Type": "application/json", "Content-Length": "10"},
        content=SIX_MIB,
    )
    assert (r.status_code, error_code(r)) == (413, "payload_too_large")


def test_content_type_is_checked_before_size(send):
    r = send("POST", SIX_MIB, headers={"Content-Type": "text/plain"})
    assert (r.status_code, error_code(r)) == (415, "unsupported_media_type")


# The file count runs before any per-file work (DESIGN.md check order), without timing.


def test_file_count_runs_before_per_file_validation(send, monkeypatch):
    calls = []
    real = paths.validate_path

    def counting(path):
        calls.append(path)
        return real(path)

    monkeypatch.setattr(paths, "validate_path", counting)
    r = send("POST", body(IDX, *[("../bad.html" if i == 0 else f"f{i}.txt", "") for i in range(100)]))
    assert (r.status_code, error_code(r)) == (422, "too_many_files")
    assert calls == []
    # The hook is live: a 100-file upload does call it, once per file.
    assert send("POST", body(IDX, *[(f"f{i}.txt", "") for i in range(99)])).status_code == 201
    assert len(calls) == 100


def test_150k_tiny_entries_is_a_clean_422(send):
    entries = [{"path": "index.html", "content": ""}] + [{"path": f"{i:x}.txt", "content": ""} for i in range(150_000)]
    raw = json.dumps({"files": entries}, separators=(",", ":")).encode()
    assert len(raw) < 5 * MiB
    r = send("POST", raw)
    assert (r.status_code, error_code(r)) == (422, "too_many_files")

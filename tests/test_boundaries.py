"""Exact boundaries that mutation testing showed were unpinned."""

import pytest
from helpers import SITE_MODES, asgi_get, auth, error_code, site_at

LIMIT = 5 * 1024 * 1024  # 5,242,880 bytes
BASE = b'{"files":[{"path":"index.html","content":"x"}]}'


def _padded(size: int) -> bytes:
    # Trailing whitespace keeps the JSON valid at any size.
    return BASE + b" " * (size - len(BASE))


@pytest.mark.parametrize("mode", ["content-length", "chunked"])
@pytest.mark.parametrize(("size", "status", "code"), [(LIMIT, 201, None), (LIMIT + 1, 413, "payload_too_large")])
def test_body_size_boundary(api, make_key, mode, size, status, code):
    raw = _padded(size)
    assert len(raw) == size
    content = raw if mode == "content-length" else (raw[i : i + 65536] for i in range(0, size, 65536))
    r = api.post("/v1/sites", headers={**auth(make_key()), "Content-Type": "application/json"}, content=content)
    assert ("content-length" in r.request.headers) == (mode == "content-length")
    assert r.status_code == status
    assert error_code(r) == code


@pytest.mark.parametrize(
    ("slug", "status"),
    [
        ("k3vq7m2xw4tpa5re", 308),  # an old slug: 16 chars, valid shape, does not exist
        ("k3vq7m2xw4tpa5r", 308),  # a name (app/names.py): 3-30 chars, valid shape
        ("abc", 308),
        ("a" * 30, 308),
        ("ab", 404),  # too short for a name
        ("a" * 31, 404),  # too long for a name, and not an old slug
        ("1abc", 404),  # a name starts with a letter
        ("ab--c", 404),
        ("trial", 404),  # reserved: a directory inside data/slugs/
        ("www", 404),
    ],
)
def test_slug_shape(sites, slug, status):
    # Path mode: /s/<slug> (test_site_addresses.py has the same for <slug>.<domain>).
    r = asgi_get(sites.app, f"/s/{slug}")
    assert r.status == status
    if status == 308:
        assert r.headers["location"] == f"/s/{slug}/"
    assert asgi_get(sites.app, f"/s/{slug}/").status == 404


@pytest.mark.parametrize(
    ("site_id", "status"),
    [
        ("8F14E45F-CEEA-467F-A8B9-0D5C3B1F2A6E", 404),  # upper case
        ("8f14e45f-ceea-167f-a8b9-0d5c3b1f2a6e", 404),  # version nibble 1
        ("8f14e45f-ceea-467f-c8b9-0d5c3b1f2a6e", 404),  # variant nibble c
        ("8f14e45fceea467fa8b90d5c3b1f2a6e----", 404),  # 36 chars of hex and dashes
        ("8f14e45f-ceea-467f-a8b9-0d5c3b1f2a6e", 200),  # control: a real lowercase UUIDv4
    ],
)
@SITE_MODES
def test_pointer_file_id_shape(sites, data_dir, settings, site_id, status):
    slug = "k3vq7m2xw4tpa5re"
    version_dir = data_dir / "sites" / site_id / "v1"
    version_dir.mkdir(parents=True)
    (version_dir / "index.html").write_text("LEAK")
    (data_dir / "sites" / site_id / "current").write_text("v1")
    (data_dir / "slugs").mkdir(parents=True, exist_ok=True)
    (data_dir / "slugs" / slug).write_text(site_id)
    r = asgi_get(sites.app, site_at(settings, slug))
    assert r.status == status
    assert (b"LEAK" in r.body) == (status == 200)

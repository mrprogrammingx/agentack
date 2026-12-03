""""Meet the founder" on /about, the photo route, and the founder in the JSON-LD.

Placeholders only ("Example Founder", example.org links, a generated 1x1 PNG): the real
name, bio, links and photo live in the server's settings, never in the repository."""

from __future__ import annotations

import json
import logging
import re
import struct
import zlib
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import founder
from app.api.main import create_app as create_api
from app.api.pages import PAGE_CSP, PHOTO_CACHE
from app.config import load_settings

API = "http://localhost:8000"
NAME = "Example Founder"
ROLE = "Founder and developer"
LINKS = (
    "https://www.linkedin.com/in/example-founder",
    "https://github.com/example-founder",
    "https://x.com/examplefounder",
    "https://founder.example.org/",
)
BIO = ("Example Founder builds small tools for people who use AI agents.", "AgenTack is one of them.")
JSON_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)


def tiny_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00\x1f\xa2\xa6"))
        + chunk(b"IEND", b"")
    )


def founder_settings(settings, photo: str = "", **extra):
    values = {
        "founder_name": NAME,
        "founder_role": ROLE,
        "founder_bio": BIO,
        "founder_links": LINKS,
        "founder_photo": photo,
        "contact_email": "hello@example.org",
        **extra,
    }
    return replace(settings, **values)


def client_for(s):
    return TestClient(create_api(s), base_url=API, raise_server_exceptions=False)


@pytest.fixture
def photo_file(tmp_path):
    path = tmp_path / "founder.jpg"  # A PNG with a .jpg name: the type comes from the bytes.
    path.write_bytes(tiny_png())
    return path


@pytest.fixture
def founder_api(settings, photo_file):
    with client_for(founder_settings(settings, str(photo_file))) as client:
        yield client


@pytest.fixture
def plain_api(settings):
    with client_for(settings) as client:
        yield client


def json_ld(page: str) -> list[dict]:
    return [json.loads(block) for block in JSON_LD.findall(page)]


def organizations(page: str) -> list[dict]:
    found = []
    for block in json_ld(page):
        for node in block.get("@graph", [block]):
            if node.get("@type") == "Organization":
                found.append(node)
    return found


# The section


def test_about_shows_the_founder_with_photo_name_role_bio_links_and_contact(founder_api):
    page = founder_api.get("/about").text
    assert "Meet the founder" in page and "Who runs it" not in page
    assert f'<p class="founder-name">{NAME}</p>' in page
    assert f'<p class="founder-role">{ROLE}</p>' in page
    for paragraph in BIO:
        assert f"<p>{paragraph}</p>" in page
    img = re.search(r'<img class="founder-photo"[^>]*>', page).group(0)
    assert re.search(r'src="/about/founder\.png\?v=[0-9a-f]{12}"', img)
    for attr in ('width="160"', 'height="160"', f'alt="{NAME}, {ROLE}"', 'loading="lazy"'):
        assert attr in img
    labels = re.findall(r'<a href="(https://[^"]+)" rel="me noopener" target="_blank">([^<]+)</a>', page)
    assert labels == list(zip(LINKS, ["LinkedIn", "GitHub", "X", "founder.example.org"]))
    assert 'Questions or ideas? Email me at <a href="mailto:hello@example.org">' in page


def test_without_a_name_there_is_no_section_and_about_is_unchanged(settings, plain_api, photo_file):
    page = plain_api.get("/about").text
    assert "Meet the founder" not in page and "founder" not in page
    assert "Who runs it" in page
    # The other founder settings alone change nothing.
    with client_for(founder_settings(settings, str(photo_file), founder_name="", contact_email=settings.contact_email)) as client:
        assert client.get("/about").text == page
        assert client.get("/about/founder.png").status_code == 404


def test_the_bio_name_and_role_are_escaped(settings):
    s = founder_settings(
        settings,
        founder_name='Example <b>Founder</b>',
        founder_role='Role "quoted"',
        founder_bio=("<script>alert(1)</script>", "Second & <i>last</i>"),
    )
    with client_for(s) as client:
        page = client.get("/about").text
    main = page.split("<main>", 1)[1]
    assert "<script>alert" not in main and "<b>" not in main and "<i>" not in main
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in main
    assert "Second &amp; &lt;i&gt;last&lt;/i&gt;" in main
    assert "Example &lt;b&gt;Founder&lt;/b&gt;" in main
    # The JSON-LD stays a data block: no "</script>" can close it early.
    for block in JSON_LD.findall(page):
        assert "<" not in block


def test_one_h1_and_the_csp_are_unchanged(founder_api, plain_api):
    with_founder, without = founder_api.get("/about"), plain_api.get("/about")
    assert with_founder.text.count("<h1") == 1
    assert with_founder.headers["content-security-policy"] == without.headers["content-security-policy"] == PAGE_CSP
    assert "<script src" not in with_founder.text.split("<main>", 1)[1]
    assert " style=" not in with_founder.text


def test_the_meta_description_mentions_the_founder(founder_api, plain_api):
    desc = re.compile(r'<meta name="description" content="([^"]+)">')
    assert NAME in desc.search(founder_api.get("/about").text).group(1)
    assert NAME not in desc.search(plain_api.get("/about").text).group(1)


# The settings


def test_bio_paragraphs_split_on_blank_lines_or_a_written_backslash_n(monkeypatch):
    monkeypatch.setenv("AGENTACK_FOUNDER_NAME", NAME)
    monkeypatch.setenv("AGENTACK_FOUNDER_BIO", "One  line.\\n\\nTwo\nlines.\n\n\nThree.")
    assert load_settings().founder_bio == ("One line.", "Two lines.", "Three.")


def test_links_must_be_https(monkeypatch):
    monkeypatch.setenv("AGENTACK_FOUNDER_LINKS", " https://github.com/example , https://example.org/me ")
    assert load_settings().founder_links == ("https://github.com/example", "https://example.org/me")
    for bad in ("http://example.org", "javascript:alert(1)", "https://", "ftp://example.org", "example.org"):
        monkeypatch.setenv("AGENTACK_FOUNDER_LINKS", f"https://github.com/example,{bad}")
        with pytest.raises(ValueError, match="AGENTACK_FOUNDER_LINKS"):
            load_settings()


def test_overlong_or_control_character_values_are_rejected(monkeypatch):
    monkeypatch.setenv("AGENTACK_FOUNDER_NAME", "x" * (founder.NAME_MAX + 1))
    with pytest.raises(ValueError, match="AGENTACK_FOUNDER_NAME"):
        load_settings()
    monkeypatch.setenv("AGENTACK_FOUNDER_NAME", "Example\x07Founder")
    with pytest.raises(ValueError, match="control"):
        load_settings()


# The photo


def test_photo_route_serves_the_type_from_the_bytes_with_a_long_cache(founder_api):
    url = re.search(r'src="(/about/founder\.png\?v=[0-9a-f]+)"', founder_api.get("/about").text).group(1)
    r = founder_api.get(url)
    assert r.status_code == 200 and r.content == tiny_png()
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == PHOTO_CACHE
    assert r.headers["x-content-type-options"] == "nosniff"
    head = founder_api.head(url)
    assert head.status_code == 200 and head.content == b""
    assert founder_api.get("/about/founder.jpg").status_code == 404
    assert founder_api.get("/about/founder.webp").status_code == 404


def test_the_version_changes_with_the_photo(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(tiny_png())
    b.write_bytes(tiny_png() + b"\x00")
    assert founder.load_photo(str(a)).url != founder.load_photo(str(b)).url


@pytest.mark.parametrize(
    "body,kind",
    [
        (b"\xff\xd8\xff\xe0" + b"\x00" * 20, ("image/jpeg", "jpg")),
        (tiny_png(), ("image/png", "png")),
        (b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 8, ("image/webp", "webp")),
        (b"GIF89a" + b"\x00" * 20, None),
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", None),
        (b"", None),
    ],
)
def test_photo_type_comes_from_magic_bytes(body, kind):
    assert founder.photo_type(body) == kind


@pytest.mark.parametrize("problem", ["missing", "not-an-image", "too-big"])
def test_a_bad_photo_logs_one_warning_and_the_section_shows_without_it(settings, tmp_path, caplog, problem):
    path = tmp_path / "founder.jpg"
    if problem == "not-an-image":
        path.write_bytes(b"<svg/>")
    elif problem == "too-big":
        path.write_bytes(b"\xff\xd8\xff" + b"\x00" * founder.PHOTO_MAX_BYTES)
    with caplog.at_level(logging.WARNING, logger="agentack.api"):
        client = client_for(founder_settings(settings, str(path)))
    warnings = [r for r in caplog.records if "founder photo" in r.getMessage()]
    assert len(warnings) == 1
    with client:
        r = client.get("/about")
        assert r.status_code == 200
        assert "Meet the founder" in r.text and "founder-photo" not in r.text
        for ext in ("jpg", "png", "webp"):
            assert client.get(f"/about/founder.{ext}").status_code == 404
        person = organizations(r.text)[0]["founder"]
        assert "image" not in person


# JSON-LD


@pytest.mark.parametrize("path", ["/about", "/"])
def test_the_organization_has_the_founder_person_only_when_set(founder_api, plain_api, path):
    orgs = organizations(founder_api.get(path).text)
    assert len(orgs) == 1
    person = orgs[0]["founder"]
    assert person["@type"] == "Person"
    assert person["name"] == NAME and person["jobTitle"] == ROLE
    assert re.fullmatch(rf"{API}/about/founder\.png\?v=[0-9a-f]{{12}}", person["image"])
    assert person["sameAs"] == list(LINKS)
    # Only what the settings say: no invented credentials.
    assert set(person) == {"@type", "@id", "name", "jobTitle", "image", "sameAs", "url"}
    for org in organizations(plain_api.get(path).text):
        assert "founder" not in org


def test_about_has_only_its_breadcrumbs_without_a_founder(plain_api):
    assert [b["@type"] for b in json_ld(plain_api.get("/about").text)] == ["BreadcrumbList"]


def test_site_labels():
    assert founder.site_label("https://www.linkedin.com/in/x") == "LinkedIn"
    assert founder.site_label("https://uk.linkedin.com/in/x") == "LinkedIn"
    assert founder.site_label("https://twitter.com/x") == "X"
    assert founder.site_label("https://www.example.org/x") == "example.org"

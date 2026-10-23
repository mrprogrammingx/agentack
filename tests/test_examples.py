"""The sample site in examples/sample-site and the folder publisher examples/publish_folder.py:
the sample is a valid upload that works under the sites server's rules, and the script
builds the same body the dashboard would."""

import base64
import importlib.util
import json
import pathlib
import re
import urllib.request

import pytest
from helpers import parse_page

from app.api.service import parse_upload
from app.storage.mime import CONTENT_TYPES

ROOT = pathlib.Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "examples" / "sample-site"
PAGES = ["index.html", "about/index.html"]


def _load_script():
    spec = importlib.util.spec_from_file_location("publish_folder", ROOT / "examples" / "publish_folder.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


publish_folder = _load_script()


# The sample site.


def test_sample_payload_has_seven_files_and_the_server_accepts_it():
    payload, skipped = publish_folder.build_payload(SAMPLE)
    assert skipped == []
    assert len(payload["files"]) == 7
    accepted = parse_upload(json.dumps(payload).encode("utf-8"))  # raises ApiError if refused
    assert sorted(f.path for f in accepted) == sorted(f["path"] for f in payload["files"])


def test_sample_files_are_pages_with_allowed_extensions_and_nothing_hidden():
    files = [p.relative_to(SAMPLE).as_posix() for p in SAMPLE.rglob("*") if p.is_file()]
    for page in PAGES:
        assert page in files
    assert not [f for f in files if any(part.startswith(".") for part in f.split("/"))]
    assert all(f.rsplit(".", 1)[-1].lower() in CONTENT_TYPES for f in files), files


@pytest.mark.parametrize("page", PAGES)
def test_sample_pages_use_relative_links_only(page):
    parts = parse_page((SAMPLE / page).read_text(encoding="utf-8"))
    refs = [attrs[name] for _, attrs in parts.tags for name in ("src", "href") if attrs.get(name) is not None]
    assert refs
    for ref in refs:
        assert re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", ref) is None, ref
        assert not ref.startswith("/"), ref  # covers "//" too
    # Folder links end in a slash: the sites server answers about/, not about.
    about = [ref for ref in refs if ref.split("#")[0].rstrip("/").endswith("about")]
    if page == "index.html":
        assert about and all(ref.split("#")[0].endswith("about/") for ref in about), about
    assert not [attrs for attrs, _ in parts.scripts if (attrs.get("type") or "").lower() == "module"]


def test_sample_css_and_js_load_nothing_else():
    css = (SAMPLE / "style.css").read_text(encoding="utf-8")
    assert re.search(r"@import", css, flags=re.I) is None
    assert re.search(r"url\(\s*['\"]?https?:", css, flags=re.I) is None
    js = (SAMPLE / "app.js").read_text(encoding="utf-8")
    assert re.search(r"^\s*import\b", js, flags=re.M) is None
    assert re.search(r"\bimport\s*\(", js) is None


# The script's own behaviour.


def _site(tmp_path, **files):
    folder = tmp_path / "site"
    for rel, content in files.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return folder


def test_hidden_files_and_other_extensions_are_skipped_and_listed(tmp_path, capsys):
    folder = _site(tmp_path, **{"index.html": "<h1>hi</h1>", ".env": "SECRET=1", "tool.exe": b"MZ\x00"})
    payload, skipped = publish_folder.build_payload(folder)
    assert [f["path"] for f in payload["files"]] == ["index.html"]
    assert dict(skipped) == {".env": "hidden", "tool.exe": "extension not allowed"}
    assert publish_folder.main([str(folder), "--json"]) == 0
    err = capsys.readouterr().err
    assert "skipped .env (hidden)" in err and "skipped tool.exe (extension not allowed)" in err


def test_text_goes_as_utf8_and_non_utf8_text_falls_back_to_base64(tmp_path):
    raw = b"caf\xe9 \xff"
    folder = _site(tmp_path, **{"index.html": "<p>Grüße</p>", "notes.txt": raw})
    files = {f["path"]: f for f in publish_folder.build_payload(folder)[0]["files"]}
    assert files["index.html"] == {"path": "index.html", "content": "<p>Grüße</p>", "encoding": "utf8"}
    assert files["notes.txt"]["encoding"] == "base64"
    assert base64.b64decode(files["notes.txt"]["content"]) == raw


def test_a_folder_without_index_html_is_refused(tmp_path):
    folder = _site(tmp_path, **{"sub/index.html": "x", "style.css": "a{}"})
    with pytest.raises(SystemExit) as exc:
        publish_folder.main([str(folder), "--json"])
    assert "index.html" in str(exc.value.code)


def test_json_prints_the_body_and_never_touches_the_network(tmp_path, capsys, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("--json made a network call")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    monkeypatch.setattr(publish_folder, "send", no_network)
    monkeypatch.delenv("AGENTPAGES_API_KEY", raising=False)
    folder = _site(tmp_path, **{"index.html": "<h1>hi</h1>"})
    assert publish_folder.main([str(folder), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == publish_folder.build_payload(folder)[0]

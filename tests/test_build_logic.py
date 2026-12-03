"""The /build page's behaviour: tests/js/build_logic.mjs runs app/ui/build.js in plain Node
against a fake DOM and a fake build service shaped exactly like agentack-agents' docs/API.md
(POST /v1/build streaming every event with ": ping" comments; GET /v1/chats/{id}; GET
/v1/chats), and checks sign-in, build tokens, the progress feed, question cards, the summary
and its suggestions, the preview frame's rules, photos, every error code, coming back to a
chat, "Your builds" and the hand-off from the home page. tests/js/compose_logic.mjs runs
app/ui/compose.js, the home page's prompt box, the same way.
Needs `node`; no npm packages."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT / "tests" / "js" / "build_logic.mjs"
BUILD_JS = ROOT / "app" / "ui" / "build.js"

# Checks that must stay: one per event and error the service sends (docs/DESIGN.md).
REQUIRED = (
    "stream: every event is one short line in the chat, in order",
    "events: plan shows its summary, pages and style",
    "events: file shows Writing <file>…",
    "events: checks lists each problem as text",
    "events: review lists each issue",
    "events: fixing shows the round and the issue count",
    "summary: a clear Made up (please check) list, as text",
    "suggestions: a click puts the message in the box to edit, and sends nothing",
    "published: the chat shows the request and the site link",
    "published: the preview shows the live site with an Open site link",
    "renamed: the new address shows as a link",
    "refused: the reason shows as plain text, marked",
    "refused: the draft shown before is taken away at once",
    "refused: a refused build never shows a preview",
    "failed: quota_exhausted is explained",
    "failed: shutdown is explained",
    "questions: submit sends chat_id and the option values, nothing else",
    "questions: skip sends answers \"skip\"",
    "questions: write your own sends the person's text",
    "questions: the recommended option is marked and preselected",
    "preview: the frame's sandbox is never changed and never gains allow-same-origin",
    "preview: never loads another origin",
    "preview: never loads the build service outside /preview/",
    "preview: each round's draft is loaded, then the live site",
    "photos: sent as images with name, role and standard base64, after message and chat_id",
    "photos: up to 6 MB in all, checked before reading anything",
    "photos: at most 3",
    "photos: only PNG, JPG and WebP, never empty, each explained",
    "follow-up: same route, with the chat id",
    "errors: rate_limited is explained",
    "errors: busy is explained",
    "errors: guest_builds_off is explained",
    "errors: build_running is explained",
    "401: one fresh token and one retry",
    "return: a running build shows its stage",
    "return: a waiting chat shows its question card",
    "builds: Show more sends the cursor and adds the page",
    "key: the key never goes to the build service",
    # The hand-off from the home page's prompt box (compose.js): read once, deleted, never in a URL.
    "handoff: the home page's text is read once, deleted, and sent on a new chat",
    "handoff: the text never appears in a URL",
    "handoff: photos are read from IndexedDB, deleted, checked again and sent",
    "handoff: the photos never appear in a URL",
    "handoff: photos that break the rules are left out and explained, and nothing is sent until they choose",
    "handoff: a request older than 30 minutes is deleted unread",
    "handoff: signed out, it waits in this tab and the sign-in card says so",
    "composer: Enter sends",
    "composer: Shift+Enter makes a new line and sends nothing",
)

# The home page's side of the hand-off (tests/js/compose_logic.mjs).
COMPOSE_HARNESS = ROOT / "tests" / "js" / "compose_logic.mjs"
COMPOSE_JS = ROOT / "app" / "ui" / "compose.js"
COMPOSE_REQUIRED = (
    "empty: an empty box does nothing",
    "send: goes to /build, exactly, with nothing in the address",
    "send: the text waits in sessionStorage with the time, no photos",
    "send: the photos wait in IndexedDB as Blobs with their names, then /build opens",
    "keys: Enter sends",
    "keys: Shift+Enter makes a new line and sends nothing",
    "photos: up to 6 MB in all and at most 3",
    "source: the text never goes in an address",
)


def _run(harness: Path, script: Path) -> list[str]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH; the build page checks run in Node")
    result = subprocess.run([node, str(harness), str(script)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    report = result.stdout + result.stderr
    assert result.returncode == 0, report
    lines = result.stdout.splitlines()
    passed = [line for line in lines if line.startswith("PASS  ")]
    assert not [line for line in lines if line.startswith("FAIL")], report
    summary = re.fullmatch(r"(\d+) of (\d+) checks passed", lines[-1])
    assert summary is not None, report
    assert int(summary[1]) == int(summary[2]) == len(passed) > 0
    return passed


def test_build_logic_checks_all_pass():
    passed = _run(HARNESS, BUILD_JS)
    for label in REQUIRED:
        assert f"PASS  {label}" in passed, label


def test_compose_logic_checks_all_pass():
    passed = _run(COMPOSE_HARNESS, COMPOSE_JS)
    for label in COMPOSE_REQUIRED:
        assert f"PASS  {label}" in passed, label


# The live site's QR code and the preview's address bar (section 14 of build_logic.mjs).
QR_CARD_REQUIRED = (
    "qr: never built from a preview or draft URL",
    "qr: a /preview/ link given as published is never encoded",
    "qr: only published addresses were ever encoded",
    "qr: the live card shows after published, and its QR opens the live address",
    "qr: it updates after renamed",
    "guest: the card adds the guest note, and the QR still shows",
    "download: Download saves padaria-sol-qr.png, a PNG of the same code with its quiet zone",
    "download: SVG saves padaria-sol-qr.svg that reads back to the address",
    "copy: Copy link copies the live address and says so",
    "popover: it opens with the same QR, address, Download and Copy link",
    "address: a draft shows Draft and the round as a pill, never its link",
    "address: a live site shows its address without https:// and a v1 pill",
    "source: the QR code is made in the page: no QR service, no request with the address",
)

# The encoder itself (tests/js/qr_logic.mjs): read back by a separate reader, and fixed vectors.
QR_HARNESS = ROOT / "tests" / "js" / "qr_logic.mjs"
QR_JS = ROOT / "app" / "ui" / "qr.js"
QR_REQUIRED = (
    "decode: site addresses read back exactly",
    "decode: every length from 1 to 213 bytes reads back, in the smallest version",
    "level: error correction is M",
    "svg: a 4-module quiet zone, black modules on a white background, crisp edges",
    "reader: a damaged code is refused",
    "source: no network, no storage, no eval",
)


def test_build_qr_card_checks_all_pass():
    passed = _run(HARNESS, BUILD_JS)
    for label in QR_CARD_REQUIRED:
        assert f"PASS  {label}" in passed, label


def test_qr_encoder_checks_all_pass():
    passed = _run(QR_HARNESS, QR_JS)
    for label in QR_REQUIRED:
        assert f"PASS  {label}" in passed, label
    assert any(line.startswith("PASS  vector: ") for line in passed), "no fixed vectors in tests/js/qr_vectors.json"

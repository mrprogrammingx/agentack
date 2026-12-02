"""The /build page's behaviour: tests/js/build_logic.mjs runs app/ui/build.js in plain Node
against a fake DOM and a fake build service shaped exactly like agentack-agents' docs/API.md
(POST /v1/build streaming every event with ": ping" comments; GET /v1/chats/{id}; GET
/v1/chats), and checks sign-in, build tokens, the progress feed, question cards, the summary
and its suggestions, the preview frame's rules, photos, every error code, coming back to a
chat and "Your builds".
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
)


def test_build_logic_checks_all_pass():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH; the build page checks run in Node")
    result = subprocess.run([node, str(HARNESS), str(BUILD_JS)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    report = result.stdout + result.stderr
    assert result.returncode == 0, report
    lines = result.stdout.splitlines()
    passed = [line for line in lines if line.startswith("PASS  ")]
    assert not [line for line in lines if line.startswith("FAIL")], report
    summary = re.fullmatch(r"(\d+) of (\d+) checks passed", lines[-1])
    assert summary is not None, report
    assert int(summary[1]) == int(summary[2]) == len(passed) > 0
    for label in REQUIRED:
        assert f"PASS  {label}" in passed, label

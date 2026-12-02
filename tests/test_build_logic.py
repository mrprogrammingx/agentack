"""The /build page's behaviour: tests/js/build_logic.mjs runs app/ui/build.js in plain Node
against a fake DOM and a fake build service shaped like agentack-agents' API (POST /v1/build
streaming chat, the stage events and one of published / renamed / refused / failed, with
": ping" comments; GET /v1/chats/{id}; GET /v1/chats), and checks sign-in, build tokens, the
steps, follow-ups, renames, every error code, coming back to a chat and "Your builds".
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
    "published: the chat shows the request and the site link",
    "renamed: the new address shows as a link",
    "refused: the reason shows as plain text, marked, steps cleared",
    "failed: quota_exhausted is explained",
    "failed: shutdown is explained",
    "stream: every stage shows, fixing with its round, all done at the end",
    "follow-up: same route, with the chat id",
    "errors: rate_limited is explained",
    "errors: busy is explained",
    "errors: guest_builds_off is explained",
    "errors: build_running is explained",
    "401: one fresh token and one retry",
    "return: a running build shows its stage",
    "builds: Show more sends the cursor and adds the page",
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

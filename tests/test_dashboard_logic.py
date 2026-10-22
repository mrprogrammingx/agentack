"""The owner dashboard's behaviour: tests/js/dashboard_logic.mjs runs app/ui/dashboard.js in
plain Node against a fake DOM (tests/js/fake_dom.mjs) and checks sign-in, listing, copy,
delete, publish and update from a folder. Needs `node`; no npm packages."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT / "tests" / "js" / "dashboard_logic.mjs"
DASHBOARD_JS = ROOT / "app" / "ui" / "dashboard.js"


def test_dashboard_logic_checks_all_pass():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH; the dashboard logic checks run in Node")
    result = subprocess.run(
        [node, str(HARNESS), str(DASHBOARD_JS)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    report = result.stdout + result.stderr
    assert result.returncode == 0, report
    lines = result.stdout.splitlines()
    passed = [line for line in lines if line.startswith("PASS  ")]
    assert not [line for line in lines if line.startswith("FAIL")], report
    summary = re.fullmatch(r"(\d+) of (\d+) checks passed", lines[-1])
    assert summary is not None, report
    assert int(summary[1]) == int(summary[2]) == len(passed) > 0
    # The checks for the bugs and properties a-e must still be there.
    for tag in "abcde":
        assert any(line.startswith(f"PASS  [{tag}] ") for line in passed), tag

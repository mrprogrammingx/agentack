"""deploy/smoke.sh: valid bash, wired to `make smoke`, and it reports an unreachable
deployment as FAIL with exit code 1 (a closed local port: no network)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "smoke.sh"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("curl") is None, reason="needs bash and curl")


def test_script_parses():
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_make_smoke_runs_the_script():
    assert "smoke:\n\tbash deploy/smoke.sh" in (ROOT / "Makefile").read_text()


def test_unreachable_deployment_fails_every_check(tmp_path):
    dead = "http://127.0.0.1:9"
    env = {
        "PATH": os.environ["PATH"],
        "TMPDIR": str(tmp_path),
        "AGENTPAGES_API_BASE_URL": dead,  # the pre-rename name is read too
        "AGENTACK_SITES_BASE_URL": dead + "/",
        "AGENTACK_MCP_URL": dead + "/mcp",
        "SMOKE_TIMEOUT": "2",
    }
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1
    lines = r.stdout.splitlines()
    assert f"API    {dead}" in lines and f"Sites  {dead}" in lines
    checks = [line for line in lines if line.startswith(("PASS", "FAIL"))]
    assert len(checks) == 8 and all(line.startswith("FAIL") for line in checks)
    assert "HTTP 000" in r.stdout and lines[-1] == "Smoke check FAILED"
    assert list(tmp_path.iterdir()) == []  # the temp file is removed

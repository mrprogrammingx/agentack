"""The tests never see the developer's settings: `make test` exports .env, and a shell
may hold settings too. conftest.py clears them before every test."""

from __future__ import annotations

import os
import re
from pathlib import Path

from helpers import UNPREFIXED_SETTINGS

APP = Path(__file__).resolve().parent.parent / "app"


def test_tests_start_without_settings_from_the_environment():
    leaked = [n for n in os.environ if n.startswith(("AGENTACK_", "AGENTPAGES_")) or n in UNPREFIXED_SETTINGS]
    assert leaked == []


def test_every_unprefixed_setting_is_cleared():
    # A new setting without the AGENTACK_ prefix must join UNPREFIXED_SETTINGS, or a
    # developer's .env would reach the tests again.
    read = set()
    for path in APP.rglob("*.py"):
        read |= set(re.findall(r'(?:_env\w*|environ\.get|getenv)\(\s*"([A-Z][A-Z0-9_]*)"', path.read_text()))
    unprefixed = {n for n in read if not n.startswith("AGENTACK_")}
    assert unprefixed <= set(UNPREFIXED_SETTINGS), sorted(unprefixed - set(UNPREFIXED_SETTINGS))

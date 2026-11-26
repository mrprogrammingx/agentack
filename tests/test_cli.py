"""agentpages CLI: output, exit codes, and that keys are shown once and stored hashed."""

import hashlib

import pytest
from helpers import run_cli

from app.storage.db import KEY_RE


def _db_bytes(data_dir):
    return b"".join(p.read_bytes() for p in data_dir.glob("agentpages.db*"))


def test_create_key_prints_it_once_and_stores_only_the_hash(settings, data_dir):
    code, out, err = run_cli("create-key", "--name", "alice")
    assert (code, err) == (0, "")
    lines = out.strip().splitlines()
    assert lines[0] == "Created key 1 (alice)."
    key = lines[-1]
    assert KEY_RE.fullmatch(key)
    assert out.count(key) == 1
    stored = _db_bytes(data_dir)
    assert key.encode() not in stored
    assert hashlib.sha256(key.encode()).hexdigest().encode() in stored


def test_cli_creates_the_db_in_an_empty_data_dir(settings, data_dir):
    assert not data_dir.exists()
    assert run_cli("create-key", "--name", "first")[0] == 0
    assert (data_dir / "agentpages.db").is_file()
    assert (data_dir / "sites").is_dir() and (data_dir / "slugs").is_dir()


def test_list_keys(settings):
    assert run_cli("list-keys") == (0, "No keys.\n", "")
    keys = [run_cli("create-key", "--name", n)[1].strip().splitlines()[-1] for n in ("alice", "bob")]
    run_cli("revoke-key", "2")
    code, out, err = run_cli("list-keys")
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[0].split() == ["ID", "NAME", "KIND", "CREATED_AT", "EXPIRES_AT", "REVOKED_AT"]
    assert lines[1].split()[:3] == ["1", "alice", "standard"] and lines[1].split()[-2:] == ["-", "-"]
    assert lines[2].split()[:2] == ["2", "bob"] and lines[2].split()[-1].endswith("Z")
    for key in keys:
        assert key not in out
        assert key[3:13] not in out
        assert hashlib.sha256(key.encode()).hexdigest()[:16] not in out


def test_revoke_key(settings):
    run_cli("create-key", "--name", "alice")
    assert run_cli("revoke-key", "1") == (0, "Revoked key 1 (alice).\n", "")
    code, out, _ = run_cli("revoke-key", "1")
    assert code == 0
    assert out.startswith("Key 1 was already revoked at ")


def test_revoke_unknown_id(settings):
    run_cli("create-key", "--name", "alice")
    assert run_cli("revoke-key", "999") == (1, "", "error: no key with id 999\n")


@pytest.mark.parametrize("value", ["99999999999999999999", "0", "-1", "abc", "1.5"])
def test_revoke_rejects_bad_ids(settings, value):
    code, out, err = run_cli("revoke-key", value)
    assert code == 2
    assert "Traceback" not in err


@pytest.mark.parametrize("name", ["", "   ", "a\x00b", "a\nb"])
def test_create_key_rejects_bad_names(settings, name):
    code, _, err = run_cli("create-key", "--name", name)
    assert code == 2
    assert "name must not" in err


@pytest.mark.parametrize("args", [[], ["nope"], ["create-key"]])
def test_usage_errors(settings, args):
    assert run_cli(*args)[0] == 2

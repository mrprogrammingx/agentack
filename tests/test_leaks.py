"""No internals in responses; no key or Authorization value in logs or output."""

import logging

import pytest
from helpers import auth, create_site, error_code, site_payload

from app.api.service import SiteService
from app.storage import db

SECRET = "/private/secret/internal_module.py: boom"
INTERNAL_ERROR = b'{"error":{"code":"internal_error","message":"internal server error"}}'


def _boom(*args, **kwargs):
    raise RuntimeError(SECRET)


@pytest.mark.parametrize(
    ("target", "name", "method", "path"),
    [
        (SiteService, "list_sites", "GET", "/v1/sites"),
        (SiteService, "get_site", "GET", "/v1/sites/{id}"),
        (db, "insert_site", "POST", "/v1/sites"),
        (db, "set_site_version", "PUT", "/v1/sites/{id}"),
        (db, "delete_site", "DELETE", "/v1/sites/{id}"),
        (db, "find_active_key_id", "GET", "/v1/sites"),
    ],
)
def test_500_body_has_no_internals(api, make_key, data_dir, monkeypatch, target, name, method, path):
    key = make_key()
    site = create_site(api, key)
    before = sorted(p.name for p in (data_dir / "sites").iterdir())
    monkeypatch.setattr(target, name, _boom)
    kwargs = {"json": site_payload()} if method in ("POST", "PUT") else {}
    r = api.request(method, path.format(id=site["id"]), headers=auth(key), **kwargs)
    assert (r.status_code, error_code(r)) == (500, "internal_error")
    assert r.content == INTERNAL_ERROR
    # The failed write left nothing behind.
    assert sorted(p.name for p in (data_dir / "sites").iterdir()) == before


def test_no_key_or_authorization_in_logs_or_output(api, sites, make_key, monkeypatch, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    key = make_key()  # the CLI prints the key once, by design; that output is not captured here
    capsys.readouterr()

    site = create_site(api, key, **{"index.html": "v1"})
    api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload(**{"index.html": "v2"}))
    api.get("/v1/sites", headers=auth(key))
    api.get(f"/v1/sites/{site['id']}", headers=auth(key))
    api.get("/v1/sites/nope", headers=auth(key))
    api.post("/v1/sites", headers=auth(key), json={"files": None})
    api.get("/v1/sites", headers=auth(key[:-1] + ("A" if key[-1] != "A" else "B")))
    sites.get(f"/s/{site['slug']}/")
    monkeypatch.setattr(SiteService, "list_sites", _boom)
    assert api.get("/v1/sites", headers=auth(key)).status_code == 500
    monkeypatch.undo()
    api.delete(f"/v1/sites/{site['id']}", headers=auth(key))

    out, err = capsys.readouterr()
    assert "unhandled error on GET /v1/sites" in caplog.text  # the 500 was logged server-side
    for text in (caplog.text, out, err):
        assert key not in text
        assert key[3:20] not in text
        assert "bearer" not in text.lower()
        assert "authorization" not in text.lower()

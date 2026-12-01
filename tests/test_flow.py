"""End-to-end flow: create, serve, update, delete, plus response shapes."""

import re

from helpers import SITE_MODES, auth, create_site, error_code, site_at, site_payload

# A 1x1 transparent PNG.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d4944415478da63f8ffff3f0005fe02fea7d6a5d50000000049454e44ae426082"
)
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


@SITE_MODES
def test_create_serve_update_delete(api, sites, make_key, data_dir, settings):
    key = make_key()
    r = api.post("/v1/sites", headers=auth(key), json=site_payload(**{"index.html": "<h1>v1</h1>", "style.css": "h1{}"}))
    assert r.status_code == 201
    site = r.json()
    assert set(site) == {"id", "slug", "url", "version"}
    assert site["version"] == 1
    assert site["url"] == site_at(settings, site["slug"])
    sid, slug, url = site["id"], site["slug"], site["url"]

    page = sites.get(url)
    assert page.status_code == 200
    assert page.text == "<h1>v1</h1>"
    assert page.headers["content-type"] == "text/html; charset=utf-8"
    assert sites.get(f"{url}style.css").status_code == 200

    r = api.put(f"/v1/sites/{sid}", headers=auth(key), json=site_payload(**{"index.html": "<h1>v2</h1>"}))
    assert r.status_code == 200
    assert r.json() == {**site, "version": 2}
    assert sites.get(url).text == "<h1>v2</h1>"
    assert sites.get(f"{url}style.css").status_code == 404
    site_dir = data_dir / "sites" / sid
    assert sorted(p.name for p in site_dir.iterdir()) == ["current", "v2"]
    assert (site_dir / "current").read_text() == "v2"

    r = api.delete(f"/v1/sites/{sid}", headers=auth(key))
    assert r.status_code == 204
    assert r.content == b""
    assert sites.get(url).status_code == 404
    assert not site_dir.exists()
    assert not (data_dir / "slugs" / slug).exists()
    r = api.get(f"/v1/sites/{sid}", headers=auth(key))
    assert (r.status_code, error_code(r)) == (404, "not_found")


def test_list_and_get_shapes(api, make_key):
    key = make_key()
    first = create_site(api, key, **{"index.html": "abc", "img/b.txt": "12345", "a.css": ""})
    second = create_site(api, key)

    listed = api.get("/v1/sites", headers=auth(key))
    assert listed.status_code == 200
    body = listed.json()
    assert list(body) == ["sites"]
    # The design doesn't fix an order (same-second sites sort by random id).
    assert {s["id"] for s in body["sites"]} == {first["id"], second["id"]}
    for s in body["sites"]:
        assert set(s) == {"id", "slug", "url", "version", "created_at", "updated_at"}
        assert TIMESTAMP.fullmatch(s["created_at"]) and TIMESTAMP.fullmatch(s["updated_at"])

    one = api.get(f"/v1/sites/{first['id']}", headers=auth(key)).json()
    assert set(one) == {"id", "slug", "status", "url", "version", "files", "created_at", "updated_at"}
    assert one["status"] == "live"
    assert one["files"] == [
        {"path": "a.css", "size": 0},
        {"path": "img/b.txt", "size": 5},
        {"path": "index.html", "size": 3},
    ]


@SITE_MODES
def test_base64_png_round_trip(api, sites, make_key):
    key = make_key()
    site = create_site(api, key, **{"index.html": "<img src=logo.png>", "logo.png": PNG})
    r = sites.get(f"{site['url']}logo.png")
    assert r.status_code == 200
    assert r.content == PNG
    assert r.headers["content-type"] == "image/png"
    files = api.get(f"/v1/sites/{site['id']}", headers=auth(key)).json()["files"]
    assert {"path": "logo.png", "size": len(PNG)} in files


def test_put_keeps_created_at_and_bumps_updated_at(api, make_key):
    key = make_key()
    site = create_site(api, key)
    before = api.get(f"/v1/sites/{site['id']}", headers=auth(key)).json()
    api.put(f"/v1/sites/{site['id']}", headers=auth(key), json=site_payload())
    after = api.get(f"/v1/sites/{site['id']}", headers=auth(key)).json()
    assert after["created_at"] == before["created_at"]
    assert after["updated_at"] >= before["updated_at"]
    assert after["version"] == 2


def test_healthz(api, sites):
    for client, path in ((api, "/v1/healthz"), (sites, "/healthz")):
        r = client.get(path)
        assert (r.status_code, r.json()) == (200, {"status": "ok"})

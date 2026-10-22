"""Tenant isolation: another key's site is indistinguishable from a missing one."""

import pytest
from helpers import auth, create_site, error_code, site_payload

MISSING = "00000000-0000-4000-8000-000000000000"


def _shape(r):
    return r.status_code, r.headers.get("content-type"), r.content


def _call(api, method, site_id, key):
    kwargs = {"json": site_payload(**{"index.html": "pwned"})} if method == "PUT" else {}
    return api.request(method, f"/v1/sites/{site_id}", headers=auth(key), **kwargs)


@pytest.fixture
def two_keys(api, make_key):
    a, b = make_key("a"), make_key("b")
    site = create_site(api, a, **{"index.html": "A's page"})
    return a, b, site


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
@pytest.mark.parametrize(
    "variant",
    ["{id}", "{upper}", "{truncated}", "{id}/x", "a/b", "{id}/", "..%2f..", "%2e%2e", "{id}%00", "{id_slash}", MISSING],
)
def test_other_keys_site_is_byte_identical_to_missing(api, sites, two_keys, method, variant):
    a, b, site = two_keys
    sid = site["id"]
    ident = variant.format(id=sid, upper=sid.upper(), truncated=sid[:20], id_slash=sid.replace("-", "%2f", 1))
    reference = _call(api, method, MISSING, b)
    r = _call(api, method, ident, b)
    assert (r.status_code, error_code(r)) == (404, "not_found")
    assert _shape(r) == _shape(reference)
    # A's site is untouched.
    assert api.get(f"/v1/sites/{sid}", headers=auth(a)).json()["version"] == 1
    assert sites.get(f"/s/{site['slug']}/").text == "A's page"


def test_list_only_shows_the_callers_sites(api, two_keys, make_key):
    a, b, site = two_keys
    mine = create_site(api, b)
    assert [s["id"] for s in api.get("/v1/sites", headers=auth(b)).json()["sites"]] == [mine["id"]]
    assert [s["id"] for s in api.get("/v1/sites", headers=auth(a)).json()["sites"]] == [site["id"]]
    assert api.get("/v1/sites", headers=auth(make_key("c"))).json() == {"sites": []}


def test_site_limit_is_per_key(api, make_key):
    a, b = make_key("a"), make_key("b")
    for _ in range(10):
        create_site(api, a)
    r = api.post("/v1/sites", headers=auth(a), json=site_payload())
    assert (r.status_code, error_code(r)) == (422, "site_limit_reached")
    assert api.post("/v1/sites", headers=auth(b), json=site_payload()).status_code == 201
    # Deleting one frees a slot.
    first = api.get("/v1/sites", headers=auth(a)).json()["sites"][0]["id"]
    assert api.delete(f"/v1/sites/{first}", headers=auth(a)).status_code == 204
    assert api.post("/v1/sites", headers=auth(a), json=site_payload()).status_code == 201

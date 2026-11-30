"""Bearer-key auth: every failure is 401 with WWW-Authenticate, and auth runs first."""

import pytest
from helpers import auth, create_site, error_code, site_payload

ENDPOINTS = [
    ("GET", "/v1/account"),
    ("GET", "/v1/sites"),
    ("POST", "/v1/sites"),
    ("GET", "/v1/sites/{id}"),
    ("PUT", "/v1/sites/{id}"),
    ("DELETE", "/v1/sites/{id}"),
]
BAD_KEYS = ["missing", "wrong scheme", "malformed", "unknown", "revoked"]


@pytest.fixture
def bad_headers(make_key, revoke_key):
    valid = make_key("valid")
    revoked = make_key("revoked")
    revoke_key(revoked)
    return valid, {
        "missing": {},
        "wrong scheme": {"Authorization": f"Basic {valid}"},
        "malformed": {"Authorization": "Bearer ap_short"},
        "unknown": {"Authorization": "Bearer ap_" + "Q" * 43},
        "revoked": auth(revoked),
    }


@pytest.mark.parametrize("case", BAD_KEYS)
@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
def test_every_endpoint_rejects_bad_keys(api, bad_headers, case, method, path):
    valid, headers = bad_headers
    site = create_site(api, valid)
    kwargs = {"json": site_payload()} if method in ("POST", "PUT") else {}
    r = api.request(method, path.format(id=site["id"]), headers=headers[case], **kwargs)
    assert r.status_code == 401
    assert error_code(r) == "unauthorized"
    assert r.headers["www-authenticate"] == "Bearer"
    expected = "missing API key" if case == "missing" else "invalid API key"
    assert r.json()["error"]["message"] == expected


def test_malformed_unknown_and_revoked_are_indistinguishable(api, bad_headers):
    _, headers = bad_headers
    responses = [api.get("/v1/sites", headers=headers[c]) for c in ("malformed", "unknown", "revoked", "wrong scheme")]
    shapes = {(r.status_code, r.headers.get("www-authenticate"), r.content) for r in responses}
    assert len(shapes) == 1


@pytest.mark.parametrize(
    "header",
    ["bearer {key}", "BEARER {key}", "Bearer  {key}", "Bearer {key} ", "Bearer {key}x", "Bearer {key_short}", "Bearer", "{key}"],
)
def test_header_variants(api, make_key, header):
    key = make_key()
    value = header.format(key=key, key_short=key[:-1])
    r = api.get("/v1/sites", headers={"Authorization": value})
    # The scheme is case-insensitive and spaces around the token are tolerated; anything else is 401.
    valid = value.split(" ", 1)[0].lower() == "bearer" and value.split(" ", 1)[-1].strip() == key
    assert r.status_code == (200 if valid else 401)


def test_revoke_takes_effect_immediately(api, make_key, revoke_key):
    key = make_key()
    assert api.get("/v1/sites", headers=auth(key)).status_code == 200
    revoke_key(key)
    r = api.get("/v1/sites", headers=auth(key))
    assert (r.status_code, error_code(r)) == (401, "unauthorized")


def test_healthz_needs_no_key(api):
    assert api.get("/v1/healthz").status_code == 200


@pytest.mark.parametrize(("method", "path"), [("POST", "/v1/sites"), ("PUT", "/v1/sites/{id}")])
def test_auth_fails_before_the_body_is_read(api, make_key, method, path):
    site = create_site(api, make_key())
    pulled = []

    def body():
        pulled.append(True)
        yield b'{"files": []}'

    r = api.request(method, path.format(id=site["id"]), headers={"Content-Type": "application/json"}, content=body())
    assert r.status_code == 401
    assert pulled == []


def test_oversized_body_without_a_key_is_401_not_413(api):
    r = api.post(
        "/v1/sites",
        headers={"Content-Type": "application/json", "Content-Length": str(6 * 1024 * 1024)},
        content=b"{}",
    )
    assert (r.status_code, error_code(r)) == (401, "unauthorized")

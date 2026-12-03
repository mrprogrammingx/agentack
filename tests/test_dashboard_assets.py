"""The owner dashboard: the served script never uses dangerous APIs, and the page shell is
strict (no inline code, labelled key input, live regions)."""

import re

import pytest
from helpers import parse_page
from test_trial_keys import clock, fake_turnstile, trial_api, trial_settings  # noqa: F401 (fixtures)

from app.ui import DASHBOARD_JS_BYTES, HEADER_JS_URL

FORBIDDEN = [
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "localStorage",
    "indexedDB",
    "document.cookie",
    "XMLHttpRequest",
    "http://",
    "https://",
]


@pytest.fixture
def served_js(api) -> str:
    r = api.get("/dashboard.js")
    assert r.status_code == 200
    assert r.content == DASHBOARD_JS_BYTES
    return r.text


@pytest.fixture
def page(api) -> str:
    r = api.get("/dashboard")
    assert r.status_code == 200
    return r.text


@pytest.mark.parametrize("token", FORBIDDEN)
def test_script_never_contains(served_js, token):
    # Anywhere in the file, comments included.
    assert token not in served_js


def test_script_has_no_dialogs_string_timers_or_console(served_js):
    assert re.search(r"\b(alert|confirm|prompt)\s*\(", served_js) is None
    assert re.search(r"\bset(Timeout|Interval)\s*\(\s*['\"`]", served_js) is None
    assert "console." not in served_js
    assert "execCommand" not in served_js


def test_every_fetch_goes_to_a_relative_v1_path(served_js):
    # The API under /v1/, plus email sign-in's two same-origin routes.
    allowed = tuple(q + p for q in ('"', "'", "`") for p in ("/v1/",)) + ('"/auth/email"', '"/auth/keep"', '"/auth/logout"')
    calls = [m.end() for m in re.finditer(r"\bfetch\s*\(", served_js)]
    assert len(calls) >= 2
    for end in calls:
        first_argument = served_js[end:].lstrip()
        assert first_argument.startswith(allowed), first_argument[:40]


def test_script_builds_links_only_from_http_urls(served_js):
    assert 'url.protocol === "http:" || url.protocol === "https:"' in served_js
    assert 'setAttribute("rel", "noopener noreferrer")' in served_js
    assert 'setAttribute("target", "_blank")' in served_js
    assert "encodeURIComponent(" in served_js


def test_script_keeps_the_key_in_a_closure(served_js):
    assert served_js.lstrip().startswith("//")
    assert "(function () {" in served_js and served_js.rstrip().endswith("})();")
    assert '"use strict";' in served_js
    assert re.search(r"\bwindow\.\w*\s*=", served_js) is None
    assert re.search(r"\bglobalThis\b", served_js) is None


def test_page_loads_only_the_dashboard_script(page):
    parts = parse_page(page)
    # The header's sign-in state first (in <head>, not deferred), then the page's own.
    assert parts.scripts == [({"src": HEADER_JS_URL}, ""), ({"src": "/dashboard.js", "defer": None}, "")]
    assert parts.styles == []
    for tag, attrs in parts.tags:
        assert not [a for a in attrs if a.lower().startswith("on")], tag
        assert "style" not in attrs, tag


def test_key_input_is_a_password_and_remembering_is_on_by_default(page):
    parts = parse_page(page)
    inputs = [attrs for tag, attrs in parts.tags if tag == "input" and attrs.get("type") == "password"]
    assert inputs == [
        {
            "id": "api-key",
            "data-clarity-mask": "True",
            "type": "password",
            "autocomplete": "off",
            "autocapitalize": "off",
            "spellcheck": "false",
            "aria-describedby": "key-note",
        }
    ]
    assert ("label", {"for": "api-key"}) in parts.tags
    boxes = [attrs for tag, attrs in parts.tags if tag == "input" and attrs.get("type") == "checkbox"]
    # Ticked by default: a reload stays signed in until the tab closes (sessionStorage only).
    assert len(boxes) == 1 and "checked" in boxes[0]
    assert {k: v for k, v in boxes[0].items() if k != "checked"} == {
        "id": "remember",
        "type": "checkbox",
        "aria-describedby": "key-note",
    }
    assert ("label", {"for": "remember"}) in parts.tags
    assert "Keep this key in this tab until I close it" in page
    assert "You stay signed in when you reload, until you close this tab." in page
    assert "On a shared computer, untick the box" in page
    assert "gone when you reload" not in page


def test_page_has_live_regions_and_real_buttons(page):
    tags = parse_page(page).tags
    assert ("p", {"id": "status", "data-clarity-mask": "True", "class": "status", "role": "status", "aria-live": "polite"}) in tags
    assert ("p", {"id": "error", "data-clarity-mask": "True", "class": "error", "role": "alert"}) in tags
    buttons = [attrs for tag, attrs in tags if tag == "button"]
    assert {b.get("id") for b in buttons} >= {"refresh", "sign-out"}
    assert any(b.get("type") == "submit" for b in buttons)
    assert ("h2", {"id": "sites-title", "tabindex": "-1"}) in tags
    assert any(tag == "noscript" for tag, _ in tags)
    assert ('meta', {'name': 'robots', 'content': 'noindex'}) in tags


def test_page_inputs_are_the_key_the_box_and_a_labelled_folder_picker(page):
    tags = parse_page(page).tags
    inputs = [attrs for tag, attrs in tags if tag == "input"]
    assert [i.get("type") for i in inputs] == ["password", "checkbox", "file", "text"]
    assert inputs[2] == {"id": "publish-folder", "type": "file", "webkitdirectory": None, "multiple": None}
    assert ("label", {"for": "publish-folder"}) in tags
    assert ("button", {"type": "button", "id": "publish-button", "disabled": None}) in tags
    # The site name field (README "Site names"): hidden until /v1/account says the key may choose.
    assert inputs[3] == {
        "id": "publish-name", "type": "text", "placeholder": "us-developer-site", "maxlength": "30",
        "autocomplete": "off", "autocapitalize": "none", "spellcheck": "false",
        "aria-describedby": "publish-address publish-name-check",
    }
    assert ("label", {"for": "publish-name"}) in tags
    assert ("div", {"id": "publish-name-row", "class": "name-row", "hidden": None}) in tags


def test_page_presents_a_sign_in_card_a_publish_card_and_an_empty_state(page):
    tags = parse_page(page).tags
    assert ("div", {"class": "card signin-card"}) in tags
    assert ("form", {"id": "signin-form", "data-clarity-mask": "True", "novalidate": None}) in tags
    assert ("div", {"id": "publish", "class": "publish-card", "data-address": "http://localhost:8001/s/<slug>/"}) in tags
    assert ("p", {"id": "empty", "class": "empty", "hidden": None}) in tags
    assert all(attrs.get("aria-hidden") == "true" for tag, attrs in tags if tag == "svg")
    # The picker is a plain folder chooser: nothing may promise drag and drop.
    assert "drag" not in page.lower() and "drop" not in page.lower()


def test_script_mirrors_the_upload_limits(served_js):
    for snippet in (
        "const MAX_FILES = 100;",
        "const MAX_FILE_BYTES = 1024 * 1024;",
        "const MAX_BODY_BYTES = 5 * 1024 * 1024;",
        'new TextDecoder("utf-8", { fatal: true, ignoreBOM: true })',
        'entry.path === "index.html"',
    ):
        assert snippet in served_js
    # Base64 in bounded chunks: never a spread or apply over the whole file.
    assert "String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000))" in served_js
    assert "...bytes" not in served_js


def test_without_free_keys_the_key_form_is_open_and_there_is_no_guest_button(page):
    tags = parse_page(page).tags
    assert ("details", {"id": "key-signin", "class": "key-signin", "data-audience": "developers", "open": None}) in tags
    assert 'id="guest"' not in page


def test_with_free_keys_the_card_leads_with_try_as_a_guest(trial_api):
    page = trial_api.get("/dashboard").text
    tags = parse_page(page).tags
    # The bot check and the key come from the sites home page, never this origin.
    assert ("a", {"class": "button guest-button", "id": "guest", "href": "http://localhost:8001/guest"}) in tags
    assert "Guest sites stay online for 1 hour, up to 3 sites. Add your email to keep them, still free." in page
    assert "free key" not in page
    assert ("details", {"id": "key-signin", "class": "key-signin", "data-audience": "developers"}) in tags
    # API-key sign-in is the developers' way in on the people's page: labelled and marked so.
    assert "<summary>For developers: API key</summary>" in page
    assert '<details id="key-signin" class="key-signin" data-audience="developers">' in page
    assert page.index('id="guest"') < page.index('id="key-signin"') < page.index('id="signin-form"')
    assert "challenges.cloudflare.com" not in page

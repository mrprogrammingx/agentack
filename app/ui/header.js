// The AgenTack header follows the visitor's sign-in (pages.header_html, ui.css "Sign-in
// state"). Every page ships the signed-out header: that is what caches hold and what people
// without JavaScript get. This script, loaded in <head> before the body is parsed, so the
// right header is the first one painted, marks <html data-ag-signed="account|guest"> when it
// finds a sign-in in this browser, and CSS hides the buttons that do not fit:
//
// - an email session: its cookie is HttpOnly, so this reads the marker cookie that
//   app/api/email_login.py sets and clears with it (SIGNED_IN_COOKIE; "1", nothing secret);
// - a key in this tab's sessionStorage (dashboard.js keeps it there): a guest key and a full
//   one look alike, so GET /v1/account says which, once; the answer is kept for this tab
//   (tagged with the key's last characters, and with a guest key's end time) so other pages
//   do not ask again.
//
// No inline script anywhere (CSP script-src 'self'); nothing here reaches another origin.
(function () {
  "use strict";
  var KEY_NAME = "agentack.dashboard.key";
  var CACHE_NAME = "agentack.header.kind";
  var root = document.documentElement;

  function set(state) {
    if (state) {
      root.setAttribute("data-ag-signed", state);
    } else {
      root.removeAttribute("data-ag-signed");
    }
  }

  function read(name) {
    try {
      return window.sessionStorage.getItem(name);
    } catch (err) {
      return null;
    }
  }

  function remember(tag, kind, ends) {
    try {
      window.sessionStorage.setItem(CACHE_NAME, JSON.stringify({ tag: tag, kind: kind, ends: ends }));
    } catch (err) {
      // No storage: the next page asks again.
    }
  }

  function fromKind(kind, ends) {
    if (kind === "none" || (ends && ends <= Date.now())) {
      return "";
    }
    return kind === "trial" ? "guest" : "account";
  }

  function check() {
    var session = false;
    try {
      session = /(?:^|;\s*)__Host-agentack_signed_in=1(?:;|$)/.test(document.cookie);
    } catch (err) {
      session = false;
    }
    if (session) {
      set("account");
      return;
    }
    var key = read(KEY_NAME);
    if (!key) {
      set("");
      return;
    }
    var tag = key.slice(-8);
    var cached = null;
    try {
      cached = JSON.parse(read(CACHE_NAME) || "null");
    } catch (err) {
      cached = null;
    }
    if (cached && cached.tag === tag && typeof cached.kind === "string") {
      set(fromKind(cached.kind, cached.ends));
      return;
    }
    // Until the answer comes: signed in (Dashboard). A guest key then adds Keep my sites.
    set("account");
    if (typeof window.fetch !== "function") {
      return;
    }
    window
      .fetch("/v1/account", { headers: { Authorization: "Bearer " + key }, cache: "no-store" })
      .then(function (r) {
        if (r.status === 401 || r.status === 403) {
          return { kind: "none" };
        }
        return r.ok ? r.json() : null;
      })
      .then(function (body) {
        if (!body || typeof body.kind !== "string" || read(KEY_NAME) !== key) {
          return;
        }
        var ends = typeof body.expires_in === "number" ? Date.now() + body.expires_in * 1000 : 0;
        remember(tag, body.kind, ends);
        set(fromKind(body.kind, ends));
      })
      .catch(function () {
        // Offline or blocked: stay on Dashboard, which works either way.
      });
  }

  check();
  // Back/forward cache: a page restored after signing out elsewhere in this tab.
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) {
      check();
    }
  });
})();

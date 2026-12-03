// AgenTack sites server: /guest.js, the only script of /guest (the light hop behind the
// people's "Try as a guest"). It runs the invisible Cloudflare Turnstile check, asks the
// API for a free key and goes straight back to the people's dashboard with the key in the
// URL fragment, which browsers never send to a server. The key is never stored here and
// never shown. Text from the server is shown with textContent only.
(function () {
  "use strict";

  const TURNSTILE_SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
  const KEY_FORMAT = /^ap_trial_[A-Za-z0-9_-]{43}$/;
  const CHALLENGE_TIMEOUT_MS = 120 * 1000;
  // The logo's entrance takes about 1.2 s: when the key comes back faster, wait for it to
  // finish before leaving, so the page never just blinks. Errors show at once.
  const MIN_SHOWN_MS = 1600;
  const shownAt = Date.now();

  const card = document.getElementById("guest");
  if (!card || !card.dataset.sitekey || !card.dataset.api) {
    return;
  }
  const api = card.dataset.api;
  const sitekey = card.dataset.sitekey;
  const els = {
    widget: document.getElementById("guest-widget"),
    status: document.getElementById("guest-status"),
    error: document.getElementById("guest-error"),
    retry: document.getElementById("guest-retry"),
  };

  let loading = null;
  let widget = null;
  let busy = false;

  function setState(waiting, status, error) {
    card.classList.toggle("is-waiting", waiting);
    els.status.textContent = status;
    els.error.textContent = error;
    els.error.hidden = !error;
    els.retry.hidden = waiting;
  }

  // Turnstile, loaded only now: no other page of this origin loads a third-party script.

  function loadTurnstile() {
    if (window.turnstile) {
      return Promise.resolve(window.turnstile);
    }
    if (loading === null) {
      loading = new Promise(function (resolve, reject) {
        const script = document.createElement("script");
        script.src = TURNSTILE_SRC;
        script.async = true;
        script.addEventListener("load", function () {
          if (window.turnstile) {
            resolve(window.turnstile);
          } else {
            reject(new Error("Turnstile did not start"));
          }
        });
        script.addEventListener("error", function () {
          loading = null;
          script.remove();
          reject(new Error("Turnstile did not load"));
        });
        document.head.appendChild(script);
      });
    }
    return loading;
  }

  function removeWidget(turnstile) {
    if (widget !== null) {
      try {
        turnstile.remove(widget);
      } catch (err) {
        // already gone
      }
      widget = null;
    }
  }

  // One fresh widget per attempt: a token can be spent only once.
  function challenge(turnstile) {
    removeWidget(turnstile);
    return new Promise(function (resolve, reject) {
      const giveUp = setTimeout(function () {
        reject(new Error("timeout"));
      }, CHALLENGE_TIMEOUT_MS);
      function settle(fn, value) {
        clearTimeout(giveUp);
        fn(value);
      }
      widget = turnstile.render(els.widget, {
        sitekey: sitekey,
        action: "trial-key",
        retry: "never",
        "response-field": false,
        callback: function (token) {
          settle(resolve, token);
        },
        "error-callback": function () {
          settle(reject, new Error("challenge failed"));
          return true;
        },
        "expired-callback": function () {
          settle(reject, new Error("challenge expired"));
        },
        "timeout-callback": function () {
          settle(reject, new Error("challenge timed out"));
        },
        "unsupported-callback": function () {
          settle(reject, new Error("browser not supported"));
        },
      });
    });
  }

  // The key

  function friendlyError(status, body) {
    const error = body && body.error;
    if (error && typeof error.message === "string" && error.message && status >= 400 && status < 600) {
      return error.message;
    }
    return "Something went wrong on our side (HTTP " + status + "). Please try again in a minute.";
  }

  async function requestKey(token) {
    let response;
    try {
      response = await fetch(api + "/v1/trial-keys", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ turnstile_token: token }),
        credentials: "omit",
        cache: "no-store",
        redirect: "error",
        referrerPolicy: "no-referrer",
      });
    } catch (err) {
      return { error: "Could not reach AgenTack. Check your connection and try again." };
    }
    let body = null;
    try {
      body = await response.json();
    } catch (err) {
      body = null;
    }
    if (response.status !== 201 || !body || typeof body.key !== "string" || !KEY_FORMAT.test(body.key)) {
      return { error: friendlyError(response.status, body) };
    }
    return { key: body.key };
  }

  async function start() {
    if (busy) {
      return;
    }
    busy = true;
    setState(true, "Setting up your guest account…", "");
    let turnstile = null;
    try {
      turnstile = await loadTurnstile();
      const token = await challenge(turnstile);
      setState(true, "Almost there…", "");
      const outcome = await requestKey(token);
      if (outcome.error) {
        setState(false, "", outcome.error);
      } else {
        // replace, not assign: Back then skips this page instead of making another key.
        setState(true, "Opening your dashboard…", "");
        const wait = MIN_SHOWN_MS - (Date.now() - shownAt);
        if (wait > 0) {
          await new Promise(function (resolve) {
            setTimeout(resolve, wait);
          });
        }
        // From /build's card (/guest?next=build): back through the dashboard, which keeps
        // the key for the tab and then returns to /build. Only that fixed value is understood.
        let next = "";
        try {
          next = new URLSearchParams(location.search).get("next") === "build" ? "?next=build" : "";
        } catch (err) {
          next = "";
        }
        location.replace(api + "/dashboard" + next + "#key=" + encodeURIComponent(outcome.key));
      }
    } catch (err) {
      setState(false, "", "The bot check could not finish. Try again; an ad blocker can also stop it.");
    } finally {
      if (turnstile) {
        removeWidget(turnstile);
      }
      busy = false;
    }
  }

  els.retry.addEventListener("click", start);
  start();
})();

// AgenTack sites home page: the "Try it free" and "Keep your site" cards. Served from the sites origin as
// /home.js, the page's only script. Cloudflare Turnstile is loaded only when the visitor
// asks for a key, so nobody else loads a third-party script. The key is shown once, in
// this page only: it is never stored, and it reaches the dashboard in the URL fragment,
// which browsers never send to a server. Text from the server is shown with textContent.
(function () {
  "use strict";

  const TURNSTILE_SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
  const KEY_FORMAT = /^ap_(trial_)?[A-Za-z0-9_-]{43}$/;
  const CHALLENGE_TIMEOUT_MS = 120 * 1000;

  const card = document.getElementById("try");
  if (!card || !card.dataset.sitekey || !card.dataset.api) {
    return;
  }
  const api = card.dataset.api;
  const sitekey = card.dataset.sitekey;
  const els = {
    widget: document.getElementById("trial-widget"),
    start: document.getElementById("trial-start"),
    button: document.getElementById("trial-button"),
    status: document.getElementById("trial-status"),
    error: document.getElementById("trial-error"),
    result: document.getElementById("trial-result"),
    key: document.getElementById("trial-key"),
    copyKey: document.getElementById("trial-copy-key"),
    countdown: document.getElementById("trial-countdown"),
    curl: document.getElementById("trial-curl"),
    copyCurl: document.getElementById("trial-copy-curl"),
    dashboard: document.getElementById("trial-dashboard"),
  };
  // Keep your site: the card's button opens the agent dashboard, with the key just made when
  // there is one; "Keep my sites" there emails a link to confirm the address.
  const keepOpen = document.getElementById("keep-open");

  let loading = null;
  // Set when the dashboard's "Try as a guest" sent the visitor here (#guest): once the key is
  // made, go straight back to the dashboard with it instead of showing it here.
  let handBack = false;
  const widgets = new Map(); // container → Turnstile widget id
  let timer = null;
  let busy = false;
  let countdownTick = null;

  // Analytics (only when /static/analytics.js is on the page): fixed event names and
  // fixed reasons only. Fire-and-forget; it never delays or blocks anything.
  function track(name, reason) {
    try {
      const send = window.apTrack;
      if (typeof send === "function") {
        send(name, reason ? { reason: reason } : {});
      }
    } catch (err) {
      // ignore
    }
  }

  function errorReason(status, body, invalid) {
    const code = body && body.error && body.error.code;
    if (status === 429) {
      return "rate_limited";
    }
    if (code === "bot_check_failed") {
      return "bot_check_failed";
    }
    if (invalid && (status === 400 || status === 401 || status === 409 || status === 422)) {
      return "invalid";
    }
    return "other";
  }

  function say(text) {
    els.status.textContent = text;
  }

  function fail(text) {
    say("");
    els.error.textContent = text;
  }

  // Turnstile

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

  function removeWidget(turnstile, container) {
    const id = widgets.get(container || els.widget);
    if (id !== undefined) {
      try {
        turnstile.remove(id);
      } catch (err) {
        // already gone
      }
      widgets.delete(container || els.widget);
    }
  }

  // One fresh widget per attempt: a token can be spent only once.
  function challenge(turnstile, container, action) {
    container = container || els.widget;
    removeWidget(turnstile, container);
    return new Promise(function (resolve, reject) {
      const giveUp = setTimeout(function () {
        reject(new Error("timeout"));
      }, CHALLENGE_TIMEOUT_MS);
      function settle(fn, value) {
        clearTimeout(giveUp);
        fn(value);
      }
      widgets.set(container, turnstile.render(container, {
        sitekey: sitekey,
        action: action || "trial-key",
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
      }));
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
      return { error: "Could not reach the API. Check your connection and try again.", reason: "other" };
    }
    let body = null;
    try {
      body = await response.json();
    } catch (err) {
      body = null;
    }
    if (
      response.status !== 201 ||
      !body ||
      typeof body.key !== "string" ||
      !KEY_FORMAT.test(body.key) ||
      typeof body.ttl_seconds !== "number"
    ) {
      return { error: friendlyError(response.status, body), reason: errorReason(response.status, body, false) };
    }
    return { key: body };
  }

  async function getKey() {
    if (busy) {
      return;
    }
    busy = true;
    track("trial_key_click");
    els.button.disabled = true;
    els.error.textContent = "";
    say("Checking that you are not a bot…");
    let turnstile = null;
    try {
      turnstile = await loadTurnstile();
      const token = await challenge(turnstile);
      say("Making your key…");
      const outcome = await requestKey(token);
      if (outcome.error) {
        handBack = false;
        track("trial_key_error", outcome.reason);
        fail(outcome.error);
      } else {
        track("trial_key_created");
        show(outcome.key);
      }
    } catch (err) {
      handBack = false;
      track("trial_key_error", "bot_check_failed");
      fail("The bot check could not finish. Reload the page and try again; an ad blocker can also stop it.");
    } finally {
      if (turnstile) {
        removeWidget(turnstile);
      }
      busy = false;
      els.button.disabled = false;
    }
  }

  function show(issued) {
    els.key.value = issued.key;
    els.curl.textContent = typeof issued.example_curl === "string" ? issued.example_curl : "";
    // This page is for agents and developers: its key opens the agent dashboard. A guest sent
    // here by the human dashboard's "Try as a guest" goes back to that one.
    const target = handBack ? "/dashboard#key=" : "/agents/dashboard#key=";
    els.dashboard.href = api + target + encodeURIComponent(issued.key);
    if (handBack) {
      // replace, not assign: Back then skips this page instead of making another key.
      say("Opening your dashboard…");
      location.replace(els.dashboard.href);
      return;
    }
    if (keepOpen) {
      keepOpen.href = api + "/agents/dashboard#key=" + encodeURIComponent(issued.key);
    }
    els.result.hidden = false;
    els.start.hidden = true;
    say("Your key is ready.");
    startCountdown(issued.ttl_seconds);
    els.key.focus();
    els.key.select();
  }

  // Counts down from the TTL in the reply, so a wrong clock on this device can't skew it.
  function startCountdown(seconds) {
    clearInterval(timer);
    const deadline = Date.now() + seconds * 1000;
    function tick() {
      const left = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      if (left === 0) {
        expire();
        return;
      }
      const minutes = Math.floor(left / 60);
      const rest = left % 60;
      els.countdown.textContent = "Expires in " + minutes + ":" + (rest < 10 ? "0" : "") + rest;
    }
    tick();
    timer = setInterval(tick, 1000);
    countdownTick = tick;
  }

  function expire() {
    clearInterval(timer);
    timer = null;
    countdownTick = null;
    els.result.hidden = true;
    els.key.value = "";
    els.curl.textContent = "";
    els.dashboard.href = "#";
    els.start.hidden = false;
    els.button.textContent = "Get a new free key";
    say("");
    els.error.textContent = "Your free key has expired. You can get a new one.";
  }

  // Copying

  async function copy(text, done, status) {
    const show = status ? function (t) { status.textContent = t; } : say;
    try {
      await navigator.clipboard.writeText(text);
      show(done);
    } catch (err) {
      show("Could not copy. Select the text and copy it yourself.");
    }
  }

  // Background tabs run timers rarely; catch up as soon as the tab is shown again.
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && countdownTick !== null) {
      countdownTick();
    }
  });
  // "#guest" from the dashboard's "Try as a guest": wipe the fragment, then make the key
  // right away (the bot check is invisible for most visitors) and go back to the dashboard.
  // If anything fails, the card shows the error and its normal button, as on a manual try.
  function takeGuestFragment() {
    if (String(location.hash || "") !== "#guest") {
      return;
    }
    try {
      history.replaceState(null, "", location.pathname + location.search);
    } catch (err) {
      location.hash = "";
    }
    card.scrollIntoView();
    handBack = true;
    getKey();
  }

  els.button.addEventListener("click", getKey);
  els.copyKey.addEventListener("click", function () {
    copy(els.key.value, "Key copied.");
  });
  els.copyCurl.addEventListener("click", function () {
    copy(els.curl.textContent, "Command copied.");
  });
  takeGuestFragment();
})();

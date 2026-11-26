// AgentPages sites home page: the "Try it free" card. Served from the sites origin as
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

  let loading = null;
  let widgetId = null;
  let timer = null;
  let busy = false;
  let countdownTick = null;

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

  function removeWidget(turnstile) {
    if (widgetId !== null) {
      try {
        turnstile.remove(widgetId);
      } catch (err) {
        // already gone
      }
      widgetId = null;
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
      widgetId = turnstile.render(els.widget, {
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
      return { error: "Could not reach the API. Check your connection and try again." };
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
      return { error: friendlyError(response.status, body) };
    }
    return { key: body };
  }

  async function getKey() {
    if (busy) {
      return;
    }
    busy = true;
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
        fail(outcome.error);
      } else {
        show(outcome.key);
      }
    } catch (err) {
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
    els.dashboard.href = api + "/dashboard#key=" + encodeURIComponent(issued.key);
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

  async function copy(text, done) {
    try {
      await navigator.clipboard.writeText(text);
      say(done);
    } catch (err) {
      say("Could not copy. Select the text and copy it yourself.");
    }
  }

  // Background tabs run timers rarely; catch up as soon as the tab is shown again.
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && countdownTick !== null) {
      countdownTick();
    }
  });
  els.button.addEventListener("click", getKey);
  els.copyKey.addEventListener("click", function () {
    copy(els.key.value, "Key copied.");
  });
  els.copyCurl.addEventListener("click", function () {
    copy(els.curl.textContent, "Command copied.");
  });
})();

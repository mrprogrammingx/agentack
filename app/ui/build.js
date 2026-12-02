// Build with AI (/build). Served from this origin as /build.js; the page has no inline
// script. It talks to agentack-agents, the separate build service at data-build-url, whose
// API is described in docs/DESIGN.md "Build with AI". What it does:
//
// 1. Finds out who is signed in: the email session cookie, or the API key the dashboard
//    keeps for this tab (sessionStorage). Signed out, the page shows the sign-in card.
// 2. Asks AgenTack for a build token (POST /v1/build-tokens) and gets a new one whenever
//    the one it has would expire within REFRESH_MARGIN_MS, so a build never starts on a
//    token about to run out. Tokens live only in this script's memory. A 401 from the
//    build service gets one fresh token and one retry.
// 3. Sends POST /v1/build {"message", "chat_id"} with fetch() and the token as a Bearer
//    header (no EventSource: it can't send one), and reads the Server-Sent Events stream:
//    chat, then planning / building / checking / reviewing / fixing, then exactly one of
//    published, renamed, refused or failed. ": ping" comments are skipped.
// 4. Keeps the chat id in the address (?chat=...), so people can leave and come back: on
//    load it GETs /v1/chats/{id}, and while its build is running checks again every
//    POLL_MS. "Your builds" lists the account's chats (GET /v1/chats).
//
// Everything the builder sends is shown with textContent; a site link is used only if it
// is an http(s) URL, and opens in a new tab with rel="noopener noreferrer".
(function () {
  "use strict";

  const root = document.getElementById("build");
  if (!root) {
    return;
  }
  const BUILD_URL = (root.getAttribute("data-build-url") || "").replace(/\/+$/, "");
  const MAX_CHARS = parseInt(root.getAttribute("data-max-chars") || "", 10) || 4000;
  const STORED_KEY_NAME = "agentack.dashboard.key";
  const KEY_FORMAT = /^ap_(trial_|kept_)?[A-Za-z0-9_-]{43}$/;
  const TOKEN_FORMAT = /^ap_bt_[A-Za-z0-9_-]{43}$/;
  // The service makes ids with token_urlsafe(24) and accepts up to 100 characters.
  const CHAT_ID_FORMAT = /^[A-Za-z0-9_-]{1,100}$/;
  const REFRESH_MARGIN_MS = 15 * 60 * 1000;
  const POLL_MS = 10 * 1000;
  const CHATS_PER_PAGE = 10;
  const STEPS = ["planning", "building", "checking", "reviewing", "fixing"];
  const STEP_WORDS = {
    starting: "Starting",
    planning: "Planning",
    building: "Building",
    checking: "Checking",
    reviewing: "Reviewing",
    fixing: "Fixing",
  };
  const UNREACHABLE = "Could not reach the builder. Check your connection and try again.";
  const GENERIC = "Something went wrong with the build. Please try again.";
  const CUT_OFF =
    "The connection to the builder ended before the build finished. It may still be working: " +
    "this page checks again in a moment.";

  const els = {
    signin: document.getElementById("build-signin"),
    chat: document.getElementById("build-chat"),
    limits: document.getElementById("build-limits"),
    log: document.getElementById("build-log"),
    steps: document.getElementById("build-steps"),
    status: document.getElementById("build-status"),
    error: document.getElementById("build-error"),
    form: document.getElementById("build-form"),
    message: document.getElementById("build-message"),
    send: document.getElementById("build-send"),
    fresh: document.getElementById("build-new"),
    history: document.getElementById("build-history"),
    chats: document.getElementById("build-chats"),
    more: document.getElementById("build-more"),
  };

  let apiKey = null; // the dashboard's key for this tab; null with the email session
  let token = null; // { value, expiresAt } from POST /v1/build-tokens
  let chatId = null;
  let busy = false;
  let pollTimer = null;
  let signedOut = false;
  let nextCursor = null;

  // Messages

  function say(text) {
    els.status.textContent = text;
  }

  function showError(text) {
    els.error.textContent = text;
  }
  const fail = showError;

  function clearMessages() {
    els.status.textContent = "";
    els.error.textContent = "";
  }

  function addToLog(who, text, problem) {
    const item = document.createElement("li");
    item.className = "from-" + who + (problem ? " is-problem" : "");
    item.textContent = text;
    els.log.append(item);
    return item;
  }

  function safeUrl(value) {
    if (typeof value !== "string") {
      return null;
    }
    try {
      const url = new URL(value);
      return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
    } catch (err) {
      return null;
    }
  }

  function siteLink(url) {
    const link = document.createElement("a");
    link.href = url;
    link.textContent = url;
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
    return link;
  }

  function addSiteLink(url, text) {
    const item = addToLog("builder", text);
    item.append(siteLink(url));
  }

  function minutesWords(seconds) {
    const minutes = Math.max(1, Math.ceil(seconds / 60));
    if (minutes >= 120) {
      return "about " + Math.round(minutes / 60) + " hours";
    }
    return minutes === 1 ? "a minute" : "about " + minutes + " minutes";
  }

  function retryAfter(response) {
    const raw = response && response.headers && response.headers.get ? response.headers.get("Retry-After") : null;
    return raw && /^[0-9]{1,6}$/.test(raw) ? parseInt(raw, 10) : null;
  }

  // The friendly words for an error or failure code from the build service, including the
  // AgenTack codes it passes on in failed {"code"}.
  function explain(code, message, seconds) {
    const wait = seconds ? " Please try again in " + minutesWords(seconds) + "." : " Please try again later.";
    switch (code) {
      case "rate_limited":
        return "You have started a lot of builds recently." + wait;
      case "busy":
        return "The builder is busy with other sites right now." + (seconds ? wait : " Please try again in a few minutes.");
      case "guest_builds_off":
        return "Building with AI isn't open to guests yet. Sign in with your email to use it.";
      case "build_running":
        return "A build is already running in this chat. This page shows the result when it's done.";
      case "agentack_unavailable":
        return "The builder couldn't reach AgenTack just now. Please try again in a minute.";
      case "quota_exhausted":
        return "The builder has used up its AI allowance for now. Please try again later.";
      case "shutdown":
        return "The builder restarted before your build finished. Please send your message again.";
      case "validation_error":
        return "The builder couldn't read that request. Please try again with a shorter message.";
      case "site_limit":
      case "site_limit_reached":
        return "Your account has as many sites as it may have. Delete one in the dashboard, or ask for changes to a site you built here.";
      case "update_limit":
        return "Your account has used all of its site updates.";
      case "trial_limit":
        return "The site came out bigger than your account's upload rules allow. Try asking for a simpler site.";
      case "name_unavailable":
      case "name_not_allowed":
      case "name_invalid":
        return "That site name can't be used. Try another name.";
      case "key_expired":
        return "Your guest time has ended. Sign in with your email to build.";
      case "unauthorized":
        return "Your sign-in has ended. Reload the page to sign in again.";
      default:
        return typeof message === "string" && message && message.length <= 300 ? message : GENERIC;
    }
  }

  // AgenTack (same origin)

  function agentackOptions(method) {
    const headers = { Accept: "application/json" };
    if (apiKey !== null) {
      headers.Authorization = "Bearer " + apiKey;
    }
    return {
      method: method,
      headers: headers,
      cache: "no-store",
      credentials: apiKey !== null ? "omit" : "same-origin",
      redirect: "error",
      referrerPolicy: "no-referrer",
    };
  }

  // Resolves to { status, body, response }; status 0 means no answer at all.
  async function settle(pending) {
    let response;
    try {
      response = await pending;
    } catch (err) {
      return { status: 0, body: null, response: null };
    }
    let body = null;
    if (response.status !== 204) {
      try {
        body = await response.json();
      } catch (err) {
        body = null;
      }
    }
    return { status: response.status, body: body, response: response };
  }

  function errorOf(result) {
    const error = result.body && result.body.error;
    return error && typeof error === "object" ? error : {};
  }

  function storedKey() {
    try {
      const value = window.sessionStorage.getItem(STORED_KEY_NAME);
      return value && KEY_FORMAT.test(value) ? value : null;
    } catch (err) {
      return null;
    }
  }

  function showSignedOut() {
    signedOut = true;
    stopPolling();
    token = null;
    els.chat.hidden = true;
    els.history.hidden = true;
    els.signin.hidden = false;
    clearMessages();
  }

  function showChat() {
    els.signin.hidden = true;
    els.chat.hidden = false;
  }

  function plural(n, word) {
    return n + " " + word + (n === 1 ? "" : "s");
  }

  // The account's limits, from GET /v1/account, in plain words.
  function showLimits(account) {
    const parts = [];
    const sites = account && account.sites;
    if (sites && typeof sites.used === "number" && typeof sites.limit === "number") {
      parts.push("You have " + sites.used + " of " + plural(sites.limit, "site") + ".");
      if (sites.used >= sites.limit) {
        parts.push("A new build needs a free place: delete a site in the dashboard first, or ask for changes to a site you built here.");
      }
    }
    const updates = account && account.updates;
    if (updates && typeof updates.used === "number" && typeof updates.limit === "number") {
      parts.push("Updates used: " + updates.used + " of " + updates.limit + ". Each change you ask for counts as one.");
    }
    if (account && account.kind === "trial") {
      // The guest allowance is the build service's setting (AGENT_GUEST_BUILDS and its
      // limits), not AgenTack's, so this says nothing either way: when guests are off, the
      // service answers guest_builds_off and the error below explains it.
      parts.push("As a guest you can try the AI builder; sign in with your email to build more.");
    }
    parts.push("Each build publishes a site to your account, so it counts toward these limits.");
    els.limits.textContent = parts.join(" ");
    els.limits.hidden = false;
  }

  async function loadAccount() {
    const result = await settle(fetch("/v1/account", agentackOptions("GET")));
    if (result.status === 401) {
      if (apiKey !== null) {
        // The tab's key no longer works: try the email session instead.
        apiKey = null;
        return loadAccount();
      }
      showSignedOut();
      return false;
    }
    showChat();
    if (result.status === 200 && result.body) {
      showLimits(result.body);
    }
    return result.status !== 0;
  }

  // A token with at least REFRESH_MARGIN_MS left, or null (with the reason shown, unless
  // quiet: the background "Your builds" list says nothing about it).
  async function buildToken(quiet) {
    const fail = quiet ? function () {} : showError;
    if (token !== null && token.expiresAt - Date.now() > REFRESH_MARGIN_MS) {
      return token.value;
    }
    token = null;
    const result = await settle(fetch("/v1/build-tokens", agentackOptions("POST")));
    if (result.status === 201 && result.body && TOKEN_FORMAT.test(result.body.token || "")) {
      const expiresAt = Date.parse(result.body.expires_at);
      const lifetime = typeof result.body.expires_in === "number" ? result.body.expires_in * 1000 : NaN;
      // The server's lifetime wins over this device's clock.
      const end = !isNaN(lifetime) ? Date.now() + lifetime : expiresAt;
      token = { value: result.body.token, expiresAt: isNaN(end) ? Date.now() : end };
      return token.value;
    }
    if (result.status === 401) {
      if (errorOf(result).code === "key_expired") {
        fail(explain("key_expired"));
        return null;
      }
      showSignedOut();
      return null;
    }
    if (result.status === 0) {
      fail("Could not reach AgenTack. Check your connection and try again.");
      return null;
    }
    const error = errorOf(result);
    if (result.status === 429) {
      fail("You have asked for a lot of builds this hour. Please try again in " + minutesWords(retryAfter(result.response) || 60) + ".");
      return null;
    }
    fail(explain(error.code, error.message));
    return null;
  }

  // The build service

  function buildOptions(method, bearer, body) {
    const headers = {
      Accept: body === undefined ? "application/json" : "text/event-stream",
      Authorization: "Bearer " + bearer,
    };
    const options = {
      method: method,
      headers: headers,
      mode: "cors",
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
      referrerPolicy: "no-referrer",
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    return options;
  }

  // fetch() to the build service with a token; on a 401 (the token ended or was revoked),
  // one fresh token and one retry. Resolves to the response, null when no token could be
  // had (the reason is shown), or "network".
  async function callBuild(method, url, body, quiet) {
    for (let attempt = 0; attempt < 2; attempt++) {
      const bearer = await buildToken(quiet);
      if (bearer === null) {
        return null;
      }
      let response;
      try {
        response = await fetch(url, buildOptions(method, bearer, body));
      } catch (err) {
        return "network";
      }
      if (response.status !== 401 || attempt === 1) {
        return response;
      }
      token = null;
    }
    return null;
  }

  async function jsonOf(response) {
    try {
      return await response.json();
    } catch (err) {
      return null;
    }
  }

  function chatUrl(id) {
    return BUILD_URL + "/v1/chats/" + encodeURIComponent(id);
  }

  function rememberChat(id) {
    chatId = id;
    els.fresh.hidden = false;
    try {
      window.history.replaceState(null, "", window.location.pathname + "?chat=" + encodeURIComponent(id));
    } catch (err) {
      // The chat still works; only coming back to it later needs the address.
    }
  }

  function chatFromAddress() {
    try {
      const id = new URLSearchParams(window.location.search).get("chat");
      return id && CHAT_ID_FORMAT.test(id) ? id : null;
    } catch (err) {
      return null;
    }
  }

  // The steps: one pill each, in order; the current one marked, the ones before it done.
  function stepLabel(step, data) {
    if (step === "fixing" && data && typeof data.round === "number" && data.round > 0) {
      return "Fixing (round " + data.round + ")";
    }
    return STEP_WORDS[step];
  }

  function showStep(step, data) {
    if (STEPS.indexOf(step) === -1 && step !== "starting") {
      return;
    }
    els.steps.hidden = false;
    const label = stepLabel(step, data);
    for (const item of els.steps.children) {
      if (item.className.indexOf("is-current") !== -1) {
        item.className = "is-done";
      }
    }
    const last = els.steps.children[els.steps.children.length - 1];
    if (last && last.getAttribute("data-step") === step && step !== "fixing") {
      last.className = "is-current";
      return;
    }
    const item = document.createElement("li");
    item.setAttribute("data-step", step);
    item.className = "is-current";
    item.textContent = label;
    els.steps.append(item);
    const issues = step === "fixing" && data && typeof data.n_issues === "number" && data.n_issues > 0
      ? ": " + plural(data.n_issues, "issue") + " to fix"
      : "";
    say(label + issues + "…");
  }

  function finishSteps() {
    for (const item of els.steps.children) {
      item.className = "is-done";
    }
  }

  function resetSteps() {
    els.steps.replaceChildren();
    els.steps.hidden = true;
  }

  // One parsed Server-Sent Event. Returns "done" once the build has its outcome.
  function handleEvent(name, data) {
    if (name === "chat") {
      if (typeof data.chat_id === "string" && CHAT_ID_FORMAT.test(data.chat_id)) {
        rememberChat(data.chat_id);
      }
      return null;
    }
    if (STEPS.indexOf(name) !== -1) {
      showStep(name, data);
      return null;
    }
    if (name === "published" || name === "renamed") {
      finishSteps();
      say("");
      const url = safeUrl(data.url);
      if (url) {
        const words = name === "renamed"
          ? "Renamed. Your site is now at "
          : typeof data.version === "number" && data.version > 1
            ? "Updated (version " + data.version + "): "
            : "Your site is live: ";
        addSiteLink(url, words);
      } else {
        addToLog("builder", name === "renamed" ? "The site was renamed." : "The site was published.");
      }
      loadChats(true);
      return "done";
    }
    if (name === "refused") {
      say("");
      resetSteps();
      const text = typeof data.reason === "string" && data.reason ? data.reason : "The builder can't make that site.";
      addToLog("builder", text, true);
      return "done";
    }
    if (name === "failed") {
      say("");
      resetSteps();
      fail(explain(data.code));
      return "done";
    }
    return null;
  }

  // Reads a text/event-stream body: "event:" and "data:" lines, events split by a blank
  // line; comment lines (": ping") are skipped.
  async function readEvents(response) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let outcome = null;
    for (;;) {
      let chunk;
      try {
        chunk = await reader.read();
      } catch (err) {
        return outcome;
      }
      if (chunk.done) {
        break;
      }
      buffer += decoder.decode(chunk.value, { stream: true }).replace(/\r\n?/g, "\n");
      let end = buffer.indexOf("\n\n");
      while (end !== -1) {
        const block = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        let name = "message";
        const data = [];
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) {
            name = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            data.push(line.slice(5).replace(/^ /, ""));
          }
        }
        if (data.length) {
          let parsed = null;
          try {
            parsed = JSON.parse(data.join("\n"));
          } catch (err) {
            parsed = null;
          }
          if (parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)) {
            outcome = handleEvent(name, parsed) || outcome;
          }
        }
        end = buffer.indexOf("\n\n");
      }
    }
    return outcome;
  }

  function setBusy(on) {
    busy = on;
    els.send.disabled = on;
    els.message.disabled = on;
  }

  async function send(event) {
    if (event) {
      event.preventDefault();
    }
    if (busy || signedOut) {
      return;
    }
    clearMessages();
    const text = els.message.value.trim();
    if (!text) {
      fail("Describe the site you want first.");
      return;
    }
    if (text.length > MAX_CHARS) {
      fail("Please keep it under " + MAX_CHARS + " characters.");
      return;
    }
    setBusy(true);
    stopPolling();
    try {
      // A token first, so nothing is shown as sent when there is none.
      if ((await buildToken()) === null) {
        return;
      }
      addToLog("you", text);
      els.message.value = "";
      resetSteps();
      say("Starting the build. It takes about 3 to 6 minutes; you can leave and come back.");
      const response = await callBuild("POST", BUILD_URL + "/v1/build", { message: text, chat_id: chatId });
      if (response === null) {
        say("");
        return;
      }
      if (response === "network") {
        say("");
        fail(UNREACHABLE);
        return;
      }
      const type = (response.headers && response.headers.get && response.headers.get("Content-Type")) || "";
      if (response.status !== 200 || type.split(";")[0].trim() !== "text/event-stream" || !response.body) {
        const body = await jsonOf(response);
        const error = (body && body.error) || {};
        say("");
        fail(explain(error.code, error.message, retryAfter(response)));
        if (error.code === "build_running") {
          startPolling();
        }
        return;
      }
      const outcome = await readEvents(response);
      if (outcome === null) {
        say("");
        fail(CUT_OFF);
        startPolling();
      }
    } finally {
      setBusy(false);
    }
  }

  // Coming back to a chat (?chat=...): its messages, its site and whether a build runs.

  function serviceText(text) {
    // "Failed: <code>" is the service's short summary; people get the words for the code.
    const failed = /^Failed: ([a-z_]{1,64})$/.exec(text);
    return failed ? explain(failed[1]) : text;
  }

  function showChatState(chat) {
    els.log.replaceChildren();
    resetSteps();
    const messages = Array.isArray(chat.messages) ? chat.messages : [];
    for (const message of messages) {
      if (!message || typeof message.text !== "string" || !message.text) {
        continue;
      }
      if (message.role === "user") {
        addToLog("you", message.text);
      } else {
        addToLog("builder", serviceText(message.text), message.text.startsWith("Refused: ") || message.text.startsWith("Failed: "));
      }
    }
    const build = chat.build && typeof chat.build === "object" ? chat.build : {};
    if (build.running === true) {
      const stage = typeof build.stage === "string" && (STEPS.indexOf(build.stage) !== -1 || build.stage === "starting")
        ? build.stage
        : "starting";
      showStep(stage, {});
      return true;
    }
    say("");
    const site = chat.site && typeof chat.site === "object" ? chat.site : null;
    const url = site ? safeUrl(site.url) : null;
    if (url) {
      addSiteLink(url, "Your site: ");
    }
    return false;
  }

  async function loadChat(id, quiet) {
    const response = await callBuild("GET", chatUrl(id));
    if (response === null) {
      return;
    }
    if (response === "network") {
      if (!quiet) {
        fail(UNREACHABLE);
      }
      startPolling();
      return;
    }
    const body = await jsonOf(response);
    if (response.status === 404) {
      chatId = null;
      els.fresh.hidden = true;
      say("");
      fail("That chat wasn't found. It may belong to another account, or it was removed after 30 quiet days. Start a new one below.");
      try {
        window.history.replaceState(null, "", window.location.pathname);
      } catch (err) {
        // Nothing else to do.
      }
      return;
    }
    if (response.status !== 200 || !body || typeof body !== "object") {
      const error = (body && body.error) || {};
      fail(explain(error.code, error.message, retryAfter(response)));
      return;
    }
    rememberChat(id);
    clearMessages();
    if (showChatState(body)) {
      startPolling();
    } else if (quiet) {
      loadChats(true);
    }
  }

  function startPolling() {
    stopPolling();
    if (chatId === null || signedOut) {
      return;
    }
    const id = chatId;
    pollTimer = setTimeout(function () {
      pollTimer = null;
      if (!busy && chatId === id) {
        loadChat(id, true);
      }
    }, POLL_MS);
  }

  function stopPolling() {
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  // "Your builds": the account's chats, newest first (GET /v1/chats).

  function chatItem(chat) {
    const item = document.createElement("li");
    const link = document.createElement("a");
    link.href = "/build?chat=" + encodeURIComponent(chat.chat_id);
    link.textContent = typeof chat.title === "string" && chat.title ? chat.title : "Untitled build";
    item.append(link);
    const build = chat.build && typeof chat.build === "object" ? chat.build : {};
    const site = chat.site && typeof chat.site === "object" ? chat.site : null;
    const url = site ? safeUrl(site.url) : null;
    if (build.running === true) {
      item.append(" · Building now");
    } else if (url) {
      item.append(" · ");
      item.append(siteLink(url));
    }
    return item;
  }

  async function loadChats(fromStart) {
    if (signedOut) {
      return;
    }
    let url = BUILD_URL + "/v1/chats?limit=" + CHATS_PER_PAGE;
    if (!fromStart && nextCursor) {
      url += "&cursor=" + encodeURIComponent(nextCursor);
    }
    const response = await callBuild("GET", url, undefined, true);
    if (response === null || response === "network" || response.status !== 200) {
      return;
    }
    const body = await jsonOf(response);
    if (!body || !Array.isArray(body.chats)) {
      return;
    }
    if (fromStart) {
      els.chats.replaceChildren();
    }
    for (const chat of body.chats) {
      if (chat && typeof chat.chat_id === "string" && CHAT_ID_FORMAT.test(chat.chat_id)) {
        els.chats.append(chatItem(chat));
      }
    }
    nextCursor = typeof body.next_cursor === "string" && body.next_cursor ? body.next_cursor : null;
    els.more.hidden = nextCursor === null;
    els.history.hidden = els.chats.children.length === 0;
  }

  function newChat() {
    if (busy) {
      return;
    }
    stopPolling();
    chatId = null;
    els.fresh.hidden = true;
    els.log.replaceChildren();
    resetSteps();
    clearMessages();
    try {
      window.history.replaceState(null, "", window.location.pathname);
    } catch (err) {
      // Nothing else to do.
    }
    els.message.focus();
  }

  async function start() {
    if (!BUILD_URL) {
      return;
    }
    apiKey = storedKey();
    const ok = await loadAccount();
    if (!ok) {
      if (!signedOut) {
        say("");
        fail("Could not reach AgenTack. Check your connection and reload the page.");
      }
      return;
    }
    say("");
    const id = chatFromAddress();
    if (id) {
      say("Loading your chat…");
      await loadChat(id, false);
    }
    await loadChats(true);
  }

  els.form.addEventListener("submit", send);
  els.fresh.addEventListener("click", newChat);
  els.more.addEventListener("click", function () {
    loadChats(false);
  });
  start();
})();

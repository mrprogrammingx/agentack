// Build with AI (/build). Served from this origin as /build.js; the page has no inline
// script. It talks to agentack-agents, the separate build service at data-build-url, whose
// contract is agentack-agents' docs/API.md (summed up in docs/DESIGN.md "Build with AI").
// What it does:
//
// 1. Finds out who is signed in: the email session cookie, or the API key the dashboard
//    keeps for this tab (sessionStorage). Signed out, the page shows the sign-in card.
// 2. Asks AgenTack for a build token (POST /v1/build-tokens) and gets a new one whenever
//    the one it has would expire within REFRESH_MARGIN_MS. Tokens live only in this
//    script's memory; the key never goes to the build service. A 401 from the build
//    service gets one fresh token and one retry.
// 3. Sends POST /v1/build with fetch() (no EventSource: it can't send a Bearer header):
//    {"message", "chat_id"} with up to 3 photos ("images"), or {"chat_id", "answers"} for
//    the questions a new chat may get. It reads the Server-Sent Events stream and shows
//    each event as a short line in the chat (the plan, "Writing <file>…", the checks'
//    problems, the review's issues, the fix rounds), question cards, the summary with what
//    was made up and suggested next messages, and the result. ": ping" is skipped.
// 4. Shows the draft of each round in a sandboxed frame (the `preview` event's URL), with
//    a width switch, a page picker (from the `file` events' .html paths) and a reload
//    button; once published, the live site and an "Open site" link.
// 5. Keeps the chat id in the address (?chat=...), so people can leave and come back: on
//    load it GETs /v1/chats/{id} (messages, questions, the draft), and while its build is
//    running checks again every POLL_MS. "Your builds" lists the account's chats.
// 6. Takes over a request typed on the home page (compose.js): its text from sessionStorage
//    and its photos from IndexedDB, each read once and deleted at once, never from or into
//    the address. The photos are checked again like picked ones; the text is sent as soon
//    as someone is signed in on a new chat. Signed out, it waits in this tab until they are.
//
// Everything the builder sends is shown with textContent. A link is used only if it is an
// http(s) URL; the frame loads only the build service's /preview/ URLs and the sites'
// addresses (the same sources as the page's CSP frame-src), and its sandbox attribute is
// the page's, never changed here.
(function () {
  "use strict";

  const root = document.getElementById("build");
  if (!root) {
    return;
  }
  const BUILD_URL = (root.getAttribute("data-build-url") || "").replace(/\/+$/, "");
  const SITES_FRAME = (root.getAttribute("data-sites-frame") || "").toLowerCase();
  const MAX_CHARS = parseInt(root.getAttribute("data-max-chars") || "", 10) || 4000;
  const MAX_PHOTOS = parseInt(root.getAttribute("data-max-photos") || "", 10) || 3;
  const MAX_PHOTO_BYTES = parseInt(root.getAttribute("data-max-photo-bytes") || "", 10) || 6000000;
  const STORED_KEY_NAME = "agentack.dashboard.key";
  const KEY_FORMAT = /^ap_(trial_|kept_)?[A-Za-z0-9_-]{43}$/;
  const TOKEN_FORMAT = /^ap_bt_[A-Za-z0-9_-]{43}$/;
  // The service makes ids with token_urlsafe(24) and accepts up to 100 characters.
  const CHAT_ID_FORMAT = /^[A-Za-z0-9_-]{1,100}$/;
  const QUESTION_ID_FORMAT = /^[a-z][a-z0-9_]{0,29}$/;
  // A page of the site, as a `file` event names it: relative, no "..", ending in .html.
  const PAGE_PATH = /^(?:[A-Za-z0-9_-][A-Za-z0-9._-]*\/){0,8}[A-Za-z0-9_-][A-Za-z0-9._-]*\.html$/;
  const PHOTO_TYPES = ["image/png", "image/jpeg", "image/webp"];
  const PHOTO_EXTENSION = /\.(png|jpe?g|webp)$/i;
  const ANSWER_MAX = 200;
  const ROLE_MAX = 80;
  const NAME_MAX = 100;
  const REFRESH_MARGIN_MS = 15 * 60 * 1000;
  // Draft links last 30 minutes; after 25, Reload asks the service for a fresh one.
  const DRAFT_FRESH_MS = 25 * 60 * 1000;
  const POLL_MS = 10 * 1000;
  const CHATS_PER_PAGE = 10;
  // What the status line says while a build runs, by the last event (GET /v1/chats/{id}
  // gives it as build.stage).
  const STAGE_WORDS = {
    starting: "Starting",
    planning: "Planning your site",
    plan: "Planning your site",
    building: "Writing the site",
    file: "Writing the site",
    preview: "Checking the draft",
    checking: "Checking the code",
    checks: "Checking the code",
    reviewing: "Reviewing the site",
    review: "Reviewing the site",
    fixing: "Fixing what the checks found",
    summary: "Publishing",
  };
  const UNREACHABLE = "Could not reach the builder. Check your connection and try again.";
  const GENERIC = "Something went wrong with the build. Please try again.";
  const CUT_OFF =
    "The connection to the builder ended before the build finished. It may still be working: " +
    "this page checks again in a moment.";
  const TERMINAL = ["questions", "published", "renamed", "refused", "failed"];
  // The home page's hand-off (the same names as compose.js and pages.BUILD_HANDOFF_*). A
  // request older than HANDOFF_MAX_AGE_MS is dropped unread.
  const HANDOFF_KEY = "agentack.build.handoff";
  const HANDOFF_DB = "agentack-handoff";
  const HANDOFF_STORE = "photos";
  const HANDOFF_RECORD = "next";
  const HANDOFF_MAX_AGE_MS = 30 * 60 * 1000;

  const els = {
    signin: document.getElementById("build-signin"),
    chat: document.getElementById("build-chat"),
    limits: document.getElementById("build-limits"),
    log: document.getElementById("build-log"),
    status: document.getElementById("build-status"),
    error: document.getElementById("build-error"),
    form: document.getElementById("build-form"),
    message: document.getElementById("build-message"),
    send: document.getElementById("build-send"),
    fresh: document.getElementById("build-new"),
    photoInput: document.getElementById("build-photo-input"),
    photoAdd: document.getElementById("build-photo-add"),
    signinNote: document.getElementById("build-signin-note"),
    scroll: document.getElementById("build-scroll"),
    views: document.getElementById("build-views"),
    viewChat: document.getElementById("build-view-chat"),
    viewPreview: document.getElementById("build-view-preview"),
    photos: document.getElementById("build-photos"),
    photoError: document.getElementById("build-photo-error"),
    history: document.getElementById("build-history"),
    chats: document.getElementById("build-chats"),
    more: document.getElementById("build-more"),
    preview: document.getElementById("build-preview"),
    widthDesktop: document.getElementById("build-width-desktop"),
    widthPhone: document.getElementById("build-width-phone"),
    page: document.getElementById("build-page"),
    reload: document.getElementById("build-reload"),
    open: document.getElementById("build-open"),
    previewNote: document.getElementById("build-preview-note"),
    frameBox: document.getElementById("build-frame-box"),
    frame: document.getElementById("build-frame"),
    address: document.getElementById("build-address"),
    qrToggle: document.getElementById("build-qr"),
    qrPop: document.getElementById("build-qr-pop"),
    siteCard: document.getElementById("build-site"),
  };

  let apiKey = null; // the dashboard's key for this tab; null with the email session
  let accountKind = null; // "trial", "kept" or "standard", from GET /v1/account
  let token = null; // { value, expiresAt } from POST /v1/build-tokens
  let chatId = null;
  let busy = false;
  let pollTimer = null;
  let signedOut = false;
  let nextCursor = null;
  let questionCard = null; // the questions this chat waits for (see showQuestions)
  let photos = []; // { file, url, role, caption, item } picked for the next message
  let preview = null; // { kind: "draft" | "live", base, round, since, version }
  let pagePath = "index.html";
  let pages = []; // the .html paths seen in `file` events of this chat
  let shownLive = null; // { url, version }: the live address in the preview bar
  let siteVersion = null; // the live site's version, from `published` or the chat's site
  let live = null; // { url, host, name, version }: the published address the QR code encodes
  let siteCardOn = false; // whether the chat shows the live site's card
  let savedBlob = null; // the blob: URL of the last QR code saved (freed on the next)
  let uid = 0;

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

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined) {
      node.textContent = text;
    }
    return node;
  }

  function nextId(prefix) {
    uid += 1;
    return prefix + "-" + uid;
  }

  // Keeps the newest message in view (the chat column scrolls on its own).
  function scrollDown() {
    if (els.scroll) {
      els.scroll.scrollTop = els.scroll.scrollHeight;
    }
  }

  let currentStep = null; // the progress line of the step running now (a small spinner)

  function endStep() {
    if (currentStep !== null) {
      currentStep.removeAttribute("data-current");
      currentStep = null;
    }
  }

  function addToLog(who, text, problem) {
    endStep();
    const item = el("li", "from-" + who + (problem ? " is-problem" : ""), text);
    els.log.append(item);
    scrollDown();
    return item;
  }

  // One short line of progress in the chat, and the same words in the status line.
  // It is the running step (a small spinner) until the next line or the end of the build.
  function progress(text, current) {
    endStep();
    const item = el("li", "from-progress", text);
    item.setAttribute("data-current", "");
    currentStep = item;
    els.log.append(item);
    scrollDown();
    say(current || text);
    return item;
  }

  // A progress line with a short list under it (the checks' problems, the review's issues).
  function progressList(text, items) {
    const item = progress(text);
    const list = el("ul");
    for (const entry of items) {
      list.append(el("li", "", entry));
    }
    item.append(list);
    return item;
  }

  function strings(value, max) {
    return Array.isArray(value) ? value.filter((v) => typeof v === "string" && v).slice(0, max) : [];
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

  function siteLink(url, text) {
    const link = el("a", "", text || url);
    link.href = url;
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
    return link;
  }

  function addSiteLink(url, text) {
    const item = addToLog("builder", text);
    item.append(siteLink(url));
  }

  function plural(n, word) {
    return n + " " + word + (n === 1 ? "" : "s");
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
    if (typeof code === "string" && /^llm_http_[0-9]{3}$/.test(code)) {
      return "The builder's AI service had a problem. Please try again in a few minutes.";
    }
    switch (code) {
      case "rate_limited":
        return "You have started a lot of builds recently." + wait;
      case "busy":
        return "The builder is busy with other sites right now." + (seconds ? wait : " Please try again in a few minutes.");
      case "guest_builds_off":
        return "Building with AI isn't open to guests yet. Sign in with your email to use it.";
      case "build_running":
        return "A build is already running in this chat. This page shows the result when it's done.";
      case "not_waiting":
        return "Those questions were already answered, or a message replaced them. The chat is shown as it is now.";
      case "not_found":
        return "That chat wasn't found. It may belong to another account, or it was removed after 30 quiet days. Start a new one below.";
      case "agentack_unavailable":
        return "The builder couldn't reach AgenTack just now. Please try again in a minute.";
      case "agentack_timeout":
      case "agentack_unreachable":
        return "The builder couldn't reach AgenTack to publish your site. Please try again in a minute.";
      case "quota_exhausted":
        return "The builder has used up its AI allowance for now. Please try again later.";
      case "llm_timeout":
      case "llm_unreachable":
        return "The builder's AI service didn't answer in time. Please try again in a few minutes.";
      case "llm_invalid_output":
        return "The builder's AI gave an answer it couldn't use. Please try again, perhaps with a simpler request.";
      case "shutdown":
        return "The builder restarted before your build finished. Please send your message again.";
      case "validation_error":
        return "The builder couldn't read that request. Please try again with a shorter message.";
      case "payload_too_large":
        return "Your photos are too big to send together. Remove one, or use smaller photos.";
      case "image_invalid":
        return "One of your photos couldn't be read. Use PNG, JPG or WebP photos of up to 40 megapixels.";
      case "image_too_large":
        return "Your photos can't be made small enough for your account's upload limits. Try fewer photos.";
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
    clearPreview();
    clearMessages();
  }

  function showChat() {
    els.signin.hidden = true;
    els.chat.hidden = false;
  }

  // The account's limits, from GET /v1/account, in plain words.
  // A small pill ("1 of 3 sites · 2 of 10 updates"); the whole explanation is its title.
  function showLimits(account) {
    const short = [];
    const parts = [];
    let full = false;
    const sites = account && account.sites;
    if (sites && typeof sites.used === "number" && typeof sites.limit === "number") {
      short.push(sites.used + " of " + plural(sites.limit, "site"));
      parts.push("You have " + sites.used + " of " + plural(sites.limit, "site") + ".");
      if (sites.used >= sites.limit) {
        full = true;
        parts.push("A new build needs a free place: delete a site in the dashboard first, or ask for changes to a site you built here.");
      }
    }
    const updates = account && account.updates;
    if (updates && typeof updates.used === "number" && typeof updates.limit === "number") {
      short.push(updates.used + " of " + updates.limit + " updates");
      parts.push("Updates used: " + updates.used + " of " + updates.limit + ". Each change you ask for counts as one.");
    }
    if (account && account.kind === "trial") {
      // The guest allowance is the build service's setting (AGENT_GUEST_BUILDS and its
      // limits), not AgenTack's, so this says nothing either way: when guests are off, the
      // service answers guest_builds_off and the error below explains it.
      short.unshift("Guest");
      parts.push("As a guest you can try the AI builder; sign in with your email to build more.");
    }
    parts.push("Each build publishes a site to your account, so it counts toward these limits.");
    if (full) {
      short.push("no free place");
    }
    els.limits.textContent = short.join(" · ");
    els.limits.setAttribute("title", parts.join(" "));
    els.limits.className = "build-pill" + (full ? " is-full" : "");
    els.limits.hidden = short.length === 0;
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
      accountKind = typeof result.body.kind === "string" ? result.body.kind : null;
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

  function forgetChat() {
    chatId = null;
    els.fresh.hidden = true;
    try {
      window.history.replaceState(null, "", window.location.pathname);
    } catch (err) {
      // Nothing else to do.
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

  // The preview: the build service's draft of a round, or the live site.

  // ".../preview/<token>/" for a draft URL of this build service, else null.
  function draftBase(value) {
    const url = safeUrl(value);
    const prefix = BUILD_URL + "/preview/";
    if (!url || !BUILD_URL || url.indexOf(prefix) !== 0) {
      return null;
    }
    const rest = url.slice(prefix.length);
    const slash = rest.indexOf("/");
    if (slash < 1 || !/^[A-Za-z0-9._~-]+$/.test(rest.slice(0, slash))) {
      return null;
    }
    return prefix + rest.slice(0, slash + 1);
  }

  // Whether a URL is a site's address: the same source the page's CSP frame-src allows
  // ("<scheme>://*.<domain>" with subdomains, else the sites host's origin).
  function isSiteUrl(value) {
    const url = safeUrl(value);
    if (!url || !SITES_FRAME) {
      return false;
    }
    const parsed = new URL(url);
    const star = SITES_FRAME.indexOf("://*.");
    if (star === -1) {
      return parsed.origin === SITES_FRAME;
    }
    const scheme = SITES_FRAME.slice(0, star) + ":";
    const host = SITES_FRAME.slice(star + 5);
    const label = parsed.host.slice(0, parsed.host.length - host.length - 1);
    return parsed.protocol === scheme && parsed.host.endsWith("." + host) && /^[a-z0-9-]+$/.test(label);
  }

  function framePage() {
    if (preview.kind === "live" && pagePath === "index.html") {
      return preview.base;
    }
    const url = new URL(pagePath, preview.base).href;
    return url.indexOf(preview.base) === 0 ? url : preview.base;
  }

  function loadFrame() {
    if (preview === null) {
      return;
    }
    if (preview.kind === "live" && accountKind === "trial") {
      // Guest sites refuse to be framed (frame-ancestors 'none'): only the link then.
      els.frame.removeAttribute("src");
      els.frame.hidden = true;
      return;
    }
    els.frame.hidden = false;
    els.frame.setAttribute("src", framePage());
  }

  function showPreviewPane() {
    els.preview.hidden = false;
    els.chat.className = "build-studio has-preview";
    if (els.views) {
      els.views.hidden = false;
    }
  }

  // Phones show one column at a time: the chat or the preview.
  function setView(view) {
    if (!els.views) {
      return;
    }
    const preview = view === "preview" && !els.preview.hidden;
    els.chat.setAttribute("data-view", preview ? "preview" : "chat");
    els.viewChat.setAttribute("aria-pressed", preview ? "false" : "true");
    els.viewPreview.setAttribute("aria-pressed", preview ? "true" : "false");
  }

  function showPages() {
    const list = pages.slice().sort(function (a, b) {
      return a === "index.html" ? -1 : b === "index.html" ? 1 : a < b ? -1 : a > b ? 1 : 0;
    });
    if (list.indexOf("index.html") === -1) {
      list.unshift("index.html");
    }
    if (list.indexOf(pagePath) === -1) {
      pagePath = "index.html";
    }
    els.page.replaceChildren();
    for (const path of list) {
      const option = el("option", "", path);
      option.value = path;
      if (path === pagePath) {
        option.selected = true;
      }
      els.page.append(option);
    }
    els.page.value = pagePath;
    els.page.disabled = list.length < 2;
  }

  function addPage(path) {
    if (PAGE_PATH.test(path) && path.length <= 200 && pages.indexOf(path) === -1) {
      pages.push(path);
      showPages();
    }
  }

  function draftNote(round) {
    return (round > 0 ? "Draft after fix round " + round : "First draft") +
      ", not published yet. Only you can see it here.";
  }

  // A draft from a `preview` event or GET /v1/chats/{id}'s "draft". The same round already
  // shown keeps its frame (no reload every time the chat is checked).
  function showDraft(url, round) {
    const base = draftBase(url);
    if (base === null) {
      return false;
    }
    const n = typeof round === "number" && round >= 0 ? round : 0;
    if (preview !== null && preview.kind === "draft" && preview.round === n && preview.chat === chatId) {
      return true;
    }
    const first = url.slice(base.length);
    if (PAGE_PATH.test(first) && (preview === null || preview.kind !== "draft")) {
      pagePath = first;
    }
    preview = { kind: "draft", base: base, round: n, since: Date.now(), chat: chatId };
    showPages();
    els.open.hidden = true;
    els.open.removeAttribute("href");
    shownLive = null;
    els.previewNote.textContent = draftNote(n);
    showAddress();
    showPreviewPane();
    loadFrame();
    return true;
  }

  // The address bar: the live site's host (no scheme) and a "v2" pill, or "Draft" and the
  // round as a pill. A draft's link holds a preview token: it is never shown or copied.
  function showAddress() {
    if (!els.address) {
      return;
    }
    els.address.replaceChildren();
    els.address.removeAttribute("title");
    if (preview !== null && preview.kind === "draft") {
      const words = (preview.round > 0 ? "Draft · round " + preview.round : "Draft") + (preview.failed ? " · not published" : "");
      els.address.append(el("span", "build-tag is-draft", words));
      els.address.setAttribute("title", "A draft only you can see");
      return;
    }
    if (shownLive === null) {
      return;
    }
    const url = new URL(shownLive.url);
    const path = preview !== null && preview.kind === "live" && pagePath !== "index.html" ? "/" + pagePath : "";
    const text = url.host + (url.pathname === "/" ? "" : url.pathname.replace(/\/$/, "")) + path;
    els.address.append(el("span", "build-host", text));
    els.address.setAttribute("title", text);
    if (typeof shownLive.version === "number") {
      const pill = el("span", "build-tag", "v" + shownLive.version);
      pill.setAttribute("title", "Version " + shownLive.version);
      els.address.append(pill);
    }
  }

  function showLive(url, words, version) {
    const safe = safeUrl(url);
    if (!safe) {
      return;
    }
    shownLive = { url: safe, version: typeof version === "number" ? version : null };
    els.open.href = safe;
    els.open.hidden = false;
    showPreviewPane();
    if (!isSiteUrl(safe)) {
      // Not an address this page may frame: the link only.
      preview = null;
      els.frame.removeAttribute("src");
      els.frame.hidden = true;
      els.previewNote.textContent = words;
      showAddress();
      return;
    }
    preview = { kind: "live", base: safe, round: null, since: Date.now(), chat: chatId };
    showPages();
    els.previewNote.textContent = accountKind === "trial"
      ? words + " Guest sites can't be shown inside another page: open it to see it."
      : words;
    showAddress();
    loadFrame();
  }

  // The live site's QR code (qr.js, made in this page: no service sees the address). It
  // only ever encodes the published address from `published`, `renamed` or the chat's
  // site, and only a site's own address: never a draft, never anything under /preview/.
  function qrAddress(value) {
    const url = safeUrl(value);
    if (!url || draftBase(url) !== null || url.indexOf("/preview/") !== -1 || !isSiteUrl(url)) {
      return null;
    }
    if (BUILD_URL && url.indexOf(BUILD_URL + "/") === 0) {
      return null;
    }
    return url;
  }

  // The site's name for the saved file: its subdomain, or with every site on the sites
  // host (no subdomains), the last part of its path.
  function siteName(address) {
    const url = new URL(address);
    const parts = SITES_FRAME.indexOf("://*.") === -1
      ? url.pathname.split("/").filter(Boolean)
      : [url.hostname.split(".")[0]];
    return (parts.length ? parts[parts.length - 1].toLowerCase().replace(/[^a-z0-9-]/g, "") : "") || "site";
  }

  // Sets (or, with no usable address, takes away) the live site behind the QR code and
  // redraws the card and the popover. showCard: whether the chat shows the card now.
  function setLive(url, version, showCard) {
    const address = url === null ? null : qrAddress(url);
    const next = address === null ? null : {
      url: address,
      host: new URL(address).host,
      name: siteName(address),
      version: typeof version === "number" ? version : null,
    };
    const same = next !== null && live !== null && next.url === live.url && next.version === live.version;
    live = next;
    const on = live !== null && showCard;
    if (same && on === siteCardOn) {
      return;
    }
    siteCardOn = on;
    if (els.qrToggle) {
      els.qrToggle.hidden = live === null;
    }
    if (live === null) {
      setQrOpen(false);
    } else if (els.qrPop && !els.qrPop.hidden) {
      qrCard(els.qrPop, true);
    }
    if (els.siteCard) {
      els.siteCard.hidden = !on;
      if (on) {
        qrCard(els.siteCard, false);
        scrollDown();
      } else {
        els.siteCard.replaceChildren();
      }
    }
  }

  function setQrOpen(open) {
    if (!els.qrPop || !els.qrToggle) {
      return;
    }
    const show = open && live !== null;
    els.qrPop.hidden = !show;
    els.qrToggle.setAttribute("aria-expanded", show ? "true" : "false");
    if (show) {
      qrCard(els.qrPop, true);
    } else {
      els.qrPop.replaceChildren();
    }
  }

  function qrCode() {
    const coder = window.AgentackQR;
    return live !== null && coder ? coder.encode(live.url) : null;
  }

  function qrSvg(qr) {
    return window.AgentackQR.svg(qr, 4);
  }

  // Saves a file the page made (a blob: URL and a download link, never a request).
  function saveFile(blob, filename) {
    if (savedBlob !== null) {
      URL.revokeObjectURL(savedBlob);
    }
    savedBlob = URL.createObjectURL(blob);
    const link = el("a", "visually-hidden");
    link.href = savedBlob;
    link.setAttribute("download", filename);
    document.body.append(link);
    link.click();
    link.remove();
  }

  // The QR code as a PNG: 12 pixels a module, a 4-module quiet zone, black on white.
  function qrPng(qr, done) {
    const scale = 12;
    const border = 4;
    const n = (qr.size + border * 2) * scale;
    const canvas = document.createElement("canvas");
    canvas.width = n;
    canvas.height = n;
    const ctx = canvas.getContext ? canvas.getContext("2d") : null;
    if (!ctx || typeof canvas.toBlob !== "function") {
      done(null);
      return;
    }
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, n, n);
    ctx.fillStyle = "#000000";
    for (let y = 0; y < qr.size; y++) {
      for (let x = 0; x < qr.size; x++) {
        if (qr.dark(x, y)) {
          ctx.fillRect((x + border) * scale, (y + border) * scale, scale, scale);
        }
      }
    }
    canvas.toBlob(done, "image/png");
  }

  // For browsers that refuse the Clipboard API: the address in a hidden field, selected and
  // copied the old way. True if the browser says it copied.
  function copyBySelection(text) {
    if (typeof document.execCommand !== "function") {
      return false;
    }
    const field = el("textarea", "visually-hidden");
    field.value = text;
    field.setAttribute("readonly", "");
    field.setAttribute("aria-hidden", "true");
    document.body.append(field);
    let ok = false;
    try {
      field.select();
      ok = document.execCommand("copy") === true;
    } catch (err) {
      ok = false;
    }
    field.remove();
    return ok;
  }

  // The card, in the chat or in the preview bar's popover: the QR code, the address, what
  // it is for, Download (PNG, or SVG) and Copy link. Guests are told their site is brief.
  function qrCard(box, popover) {
    box.replaceChildren();
    const qr = qrCode();
    if (qr === null) {
      return;
    }
    const site = live;
    const head = el("div", "build-qr-head");
    head.append(el(popover ? "p" : "h3", "build-qr-title", popover ? "Open it on a phone" : "Your site is live"));
    if (popover) {
      const close = el("button", "build-qr-close", "×");
      close.setAttribute("type", "button");
      close.setAttribute("aria-label", "Close");
      close.addEventListener("click", function () {
        setQrOpen(false);
        els.qrToggle.focus();
      });
      head.append(close);
    }
    const figure = el("div", "build-qr-code");
    const img = el("img", "build-qr-img");
    img.setAttribute("src", "data:image/svg+xml;charset=utf-8," + encodeURIComponent(qrSvg(qr)));
    img.setAttribute("alt", "QR code that opens " + site.host);
    img.setAttribute("width", "168");
    img.setAttribute("height", "168");
    figure.append(img);
    const info = el("div", "build-qr-info");
    const address = el("p", "build-qr-address");
    address.append(siteLink(site.url, site.host));
    info.append(address);
    info.append(el("p", "build-qr-hint", "Scan it to open your site on a phone. Print it on your menu, flyer or shop window, or share it."));
    if (accountKind === "trial") {
      info.append(el("p", "build-qr-guest", "Guest sites stay online for 1 hour. Sign in with your email to keep it."));
    }
    const status = el("p", "build-qr-status");
    status.setAttribute("role", "status");
    const actions = el("div", "build-qr-actions");
    const png = el("button", "build-qr-download", "Download");
    png.setAttribute("type", "button");
    png.setAttribute("title", "Save the QR code as a PNG image");
    png.addEventListener("click", function () {
      qrPng(qr, function (blob) {
        if (blob) {
          saveFile(blob, site.name + "-qr.png");
          status.textContent = "Saved " + site.name + "-qr.png.";
        } else {
          status.textContent = "This browser can't make a PNG here. Try SVG.";
        }
      });
    });
    const svg = el("button", "build-qr-svg", "SVG");
    svg.setAttribute("type", "button");
    svg.setAttribute("title", "Save the QR code as an SVG file, for print");
    svg.addEventListener("click", function () {
      saveFile(new Blob([qrSvg(qr)], { type: "image/svg+xml" }), site.name + "-qr.svg");
      status.textContent = "Saved " + site.name + "-qr.svg.";
    });
    const copy = el("button", "build-qr-copy", "Copy link");
    copy.setAttribute("type", "button");
    copy.addEventListener("click", async function () {
      const clipboard = window.navigator && window.navigator.clipboard;
      let done = false;
      try {
        await clipboard.writeText(site.url);
        done = true;
      } catch (err) {
        done = copyBySelection(site.url);
      }
      if (done) {
        copy.textContent = "Copied";
        status.textContent = "Link copied.";
      } else {
        status.textContent = "Couldn't copy here. Press and hold the address to copy it.";
      }
    });
    actions.append(png, svg, copy);
    info.append(actions, status);
    const body = el("div", "build-qr-body");
    body.append(figure, info);
    box.append(head, body);
  }

  function clearPreview() {
    preview = null;
    pages = [];
    pagePath = "index.html";
    els.frame.removeAttribute("src");
    els.frame.hidden = true;
    els.page.replaceChildren();
    els.page.disabled = true;
    els.open.hidden = true;
    els.open.removeAttribute("href");
    els.previewNote.textContent = "";
    shownLive = null;
    showAddress();
    setLive(null, null, false);
    els.preview.hidden = true;
    els.chat.className = "build-studio";
    if (els.views) {
      els.views.hidden = true;
      setView("chat");
    }
  }

  function setWidth(phone) {
    els.frameBox.className = "build-frame-box" + (phone ? " is-phone" : "");
    els.widthPhone.setAttribute("aria-pressed", phone ? "true" : "false");
    els.widthDesktop.setAttribute("aria-pressed", phone ? "false" : "true");
  }

  // Reload: the same page again; a draft link older than DRAFT_FRESH_MS is swapped for the
  // fresh one GET /v1/chats/{id} gives.
  async function reloadPreview() {
    if (preview === null) {
      return;
    }
    if (preview.kind === "draft" && Date.now() - preview.since > DRAFT_FRESH_MS && chatId !== null && !busy) {
      const id = chatId;
      const response = await callBuild("GET", chatUrl(id));
      const body = response && response !== "network" && response.status === 200 ? await jsonOf(response) : null;
      if (body && chatId === id) {
        const draft = body.draft && typeof body.draft === "object" ? body.draft : null;
        preview = null;
        if (!(draft && showDraft(draft.url, draft.round))) {
          const site = body.site && typeof body.site === "object" ? body.site : null;
          if (site && safeUrl(site.url)) {
            showLive(site.url, "Your live site.", siteVersion);
          } else {
            clearPreview();
          }
        }
        return;
      }
    }
    loadFrame();
  }

  // Questions (only the first message of a new chat may get them)

  function validQuestion(q) {
    if (!q || typeof q !== "object" || typeof q.id !== "string" || !QUESTION_ID_FORMAT.test(q.id) ||
        typeof q.text !== "string" || !q.text || !Array.isArray(q.options)) {
      return false;
    }
    const options = q.options.filter(function (o) {
      return o && typeof o.value === "string" && o.value && typeof o.label === "string" && o.label;
    });
    return options.length >= 2 && options.length === q.options.length;
  }

  function setCardDisabled(card, off) {
    for (const node of card.controls) {
      node.disabled = off;
    }
  }

  // The card: one fieldset per question (its text as the legend), a radio per option with
  // its label and description, the recommended one marked and chosen, "Write your own"
  // where allowed, then Submit and Skip. Native radios in a fieldset: arrow keys move
  // between options, and screen readers read the question with each.
  function showQuestions(list) {
    const valid = Array.isArray(list) ? list.filter(validQuestion).slice(0, 3) : [];
    if (!valid.length) {
      return false;
    }
    dropQuestions();
    const card = { item: el("li", "from-builder build-question-item"), fields: [], controls: [] };
    const form = el("form", "build-questions");
    form.setAttribute("novalidate", "");
    form.append(el("p", "", "A few questions before building. Pick the answers that fit, or skip them to use the recommended ones."));
    const group = nextId("bq");
    for (const q of valid) {
      const fieldset = el("fieldset");
      fieldset.append(el("legend", "", q.text));
      const field = { question: q, radios: [], custom: null };
      for (const option of q.options) {
        const id = nextId("bq");
        const row = el("div", "build-option");
        const radio = el("input");
        radio.type = "radio";
        radio.setAttribute("type", "radio");
        radio.name = group + "-" + q.id;
        radio.setAttribute("name", group + "-" + q.id);
        radio.id = id;
        radio.value = option.value;
        radio.checked = option.value === q.recommended;
        const label = el("label");
        label.setAttribute("for", id);
        label.append(el("span", "build-option-label", option.label));
        if (option.value === q.recommended) {
          label.append(el("span", "build-recommended", " (recommended)"));
        }
        row.append(radio, label);
        if (typeof option.description === "string" && option.description) {
          const hint = el("span", "hint", option.description);
          hint.id = id + "-d";
          radio.setAttribute("aria-describedby", hint.id);
          row.append(hint);
        }
        fieldset.append(row);
        field.radios.push({ input: radio, option: option });
        card.controls.push(radio);
      }
      if (!field.radios.some((r) => r.input.checked)) {
        field.radios[0].input.checked = true;
      }
      if (q.allow_custom === true) {
        const id = nextId("bq");
        const row = el("div", "build-option build-own");
        const radio = el("input");
        radio.type = "radio";
        radio.setAttribute("type", "radio");
        radio.name = group + "-" + q.id;
        radio.setAttribute("name", group + "-" + q.id);
        radio.id = id;
        radio.value = "";
        const label = el("label", "", "Write your own");
        label.setAttribute("for", id);
        const text = el("input");
        text.type = "text";
        text.setAttribute("type", "text");
        text.setAttribute("maxlength", String(ANSWER_MAX));
        text.setAttribute("aria-label", "Your own answer: " + q.text);
        text.setAttribute("data-clarity-mask", "True");
        text.addEventListener("input", function () {
          for (const r of field.radios) {
            r.input.checked = false;
          }
          radio.checked = true;
        });
        row.append(radio, label, text);
        fieldset.append(row);
        field.custom = { radio: radio, text: text };
        card.controls.push(radio, text);
      }
      form.append(fieldset);
      card.fields.push(field);
    }
    card.error = el("p", "error");
    card.error.setAttribute("role", "alert");
    const bar = el("div", "toolbar");
    const submit = el("button", "", "Submit answers");
    submit.type = "submit";
    submit.setAttribute("type", "submit");
    const skip = el("button", "secondary", "Skip");
    skip.type = "button";
    skip.setAttribute("type", "button");
    skip.setAttribute("aria-label", "Skip the questions and use the recommended answers");
    bar.append(submit, skip);
    card.controls.push(submit, skip);
    form.append(card.error, bar);
    form.addEventListener("submit", function (event) {
      if (event) {
        event.preventDefault();
      }
      return answerQuestions(card, false);
    });
    skip.addEventListener("click", function () {
      return answerQuestions(card, true);
    });
    card.form = form;
    card.submit = submit;
    card.skip = skip;
    card.item.append(form);
    endStep();
    els.log.append(card.item);
    scrollDown();
    questionCard = card;
    const first = card.fields[0].radios.find((r) => r.input.checked);
    if (first) {
      first.input.focus();
    }
    return true;
  }

  // The answers as the contract wants them: { question id: an option's value or the
  // person's own text }, and the words shown in the chat. null (with the reason shown)
  // when a "Write your own" is chosen but empty.
  function collectAnswers(card) {
    const answers = {};
    const words = [];
    for (const field of card.fields) {
      if (field.custom && field.custom.radio.checked) {
        const own = field.custom.text.value.trim();
        if (!own) {
          card.error.textContent = "Write your own answer to “" + field.question.text + "”, or pick one of its options.";
          field.custom.text.focus();
          return null;
        }
        if (Array.from(own).length > ANSWER_MAX) {
          card.error.textContent = "Please keep each answer under " + ANSWER_MAX + " characters.";
          return null;
        }
        answers[field.question.id] = own;
        words.push(own);
        continue;
      }
      const chosen = field.radios.find((r) => r.input.checked) || field.radios[0];
      answers[field.question.id] = chosen.option.value;
      words.push(chosen.option.label);
    }
    return { answers: answers, words: "My answers: " + words.join("; ") };
  }

  async function answerQuestions(card, skip) {
    if (busy || signedOut || card !== questionCard || chatId === null) {
      return;
    }
    clearMessages();
    card.error.textContent = "";
    const chosen = skip ? { answers: "skip", words: "Skip the questions: use the recommended answers." } : collectAnswers(card);
    if (chosen === null) {
      return;
    }
    setBusy(true);
    setCardDisabled(card, true);
    stopPolling();
    let started = false;
    try {
      if ((await buildToken()) === null) {
        return;
      }
      const line = addToLog("you", chosen.words);
      const outcome = await stream({ chat_id: chatId, answers: chosen.answers });
      started = outcome === "started";
      if (started) {
        card.item.className += " is-answered";
        questionCard = null;
      } else {
        line.remove();
        if (outcome === "not_waiting") {
          questionCard = null;
          loadChat(chatId, true);
        }
      }
    } finally {
      if (!started && questionCard === card) {
        setCardDisabled(card, false);
      }
      setBusy(false);
    }
  }

  // A message instead of answers drops the questions (the service plans without them).
  function dropQuestions() {
    if (questionCard !== null) {
      setCardDisabled(questionCard, true);
      questionCard.item.className += " is-answered";
      questionCard = null;
    }
  }

  // The summary: what was built, what was made up, and ready follow-ups.

  function useSuggestion(message) {
    els.message.value = Array.from(message).slice(0, MAX_CHARS).join("");
    els.message.focus();
  }

  function showSummary(text, madeUp, suggestions) {
    const item = el("li", "from-builder build-summary");
    if (typeof text === "string" && text) {
      item.append(el("p", "", text));
    }
    const made = Array.isArray(madeUp)
      ? madeUp.filter((m) => m && typeof m.what === "string" && m.what && typeof m.value === "string").slice(0, 30)
      : [];
    if (made.length) {
      const box = el("div", "build-made-up");
      box.append(el("h3", "", "Made up (please check)"));
      box.append(el("p", "hint", "The builder invented these details. Check each one on your site, and send the real ones in a message."));
      const list = el("ul");
      for (const m of made) {
        const entry = el("li");
        entry.append(el("strong", "", m.what + ": "), m.value);
        list.append(entry);
      }
      box.append(list);
      item.append(box);
    }
    const ideas = Array.isArray(suggestions)
      ? suggestions.filter((s) => s && typeof s.label === "string" && s.label && typeof s.message === "string" && s.message).slice(0, 3)
      : [];
    if (ideas.length) {
      const box = el("div", "build-suggestions");
      box.append(el("p", "hint", "Ideas for your next message (you can edit it before sending):"));
      for (const s of ideas) {
        const button = el("button", "secondary", s.label);
        button.type = "button";
        button.setAttribute("type", "button");
        button.addEventListener("click", function () {
          useSuggestion(s.message);
        });
        box.append(button);
      }
      item.append(box);
    }
    if (item.children.length) {
      endStep();
      els.log.append(item);
      scrollDown();
    }
    return item;
  }

  // One parsed Server-Sent Event. Returns "done" once the stream has its outcome.
  function handleEvent(name, data) {
    switch (name) {
      case "chat":
        if (typeof data.chat_id === "string" && CHAT_ID_FORMAT.test(data.chat_id)) {
          rememberChat(data.chat_id);
        }
        return null;
      case "questions":
        if (showQuestions(data.questions)) {
          say("Answer the questions above, or skip them, and the build starts.");
        } else {
          say("");
        }
        return "done";
      case "planning":
        progress("Planning your site…");
        return null;
      case "plan": {
        if (typeof data.summary === "string" && data.summary) {
          progress("Plan: " + data.summary, "Planning your site…");
        }
        const titles = strings(data.pages, 8);
        if (titles.length) {
          progress("Pages: " + titles.join(", "), "Planning your site…");
        }
        if (typeof data.style === "string" && data.style) {
          progress("Style: " + data.style, "Planning your site…");
        }
        return null;
      }
      case "building":
        progress("Writing the site…");
        return null;
      case "file":
        if (typeof data.path === "string" && data.path && data.path.length <= 200) {
          progress("Writing " + data.path + "…");
          if (/\.html$/.test(data.path)) {
            addPage(data.path);
          }
        }
        return null;
      case "preview":
        if (draftBase(data.url) !== null) {
          const round = typeof data.round === "number" ? data.round : 0;
          progress(round > 0 ? "The fixed draft (round " + round + ") is in the preview." : "A first draft is in the preview.");
          showDraft(data.url, round);
        }
        // The live site's `preview` comes right before `published`, which shows it.
        return null;
      case "checking":
        progress("Checking the code…");
        return null;
      case "checks": {
        const problems = strings(data.problems, 5);
        if (problems.length) {
          progressList("The checks found " + plural(problems.length, "problem") + ":", problems);
        } else {
          progress("The checks passed.");
        }
        return null;
      }
      case "reviewing":
        progress("Reviewing the site…");
        return null;
      case "review": {
        const issues = strings(data.issues, 5);
        if (issues.length) {
          progressList("The review asks for changes:", issues);
        } else {
          progress("The review approved the site.");
        }
        return null;
      }
      case "fixing": {
        const round = typeof data.round === "number" && data.round > 0 ? " (round " + data.round + ")" : "";
        const n = typeof data.n_issues === "number" && data.n_issues > 0 ? ": " + plural(data.n_issues, "issue") + " to fix" : "";
        progress("Fixing" + round + n + "…");
        return null;
      }
      case "summary":
        showSummary(data.text, data.made_up, data.suggestions);
        say("Publishing…");
        return null;
      case "published":
      case "renamed": {
        say("");
        const url = safeUrl(data.url);
        if (url) {
          const words = name === "renamed"
            ? "Renamed. Your site is now at "
            : typeof data.version === "number" && data.version > 1
              ? "Updated (version " + data.version + "): "
              : "Your site is live: ";
          addSiteLink(url, words);
          if (name === "published" && typeof data.version === "number") {
            siteVersion = data.version;
          }
          showLive(url, name === "renamed"
            ? "Your live site, at its new address."
            : "Your live site" + (typeof data.version === "number" ? ", version " + data.version : "") + ".", siteVersion);
          setLive(url, siteVersion, true);
        } else {
          addToLog("builder", name === "renamed" ? "The site was renamed." : "The site was published.");
        }
        loadChats(true);
        return "done";
      }
      case "refused": {
        say("");
        // The service deletes the chat's draft at once: nothing of it may stay on screen.
        clearPreview();
        const text = typeof data.reason === "string" && data.reason ? data.reason : "The builder can't make that site.";
        addToLog("builder", text, true);
        return "done";
      }
      case "failed":
        say("");
        if (preview !== null && preview.kind === "draft") {
          els.previewNote.textContent = "This draft wasn't published.";
          preview.failed = true;
          showAddress();
        }
        fail(explain(data.code));
        return "done";
      default:
        return null;
    }
  }

  // Reads a text/event-stream body: "event:" and "data:" lines, events split by a blank
  // line; comment lines (": ping") are skipped. Nothing after the outcome is handled.
  async function readEvents(response) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      let chunk;
      try {
        chunk = await reader.read();
      } catch (err) {
        return null;
      }
      if (chunk.done) {
        return null;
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
          if (parsed !== null && typeof parsed === "object" && !Array.isArray(parsed) && handleEvent(name, parsed) === "done") {
            if (typeof reader.cancel === "function") {
              reader.cancel().catch(function () {});
            }
            return "done";
          }
        }
        end = buffer.indexOf("\n\n");
      }
    }
  }

  function setBusy(on) {
    busy = on;
    els.send.disabled = on;
    els.message.disabled = on;
    els.photoInput.disabled = on;
    if (els.photoAdd) {
      els.photoAdd.disabled = on;
    }
    if (!on) {
      endStep();
    }
  }

  // POST /v1/build and the stream. Resolves to "started" (the stream was read, to its end
  // or until it was cut off), "not_waiting", or null (an error before the stream, shown).
  // onStart runs once the service has accepted the build, before its events are read.
  async function stream(body, onStart) {
    say("Starting… A build takes about 5 to 10 minutes; you can leave and come back.");
    const response = await callBuild("POST", BUILD_URL + "/v1/build", body);
    if (response === null) {
      say("");
      return null;
    }
    if (response === "network") {
      say("");
      fail(UNREACHABLE);
      return null;
    }
    const type = (response.headers && response.headers.get && response.headers.get("Content-Type")) || "";
    if (response.status !== 200 || type.split(";")[0].trim() !== "text/event-stream" || !response.body) {
      const json = await jsonOf(response);
      const error = (json && json.error) || {};
      say("");
      fail(explain(error.code, error.message, retryAfter(response)));
      if (error.code === "build_running") {
        startPolling();
      }
      return error.code === "not_waiting" ? "not_waiting" : null;
    }
    if (onStart) {
      onStart();
    }
    const outcome = await readEvents(response);
    if (outcome === null) {
      say("");
      fail(CUT_OFF);
      startPolling();
    }
    return "started";
  }

  // Photos for the next message

  function photoError(text) {
    els.photoError.textContent = text;
  }

  function photoBytes() {
    return photos.reduce((sum, p) => sum + p.file.size, 0);
  }

  function isPhoto(file) {
    if (PHOTO_TYPES.indexOf(file.type) !== -1) {
      return true;
    }
    return !file.type && PHOTO_EXTENSION.test(file.name || "");
  }

  function sizeWords(bytes) {
    return bytes >= 1000000 ? (Math.round(bytes / 100000) / 10) + " MB" : Math.max(1, Math.round(bytes / 1000)) + " KB";
  }

  function removePhoto(photo) {
    photos = photos.filter((p) => p !== photo);
    photo.item.remove();
    if (photo.url && typeof URL.revokeObjectURL === "function") {
      URL.revokeObjectURL(photo.url);
    }
    photoError("");
  }

  function clearPhotos() {
    for (const photo of photos.slice()) {
      removePhoto(photo);
    }
  }

  // A chip: the thumbnail, what the photo is for (photo, logo or a caption) and ×.
  function addPhoto(file) {
    const name = typeof file.name === "string" && file.name ? file.name : "photo";
    const photo = { file: file, url: null, item: el("li", "composer-chip build-photo") };
    photo.item.setAttribute("title", name);
    if (typeof URL.createObjectURL === "function") {
      try {
        // A photo handed over from the home page keeps its Blob in .data.
        photo.url = URL.createObjectURL(file.data || file);
      } catch (err) {
        photo.url = null;
      }
    }
    if (photo.url && /^blob:/.test(photo.url)) {
      const img = el("img");
      img.setAttribute("src", photo.url);
      img.setAttribute("alt", "");
      photo.item.append(img);
    }
    photo.item.append(el("span", "visually-hidden", name + " (" + sizeWords(file.size) + ")"));
    const id = nextId("bp");
    const label = el("label", "visually-hidden", "Use as");
    label.setAttribute("for", id);
    const role = el("select", "composer-chip-role");
    role.id = id;
    for (const [value, words] of [["photo", "Photo"], ["logo", "Logo"], ["caption", "Caption…"]]) {
      const option = el("option", "", words);
      option.value = value;
      role.append(option);
    }
    role.value = "photo";
    const caption = el("input", "composer-chip-caption");
    caption.type = "text";
    caption.setAttribute("type", "text");
    caption.setAttribute("maxlength", String(ROLE_MAX));
    caption.setAttribute("aria-label", "Short caption for " + name);
    caption.setAttribute("placeholder", "our shop front");
    caption.hidden = true;
    role.addEventListener("change", function () {
      caption.hidden = role.value !== "caption";
      if (!caption.hidden) {
        caption.focus();
      }
    });
    const remove = el("button", "composer-chip-x", "×");
    remove.type = "button";
    remove.setAttribute("type", "button");
    remove.setAttribute("aria-label", "Remove " + name);
    remove.addEventListener("click", function () {
      removePhoto(photo);
      (els.photoAdd || els.photoInput).focus();
    });
    photo.role = role;
    photo.caption = caption;
    photo.name = name;
    photo.item.append(label, role, caption, remove);
    els.photos.append(photo.item);
    photos.push(photo);
  }

  // Checks before anything is read: the count, the type and the size all together.
  function pickPhotos() {
    addPhotos(Array.from(els.photoInput.files || []));
    try {
      els.photoInput.value = "";
    } catch (err) {
      // Picking the same file again then needs a reload; nothing else breaks.
    }
  }

  // The rules for every photo, picked here or handed over from the home page.
  function addPhotos(picked) {
    photoError("");
    const problems = [];
    for (const file of picked) {
      const name = file.name || "That file";
      if (photos.length >= MAX_PHOTOS) {
        problems.push("You can add up to " + MAX_PHOTOS + " photos, so " + name + " was left out.");
        continue;
      }
      if (!isPhoto(file)) {
        problems.push(name + " isn't a PNG, JPG or WebP image.");
        continue;
      }
      if (!file.size) {
        problems.push(name + " is empty.");
        continue;
      }
      if (photoBytes() + file.size > MAX_PHOTO_BYTES) {
        problems.push(name + " is too big: your photos can be up to " + sizeWords(MAX_PHOTO_BYTES) + " in all.");
        continue;
      }
      addPhoto(file);
    }
    photoError(problems.join(" "));
  }

  function base64(bytes) {
    let text = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(text);
  }

  // The photos as the contract's Image objects, or null (with the reason shown).
  async function readPhotos() {
    const images = [];
    for (const photo of photos) {
      let role = photo.role.value;
      if (role === "caption") {
        role = photo.caption.value.trim();
        if (!role) {
          photoError("Write a short caption for " + photo.name + ", or use it as a photo or logo.");
          photo.caption.focus();
          return null;
        }
        if (Array.from(role).length > ROLE_MAX) {
          photoError("Please keep each caption under " + ROLE_MAX + " characters.");
          return null;
        }
      } else if (role !== "photo" && role !== "logo") {
        role = "photo";
      }
      let data;
      try {
        data = base64(new Uint8Array(await photo.file.arrayBuffer()));
      } catch (err) {
        photoError(photo.name + " couldn't be read. Remove it and add it again.");
        return null;
      }
      images.push({ name: Array.from(photo.name).slice(0, NAME_MAX).join(""), role: role, data: data });
    }
    return images;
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
    if (Array.from(text).length > MAX_CHARS) {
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
      const images = photos.length ? await readPhotos() : [];
      if (images === null) {
        return;
      }
      photoError("");
      const body = { message: text, chat_id: chatId };
      if (images.length) {
        body.images = images;
      }
      const line = addToLog("you", text + (images.length ? " (with " + plural(images.length, "photo") + ")" : ""));
      // The live site's card steps aside while a new build runs; `published` brings it back.
      const cardWas = siteCardOn;
      if (live !== null) {
        setLive(live.url, live.version, false);
      }
      els.message.value = "";
      const waiting = questionCard;
      // The photos leave the box as soon as the build is accepted: they were sent.
      const outcome = await stream(body, clearPhotos);
      if (outcome === "started") {
        if (waiting !== null && questionCard === waiting) {
          dropQuestions(); // the message replaced them; a card from this stream stays
        }
      } else {
        // Nothing was sent: the message goes back in the box, unless they typed again.
        line.remove();
        if (cardWas && live !== null) {
          setLive(live.url, live.version, true);
        }
        if (!els.message.value) {
          els.message.value = text;
        }
      }
    } finally {
      setBusy(false);
    }
  }

  // Coming back to a chat (?chat=...): its messages, its questions, its draft or site, and
  // whether a build runs.

  function serviceText(text) {
    // "Failed: <code>" is the service's short summary; people get the words for the code.
    const failed = /^Failed: ([a-z0-9_]{1,64})$/.exec(text);
    return failed ? explain(failed[1]) : text;
  }

  function showChatState(chat) {
    els.log.replaceChildren();
    questionCard = null;
    const messages = Array.isArray(chat.messages) ? chat.messages : [];
    for (const message of messages) {
      if (!message || typeof message.text !== "string" || !message.text) {
        continue;
      }
      if (message.role === "user") {
        addToLog("you", message.text);
      } else if (Array.isArray(message.made_up) || Array.isArray(message.suggestions)) {
        showSummary(message.text, message.made_up, message.suggestions);
      } else {
        addToLog("builder", serviceText(message.text), message.text.startsWith("Refused: ") || message.text.startsWith("Failed: "));
      }
    }
    if (Array.isArray(chat.questions)) {
      showQuestions(chat.questions);
    }
    const site = chat.site && typeof chat.site === "object" ? chat.site : null;
    const url = site ? safeUrl(site.url) : null;
    const draft = chat.draft && typeof chat.draft === "object" ? chat.draft : null;
    if (url && typeof site.version === "number") {
      siteVersion = site.version;
    }
    if (!(draft && showDraft(draft.url, draft.round))) {
      if (url) {
        if (preview === null || preview.kind !== "live" || preview.base !== url) {
          showLive(url, "Your live site" + (typeof site.version === "number" ? ", version " + site.version : "") + ".", siteVersion);
        }
      } else {
        clearPreview();
      }
    }
    const build = chat.build && typeof chat.build === "object" ? chat.build : {};
    // The chat's site is the address `published` or `renamed` gave; its card waits while a
    // build runs.
    setLive(url, siteVersion, build.running !== true);
    if (build.running === true) {
      const stage = typeof build.stage === "string" && STAGE_WORDS[build.stage] ? build.stage : "starting";
      say(STAGE_WORDS[stage] + "…");
      return true;
    }
    say(questionCard !== null ? "Answer the questions above, or skip them, and the build starts." : "");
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
      forgetChat();
      clearPreview();
      say("");
      fail(explain("not_found"));
      return;
    }
    if (response.status !== 200 || !body || typeof body !== "object") {
      const error = (body && body.error) || {};
      fail(explain(error.code, error.message, retryAfter(response)));
      return;
    }
    if (preview !== null && preview.chat !== id) {
      clearPreview();
    }
    rememberChat(id);
    if (!quiet) {
      clearMessages();
    } else {
      els.status.textContent = "";
    }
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
    const item = el("li");
    const link = el("a", "", typeof chat.title === "string" && chat.title ? chat.title : "Untitled build");
    link.href = "/build?chat=" + encodeURIComponent(chat.chat_id);
    item.append(link);
    const build = chat.build && typeof chat.build === "object" ? chat.build : {};
    const site = chat.site && typeof chat.site === "object" ? chat.site : null;
    const url = site ? safeUrl(site.url) : null;
    if (build.running === true) {
      item.append(" · Building now");
    } else if (chat.waiting_for_answers === true) {
      item.append(" · Waiting for your answers");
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
    forgetChat();
    questionCard = null;
    els.log.replaceChildren();
    siteVersion = null;
    clearPreview();
    clearMessages();
    els.message.focus();
  }

  // The home page's hand-off

  // Whether a request from the home page waits in this tab (read without taking it).
  function handoffWaiting() {
    try {
      return window.sessionStorage.getItem(HANDOFF_KEY) !== null;
    } catch (err) {
      return false;
    }
  }

  // The request's text, taken: read once and deleted at once. null when there is none, or
  // it is malformed, too old or from the future.
  function takeHandoff() {
    let raw = null;
    try {
      raw = window.sessionStorage.getItem(HANDOFF_KEY);
      window.sessionStorage.removeItem(HANDOFF_KEY);
    } catch (err) {
      return null;
    }
    let value = null;
    try {
      value = raw === null ? null : JSON.parse(raw);
    } catch (err) {
      return null;
    }
    if (!value || typeof value !== "object" || typeof value.text !== "string" || typeof value.at !== "number") {
      return null;
    }
    const age = Date.now() - value.at;
    if (age > HANDOFF_MAX_AGE_MS || age < -60 * 1000) {
      return null;
    }
    const text = Array.from(value.text.trim()).slice(0, MAX_CHARS).join("");
    return text ? { text: text, photos: value.photos === true } : null;
  }

  // The request's photos, taken from IndexedDB: read and deleted in one transaction.
  // Resolves to a list of File-like objects ({ name, type, size, arrayBuffer }), empty when
  // there are none or this browser can't.
  function takeHandoffPhotos() {
    return new Promise(function (resolve) {
      let request;
      try {
        request = window.indexedDB.open(HANDOFF_DB, 1);
      } catch (err) {
        resolve([]);
        return;
      }
      request.onupgradeneeded = function () {
        request.result.createObjectStore(HANDOFF_STORE);
      };
      request.onerror = function () {
        resolve([]);
      };
      request.onsuccess = function () {
        const db = request.result;
        let record = null;
        try {
          const tx = db.transaction(HANDOFF_STORE, "readwrite");
          const store = tx.objectStore(HANDOFF_STORE);
          const get = store.get(HANDOFF_RECORD);
          get.onsuccess = function () {
            record = get.result || null;
          };
          store.delete(HANDOFF_RECORD);
          tx.oncomplete = function () {
            db.close();
            resolve(handoffFiles(record));
          };
          tx.onerror = tx.onabort = function () {
            db.close();
            resolve([]);
          };
        } catch (err) {
          db.close();
          resolve([]);
        }
      };
    });
  }

  function handoffFiles(record) {
    if (!record || typeof record !== "object" || typeof record.at !== "number" || !Array.isArray(record.files)) {
      return [];
    }
    const age = Date.now() - record.at;
    if (age > HANDOFF_MAX_AGE_MS || age < -60 * 1000) {
      return [];
    }
    const files = [];
    for (const entry of record.files.slice(0, 10)) {
      const data = entry && entry.data;
      if (!data || typeof data.size !== "number" || typeof data.arrayBuffer !== "function") {
        continue;
      }
      files.push({
        name: typeof entry.name === "string" ? entry.name : "photo",
        type: typeof entry.type === "string" ? entry.type : "",
        size: data.size,
        data: data,
        arrayBuffer: function () {
          return data.arrayBuffer();
        },
      });
    }
    return files;
  }

  // On a new chat once signed in: the text in the box, the photos checked and listed, then
  // sent. Photos that were expected but didn't come along are asked for instead of sending.
  async function useHandoff() {
    const handoff = takeHandoff();
    if (handoff === null) {
      return;
    }
    const files = handoff.photos ? await takeHandoffPhotos() : [];
    els.message.value = handoff.text;
    if (files.length) {
      addPhotos(files);
    }
    if (handoff.photos && !files.length) {
      photoError("Your photos didn't come along from the home page. Add them again with the photo button, then send.");
      els.message.focus();
      return;
    }
    if (els.photoError.textContent) {
      // Some photos broke the rules: the reasons show, and they choose what to send.
      els.message.focus();
      return;
    }
    await send();
  }

  async function start() {
    if (!BUILD_URL) {
      return;
    }
    apiKey = storedKey();
    const ok = await loadAccount();
    if (!ok) {
      if (signedOut && els.signinNote) {
        // A request from the home page waits in this tab until they are signed in.
        els.signinNote.hidden = !handoffWaiting();
      }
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
    } else {
      await useHandoff();
    }
    await loadChats(true);
  }

  els.form.addEventListener("submit", send);
  els.fresh.addEventListener("click", newChat);
  els.more.addEventListener("click", function () {
    loadChats(false);
  });
  els.photoInput.addEventListener("change", pickPhotos);
  els.widthDesktop.addEventListener("click", function () {
    setWidth(false);
  });
  els.widthPhone.addEventListener("click", function () {
    setWidth(true);
  });
  els.page.addEventListener("change", function () {
    if (PAGE_PATH.test(els.page.value)) {
      pagePath = els.page.value;
      showAddress();
      loadFrame();
    }
  });
  els.reload.addEventListener("click", reloadPreview);
  if (els.qrToggle && els.qrPop) {
    els.qrToggle.addEventListener("click", function () {
      setQrOpen(els.qrPop.hidden);
    });
    els.qrPop.addEventListener("keydown", function (event) {
      if (event && event.key === "Escape") {
        setQrOpen(false);
        els.qrToggle.focus();
      }
    });
    if (typeof document.addEventListener === "function") {
      // A click anywhere else closes the popover.
      document.addEventListener("click", function (event) {
        const target = event && event.target;
        if (!els.qrPop.hidden && target && !els.qrPop.contains(target) && !els.qrToggle.contains(target)) {
          setQrOpen(false);
        }
      });
    }
  }
  if (els.views) {
    els.viewChat.addEventListener("click", function () {
      setView("chat");
    });
    els.viewPreview.addEventListener("click", function () {
      setView("preview");
    });
  }
  if (els.photoAdd) {
    els.photoAdd.addEventListener("click", function () {
      els.photoInput.click();
    });
  }
  // Enter sends; Shift+Enter makes a new line (and nothing while an IME is composing).
  els.message.addEventListener("keydown", function (event) {
    if (event && event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      send(event);
    }
  });
  start();
})();

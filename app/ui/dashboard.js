// AgenTack dashboard. Served from the API origin; talks only to /v1/ on that origin.
// The API key lives in one variable inside this closure, for this tab only. While the
// "keep" box is ticked (the default) it is also kept in this tab's sessionStorage, under one
// name, so a reload stays signed in; it is removed from there when the tab closes, on
// sign-out, on any 401 and when the box is unticked. Every node is
// built with createElement, textContent and setAttribute; text from the server is shown
// with textContent only. A key handed over by the sites home page ("Try it free") arrives
// in the URL fragment, which is never sent to a server; it is read once and wiped from the
// address bar and history before anything else runs.
(function () {
  "use strict";

  const KEY_FORMAT = /^ap_(trial_|kept_)?[A-Za-z0-9_-]{43}$/;
  const INVALID_KEY = "That key is invalid or was revoked.";
  const UNREACHABLE = "Could not reach the API.";
  const STORED_KEY_NAME = "agentack.dashboard.key";

  // Upload limits, mirrored from the server for fast feedback only; the server decides.
  const ALLOWED_EXTENSIONS = ["html", "css", "js", "svg", "png", "jpg", "jpeg", "webp", "gif", "avif", "ico", "txt", "json",
    "woff2", "woff", "ttf", "otf", "mp4", "webm"];
  const TEXT_EXTENSIONS = ["html", "css", "js", "svg", "txt", "json"];
  const MAX_FILES = 100;
  const MAX_FILE_BYTES = 1024 * 1024;
  const MAX_BODY_BYTES = 5 * 1024 * 1024;
  const SKIPPED_SHOWN = 50;

  // Site names (README "Site names"), mirrored from app/names.py for fast feedback only; the
  // server decides, and GET /v1/names/{name} says whether a name is free.
  const NAME_RE = /^[a-z][a-z0-9-]{1,28}[a-z0-9]$/;
  const NAME_MAX = 30;
  const NAME_RULES =
    "A site name is 3 to 30 characters: lowercase letters a-z, digits and hyphens. It starts with a " +
    "letter, ends with a letter or a digit, and has no two hyphens in a row.";
  const NAME_CHECK_DELAY_MS = 400;
  // Letters NFKD doesn't take apart into ASCII (the same table as app/names.py).
  const SPELLED_OUT = {
    "ß": "ss", "æ": "ae", "Æ": "ae", "ø": "o", "Ø": "o", "œ": "oe", "Œ": "oe", "đ": "d", "Đ": "d",
    "ł": "l", "Ł": "l", "þ": "th", "Þ": "th", "ð": "d", "Ð": "d", "ı": "i",
  };

  let apiKey = null;
  // Signed in by email (the people's /login): the API takes the HttpOnly session cookie in
  // place of a key, so there is no key in this page at all.
  let sessionMode = false;
  let lastLoadUnauthorized = false;
  let lastAuthMessage = "";
  // The files of the folder picked to publish (the request body is built when it is sent).
  let pendingPublish = null;
  // Choosing names (the publish card's Site name field, each site's Rename): only for keys
  // that may, which GET /v1/account tells (never a guest key).
  let canChooseName = false;
  // The Rename buttons of the sites shown now, shown or hidden with canChooseName.
  let renameButtons = [];
  // Unique ids for the label and descriptions of each Rename form.
  let renameForms = 0;
  let expiryTimer = null;
  let expiryTick = null;

  // The agent dashboard has two addresses for one page: /agents/login while signed out and
  // /agents/dashboard once signed in. The page names them on #signin; without them (the human
  // dashboard) the address never changes. Changing it uses replaceState, never a reload, so
  // the key never has to cross from one page to another.
  const signinSection = document.getElementById("signin");
  const LOGIN_PATH = (signinSection && signinSection.getAttribute("data-login-path")) || "";
  const DASHBOARD_PATH = (signinSection && signinSection.getAttribute("data-dashboard-path")) || "";
  // The people's page with email sign-in on: look for a session on load.
  const SESSION_LOGIN = Boolean(signinSection && signinSection.getAttribute("data-session-login") === "on");
  // The people's page (/login and /dashboard) says "account" where the agent page says "key".
  const PEOPLE = Boolean(signinSection && signinSection.getAttribute("data-words") === "people");
  // Whom "Need more sites? Contact us" names on the people's page (data-contact; may be absent).
  const CONTACT = (PEOPLE && signinSection && signinSection.getAttribute("data-contact")) || "";
  // Opened from a guest site's "Keep this site" (/dashboard#keep-help). Read here, before
  // anything moves the address to /login or /dashboard (which drops the fragment). Signed
  // out, the sign-in card's note (shown by CSS :target) explains; signed in, the note is
  // hidden with the card, so keepHelpNote() says it once in the status line instead.
  let keepHelpPending = false;
  try {
    keepHelpPending = PEOPLE && typeof location !== "undefined" && String(location.hash || "") === "#keep-help";
  } catch (err) {
    keepHelpPending = false;
  }
  const KEEP_HELP_ACCOUNT =
    "That guest site isn't in this account yet. To keep it, go back to the tab where you made it and " +
    "choose Keep my sites before your guest time ends.";
  const GUEST_ENDED = "Your guest time has ended, and its sites are gone. Try again as a guest, or sign in with your email.";
  const KEEP_HELP_GUEST = "To keep your guest sites, choose Keep my sites below before your guest time ends.";

  // Sent here from /build's sign-in card (/login?next=build, or a guest key handed back as
  // /dashboard?next=build#key=...): remembered for this tab, so the sign-in that follows, by
  // guest key, API key or email (whose link may open in another tab while this one waits),
  // goes back to /build, where the request typed there still waits in this tab. Only the
  // fixed value "build" is understood; nothing from the address becomes a URL.
  const NEXT_NAME = "agentack.next";
  const BUILD_PATH = "/build";
  try {
    if (PEOPLE && new URLSearchParams(location.search).get("next") === "build") {
      sessionStorage.setItem(NEXT_NAME, "build");
    }
  } catch (err) {
    // No storage: the sign-in just ends on the dashboard, as before.
  }

  // Sent here from /pricing's plan buttons (/login?plan=pro|scale, with &billing=annual when
  // the switch was on Annual): remembered for this tab like ?next=build, so the sign-in that
  // follows, by email, API key or keeping guest sites, ends with one note asking to send the
  // request (planChoiceNote). Only the fixed values are understood; nothing from the address
  // becomes a URL or HTML. The operator switches the account by hand: there is no checkout.
  const PLAN_NAME = "agentack.plan";
  const PLAN_WORDS = { pro: "Pro", scale: "Scale" };
  try {
    const query = new URLSearchParams(location.search);
    const plan = query.get("plan");
    if (PEOPLE && (plan === "pro" || plan === "scale")) {
      sessionStorage.setItem(PLAN_NAME, plan + ":" + (query.get("billing") === "annual" ? "annual" : "monthly"));
    }
  } catch (err) {
    // No storage: the plan buttons just lead to the sign-in.
  }

  function chosenPlan() {
    let value = null;
    try {
      value = sessionStorage.getItem(PLAN_NAME);
    } catch (err) {
      value = null;
    }
    const match = /^(pro|scale):(monthly|annual)$/.exec(value || "");
    return match ? { plan: match[1], billing: match[2] } : null;
  }

  // The note planChoiceNote shows, so sign-out can take it away.
  let planNote = null;

  function forgetPlan() {
    try {
      sessionStorage.removeItem(PLAN_NAME);
    } catch (err) {
      // Nothing was stored.
    }
  }

  function goBackToBuild() {
    let next = null;
    try {
      next = sessionStorage.getItem(NEXT_NAME);
      sessionStorage.removeItem(NEXT_NAME);
    } catch (err) {
      next = null;
    }
    if (next !== "build") {
      return false;
    }
    location.replace(BUILD_PATH);
    return true;
  }

  function showPath(path) {
    if (!path) {
      return;
    }
    if (PEOPLE && path === DASHBOARD_PATH && goBackToBuild()) {
      return;
    }
    try {
      if (location.pathname !== path) {
        history.replaceState(null, "", path);
      }
    } catch (err) {
      // The address just stays as it was; the page itself is right either way.
    }
  }

  const els = {
    signin: document.getElementById("signin"),
    form: document.getElementById("signin-form"),
    input: document.getElementById("api-key"),
    remember: document.getElementById("remember"),
    status: document.getElementById("status"),
    // Said to screen readers only: the site count, which the plan line already shows.
    quiet: document.getElementById("status-quiet"),
    // "Dashboard" and its line: only once signed in (the sign-in card has its own title).
    hero: document.getElementById("dash-hero"),
    error: document.getElementById("error"),
    sites: document.getElementById("sites"),
    heading: document.getElementById("sites-title"),
    refresh: document.getElementById("refresh"),
    signOut: document.getElementById("sign-out"),
    empty: document.getElementById("empty"),
    list: document.getElementById("site-list"),
    publishFolder: document.getElementById("publish-folder"),
    publishSummary: document.getElementById("publish-summary"),
    publishButton: document.getElementById("publish-button"),
    publishResult: document.getElementById("publish-result"),
    publishCard: document.getElementById("publish"),
    publishNameRow: document.getElementById("publish-name-row"),
    publishName: document.getElementById("publish-name"),
    publishAddress: document.getElementById("publish-address"),
    publishNameCheck: document.getElementById("publish-name-check"),
    keepRow: document.getElementById("keep-row"),
    keepSites: document.getElementById("keep-sites"),
    keepDialog: document.getElementById("keep-dialog"),
    keepForm: document.getElementById("keep-form"),
    keepEmail: document.getElementById("keep-email"),
    keepSend: document.getElementById("keep-send"),
    keepCancel: document.getElementById("keep-cancel"),
    keepStatus: document.getElementById("keep-dialog-status"),
    keepError: document.getElementById("keep-dialog-error"),
    keepTerms: document.getElementById("keep-terms"),
    keepTermsError: document.getElementById("keep-terms-error"),
    keyDetails: document.getElementById("key-signin"),
    emailStart: document.getElementById("email-start"),
    emailForm: document.getElementById("email-form"),
    emailInput: document.getElementById("email"),
    emailSubmit: document.getElementById("email-submit"),
    emailSent: document.getElementById("email-sent"),
    emailSentTo: document.getElementById("email-sent-to"),
    emailAgain: document.getElementById("email-again"),
    emailTerms: document.getElementById("email-terms"),
    emailTermsError: document.getElementById("email-terms-error"),
    plan: document.getElementById("plan"),
    expiry: document.getElementById("expiry"),
  };

  // Messages

  function say(message) {
    els.status.textContent = message;
  }

  function fail(message) {
    els.error.textContent = message;
  }

  function clearMessages() {
    say("");
    fail("");
  }

  // Once, after the first sign-in on a page opened at #keep-help (people's page only). A
  // guest key in this tab has the Keep my sites button right here; any other account doesn't
  // hold that guest site.
  function keepHelpNote(guest) {
    if (!keepHelpPending) {
      return;
    }
    keepHelpPending = false;
    say(guest ? KEEP_HELP_GUEST : KEEP_HELP_ACCOUNT);
  }

  // Requests. Every call passes a literal /v1/ or /auth/ path straight to fetch. With a key,
  // the key goes in the header and no cookie is sent; signed in by email, the session
  // cookie goes instead (same-origin only).

  function signedIn() {
    return apiKey !== null || sessionMode;
  }

  function requestOptions(method) {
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

  function uploadOptions(method, body) {
    const options = requestOptions(method);
    options.headers["Content-Type"] = "application/json";
    options.body = body;
    return options;
  }

  // Resolves to { status, body }; status 0 means the request never got an answer.
  async function settle(pending) {
    let response;
    try {
      response = await pending;
    } catch (err) {
      return { status: 0, body: null };
    }
    let body = null;
    if (response.status !== 204) {
      try {
        body = await response.json();
      } catch (err) {
        body = null;
      }
    }
    return { status: response.status, body: body };
  }

  // An expired trial key says so (and what to do next); every other 401 reads the same.
  function authFailure(result) {
    const error = result.body && result.body.error;
    if (error && error.code === "key_expired" && typeof error.message === "string" && error.message) {
      // The API's message talks about the trial key; people get the guest version.
      return PEOPLE ? GUEST_ENDED : error.message;
    }
    return INVALID_KEY;
  }

  function serverMessage(result, fallback) {
    const error = result.body && result.body.error;
    if (error && typeof error.message === "string" && error.message) {
      return error.message;
    }
    return fallback;
  }

  // The remembered key. Storage that throws (blocked, private mode, full) just means the
  // key stays in memory only, as if the box were never ticked.

  function storedKey() {
    try {
      const value = sessionStorage.getItem(STORED_KEY_NAME);
      return typeof value === "string" ? value : null;
    } catch (err) {
      return null;
    }
  }

  function storeKey(key) {
    try {
      sessionStorage.setItem(STORED_KEY_NAME, key);
    } catch (err) {
      forgetKey();
    }
  }

  function forgetKey() {
    try {
      sessionStorage.removeItem(STORED_KEY_NAME);
    } catch (err) {
      // nothing could be stored either
    }
  }

  // Signing in and out

  function showSignedOut(errorText) {
    apiKey = null;
    sessionMode = false;
    forgetKey();
    resetPublish();
    showNameField(false);
    els.list.replaceChildren();
    if (els.plan) {
      els.plan.hidden = true;
      els.plan.textContent = "";
    }
    if (planNote) {
      planNote.remove();
      planNote = null;
    }
    stopExpiry();
    els.sites.hidden = true;
    els.signin.hidden = false;
    clearMessages();
    if (errorText) {
      fail(errorText);
    }
    showPath(LOGIN_PATH);
    // A key that didn't work: show the key form, folded away behind "Try as a guest".
    if (errorText === INVALID_KEY && els.keyDetails) {
      els.keyDetails.open = true;
    }
    els.input.focus();
  }

  async function signIn(event) {
    event.preventDefault();
    const candidate = els.input.value.trim();
    els.input.value = "";
    clearMessages();
    if (!candidate) {
      fail("Enter your API key.");
      els.input.focus();
      return;
    }
    if (!KEY_FORMAT.test(candidate)) {
      showSignedOut(INVALID_KEY);
      return;
    }
    await useKey(candidate);
  }

  async function useKey(candidate, fromStorage) {
    apiKey = candidate;
    const quiet = Boolean(fromStorage && SESSION_LOGIN);
    const loaded = await loadSites(quiet);
    if (!loaded && quiet && lastLoadUnauthorized) {
      // e.g. a guest key whose sites were just kept by email: the session takes over. With
      // no session either, an expired guest key still says so ("invalid" would only confuse
      // someone whose key was just kept).
      const keyMessage = lastAuthMessage;
      apiKey = null;
      forgetKey();
      await useSession();
      if (!signedIn() && keyMessage && keyMessage !== INVALID_KEY) {
        fail(keyMessage);
      }
      return;
    }
    if (loaded) {
      if (els.remember.checked) {
        storeKey(candidate);
      } else {
        forgetKey();
      }
      els.signin.hidden = true;
      els.sites.hidden = false;
      // GA4 page event only (Clarity is off here); no key, prefix or count is sent.
      try {
        const track = window.apTrack;
        if (typeof track === "function") {
          track("dashboard_sign_in");
        }
      } catch (err) {
        // ignore
      }
      if (els.keepRow) {
        els.keepRow.hidden = candidate.indexOf("ap_trial_") !== 0;
      }
      showPath(DASHBOARD_PATH);
      keepHelpNote(candidate.indexOf("ap_trial_") === 0 && Boolean(els.keepRow));
      els.heading.focus();
    } else if (signedIn()) {
      // Not verified (network or server error): don't keep it, and show the sign-in again
      // with the message loadSites left.
      apiKey = null;
      els.signin.hidden = false;
      els.sites.hidden = true;
      els.input.focus();
    }
  }

  // Listing

  // quiet401: on a 401, return false without signing out (the caller has another way in).
  // silent: the background session check on a signed-out page; it shows nothing at all
  // unless it finds a session.
  async function loadSites(quiet401, silent) {
    lastLoadUnauthorized = false;
    if (!signedIn()) {
      return false;
    }
    if (!silent) {
      clearMessages();
      say("Loading your sites…");
    }
    els.list.setAttribute("aria-busy", "true");
    const result = await settle(fetch("/v1/sites", requestOptions("GET")));
    els.list.removeAttribute("aria-busy");
    if (result.status === 401 && quiet401) {
      lastLoadUnauthorized = true;
      lastAuthMessage = authFailure(result);
      if (!silent) {
        say("");
      }
      return false;
    }
    if (silent && result.status !== 200) {
      // No session (or no answer): the visitor stays on the sign-in, untouched.
      return false;
    }
    if (result.status === 401) {
      // A session that ended (signed out elsewhere, or 30 days unused) just shows the sign-in.
      showSignedOut(sessionMode ? "" : authFailure(result));
      return false;
    }
    if (result.status === 0) {
      say("");
      fail(UNREACHABLE);
      return false;
    }
    if (result.status !== 200 || !result.body || !Array.isArray(result.body.sites)) {
      say("");
      fail(serverMessage(result, "Could not load your sites (HTTP " + result.status + ")."));
      return false;
    }
    render(result.body.sites);
    const count = result.body.sites.length;
    const words = count === 1 ? "You have 1 site." : "You have " + count + " sites.";
    say("");
    if (els.quiet) {
      els.quiet.textContent = words;
    } else {
      say(words);
    }
    await loadPlan();
    return true;
  }

  // The key's plan: kind, usage against its limits, and how to get past them. Best effort:
  // any failure just leaves the line hidden; the site list is what matters.

  const KIND_NAMES = PEOPLE
    ? { standard: "Pro account", trial: "Signed in as a guest", kept: "Free account" }
    : { standard: "Full key", trial: "Signed in as a guest", kept: "Kept free key" };

  function usage(part, noun) {
    if (!part || typeof part.used !== "number") {
      return null;
    }
    if (typeof part.limit !== "number") {
      return null;
    }
    return part.used + " of " + part.limit + " " + noun;
  }

  async function loadPlan() {
    if (!els.plan) {
      return;
    }
    els.plan.hidden = true;
    els.plan.textContent = "";
    stopExpiry();
    const result = await settle(fetch("/v1/account", requestOptions("GET")));
    const body = result.body;
    if (result.status !== 200 || !body || typeof body.kind !== "string") {
      return;
    }
    const parts = [KIND_NAMES[body.kind] || (PEOPLE ? "Account" : "API key")];
    const sites = usage(body.sites, "sites");
    const updates = usage(body.updates, "updates");
    if (sites) {
      parts.push(sites);
    }
    if (updates) {
      parts.push(updates);
    }
    let text = parts.join(" · ") + ".";
    const nextStep = typeof body.next_step === "string" ? body.next_step : "";
    // A trial key's next step is "keep it before it expires": the countdown and the Keep
    // row below say that, so the line doesn't say it a third time.
    if (PEOPLE) {
      // The API's next_step talks about keys and the operator (the agent dashboard and the
      // MCP server use it as is); people get "Contact us" instead, for a free account always
      // and for a full one only when the API says there is a next step.
      els.plan.textContent = text;
      if (body.kind === "kept" || (body.kind !== "trial" && nextStep)) {
        appendContact(els.plan, body.kind === "kept" ? "Need more sites?" : "Need more?");
      }
    } else {
      if (body.kind !== "trial" && nextStep) {
        text += " " + nextStep;
      }
      els.plan.textContent = text;
    }
    els.plan.hidden = false;
    if (PEOPLE) {
      planChoiceNote(body);
    }
    // A guest (trial) key can't choose a name: its sites always get a random one.
    showNameField(body.kind !== "trial");
    if (typeof body.expires_in === "number" && body.expires_in >= 0) {
      startExpiry(body.expires_in);
    }
  }

  // The plan chosen on /pricing, once signed in to an account (a guest key waits until its
  // sites are kept): one note, then the choice is forgotten. "Send my request" is a mailto to
  // the contact address with the plan, the billing period and the account id; it is sent from
  // the visitor's own mail app, so it comes from their address (the page never knows the
  // account's email: GET /v1/account doesn't give it). Built from nodes and text only.
  function planChoiceNote(account) {
    // Shown once: a later reload of the plan line (after a publish) leaves it as it is.
    const choice = chosenPlan();
    if (!choice || account.kind === "trial") {
      return;
    }
    if (planNote) {
      planNote.remove();
    }
    forgetPlan();
    const note = document.createElement("p");
    planNote = note;
    note.id = "plan-choice";
    note.className = "plan-choice";
    note.setAttribute("role", "status");
    const name = PLAN_WORDS[choice.plan];
    if (choice.plan === "pro" && account.kind === "standard") {
      note.textContent = "Your account is already on Pro.";
      els.plan.after(note);
      return;
    }
    note.append("You chose " + name + " (" + choice.billing + "). We'll switch your account and email you when it's done.");
    if (CONTACT) {
      const id = typeof account.account_id === "string" ? account.account_id : "";
      const subject = "Upgrade request: " + name + " (" + choice.billing + ")";
      const lines = [
        "Please switch my AgenTack account to the " + name + " plan, billed " +
          (choice.billing === "annual" ? "yearly" : "monthly") + ".",
        "",
        "Plan: " + name,
        "Billing: " + choice.billing,
        "Account ID: " + (id || "(not shown)"),
        "Account email: the address this email is sent from (the one I sign in with).",
      ];
      const link = document.createElement("a");
      link.className = "button plan-choice-send";
      link.setAttribute(
        "href",
        "mailto:" + CONTACT + "?subject=" + encodeURIComponent(subject) + "&body=" + encodeURIComponent(lines.join("\n"))
      );
      link.textContent = "Send my request";
      note.append(" ", link);
    } else {
      note.append(" To finish, contact the operator of this AgenTack server.");
    }
    els.plan.after(note);
  }

  // " Need more sites? Contact us at <a href="mailto:…">…</a>." (or "Contact us." with no
  // address). Built from nodes and text only.
  function appendContact(node, question) {
    if (!CONTACT) {
      node.append(" " + question + " Contact us.");
      return;
    }
    const link = document.createElement("a");
    link.setAttribute("href", "mailto:" + CONTACT);
    link.textContent = CONTACT;
    node.append(" " + question + " Contact us at ", link, ".");
  }

  // The trial countdown. It counts down from the seconds the server gave, so a wrong clock
  // on this device can't skew it.

  function countdownText(left) {
    const hours = Math.floor(left / 3600);
    const minutes = Math.floor((left % 3600) / 60);
    const seconds = left % 60;
    const ss = (seconds < 10 ? "0" : "") + seconds;
    if (hours > 0) {
      return hours + ":" + (minutes < 10 ? "0" : "") + minutes + ":" + ss;
    }
    return minutes + ":" + ss;
  }

  function startExpiry(seconds) {
    if (!els.expiry) {
      return;
    }
    stopExpiry();
    const deadline = Date.now() + seconds * 1000;
    function tick() {
      const left = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      els.expiry.hidden = false;
      if (left === 0) {
        els.expiry.textContent = PEOPLE ? "Your guest time has ended." : "This free key has expired.";
        clearInterval(expiryTimer);
        expiryTimer = null;
        expiryTick = null;
        return;
      }
      els.expiry.textContent = "Expires in " + countdownText(left);
    }
    expiryTick = tick;
    tick();
    if (expiryTick !== null) {
      expiryTimer = setInterval(tick, 1000);
    }
  }

  function stopExpiry() {
    if (expiryTimer !== null) {
      clearInterval(expiryTimer);
    }
    expiryTimer = null;
    expiryTick = null;
    if (els.expiry) {
      els.expiry.hidden = true;
      els.expiry.textContent = "";
    }
  }

  // Background tabs run timers rarely; catch up as soon as the tab is shown again.
  if (typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && expiryTick !== null) {
        expiryTick();
      }
    });
  }

  function render(sites) {
    renameButtons = [];
    const items = [];
    for (const site of sites) {
      items.push(siteItem(site));
    }
    els.list.replaceChildren(...items);
    els.empty.hidden = items.length !== 0;
  }

  function safeUrl(value) {
    try {
      const url = new URL(String(value));
      if (url.protocol === "http:" || url.protocol === "https:") {
        return url.href;
      }
    } catch (err) {
      // fall through
    }
    return null;
  }

  function button(label, className) {
    const node = document.createElement("button");
    node.setAttribute("type", "button");
    node.className = className;
    node.textContent = label;
    return node;
  }

  function timeNode(label, iso) {
    const wrap = document.createElement("span");
    wrap.append(label + " ");
    const time = document.createElement("time");
    const text = typeof iso === "string" ? iso : "";
    const date = new Date(text);
    time.setAttribute("datetime", text);
    time.setAttribute("title", text);
    time.textContent = Number.isNaN(date.getTime()) ? text : date.toLocaleString();
    wrap.append(time);
    return wrap;
  }

  function siteItem(site) {
    const slug = String(site.slug);
    const item = document.createElement("li");
    item.className = "card";

    const title = document.createElement("h3");
    title.textContent = slug;
    item.append(title);

    const meta = document.createElement("p");
    meta.className = "meta";
    const version = document.createElement("span");
    version.className = "badge";
    version.textContent = "Version " + String(site.version);
    meta.append(
      version,
      " ",
      timeNode("Created", site.created_at),
      " · ",
      timeNode("updated", site.updated_at),
    );
    item.append(meta);

    const actions = document.createElement("div");
    actions.className = "actions";
    const url = safeUrl(site.url);
    if (url !== null) {
      const open = document.createElement("a");
      open.className = "button";
      open.textContent = "Open";
      open.setAttribute("href", url);
      open.setAttribute("target", "_blank");
      open.setAttribute("rel", "noopener noreferrer");
      open.setAttribute("aria-label", "Open " + slug + " in a new tab");
      actions.append(open);

      const copy = button("Copy URL", "secondary");
      copy.setAttribute("aria-label", "Copy the URL of " + slug);
      copy.addEventListener("click", function () {
        copyUrl(url, slug);
      });
      actions.append(copy);
    }
    const update = button("Update from folder", "secondary update");
    update.setAttribute("aria-label", "Update " + slug + " from a folder");
    const picker = folderInput();
    picker.addEventListener("change", function () {
      chooseUpdate(item, actions, update, picker, site);
    });
    update.addEventListener("click", function () {
      picker.click();
    });
    actions.append(update, picker);

    // Shown once GET /v1/account says this key may choose names (see showNameField).
    const rename = button("Rename", "secondary rename");
    rename.setAttribute("aria-label", "Rename " + slug);
    rename.hidden = !canChooseName;
    rename.addEventListener("click", function () {
      askRename(actions, rename, site);
    });
    renameButtons.push(rename);
    actions.append(rename);

    const remove = button("Delete", "danger");
    remove.setAttribute("aria-label", "Delete " + slug);
    remove.addEventListener("click", function () {
      askToDelete(item, actions, remove, site);
    });
    actions.append(remove);
    item.append(actions);
    return item;
  }

  function folderInput() {
    const input = document.createElement("input");
    input.setAttribute("type", "file");
    input.setAttribute("webkitdirectory", "");
    input.setAttribute("multiple", "");
    input.hidden = true;
    return input;
  }

  // Actions

  async function copyUrl(url, slug) {
    clearMessages();
    try {
      if (!navigator.clipboard || !navigator.clipboard.writeText) {
        throw new Error("no clipboard");
      }
      await navigator.clipboard.writeText(url);
      say("Copied the URL of " + slug + ".");
    } catch (err) {
      fail("Copy failed");
    }
  }

  // Two-step confirmation inside the row: its buttons are swapped for a question with
  // two buttons. Cancel puts them back and returns focus to the button that asked.
  function askInline(actions, focusBack, text, yesLabel, skipped, onYes) {
    clearMessages();
    const question = document.createElement("div");
    question.className = "actions";
    const questionText = document.createElement("p");
    questionText.className = "meta";
    questionText.textContent = text;
    question.append(questionText);
    const details = skippedDetails(skipped);
    if (details) {
      question.append(details);
    }
    const yes = button(yesLabel, "danger");
    const no = button("Cancel", "secondary");
    no.addEventListener("click", function () {
      question.replaceWith(actions);
      focusBack.focus();
    });
    yes.addEventListener("click", function () {
      yes.disabled = true;
      no.disabled = true;
      onYes();
    });
    question.append(yes, no);
    actions.replaceWith(question);
    no.focus();
  }

  function askToDelete(item, actions, deleteButton, site) {
    const text = "Delete " + String(site.slug) + "? This can't be undone.";
    askInline(actions, deleteButton, text, "Yes, delete it", [], function () {
      deleteSite(item, site);
    });
  }

  async function deleteSite(item, site) {
    const slug = String(site.slug);
    say("Deleting " + slug + "…");
    fail("");
    const result = await settle(
      fetch(`/v1/sites/${encodeURIComponent(String(site.id))}`, requestOptions("DELETE")),
    );
    if (result.status === 204) {
      const neighbour = item.nextElementSibling || item.previousElementSibling;
      item.remove();
      els.empty.hidden = els.list.children.length !== 0;
      say("Deleted " + slug + ".");
      const target = neighbour ? neighbour.querySelector("a, button") : null;
      (target || els.heading).focus();
      return;
    }
    if (result.status === 401) {
      showSignedOut(authFailure(result));
      return;
    }
    if (result.status === 404) {
      await loadSites();
      if (signedIn()) {
        say(slug + " was already gone.");
        els.heading.focus();
      }
      return;
    }
    // Put the row back as it was, then explain.
    const fresh = siteItem(site);
    item.replaceWith(fresh);
    say("");
    fail(result.status === 0 ? UNREACHABLE : serverMessage(result, "Could not delete " + slug + "."));
    const again = fresh.querySelector("button.danger");
    if (again) {
      again.focus();
    }
  }

  // Folder uploads: the chosen folder's own name is dropped from each path; hidden files
  // and files with other extensions are skipped and listed.

  function relativePath(file) {
    const full = file.webkitRelativePath || "";
    if (!full) {
      return String(file.name);
    }
    const slash = full.indexOf("/");
    return slash === -1 ? full : full.slice(slash + 1);
  }

  function extensionOf(path) {
    const name = path.slice(path.lastIndexOf("/") + 1);
    const dot = name.lastIndexOf(".");
    return dot === -1 ? "" : name.slice(dot + 1).toLowerCase();
  }

  function toBase64(bytes) {
    let binary = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(binary);
  }

  async function encodeFile(path, file) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (TEXT_EXTENSIONS.includes(extensionOf(path))) {
      try {
        const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
        return { path: path, content: text, encoding: "utf8" };
      } catch (err) {
        // not valid UTF-8: send the bytes as base64
      }
    }
    return { path: path, content: toBase64(bytes), encoding: "base64" };
  }

  // Resolves to { ok: true, body, count, skipped } or { ok: false, error, skipped }.
  async function prepareUpload(fileList) {
    const picked = [];
    const skipped = [];
    for (const file of Array.from(fileList || [])) {
      const path = relativePath(file);
      const hidden = path.split("/").some(function (segment) {
        return segment.startsWith(".");
      });
      if (hidden || !ALLOWED_EXTENSIONS.includes(extensionOf(path))) {
        skipped.push(path);
      } else {
        picked.push({ path: path, file: file });
      }
    }
    function refuse(error) {
      return { ok: false, error: error, skipped: skipped };
    }
    if (picked.length === 0) {
      return refuse("That folder has no files with an allowed extension.");
    }
    if (picked.length > MAX_FILES) {
      return refuse(picked.length + " files to upload; the limit is " + MAX_FILES + " per site.");
    }
    if (!picked.some(function (entry) { return entry.path === "index.html"; })) {
      return refuse("The folder needs an index.html at its top level.");
    }
    for (const entry of picked) {
      if (entry.file.size > MAX_FILE_BYTES) {
        return refuse(entry.path + " is larger than 1 MiB.");
      }
    }
    const files = [];
    for (const entry of picked) {
      files.push(await encodeFile(entry.path, entry.file));
    }
    const body = JSON.stringify({ files: files });
    const size = new TextEncoder().encode(body).length;
    if (size > MAX_BODY_BYTES) {
      return refuse("The upload would be " + (size / (1024 * 1024)).toFixed(1) + " MiB; the limit is 5 MiB.");
    }
    return { ok: true, body: body, files: files, count: files.length, skipped: skipped };
  }

  function skippedDetails(skipped) {
    if (!skipped || skipped.length === 0) {
      return null;
    }
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = skipped.length === 1 ? "1 file skipped" : skipped.length + " files skipped";
    const list = document.createElement("ul");
    for (const path of skipped.slice(0, SKIPPED_SHOWN)) {
      const entry = document.createElement("li");
      entry.textContent = path;
      list.append(entry);
    }
    if (skipped.length > SKIPPED_SHOWN) {
      const more = document.createElement("li");
      more.textContent = "…and " + (skipped.length - SKIPPED_SHOWN) + " more";
      list.append(more);
    }
    details.append(summary, list);
    return details;
  }

  function filesWord(count) {
    return count === 1 ? "1 file" : count + " files";
  }

  // The site name field

  function validName(name) {
    return NAME_RE.test(name) && name.indexOf("--") === -1;
  }

  // A typed name, trimmed and lowercased. Only ASCII is lowercased (like the server), so no
  // Unicode letter can turn into an ASCII one.
  function normalizedName(value) {
    const raw = String(value || "").trim();
    return /^[\x00-\x7f]*$/.test(raw) ? raw.toLowerCase() : raw;
  }

  function trimName(name, limit) {
    if (name.length <= limit) {
      return name;
    }
    let cut = name.slice(0, limit + 1);
    cut = cut.indexOf("-") === -1 ? name.slice(0, limit) : cut.slice(0, cut.lastIndexOf("-"));
    return cut.replace(/^-+|-+$/g, "");
  }

  // A name from a page title, the way app/names.py from_text makes one: ASCII where that's
  // trivial, lowercase, hyphens between words, starting at the first letter, at most 30.
  function nameFromTitle(text) {
    let s = String(text).replace(/['\u2019]/g, "");
    s = s.replace(/[ßæÆøØœŒđĐłŁþÞðÐı]/g, function (ch) {
      return SPELLED_OUT[ch];
    });
    s = s.normalize("NFKD").replace(/[^\x00-\x7f]/g, "").toLowerCase();
    s = s.replace(/[^a-z0-9]+/g, "-").replace(/^[^a-z]+/, "").replace(/-+$/, "");
    s = trimName(s, NAME_MAX);
    return validName(s) ? s : "";
  }

  const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " };

  function decodeEntities(text) {
    return text.replace(/&(#x[0-9a-f]+|#[0-9]+|[a-z]+);/gi, function (whole, ref) {
      if (ref[0] === "#") {
        const code = ref[1] === "x" || ref[1] === "X" ? parseInt(ref.slice(2), 16) : parseInt(ref.slice(1), 10);
        return code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : " ";
      }
      return Object.prototype.hasOwnProperty.call(ENTITIES, ref.toLowerCase()) ? ENTITIES[ref.toLowerCase()] : " ";
    });
  }

  // The page's <title>, or else its first <h1>, as plain text ("" if neither has a name).
  function titleOf(html) {
    for (const pattern of [/<title[^>]*>([\s\S]*?)<\/title>/i, /<h1[^>]*>([\s\S]*?)<\/h1>/i]) {
      const found = pattern.exec(html);
      if (found) {
        const text = decodeEntities(found[1].replace(/<[^>]*>/g, " ")).replace(/\s+/g, " ").trim();
        if (nameFromTitle(text)) {
          return text;
        }
      }
    }
    return "";
  }

  function addressFor(name) {
    const template = (els.publishCard && els.publishCard.getAttribute("data-address")) || "";
    return template ? template.split("<slug>").join(name) : "";
  }

  // One name field with its address line and its check line: the publish card's Site name
  // and each Rename form. The address shows at once; GET /v1/names/{name} runs after a pause,
  // and an answer for an older value is dropped. options.emptyText: the address line for an
  // empty field; options.current: the site's name now (a rename), never checked;
  // options.onChange: called whenever the value changes.
  function nameField(input, addressNode, checkNode, options) {
    let timer = null;
    let seq = 0;
    const field = {
      // The person typed in it (so a newly picked folder doesn't replace their name).
      touched: false,
      value: function () {
        return normalizedName(input.value);
      },
      cancel: function () {
        seq++;
        if (timer !== null) {
          clearTimeout(timer);
          timer = null;
        }
      },
      reset: function () {
        field.touched = false;
        field.cancel();
        input.value = "";
        field.show();
      },
      // The address line, and the rules when the value can't be a name. Nothing is fetched.
      show: function () {
        const name = field.value();
        checkNode.replaceChildren();
        if (!name) {
          addressNode.textContent = options.emptyText || "";
          return;
        }
        if (!validName(name)) {
          addressNode.textContent = "";
          checkNode.textContent = NAME_RULES;
          return;
        }
        const address = addressFor(name);
        addressNode.textContent = address ? "Address: " + address : "";
        if (name === options.current) {
          checkNode.textContent = "That's its name now.";
        }
      },
      // On every change of the value: the address at once, the check after a pause.
      schedule: function () {
        field.cancel();
        field.show();
        if (options.onChange) {
          options.onChange();
        }
        const name = field.value();
        if (!canChooseName || !signedIn() || !validName(name) || name === options.current) {
          return;
        }
        const mine = seq;
        timer = setTimeout(function () {
          timer = null;
          check(name, mine);
        }, NAME_CHECK_DELAY_MS);
      },
      edited: function () {
        // An emptied field may be filled from the next folder's title again.
        field.touched = field.value() !== "";
        field.schedule();
      },
    };

    async function check(name, mine) {
      checkNode.textContent = "Checking…";
      const result = await settle(fetch("/v1/names/" + encodeURIComponent(name), requestOptions("GET")));
      if (mine !== seq) {
        return;
      }
      checkNode.replaceChildren();
      const body = result.body;
      if (result.status === 200 && body && typeof body.available === "boolean") {
        if (body.available) {
          checkNode.textContent = "Available.";
          return;
        }
        checkNode.append("Not available.");
        const suggestion = typeof body.suggestion === "string" ? body.suggestion : "";
        if (validName(suggestion)) {
          const use = button(suggestion, "secondary suggestion");
          use.setAttribute("aria-label", "Use " + suggestion);
          use.addEventListener("click", function () {
            input.value = suggestion;
            field.touched = true;
            field.schedule();
            input.focus();
          });
          checkNode.append(" Try ", use);
        }
        return;
      }
      if (result.status !== 0 && result.status !== 401) {
        checkNode.textContent = serverMessage(result, "Could not check the name (HTTP " + result.status + ").");
      }
    }

    return field;
  }

  const publishField =
    els.publishName && els.publishAddress && els.publishNameCheck
      ? nameField(els.publishName, els.publishAddress, els.publishNameCheck, {
          emptyText: "Leave it empty to get a name from your page's title, or a random one.",
        })
      : null;

  function showNameField(on) {
    const wasOn = canChooseName;
    canChooseName = Boolean(on);
    if (els.publishNameRow) {
      els.publishNameRow.hidden = !canChooseName || publishField === null;
    }
    for (const rename of renameButtons) {
      rename.hidden = !canChooseName;
    }
    if (!canChooseName) {
      resetName();
    } else if (!wasOn && publishField) {
      publishField.show();
    }
  }

  function resetName() {
    if (publishField) {
      publishField.reset();
    }
  }

  // A newly picked folder: put its title's name in the field, unless the person typed one.
  function prefillName(files) {
    if (!canChooseName || !publishField || publishField.touched) {
      return;
    }
    const index = files.find(function (file) {
      return file.path === "index.html" && file.encoding === "utf8";
    });
    els.publishName.value = index ? nameFromTitle(titleOf(index.content)) : "";
    publishField.schedule();
  }

  // Publishing a new site

  function resetPublish() {
    pendingPublish = null;
    els.publishFolder.value = "";
    els.publishSummary.replaceChildren();
    els.publishButton.disabled = true;
  }

  async function choosePublish() {
    // Read the files first: clearing the input's value empties its file list.
    const chosen = Array.from(els.publishFolder.files || []);
    resetPublish();
    els.publishResult.replaceChildren();
    if (chosen.length === 0) {
      return;
    }
    clearMessages();
    say("Reading the folder…");
    const prepared = await prepareUpload(chosen);
    say("");
    const line = document.createElement("p");
    line.className = "meta";
    if (!prepared.ok) {
      fail(prepared.error);
      line.textContent = "Nothing to publish yet.";
    } else {
      pendingPublish = prepared.files;
      line.textContent = filesWord(prepared.count) + " ready to publish.";
      els.publishButton.disabled = false;
      prefillName(prepared.files);
    }
    els.publishSummary.append(line);
    const details = skippedDetails(prepared.skipped);
    if (details) {
      els.publishSummary.append(details);
    }
    if (!els.publishButton.disabled) {
      els.publishButton.focus();
    }
  }

  function showPublished(url) {
    els.publishResult.replaceChildren();
    const safe = safeUrl(url);
    els.publishResult.append("Published: ");
    if (safe === null) {
      els.publishResult.append(String(url));
      return;
    }
    const link = document.createElement("a");
    link.textContent = safe;
    link.setAttribute("href", safe);
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
    els.publishResult.append(link);
  }

  async function publish() {
    if (pendingPublish === null || !signedIn()) {
      return;
    }
    const request = { files: pendingPublish };
    // An empty field: the server picks the name (from the title, else a random one).
    const name = canChooseName && publishField ? publishField.value() : "";
    if (name) {
      request.name = name;
    }
    const body = JSON.stringify(request);
    els.publishButton.disabled = true;
    clearMessages();
    say("Publishing…");
    const result = await settle(fetch("/v1/sites", uploadOptions("POST", body)));
    if (result.status === 401) {
      showSignedOut(authFailure(result));
      return;
    }
    if (result.status !== 201 || !result.body) {
      say("");
      fail(result.status === 0 ? UNREACHABLE : serverMessage(result, "Could not publish (HTTP " + result.status + ")."));
      els.publishButton.disabled = false;
      return;
    }
    resetPublish();
    resetName();
    await loadSites();
    if (signedIn()) {
      showPublished(result.body.url);
      say("Published " + String(result.body.slug) + ".");
    }
  }

  // Updating a site from a folder

  async function chooseUpdate(item, actions, updateButton, picker, site) {
    const chosen = Array.from(picker.files || []);
    picker.value = "";
    if (chosen.length === 0) {
      return;
    }
    clearMessages();
    say("Reading the folder…");
    const prepared = await prepareUpload(chosen);
    say("");
    if (!prepared.ok) {
      const skippedNote = prepared.skipped.length ? " (" + filesWord(prepared.skipped.length) + " skipped)" : "";
      fail(prepared.error + skippedNote);
      updateButton.focus();
      return;
    }
    const slug = String(site.slug);
    const text = "Replace " + slug + " with " + filesWord(prepared.count) + "? An update replaces the whole site.";
    askInline(actions, updateButton, text, "Replace site", prepared.skipped, function () {
      updateSite(item, site, prepared.body);
    });
  }

  // Renaming a site (PATCH /v1/sites/{id}): a small form in place of the card's buttons, with
  // the same live address and check as the Site name field.
  function askRename(actions, renameButton, site) {
    clearMessages();
    const current = String(site.slug);
    const n = ++renameForms;
    const form = document.createElement("form");
    form.className = "rename-form";
    form.setAttribute("novalidate", "");
    const label = document.createElement("label");
    label.setAttribute("for", "rename-" + n);
    label.textContent = "New name for " + current;
    const input = document.createElement("input");
    input.id = "rename-" + n;
    input.setAttribute("id", "rename-" + n);
    input.setAttribute("type", "text");
    input.setAttribute("maxlength", "30");
    input.setAttribute("autocomplete", "off");
    input.setAttribute("autocapitalize", "none");
    input.setAttribute("spellcheck", "false");
    input.setAttribute("aria-describedby", "rename-" + n + "-address rename-" + n + "-check");
    input.value = current;
    const address = document.createElement("p");
    address.className = "hint";
    address.setAttribute("id", "rename-" + n + "-address");
    const check = document.createElement("p");
    check.className = "status";
    check.setAttribute("id", "rename-" + n + "-check");
    check.setAttribute("role", "status");
    check.setAttribute("aria-live", "polite");
    const note = document.createElement("p");
    note.className = "hint";
    note.textContent = "The old address sends visitors to the new one for 90 days.";
    const save = button("Rename", "primary");
    save.setAttribute("type", "submit");
    const cancel = button("Cancel", "secondary");
    const row = document.createElement("div");
    row.className = "actions";
    row.append(save, cancel);
    form.append(label, input, address, check, note, row);

    const field = nameField(input, address, check, {
      current: current,
      onChange: function () {
        const name = field.value();
        save.disabled = !validName(name) || name === current;
      },
    });
    input.addEventListener("input", field.edited);
    cancel.addEventListener("click", function () {
      field.cancel();
      form.replaceWith(actions);
      renameButton.focus();
    });
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (!save.disabled) {
        renameSite(site, field, [input, save, cancel]);
      }
    });
    actions.replaceWith(form);
    field.schedule();
    input.focus();
  }

  async function renameSite(site, field, controls) {
    const name = field.value();
    if (!validName(name) || name === String(site.slug) || !signedIn()) {
      return;
    }
    field.cancel();
    for (const control of controls) {
      control.disabled = true;
    }
    clearMessages();
    say("Renaming " + String(site.slug) + "…");
    const result = await settle(
      fetch(`/v1/sites/${encodeURIComponent(String(site.id))}`, uploadOptions("PATCH", JSON.stringify({ name: name }))),
    );
    if (result.status === 401) {
      showSignedOut(authFailure(result));
      return;
    }
    if (result.status === 200 && result.body) {
      await loadSites();
      if (signedIn()) {
        say("Renamed to " + String(result.body.slug) + ". The old address sends visitors here for 90 days.");
        els.heading.focus();
      }
      return;
    }
    say("");
    fail(result.status === 0 ? UNREACHABLE : serverMessage(result, "Could not rename (HTTP " + result.status + ")."));
    for (const control of controls) {
      control.disabled = false;
    }
    field.schedule();
  }

  async function updateSite(item, site, body) {
    const slug = String(site.slug);
    say("Updating " + slug + "…");
    fail("");
    const result = await settle(
      fetch(`/v1/sites/${encodeURIComponent(String(site.id))}`, uploadOptions("PUT", body)),
    );
    if (result.status === 200 && result.body) {
      await loadSites();
      if (signedIn()) {
        say("Updated " + slug + " to version " + String(result.body.version) + ".");
        els.heading.focus();
      }
      return;
    }
    if (result.status === 401) {
      showSignedOut(authFailure(result));
      return;
    }
    if (result.status === 404) {
      await loadSites();
      if (signedIn()) {
        say(slug + " was already gone.");
        els.heading.focus();
      }
      return;
    }
    const fresh = siteItem(site);
    item.replaceWith(fresh);
    say("");
    fail(result.status === 0 ? UNREACHABLE : serverMessage(result, "Could not update " + slug + "."));
    const again = fresh.querySelector("button.update");
    if (again) {
      again.focus();
    }
  }

  // "#key=ap_..." from the sites home page. Returns the key once, or "" for a fragment that
  // held something else, or null when there was no key fragment at all.
  function takeKeyFromFragment() {
    let hash = "";
    try {
      hash = typeof location === "undefined" ? "" : String(location.hash || "");
    } catch (err) {
      return null;
    }
    if (hash.indexOf("#key=") !== 0) {
      return null;
    }
    try {
      history.replaceState(null, "", location.pathname + location.search);
    } catch (err) {
      try {
        location.hash = "";
      } catch (err2) {
        // nothing more can be done; the key is still never sent anywhere
      }
    }
    let candidate = "";
    try {
      candidate = decodeURIComponent(hash.slice("#key=".length)).trim();
    } catch (err) {
      return "";
    }
    return KEY_FORMAT.test(candidate) ? candidate : "";
  }

  // A key kept from earlier in this tab signs in the same way, with one list call.
  // A key from the address or the tab means a sign-in is under way: show the sites view
  // ("Loading your sites…") at once, instead of the sign-in card until the list arrives.
  // useKey puts the sign-in back if the key doesn't work.
  function showLoading() {
    els.signin.hidden = true;
    els.sites.hidden = false;
    say("Loading your sites…");
  }

  function restore() {
    const handed = takeKeyFromFragment();
    if (handed === "") {
      showSignedOut(INVALID_KEY);
      return;
    }
    if (handed !== null) {
      showLoading();
      useKey(handed);
      return;
    }
    const remembered = storedKey();
    if (remembered === null) {
      if (SESSION_LOGIN) {
        useSession();
        return;
      }
      showPath(LOGIN_PATH);
      return;
    }
    if (!KEY_FORMAT.test(remembered)) {
      forgetKey();
      showPath(LOGIN_PATH);
      return;
    }
    els.remember.checked = true;
    showLoading();
    useKey(remembered, true);
  }

  // Email sign-in. The session lives in an HttpOnly cookie this page can't read, so the only
  // way to know is to ask: one list call with the cookie. 401 means signed out, quietly.
  async function useSession() {
    // The page shows the sign-in (no session cookie came with it): check quietly. The page
    // shows the sites view (a session cookie came, or a kept key just failed): check aloud.
    const silent = !els.signin.hidden;
    sessionMode = true;
    const loaded = await loadSites(silent, silent);
    if (!loaded && silent) {
      sessionMode = false;
      showPath(LOGIN_PATH);
      return;
    }
    if (!loaded) {
      if (sessionMode) {
        // Network or server error: stay on the sign-in, with the message loadSites showed.
        sessionMode = false;
        els.signin.hidden = false;
        els.sites.hidden = true;
      }
      showPath(LOGIN_PATH);
      return;
    }
    els.signin.hidden = true;
    els.sites.hidden = false;
    if (els.keepRow) {
      els.keepRow.hidden = true;
    }
    showPath(DASHBOARD_PATH);
    keepHelpNote(false);
    els.heading.focus();
  }

  // The forms that make an account (email sign-in, Keep my sites) carry a required "I agree
  // to the Terms of Service and Privacy Policy" box. Unticked, nothing is sent and a short
  // message shows by the box; ticked, the request says so (accepted_terms), and the server
  // checks it too.
  const TERMS_NEEDED = "Please tick the box to agree to the Terms of Service and Privacy Policy.";

  function termsAgreed(box, message) {
    const agreed = Boolean(box && box.checked);
    if (message) {
      message.textContent = agreed ? "" : TERMS_NEEDED;
    }
    if (!agreed && box) {
      box.focus();
    }
    return agreed;
  }

  function clearOnTick(box, message) {
    if (box && message) {
      box.addEventListener("change", function () {
        if (box.checked) {
          message.textContent = "";
        }
      });
    }
  }

  function showEmailForm() {
    els.emailStart.hidden = true;
    els.emailForm.hidden = false;
    els.emailInput.focus();
  }

  // The "Check your email" panel takes the form's place in the card, so it shows where the
  // person clicked instead of below the fold. The page-level line is the fallback.
  function showEmailSent(email) {
    if (!els.emailSent || !els.emailSentTo) {
      say("Check your email. Open the link in this browser: it works once, for 15 minutes.");
      return;
    }
    els.emailSentTo.textContent = email;
    els.emailForm.hidden = true;
    els.emailSent.hidden = false;
    els.emailSent.focus();
  }

  function useAnotherEmail() {
    els.emailSent.hidden = true;
    els.emailForm.hidden = false;
    els.emailInput.focus();
  }

  async function sendEmailLink(event) {
    event.preventDefault();
    const email = els.emailInput.value.trim();
    clearMessages();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s.]+$/.test(email) || email.length > 254) {
      fail("That doesn't look like an email address.");
      els.emailInput.focus();
      return;
    }
    if (!termsAgreed(els.emailTerms, els.emailTermsError)) {
      return;
    }
    els.emailSubmit.disabled = true;
    say("Sending your sign-in link…");
    const result = await settle(
      fetch("/auth/email", {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify({ email: email, accepted_terms: true }),
        cache: "no-store",
        credentials: "same-origin",
        redirect: "error",
        referrerPolicy: "no-referrer",
      }),
    );
    els.emailSubmit.disabled = false;
    if (result.status === 202) {
      say("");
      showEmailSent(email);
      return;
    }
    say("");
    fail(result.status === 0 ? UNREACHABLE : serverMessage(result, "We couldn't send the email (HTTP " + result.status + ")."));
  }

  async function signOut() {
    if (sessionMode) {
      // Ends the session on the server; the page signs out whatever the answer.
      await settle(
        fetch("/auth/logout", {
          method: "POST",
          headers: { Accept: "application/json" },
          cache: "no-store",
          credentials: "same-origin",
          redirect: "error",
          referrerPolicy: "no-referrer",
        }),
      );
    }
    showSignedOut("");
    say("Signed out.");
  }

  // "Keep my sites": a popup asks for an email; POST /auth/keep sends a link to confirm it.
  // The guest key goes in the header as always; this one request also sends this origin's
  // cookie, so the link works only in this browser. Opening the link (and clicking) moves
  // the sites into that email's account and signs this browser in to it.
  function keepSay(status, error) {
    els.keepStatus.textContent = status;
    els.keepError.textContent = error;
  }

  function openKeep() {
    if (apiKey === null || typeof els.keepDialog.showModal !== "function") {
      return;
    }
    keepSay("", "");
    if (els.keepTermsError) {
      els.keepTermsError.textContent = "";
    }
    els.keepSend.disabled = false;
    els.keepDialog.showModal();
    els.keepEmail.focus();
  }

  async function sendKeepLink(event) {
    event.preventDefault();
    const email = els.keepEmail.value.trim();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s.]+$/.test(email) || email.length > 254) {
      keepSay("", "That doesn't look like an email address.");
      els.keepEmail.focus();
      return;
    }
    keepSay("", "");
    if (!termsAgreed(els.keepTerms, els.keepTermsError)) {
      return;
    }
    if (apiKey === null) {
      return;
    }
    els.keepSend.disabled = true;
    keepSay("Sending the link…", "");
    const result = await settle(
      fetch("/auth/keep", {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json", Authorization: "Bearer " + apiKey },
        body: JSON.stringify({ email: email, accepted_terms: true }),
        cache: "no-store",
        credentials: "same-origin",
        redirect: "error",
        referrerPolicy: "no-referrer",
      }),
    );
    if (result.status === 202) {
      keepSay("Check your email. Open the link in this browser to confirm: it works once, for 15 minutes, and must be opened before your guest time runs out.", "");
      return;
    }
    els.keepSend.disabled = false;
    keepSay("", result.status === 0 ? UNREACHABLE : serverMessage(result, "We couldn't send the email (HTTP " + result.status + ")."));
  }

  clearOnTick(els.emailTerms, els.emailTermsError);
  clearOnTick(els.keepTerms, els.keepTermsError);
  if (els.keepSites && els.keepDialog && els.keepForm && els.keepEmail && els.keepSend) {
    els.keepSites.addEventListener("click", openKeep);
    els.keepForm.addEventListener("submit", sendKeepLink);
    els.keepCancel.addEventListener("click", function () {
      els.keepDialog.close();
    });
  }

  els.form.addEventListener("submit", signIn);
  els.remember.addEventListener("change", function () {
    if (!els.remember.checked) {
      forgetKey();
    }
  });
  els.publishFolder.addEventListener("change", choosePublish);
  els.publishButton.addEventListener("click", publish);
  if (publishField) {
    els.publishName.addEventListener("input", publishField.edited);
  }
  els.refresh.addEventListener("click", function () {
    loadSites();
  });
  els.signOut.addEventListener("click", signOut);
  if (els.emailStart && els.emailForm && els.emailInput && els.emailSubmit) {
    els.emailStart.addEventListener("click", showEmailForm);
    els.emailForm.addEventListener("submit", sendEmailLink);
    if (els.emailAgain && els.emailSent) {
      els.emailAgain.addEventListener("click", useAnotherEmail);
    }
  }
  // /build's card links here as /login?next=build#email or #key-signin: open that choice.
  let opened = "";
  try {
    opened = PEOPLE ? String(location.hash || "") : "";
  } catch (err) {
    opened = "";
  }
  if (opened === "#email" && els.emailStart && els.emailForm && els.emailInput && els.emailSubmit) {
    showEmailForm();
  } else if (opened === "#key-signin") {
    const details = document.getElementById("key-signin");
    if (details) {
      details.open = true;
      els.input.focus();
    }
  }
  // Waiting for an email link opened in another tab: when this tab is looked at again,
  // check once for the session, which then goes back to /build.
  if (SESSION_LOGIN && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", function () {
      let waiting = false;
      try {
        waiting = sessionStorage.getItem(NEXT_NAME) === "build";
      } catch (err) {
        waiting = false;
      }
      if (document.visibilityState === "visible" && waiting && !els.signin.hidden && !signedIn()) {
        useSession();
      }
    });
  }
  // The page's heading and the tab's title follow what is shown: the sign-in card is its own
  // page ("Sign in", the card's heading) and the sites are the dashboard. One place for it,
  // whichever of the many paths above shows or hides the sites.
  function syncTitle() {
    const signedIn = !els.sites.hidden;
    if (els.hero) {
      // One <h1>: "Dashboard" (shown, with its line) once signed in; signed out it says
      // "Sign in to AgenTack" to screen readers only, as the card carries the visible title.
      els.hero.toggleAttribute("data-signed-out", !signedIn);
      const title = document.getElementById("dash-title");
      if (title) {
        title.textContent = signedIn ? "Dashboard" : "Sign in to AgenTack";
        title.classList.toggle("visually-hidden", !signedIn);
      }
      els.hero.querySelectorAll("[data-signed-in-only]").forEach(function (el) {
        el.hidden = !signedIn;
      });
    }
    document.title = (signedIn ? "Dashboard" : "Sign in") + " · AgenTack";
  }
  if (els.sites && typeof MutationObserver === "function") {
    new MutationObserver(syncTitle).observe(els.sites, { attributes: true, attributeFilter: ["hidden"] });
    syncTitle();
  }
  restore();
})();

// Behavioural checks of app/ui/dashboard.js in a fake DOM, with plain Node (no npm packages).
//
//   node tests/js/dashboard_logic.mjs app/ui/dashboard.js
//
// Prints one PASS or FAIL line per check and a summary line, and exits 1 on any failure.
// tests/test_dashboard_logic.py runs it under pytest. Checks tagged [a] to [e] guard:
//   [a] picking a folder makes it ready to publish (the file list is read before the
//       picker is cleared);
//   [b] the key is nowhere in the page, title, storage or cookies after sign-in;
//   [c] every request omits credentials, skips the cache, refuses redirects and sends
//       no referrer;
//   [d] links to sites open in a new tab with rel="noopener noreferrer";
//   [e] a sign-in that can't be verified keeps no key.
// The "remember" checks cover the box, ticked by default: sessionStorage only, under one
// name, cleared on sign-out, on any 401 and on untick; localStorage is never touched.
// The "plan" checks cover the line that shows the key's kind, usage and next step, from
// GET /v1/account (answered by the fake fetch from its own queue).
// The "trial" checks cover free trial keys: the ap_trial_ format, the key handed over in
// the URL fragment (read once, wiped from the address bar), and the expired-key message.
// Each scenario runs the script on a fresh page; a reload is a fresh page that is handed
// the previous page's sessionStorage.
import fs from "node:fs";
import vm from "node:vm";
import { createEnvironment, makeFetch, pick, fakeFile, sizedFile } from "./fake_dom.mjs";

const SCRIPT = fs.readFileSync(process.argv[2], "utf8");
const KEY = "ap_" + "A".repeat(43);
const INVALID_KEY = "That key is invalid or was revoked.";
const UNREACHABLE = "Could not reach the API.";
const UNAUTHORIZED = { status: 401, body: { error: { code: "unauthorized", message: "invalid API key" } } };

const SITES = [
  {
    id: "11111111-1111-4111-8111-111111111111",
    slug: "aaaaaaaaaaaaaaaa",
    url: "http://aaaaaaaaaaaaaaaa.localhost:8001/",
    version: 2,
    created_at: "2026-10-22T08:00:00Z",
    updated_at: "2026-10-22T09:00:00Z",
  },
  { id: "../x?y", slug: "<img src=x onerror=alert(1)>", url: "javascript:alert(1)", version: 1, created_at: "nope", updated_at: null },
  {
    id: "33333333-3333-4333-8333-333333333333",
    slug: "cccccccccccccccc",
    url: "https://pages.example/s/cccccccccccccccc/",
    version: 5,
    created_at: "2026-10-22T10:00:00Z",
    updated_at: "2026-10-22T10:00:00Z",
  },
];

let passed = 0;
let failed = 0;

function check(label, ok, detail) {
  if (ok) {
    passed++;
  } else {
    failed++;
  }
  console.log(`${ok ? "PASS" : "FAIL"}  ${label}`);
  if (!ok && detail !== undefined) {
    console.log(`      ${typeof detail === "string" ? detail : JSON.stringify(detail)}`);
  }
}

const tick = () => new Promise((resolve) => setImmediate(resolve));
async function settle() {
  for (let i = 0; i < 20; i++) await tick();
}

// Every request from every page, and every touch of localStorage, for the checks that
// cover all of them.
const allCalls = [];
const localStorageTouches = [];

function watched(storage) {
  return new Proxy(storage, {
    get(target, name) {
      localStorageTouches.push(`get ${String(name)}`);
      return Reflect.get(target, name);
    },
    set(target, name, value) {
      localStorageTouches.push(`set ${String(name)}`);
      return Reflect.set(target, name, value);
    },
  });
}

// Storage the browser refuses to use (blocked site data, some private modes).
const refusingStorage = {
  items: new Map(),
  getItem() {
    throw new Error("SecurityError: storage is disabled");
  },
  setItem() {
    throw new Error("QuotaExceededError");
  },
  removeItem() {
    throw new Error("SecurityError: storage is disabled");
  },
};

// A fresh page with the dashboard script running in it. options.sessionStorage carries a
// tab's storage over a reload; options.replies are queued before the script runs, for the
// request it makes on load; options.storageAccessThrows makes reading the sessionStorage
// global itself throw; options.hash is the URL fragment the page opens with.
function boot(options = {}) {
  const env = createEnvironment();
  if (options.sessionStorage) env.sessionStorage = options.sessionStorage;
  const net = makeFetch();
  net.replies.push(...(options.replies || []));
  const clipboard = {
    mode: "ok",
    copied: null,
    async writeText(text) {
      if (this.mode !== "ok") throw new Error("denied");
      this.copied = text;
    },
  };
  const navigator = { clipboard };
  function fetch(url, options) {
    allCalls.push({ url, options });
    return net.fetch(url, options);
  }
  // A fake clock and interval timers, so the trial countdown can be stepped through.
  const clock = { ms: Date.UTC(2026, 10, 27, 12, 0, 0) };
  class FakeDate extends Date {
    constructor(...args) {
      super(...(args.length ? args : [clock.ms]));
    }
    static now() {
      return clock.ms;
    }
  }
  const intervals = new Map();
  const timeouts = new Map();
  let nextTimer = 1;
  const context = {
    document: env.document,
    fetch,
    Date: FakeDate,
    setInterval(fn, ms) {
      const id = nextTimer++;
      intervals.set(id, { fn, ms });
      return id;
    },
    clearInterval(id) {
      intervals.delete(id);
    },
    // One-shot timers (the site name check's pause) wait until page.runTimers().
    setTimeout(fn, ms) {
      const id = nextTimer++;
      timeouts.set(id, { fn, ms });
      return id;
    },
    clearTimeout(id) {
      timeouts.delete(id);
    },
    navigator,
    localStorage: watched(env.localStorage),
    URL,
    URLSearchParams,
    TextDecoder,
    TextEncoder,
    btoa,
    encodeURIComponent,
    decodeURIComponent,
  };
  const opened = [];
  context.window = { open: (url, target, features) => opened.push({ url, target, features }) };
  const address = { pathname: options.pathname || "/dashboard", search: options.search || "", hash: options.hash || "" };
  // options.signinPaths: the page's data-login-path / data-dashboard-path on #signin.
  if (options.signinPaths) {
    env.$("signin").setAttribute("data-login-path", options.signinPaths[0]);
    env.$("signin").setAttribute("data-dashboard-path", options.signinPaths[1]);
  }
  // options.sessionLogin: the people's page with email sign-in on.
  if (options.sessionLogin) env.$("signin").setAttribute("data-session-login", "on");
  // options.people: the people's page (/login, /dashboard), which says "account" for "key".
  if (options.people) env.$("signin").setAttribute("data-words", "people");
  // options.contact: the people's page's data-contact (whom "Contact us" names).
  if (options.contact) env.$("signin").setAttribute("data-contact", options.contact);
  // options.startSignedIn: the page the server sends with a session cookie (no sign-in flash).
  if (options.startSignedIn) {
    env.$("signin").hidden = true;
    env.$("sites").hidden = false;
  }
  const historyCalls = [];
  context.location = address;
  context.history = {
    replaceState(state, title, url) {
      historyCalls.push(url);
      address.hash = "";
      const path = String(url).split(/[?#]/)[0];
      if (path) address.pathname = path;
    },
  };
  if (options.storageAccessThrows) {
    Object.defineProperty(context, "sessionStorage", {
      get() {
        throw new Error("SecurityError: access is denied");
      },
    });
  } else {
    context.sessionStorage = env.sessionStorage;
  }
  vm.runInNewContext(SCRIPT, context);
  const page = { ...env, calls: net.calls, clipboard, navigator, address, historyCalls, opened };
  page.account = { calls: net.accountCalls, replies: net.accountReplies };
  page.names = { calls: net.namesCalls, replies: net.namesReplies };
  page.timeouts = timeouts;
  page.runTimers = () => {
    for (const [id, { fn }] of [...timeouts.entries()]) {
      timeouts.delete(id);
      fn();
    }
  };
  page.intervals = intervals;
  // Move the clock on by `seconds` and fire every running interval once, as a browser would
  // (a background tab may fire them late, so once is enough for the countdown).
  page.advance = (seconds) => {
    clock.ms += seconds * 1000;
    for (const { fn } of [...intervals.values()]) fn();
  };
  page.reply = (...replies) => net.replies.push(...replies);
  page.signIn = async (key) => {
    env.$("api-key").value = key;
    await env.$("signin-form").fire("submit");
    await settle();
  };
  page.setRemember = async (checked) => {
    env.$("remember").checked = checked;
    await env.$("remember").fire("change");
  };
  return page;
}

// Every place on the page where the key shows up. With sessionStorageAllowed, the one place
// the box is meant to put it is left out.
function keyLeaks(page, key, { sessionStorageAllowed = false } = {}) {
  const places = [];
  for (const node of page.root.walk()) {
    const where = node.id ? `#${node.id}` : `<${node.tagName.toLowerCase()}>`;
    if (node.childNodes.some((n) => typeof n === "string" && n.includes(key))) places.push(`${where} text`);
    for (const [name, value] of Object.entries(node.attributes)) {
      if (value.includes(key)) places.push(`${where} attribute ${name}`);
    }
    if (String(node.value).includes(key)) places.push(`${where} value`);
    for (const [name, value] of Object.entries(node)) {
      if (typeof value === "string" && value.includes(key)) places.push(`${where} property ${name}`);
    }
  }
  for (const [name, value] of Object.entries(page.document)) {
    if (typeof value === "string" && value.includes(key)) places.push(`document.${name}`);
  }
  const stores = [["localStorage", page.localStorage]];
  if (!sessionStorageAllowed) stores.push(["sessionStorage", page.sessionStorage]);
  for (const [label, storage] of stores) {
    for (const [k, v] of storage.items) {
      if (k.includes(key) || v.includes(key)) places.push(label);
    }
  }
  if (page.cookieWrites.some((c) => c.includes(key))) places.push("document.cookie");
  return places;
}

function carriesKey(call, key) {
  const headers = (call.options && call.options.headers) || {};
  return Object.values(headers).some((v) => String(v).includes(key));
}

function relTokens(link) {
  return ((link && link.getAttribute("rel")) || "").split(/\s+/).filter(Boolean);
}

function opensSafely(link) {
  const rel = relTokens(link);
  return Boolean(link) && link.getAttribute("target") === "_blank" && rel.includes("noopener") && rel.includes("noreferrer");
}

function describeLink(link) {
  return link ? { href: link.getAttribute("href"), target: link.getAttribute("target"), rel: link.getAttribute("rel") } : "no link";
}

function bodyOf(call) {
  try {
    return JSON.parse(call.options.body);
  } catch (err) {
    return null;
  }
}

const enc = new TextEncoder();
const textFile = (relativePath, text) => fakeFile(relativePath, enc.encode(text));

// Scenarios

const TRIAL_KEY = "ap_trial_" + "T".repeat(43);
const EXPIRED = {
  status: 401,
  body: { error: { code: "key_expired", message: "Trial key expired. Create a new one or keep your site (coming soon)." } },
};

async function trialKeyFromFragment() {
  const page = boot({ hash: "#key=" + encodeURIComponent(TRIAL_KEY), replies: [{ status: 200, body: { sites: [] } }] });
  await settle();
  const $ = page.$;
  check("trial: a key in the fragment signs in with one list call", page.calls.length === 1 && carriesKey(page.calls[0], TRIAL_KEY));
  check("trial: the fragment is wiped from the address bar", page.address.hash === "" && page.historyCalls[0] === "/dashboard");
  check("trial: signed in, the sites list shows", $("sites").hidden === false && $("signin").hidden === true);
  check(
    "trial: the handed-over key is kept in this tab, so a reload stays signed in",
    stored(page).length === 1 && stored(page)[0][1] === TRIAL_KEY,
  );
  check("trial: [b] the handed-over key is nowhere in the page, cookies or localStorage", keyLeaks(page, TRIAL_KEY, { sessionStorageAllowed: true }).length === 0, keyLeaks(page, TRIAL_KEY, { sessionStorageAllowed: true }));
}

async function keepButton() {
  const page = boot();
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(TRIAL_KEY);
  check("keep: a trial key shows the Keep my sites row", page.$("keep-row").hidden === false);
  await page.$("keep-sites").fire("click");
  check("keep: the button opens the Keep your sites popup", page.$("keep-dialog").open === true && page.opened.length === 0);
  page.$("keep-email").value = "nope";
  await page.$("keep-form").fire("submit");
  await settle();
  check("keep: a bad address is refused without a request", page.calls.length === 1 && page.$("keep-dialog-error").textContent === "That doesn't look like an email address.");
  page.$("keep-email").value = " me@example.org ";
  // The "I agree" box is required: unticked, nothing is sent and the message shows by it.
  await page.$("keep-form").fire("submit");
  await settle();
  check(
    "keep: unticked, the I agree box blocks sending and says why, by the box",
    page.calls.length === 1 &&
      page.$("keep-terms-error").textContent === "Please tick the box to agree to the Terms of Service and Privacy Policy." &&
      page.$("keep-dialog-error").textContent === "",
  );
  page.$("keep-terms").checked = true;
  await page.$("keep-terms").fire("change");
  check("keep: ticking the box clears its message", page.$("keep-terms-error").textContent === "");
  page.reply({ status: 202, body: { status: "sent" } });
  await page.$("keep-form").fire("submit");
  await settle();
  const sent = page.calls[page.calls.length - 1];
  check(
    "keep: the email goes to POST /auth/keep with the guest key and this origin's cookie",
    sent.url === "/auth/keep" && sent.options.method === "POST" && sent.options.credentials === "same-origin" &&
      sent.options.headers.Authorization === "Bearer " + TRIAL_KEY && JSON.parse(sent.options.body).email === "me@example.org",
  );
  check("keep: ticked, the request says accepted_terms: true", JSON.parse(sent.options.body).accepted_terms === true);
  check(
    "keep: then it says to confirm in this browser, before the guest time runs out",
    page.$("keep-dialog-status").textContent.startsWith("Check your email. Open the link in this browser to confirm") &&
      page.$("keep-send").disabled === true,
  );
  await page.$("keep-cancel").fire("click");
  check("keep: Close closes the popup", page.$("keep-dialog").open === false);
  check("keep: [b] the key is still nowhere in the page", keyLeaks(page, TRIAL_KEY, { sessionStorageAllowed: true }).length === 0, keyLeaks(page, TRIAL_KEY, { sessionStorageAllowed: true }));

  // After the link is confirmed, the tab's guest key is revoked: on the people's page a
  // reload quietly moves to the new email session instead of saying "invalid key".
  const stored = boot();
  stored.sessionStorage.setItem("agentack.dashboard.key", TRIAL_KEY);
  const after = boot({
    ...PEOPLE,
    sessionStorage: stored.sessionStorage,
    replies: [UNAUTHORIZED, { status: 200, body: { sites: [SITES[0]] } }],
  });
  await settle();
  check(
    "keep: a revoked guest key in the tab gives way to the email session, quietly",
    signedIn(after) && after.calls.length === 2 && carriesKey(after.calls[0], TRIAL_KEY) &&
      !("Authorization" in after.calls[1].options.headers) && after.$("error").textContent === "" &&
      after.sessionStorage.items.size === 0 && after.address.pathname === "/dashboard",
  );

  const standard = boot();
  standard.reply({ status: 200, body: { sites: [] } });
  await standard.signIn(KEY);
  check("keep: a standard key doesn't see the row", standard.$("keep-row").hidden === true);
  const kept = boot();
  kept.reply({ status: 200, body: { sites: [] } });
  await kept.signIn("ap_kept_" + "K".repeat(43));
  check("keep: a kept key signs in and doesn't see the row", kept.$("sites").hidden === false && kept.$("keep-row").hidden === true);
}

async function trialBadFragment() {
  const page = boot({ hash: "#key=nope" });
  await settle();
  check("trial: a fragment without a valid key sends nothing", page.calls.length === 0);
  check("trial: and says the key is invalid", page.$("error").textContent === INVALID_KEY);
  check("trial: and is wiped too", page.address.hash === "");
}

async function trialKeyTypedAndExpired() {
  const page = boot();
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(TRIAL_KEY);
  check("trial: a pasted ap_trial_ key is accepted", page.calls.length === 1 && page.$("sites").hidden === false);
  page.reply(EXPIRED);
  await page.$("refresh").fire("click");
  await settle();
  check("trial: an expired key signs out with the server's expiry message", page.$("signin").hidden === false && page.$("error").textContent === EXPIRED.body.error.message);
  page.reply(UNAUTHORIZED);
  await page.signIn(KEY);
  check("trial: a plain 401 still reads as invalid or revoked", page.$("error").textContent === INVALID_KEY);
}

async function signInListCopyDelete() {
  const page = boot();
  const { $, document } = page;

  await page.signIn("not-a-key");
  check(
    "a malformed key sends no request, says it's invalid and focuses the input",
    page.calls.length === 0 && $("error").textContent === INVALID_KEY && document.activeElement === $("api-key"),
  );
  check("the key input is cleared after a sign-in attempt", $("api-key").value === "");

  page.reply(UNAUTHORIZED);
  await page.signIn(KEY);
  check(
    "401 on sign-in: invalid-key message, list hidden, focus on the input",
    $("error").textContent === INVALID_KEY && $("sites").hidden && document.activeElement === $("api-key"),
  );
  check(
    "sign-in sends GET /v1/sites with the bearer key",
    page.calls[0].url === "/v1/sites" && page.calls[0].options.method === "GET" && page.calls[0].options.headers.Authorization === "Bearer " + KEY,
  );
  await $("refresh").fire("click");
  await settle();
  check("after a 401 the key is gone: Refresh sends nothing", page.calls.length === 1);

  page.reply({ status: 200, body: { sites: SITES } });
  await page.signIn(KEY);
  const items = $("site-list").children;
  check(
    "signed in: list shown, sign-in hidden, focus on the list heading",
    !$("sites").hidden && $("signin").hidden && document.activeElement === $("sites-title"),
  );
  const leaks = keyLeaks(page, KEY, { sessionStorageAllowed: true });
  check(
    "[b] after sign-in the key is in no element's text, attribute or value, nor the title, cookies or localStorage",
    leaks.length === 0,
    "key found in: " + leaks.join(", "),
  );
  check("status counts the sites", $("status").textContent === "You have 3 sites.");
  check("three rows, slugs shown as text", items.length === 3 && items[1].querySelector("h3").textContent === SITES[1].slug);
  check("no element is created from a hostile slug", ![...page.root.walk()].some((n) => n.tagName === "IMG"));
  const badge = items[0].querySelector("span.badge");
  check("each row shows its version as a badge", badge !== null && badge.textContent === "Version 2" && items[0].children[1].className === "meta");
  const open = items[0].querySelector("a");
  check("the Open link points at the site's URL", open !== null && open.getAttribute("href") === SITES[0].url);
  check("[d] the Open link opens a new tab with rel noopener and noreferrer", opensSafely(open), describeLink(open));
  const buttons = [...items[1].walk()].filter((n) => n.tagName === "BUTTON").map((n) => n.textContent);
  check("a javascript: URL gets no Open link and no Copy button", items[1].querySelector("a") === null && buttons.join("|") === "Update from folder|Rename|Delete");
  const renameHidden = [...items[0].walk()].find((n) => n.tagName === "BUTTON" && n.textContent === "Rename");
  check("Rename stays hidden until /v1/account says the key may choose names", renameHidden && renameHidden.hidden === true);
  const time = [...items[0].walk()].find((n) => n.tagName === "TIME");
  check(
    "times: ISO in title and datetime, local time as text",
    time.getAttribute("title") === SITES[0].created_at &&
      time.getAttribute("datetime") === SITES[0].created_at &&
      time.textContent === new Date(SITES[0].created_at).toLocaleString(),
  );

  const copy = items[0].querySelector("button.secondary");
  await copy.fire("click");
  await settle();
  check("Copy URL copies the URL and says so", page.clipboard.copied === SITES[0].url && $("status").textContent === "Copied the URL of aaaaaaaaaaaaaaaa.");
  page.clipboard.mode = "deny";
  await copy.fire("click");
  await settle();
  check("a refused clipboard says 'Copy failed'", $("error").textContent === "Copy failed");
  page.navigator.clipboard = undefined;
  await copy.fire("click");
  await settle();
  check("no clipboard API says 'Copy failed'", $("error").textContent === "Copy failed");
  page.navigator.clipboard = page.clipboard;
  page.clipboard.mode = "ok";

  const del = items[0].querySelector("button.danger");
  await del.fire("click");
  const ask = items[0].children[2];
  check(
    "Delete asks inline and focuses Cancel",
    ask.textContent.startsWith("Delete aaaaaaaaaaaaaaaa? This can't be undone.") && document.activeElement.textContent === "Cancel",
  );
  await document.activeElement.fire("click");
  check("Cancel restores the buttons and focuses Delete", items[0].children[2].querySelector("button.danger") === del && document.activeElement === del);

  const before = page.calls.length;
  await del.fire("click");
  page.reply({ status: 500, body: { error: { code: "internal_error", message: "<b>boom</b>" } } });
  await items[0].children[2].querySelector("button.danger").fire("click");
  await settle();
  check(
    "DELETE goes to /v1/sites/<id>",
    page.calls[before].url === "/v1/sites/11111111-1111-4111-8111-111111111111" && page.calls[before].options.method === "DELETE",
  );
  check(
    "a server error is shown as plain text, the row is restored and Delete focused",
    $("error").textContent === "<b>boom</b>" && $("site-list").children[0].querySelector("button.danger") === document.activeElement,
  );

  const second = $("site-list").children[1];
  await second.querySelector("button.danger").fire("click");
  page.reply({ status: 404, body: { error: { code: "not_found", message: "not found" } } }, { status: 200, body: { sites: [SITES[0], SITES[2]] } });
  await second.children[2].querySelector("button.danger").fire("click");
  await settle();
  check("an odd site id is URL-encoded", page.calls[page.calls.length - 2].url === "/v1/sites/..%2Fx%3Fy");
  check(
    "404 on delete refreshes the list, says 'already gone', focuses the heading",
    page.calls[page.calls.length - 1].url === "/v1/sites" &&
      $("status").textContent.endsWith("was already gone.") &&
      document.activeElement === $("sites-title") &&
      $("site-list").children.length === 2,
  );

  const first = $("site-list").children[0];
  await first.querySelector("button.danger").fire("click");
  page.reply({ status: 204 });
  await first.children[2].querySelector("button.danger").fire("click");
  await settle();
  check(
    "204 removes the row and focuses the next row's first control",
    $("site-list").children.length === 1 &&
      document.activeElement === $("site-list").children[0].querySelector("a, button") &&
      $("status").textContent === "Deleted aaaaaaaaaaaaaaaa.",
  );

  const last = $("site-list").children[0];
  await last.querySelector("button.danger").fire("click");
  page.reply({ status: 204 });
  await last.children[2].querySelector("button.danger").fire("click");
  await settle();
  check(
    "deleting the last site shows the empty state and focuses the heading",
    $("site-list").children.length === 0 && !$("empty").hidden && document.activeElement === $("sites-title"),
  );

  page.reply({ status: 200, body: { sites: [SITES[0]] } });
  await $("refresh").fire("click");
  await settle();
  const only = $("site-list").children[0];
  await only.querySelector("button.danger").fire("click");
  page.reply(UNAUTHORIZED);
  await only.children[2].querySelector("button.danger").fire("click");
  await settle();
  check(
    "401 during delete signs out with the invalid-key message",
    $("sites").hidden && $("error").textContent === INVALID_KEY && $("site-list").children.length === 0,
  );

  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(KEY);
  check("an empty account shows the empty state", !$("empty").hidden && $("status").textContent === "You have 0 sites.");
  await $("sign-out").fire("click");
  await settle();
  const count = page.calls.length;
  await $("refresh").fire("click");
  await settle();
  check(
    "sign out: list hidden, 'Signed out.', focus on the input, Refresh sends nothing",
    $("sites").hidden && $("status").textContent === "Signed out." && document.activeElement === $("api-key") && page.calls.length === count,
  );
  const leaksAfter = keyLeaks(page, KEY, { sessionStorageAllowed: true });
  check("[b] the key is nowhere on the page after copy, delete and sign-out", leaksAfter.length === 0, "key found in: " + leaksAfter.join(", "));
}

async function publishAndUpdateFromFolders() {
  const page = boot();
  const { $, document } = page;
  const folder = $("publish-folder");
  const summary = () => $("publish-summary").textContent;
  const choose = async (files) => {
    await pick(folder, files);
    await settle();
  };

  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(KEY);
  check("signed in with no sites", !$("sites").hidden && !$("empty").hidden);

  const png = new Uint8Array(70000).map((_, i) => (i * 7 + 3) % 256);
  const bom = new Uint8Array([0xef, 0xbb, 0xbf, ...enc.encode("body{}")]);
  const badUtf8 = new Uint8Array([0x7b, 0xff, 0xfe, 0x7d]);
  await choose([
    textFile("my-site/index.html", "<h1>Hi é</h1>"),
    fakeFile("my-site/css/a.css", bom),
    fakeFile("my-site/img/logo.png", png),
    fakeFile("my-site/data.json", badUtf8),
    textFile("my-site/.DS_Store", "x"),
    textFile("my-site/.git/config", "x"),
    textFile("my-site/notes.md", "x"),
    textFile("my-site/README", "x"),
  ]);
  check(
    "[a] picking a folder enables Publish and shows '4 files ready'",
    !$("publish-button").disabled && summary().startsWith("4 files ready to publish."),
    { publishDisabled: $("publish-button").disabled, summary: summary(), error: $("error").textContent },
  );
  check("Publish is focused and the skipped count is shown", document.activeElement === $("publish-button") && summary().includes("4 files skipped"));
  for (const path of [".DS_Store", ".git/config", "notes.md", "README"]) {
    check(`the skipped list shows ${path}`, summary().includes(path));
  }
  check("picking a folder sends nothing", page.calls.length === 1);

  const published = { id: "44444444-4444-4444-8444-444444444444", slug: "dddddddddddddddd", url: "http://dddddddddddddddd.localhost:8001/", version: 1 };
  page.reply(
    { status: 201, body: published },
    { status: 200, body: { sites: [{ ...published, created_at: "2026-10-22T08:00:00Z", updated_at: "2026-10-22T08:00:00Z" }] } },
  );
  await $("publish-button").fire("click");
  await settle();
  const post = page.calls[1];
  const sent = post ? bodyOf(post) : null;
  check(
    "Publish sends POST /v1/sites with JSON and the bearer key",
    Boolean(post) &&
      post.url === "/v1/sites" &&
      post.options.method === "POST" &&
      post.options.headers["Content-Type"] === "application/json" &&
      post.options.headers.Authorization === "Bearer " + KEY,
  );
  const files = (sent && sent.files) || [];
  check("the folder's own name is dropped from paths", JSON.stringify(files.map((f) => f.path)) === JSON.stringify(["index.html", "css/a.css", "img/logo.png", "data.json"]));
  check("HTML goes as utf8, exact text", files[0] && files[0].encoding === "utf8" && files[0].content === "<h1>Hi é</h1>");
  check("a BOM is kept in a utf8 text file", files[1] && files[1].encoding === "utf8" && files[1].content === "﻿body{}");
  check(
    "binary goes as base64, byte-exact, across more than one 32 KiB chunk",
    files[2] && files[2].encoding === "base64" && files[2].content === Buffer.from(png).toString("base64"),
  );
  check(
    "invalid UTF-8 with a text extension falls back to base64",
    files[3] && files[3].encoding === "base64" && files[3].content === Buffer.from(badUtf8).toString("base64"),
  );
  const link = $("publish-result").querySelector("a");
  check("success shows the API's URL as a link", $("publish-result").textContent === "Published: " + published.url && link !== null && link.getAttribute("href") === published.url);
  check("[d] the 'Published:' link opens a new tab with rel noopener and noreferrer", opensSafely(link), describeLink(link));
  check(
    "after publishing: list refreshed, status says published, picker cleared, Publish disabled",
    page.calls[2] !== undefined &&
      page.calls[2].url === "/v1/sites" &&
      $("status").textContent === "Published dddddddddddddddd." &&
      folder.value === "" &&
      folder.files.length === 0 &&
      $("publish-button").disabled,
  );

  // Client-side limits: none of these sends a request.
  const sentBefore = page.calls.length;
  const refused = async (label, files, message) => {
    await choose(files);
    check(
      label,
      $("error").textContent === message && $("publish-button").disabled && page.calls.length === sentBefore,
      { error: $("error").textContent, publishDisabled: $("publish-button").disabled, requests: page.calls.length - sentBefore },
    );
  };
  await refused("refused: no index.html at the top", [textFile("s/sub/index.html", "x"), textFile("s/a.css", "x")], "The folder needs an index.html at its top level.");
  await refused(
    "refused: 101 files",
    [textFile("s/index.html", "x"), ...Array.from({ length: 100 }, (_, i) => textFile(`s/f${i}.txt`, "x"))],
    "101 files to upload; the limit is 100 per site.",
  );
  await refused("refused: a file over 1 MiB", [textFile("s/index.html", "x"), sizedFile("s/big.png", 1024 * 1024 + 1)], "big.png is larger than 1 MiB.");
  await refused(
    "refused: a body over 5 MiB once encoded",
    [textFile("s/index.html", "x"), ...Array.from({ length: 5 }, (_, i) => sizedFile(`s/p${i}.png`, 1000000))],
    "The upload would be 6.4 MiB; the limit is 5 MiB.",
  );
  await refused("refused: only skipped files", [textFile("s/.env", "x"), textFile("s/a.md", "x")], "That folder has no files with an allowed extension.");
  check("skipped files are listed even when refused", summary().includes("2 files skipped") && summary().includes(".env"));
  await choose([fakeFile("", enc.encode("x"), "index.html")]);
  check("a plain file pick (no folder path) uses the file name", summary().startsWith("1 file ready to publish."), { summary: summary() });

  page.reply({ status: 422, body: { error: { code: "site_limit_reached", message: "this key already owns 10 sites" } } });
  await $("publish-button").fire("click");
  await settle();
  check("a server error on publish is shown as text and Publish is enabled again", $("error").textContent === "this key already owns 10 sites" && !$("publish-button").disabled);

  const row = $("site-list").children[0];
  if (!row) {
    check("the published site has a row to update", false, "the list is empty");
  } else {
    const update = row.querySelector("button.update");
    const picker = [...row.walk()].find((n) => n.tagName === "INPUT");
    check(
      "a row has an Update button and a hidden folder picker",
      update && picker && picker.hidden && picker.getAttribute("webkitdirectory") === "" && picker.getAttribute("type") === "file",
    );
    await update.fire("click");
    check("Update opens the picker", picker.clicks === 1);
    await pick(picker, [textFile("v2/index.html", "<h1>v2</h1>"), textFile("v2/.hidden.txt", "x")]);
    await settle();
    check(
      "Update asks inline before replacing, lists skipped files, focuses Cancel",
      row.children[2].textContent.startsWith("Replace dddddddddddddddd with 1 file? An update replaces the whole site.1 file skipped") &&
        document.activeElement.textContent === "Cancel",
      row.children[2].textContent,
    );
    check("the row's picker is cleared once read", picker.value === "" && picker.files.length === 0);
    await document.activeElement.fire("click");
    check("Cancel restores the row and focuses Update", row.children[2].querySelector("button.update") === update && document.activeElement === update);

    await pick(picker, [textFile("v2/index.html", "<h1>v2</h1>")]);
    await settle();
    page.reply({ status: 200, body: { ...published, version: 2 } }, { status: 200, body: { sites: [] } });
    await row.children[2].querySelector("button.danger").fire("click");
    await settle();
    const put = page.calls[page.calls.length - 2];
    const putBody = bodyOf(put);
    check(
      "Replace sends PUT /v1/sites/<id> with the new files",
      put.url === "/v1/sites/" + published.id && put.options.method === "PUT" && putBody !== null && putBody.files[0].content === "<h1>v2</h1>",
    );
    check("update success says the new version and focuses the heading", $("status").textContent === "Updated dddddddddddddddd to version 2." && document.activeElement === $("sites-title"));
  }

  const leaks = keyLeaks(page, KEY, { sessionStorageAllowed: true });
  check("[b] the key is nowhere on the page after publishing and updating", leaks.length === 0, "key found in: " + leaks.join(", "));
}

async function unverifiedSignIn(what, reply, message) {
  const page = boot();
  const { $ } = page;
  page.reply(reply);
  await page.signIn(KEY);
  check(
    `sign-in that gets ${what} stays signed out and says why`,
    $("error").textContent === message && !$("signin").hidden && $("sites").hidden,
    $("error").textContent,
  );
  const mark = page.calls.length;
  await $("refresh").fire("click");
  await settle();
  await $("publish-button").fire("click");
  await settle();
  const later = page.calls.slice(mark);
  check(
    `[e] after ${what} on sign-in, the next action (Refresh) sends no request carrying the old key`,
    !later.some((call) => carriesKey(call, KEY)),
    later.map((call) => `${call.options.method} ${call.url} with the old key`).join(", "),
  );
}

// The plan line

async function planLine() {
  const page = boot();
  const plan = page.$("plan");
  page.account.replies.push({
    status: 200,
    body: {
      kind: "kept",
      expires_at: null,
      sites: { used: 3, limit: 3 },
      updates: { used: 4, limit: 10 },
      next_step: "This key has the free-trial limits. To have them lifted, email help@example.org.",
    },
  });
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(KEY);
  check(
    "plan: a kept key shows its kind, usage and whom to ask",
    !plan.hidden && plan.textContent === "Kept free key · 3 of 3 sites · 4 of 10 updates. This key has the free-trial limits. To have them lifted, email help@example.org.",
    plan.textContent,
  );
  check("plan: the account request carries the key", page.account.calls.length === 1 && carriesKey(page.account.calls[0], KEY));

  // Refresh: a full key with no update limit and no next step; server text stays text.
  page.account.replies.push({
    status: 200,
    body: { kind: "standard", sites: { used: 1, limit: 10 }, updates: { used: 7, limit: null }, next_step: null },
  });
  page.reply({ status: 200, body: { sites: [SITES[0]] } });
  await page.$("refresh").fire("click");
  await settle();
  check("plan: a full key shows only what is limited", !plan.hidden && plan.textContent === "Full key · 1 of 10 sites.", plan.textContent);

  page.account.replies.push({ status: 200, body: { kind: "kept", sites: { used: 0, limit: 3 }, next_step: "<img src=x onerror=alert(1)>" } });
  page.reply({ status: 200, body: { sites: [] } });
  await page.$("refresh").fire("click");
  await settle();
  check(
    "plan: server text is shown as text, never as markup",
    plan.childNodes.every((n) => typeof n === "string") && plan.textContent.endsWith("<img src=x onerror=alert(1)>"),
  );

  // The account call fails: the line is hidden, the list and its message are unaffected.
  page.account.replies.push({ status: 500, body: { error: { code: "internal_error", message: "internal error" } } });
  page.reply({ status: 200, body: { sites: [SITES[0]] } });
  await page.$("refresh").fire("click");
  await settle();
  check(
    "plan: a failed account request hides the line and shows no error",
    plan.hidden && plan.textContent === "" && page.$("error").textContent === "" && page.$("status").textContent === "You have 1 site.",
  );

  page.account.replies.push({ status: 200, body: { kind: "trial", sites: { used: 1, limit: 3 }, updates: { used: 0, limit: 10 } } });
  page.reply({ status: 200, body: { sites: [SITES[0]] } });
  await page.$("refresh").fire("click");
  await settle();
  await page.$("sign-out").fire("click");
  await settle();
  check("plan: signing out hides and clears the line", plan.hidden && plan.textContent === "");
}

async function keyFormFoldsAway() {
  const page = boot();
  check("guest: the API key form starts folded away", page.$("key-signin").open === false);
  const typo = boot();
  await typo.signIn("not-a-key");
  check(
    "guest: a key that doesn't work opens the key form and says so",
    typo.$("key-signin").open === true && typo.$("error").textContent === INVALID_KEY,
  );
}

// Email sign-in: the session is an HttpOnly cookie the page never sees.
const PEOPLE = { pathname: "/login", signinPaths: ["/login", "/dashboard"], sessionLogin: true };
const NO_SESSION = { status: 401, body: { error: { code: "unauthorized", message: "missing API key" } } };

async function emailSession() {
  const page = boot({ ...PEOPLE, replies: [{ status: 200, body: { sites: [SITES[0]] } }] });
  await settle();
  const first = page.calls[0];
  check(
    "email: a live session signs in by itself with one cookie list call and no key",
    signedIn(page) && page.calls.length === 1 && first.url === "/v1/sites" &&
      !("Authorization" in first.options.headers) && first.options.credentials === "same-origin",
  );
  check("email: signed in by session, the address is /dashboard and nothing is stored", page.address.pathname === "/dashboard" && page.sessionStorage.items.size === 0);
  check("email: a session user doesn't see the trial Keep row", page.$("keep-row").hidden === true);
  page.reply({ status: 204 });
  await page.$("sign-out").fire("click");
  await settle();
  const out = page.calls[page.calls.length - 1];
  check(
    "email: signing out ends the session on the server",
    out.url === "/auth/logout" && out.options.method === "POST" && out.options.credentials === "same-origin" &&
      !signedIn(page) && page.address.pathname === "/login",
  );

  // The server's signed-in start: a live session keeps it; a dead one shows the sign-in.
  const started = boot({ ...PEOPLE, startSignedIn: true, replies: [{ status: 200, body: { sites: [] } }] });
  await settle();
  check("email: a page that starts signed in stays so with a live session", signedIn(started) && started.$("signin").hidden === true);
  const ended = boot({ ...PEOPLE, startSignedIn: true, replies: [NO_SESSION] });
  await settle();
  check(
    "email: a page that starts signed in shows the sign-in when the session has ended",
    !signedIn(ended) && ended.$("signin").hidden === false && ended.$("sites").hidden === true && ended.$("error").textContent === "",
  );

  // No session: the sign-in shows, with no error.
  const none = boot({ ...PEOPLE, replies: [NO_SESSION] });
  await settle();
  check(
    "email: without a session the sign-in shows quietly",
    !signedIn(none) && none.$("error").textContent === "" && none.$("status").textContent === "" && none.address.pathname === "/login",
  );

  // A key kept in the tab comes first: no cookie call.
  const keyed = boot({ ...PEOPLE, sessionStorage: page.sessionStorage });
  keyed.sessionStorage.setItem("agentack.dashboard.key", KEY);
  const withKey = boot({ ...PEOPLE, sessionStorage: keyed.sessionStorage, replies: [{ status: 200, body: { sites: [] } }] });
  await settle();
  check("email: a key kept in the tab is used before any session", withKey.calls.length === 1 && carriesKey(withKey.calls[0], KEY));

  // The agent page never looks for a session.
  const agent = boot({ pathname: "/agents/login", signinPaths: ["/agents/login", "/agents/dashboard"] });
  await settle();
  check("email: the agent page sends nothing on load", agent.calls.length === 0);
}

async function emailLink() {
  const page = boot({ ...PEOPLE, replies: [NO_SESSION] });
  await settle();
  await page.$("email-start").fire("click");
  check("email: Continue with email shows the email field", page.$("email-form").hidden === false && page.$("email-start").hidden === true);
  page.$("email").value = "not-an-email";
  await page.$("email-form").fire("submit");
  await settle();
  check("email: a bad address is refused without a request", page.calls.length === 1 && page.$("error").textContent === "That doesn't look like an email address.");
  page.$("email").value = " Me@Example.org ";
  // Signing in by email makes the account the first time: the "I agree" box is required.
  await page.$("email-form").fire("submit");
  await settle();
  check(
    "email: unticked, the I agree box blocks sending and says why, by the box",
    page.calls.length === 1 &&
      page.$("email-terms-error").textContent === "Please tick the box to agree to the Terms of Service and Privacy Policy." &&
      page.$("error").textContent === "" && page.$("email-submit").disabled === false,
  );
  page.$("email-terms").checked = true;
  await page.$("email-terms").fire("change");
  check("email: ticking the box clears its message", page.$("email-terms-error").textContent === "");
  page.reply({ status: 202, body: { status: "sent" } });
  await page.$("email-form").fire("submit");
  await settle();
  const sent = page.calls[page.calls.length - 1];
  check(
    "email: ticked, the request says accepted_terms: true, and nothing else is added",
    JSON.parse(sent.options.body).accepted_terms === true && Object.keys(JSON.parse(sent.options.body)).sort().join() === "accepted_terms,email",
  );
  check(
    "email: the address goes to POST /auth/email as JSON, with the browser's cookie",
    sent.url === "/auth/email" && sent.options.method === "POST" && sent.options.credentials === "same-origin" &&
      JSON.parse(sent.options.body).email === "Me@Example.org" && !("Authorization" in sent.options.headers),
  );
  check(
    "email: then the card says to check the inbox, in place of the form, with the address",
    page.$("email-sent").hidden === false && page.$("email-form").hidden === true &&
      page.$("email-sent-to").textContent === "Me@Example.org" && page.$("status").textContent === "" &&
      page.document.activeElement === page.$("email-sent"),
  );
  await page.$("email-again").fire("click");
  check(
    "email: Use a different email brings the form back",
    page.$("email-sent").hidden === true && page.$("email-form").hidden === false && page.document.activeElement === page.$("email"),
  );
  page.reply({ status: 429, body: { error: { code: "rate_limited", message: "Too many sign-in emails. Please wait an hour and try again." } } });
  await page.$("email-form").fire("submit");
  await settle();
  check("email: the server's limit message is shown", page.$("error").textContent === "Too many sign-in emails. Please wait an hour and try again." && page.$("email-submit").disabled === false);
}

// The agent dashboard: one page at two addresses, kept in step with the signed-in state.
const AGENT_PATHS = ["/agents/login", "/agents/dashboard"];

async function agentAddresses() {
  const page = boot({ pathname: "/agents/dashboard", signinPaths: AGENT_PATHS });
  await settle();
  check("agents: signed out at /agents/dashboard, the address becomes /agents/login", page.address.pathname === "/agents/login" && page.calls.length === 0);
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(KEY);
  check("agents: after sign-in the address is /agents/dashboard", signedIn(page) && page.address.pathname === "/agents/dashboard");
  check("agents: the key is never in the address", page.historyCalls.every((url) => !url.includes(KEY)));
  await page.$("sign-out").fire("click");
  await settle();
  check("agents: signing out goes back to /agents/login", page.address.pathname === "/agents/login");

  // A reload at /agents/login with the key kept in the tab lands on /agents/dashboard.
  const reloaded = boot({ pathname: "/agents/login", signinPaths: AGENT_PATHS, sessionStorage: page.sessionStorage });
  check("agents: sign-out cleared the kept key", reloaded.sessionStorage.items.size === 0);
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(KEY);
  const back = boot({
    pathname: "/agents/login",
    signinPaths: AGENT_PATHS,
    sessionStorage: page.sessionStorage,
    replies: [{ status: 200, body: { sites: [] } }],
  });
  await settle();
  check("agents: a kept key at /agents/login signs in and moves to /agents/dashboard", signedIn(back) && back.address.pathname === "/agents/dashboard");

  // A page that names no addresses never rewrites the address bar.
  const plain = boot();
  plain.reply({ status: 200, body: { sites: [] } });
  await plain.signIn(KEY);
  await plain.$("sign-out").fire("click");
  await settle();
  check("agents: a page that names no addresses never changes it", plain.historyCalls.length === 0 && plain.address.pathname === "/dashboard");

  // The people's pages work the same way with /login and /dashboard.
  const human = boot({ pathname: "/dashboard", signinPaths: ["/login", "/dashboard"] });
  await settle();
  check("people: signed out at /dashboard, the address becomes /login", human.address.pathname === "/login");
  human.reply({ status: 200, body: { sites: [] } });
  await human.signIn(KEY);
  check("people: after sign-in the address is /dashboard", signedIn(human) && human.address.pathname === "/dashboard");
}

// A reload with a key in the tab (a guest, or the agent dashboard) never flashes the
// sign-in card: the sites view shows before the list request is even answered.
async function reloadWithAKey() {
  const tab = boot();
  tab.sessionStorage.setItem("agentack.dashboard.key", TRIAL_KEY);
  const page = boot({ ...PEOPLE, sessionStorage: tab.sessionStorage, replies: [{ status: 200, body: { sites: [] } }] });
  // No settle(): this is the state before any answer arrives.
  check(
    "reload: with a key in the tab the sites view shows at once, not the sign-in",
    page.$("signin").hidden === true && page.$("sites").hidden === false && page.$("status").textContent === "Loading your sites…",
  );
  await settle();
  check("reload: then it is signed in", signedIn(page) && page.$("signin").hidden === true);

  // The key fails on the agent page: the sign-in comes back, with the message.
  const agentTab = boot();
  agentTab.sessionStorage.setItem("agentack.dashboard.key", KEY);
  const agent = boot({
    pathname: "/agents/dashboard",
    signinPaths: ["/agents/login", "/agents/dashboard"],
    sessionStorage: agentTab.sessionStorage,
    replies: [UNAUTHORIZED],
  });
  check("reload: the agent page shows the sites view at once too", agent.$("signin").hidden === true);
  await settle();
  check(
    "reload: a key that no longer works brings the sign-in back with the message",
    agent.$("signin").hidden === false && agent.$("sites").hidden === true && agent.$("error").textContent === INVALID_KEY,
  );

  // The API can't be reached: the sign-in comes back too, saying so.
  const offTab = boot();
  offTab.sessionStorage.setItem("agentack.dashboard.key", KEY);
  const off = boot({ sessionStorage: offTab.sessionStorage, replies: ["network"] });
  await settle();
  check(
    "reload: unreachable API brings the sign-in back, saying so",
    off.$("signin").hidden === false && off.$("sites").hidden === true && off.$("error").textContent === UNREACHABLE,
  );

  // A signed-out visitor on the people's page: the session check says nothing while it waits.
  const visitor = boot({ ...PEOPLE, replies: [NO_SESSION] });
  check(
    "reload: a signed-out visitor sees no Loading text while the session is checked",
    visitor.$("signin").hidden === false && visitor.$("status").textContent === "" && visitor.calls.length === 1,
  );
  await settle();
  check("reload: and still nothing after the check", visitor.$("status").textContent === "" && visitor.$("error").textContent === "");

  // An expired guest key in the tab, no session: the sign-in says the key expired.
  const expiredTab = boot();
  expiredTab.sessionStorage.setItem("agentack.dashboard.key", TRIAL_KEY);
  const EXPIRED = "Trial key expired. Create a new one or keep your site before it expires.";
  const expired = boot({
    ...PEOPLE,
    sessionStorage: expiredTab.sessionStorage,
    replies: [{ status: 401, body: { error: { code: "key_expired", message: EXPIRED } } }, NO_SESSION],
  });
  await settle();
  check(
    "reload: an expired guest key with no session shows the sign-in with the expiry message",
    !signedIn(expired) && expired.$("signin").hidden === false && expired.$("error").textContent === EXPIRED &&
      expired.sessionStorage.items.size === 0,
  );
  // A revoked guest key (its sites were kept) with no session: no confusing "invalid key".
  const revokedTab = boot();
  revokedTab.sessionStorage.setItem("agentack.dashboard.key", TRIAL_KEY);
  const revoked = boot({ ...PEOPLE, sessionStorage: revokedTab.sessionStorage, replies: [UNAUTHORIZED, NO_SESSION] });
  await settle();
  check("reload: a revoked guest key with no session shows the sign-in quietly", revoked.$("signin").hidden === false && revoked.$("error").textContent === "");

  // Nothing in the tab and no email sign-in: the sign-in shows, with nothing sent.
  const empty = boot();
  await settle();
  check("reload: with no key the sign-in shows and nothing is sent", empty.$("signin").hidden === false && empty.calls.length === 0);
}

async function peoplesWords() {
  // The people's dashboard says "account", never "key", in the plan line and the countdown.
  const page = boot({ people: true });
  const plan = page.$("plan");
  const expiry = page.$("expiry");
  page.account.replies.push({ status: 200, body: { kind: "kept", sites: { used: 1, limit: 3 }, next_step: null } });
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(KEY);
  check("people: a kept key is a free account", plan.textContent === "Free account · 1 of 3 sites. Need more sites? Contact us.", plan.textContent);
  page.account.replies.push({ status: 200, body: { kind: "standard", sites: { used: 1, limit: 10 }, next_step: null } });
  page.reply({ status: 200, body: { sites: [] } });
  await page.$("refresh").fire("click");
  await settle();
  check("people: a standard key is a Pro account", plan.textContent === "Pro account · 1 of 10 sites.", plan.textContent);
  page.account.replies.push({ status: 200, body: { kind: "trial", expires_in: 2, sites: { used: 0, limit: 3 } } });
  page.reply({ status: 200, body: { sites: [] } });
  await page.$("refresh").fire("click");
  await settle();
  page.advance(2);
  check("people: the guest countdown ends with the guest time, not a key", expiry.textContent === "Your guest time has ended.", expiry.textContent);
}

const KEEP_HELP_ACCOUNT =
  "That guest site isn't in this account yet. To keep it, go back to the tab where you made it and choose Keep my sites before your guest time ends.";

async function keepHelp() {
  const PEOPLE_PAGE = { people: true, pathname: "/dashboard", signinPaths: ["/login", "/dashboard"] };
  // Signed in by email on the people's page, opened at #keep-help: one line in the status area.
  const session = boot({ ...PEOPLE_PAGE, sessionLogin: true, hash: "#keep-help", replies: [{ status: 200, body: { sites: [SITES[0]] } }] });
  await settle();
  check(
    "keep help: signed in by email at #keep-help, the status line says how to keep the guest site",
    signedIn(session) && session.$("status").textContent === KEEP_HELP_ACCOUNT && session.address.pathname === "/dashboard",
    session.$("status").textContent,
  );
  // Only once: a refresh shows the usual count again.
  session.reply({ status: 200, body: { sites: [SITES[0]] } });
  await session.$("refresh").fire("click");
  await settle();
  check("keep help: said once, a refresh shows the count again", session.$("status").textContent === "You have 1 site.", session.$("status").textContent);

  // Signed in with a key at #keep-help: the same line (a full or kept account has no guest site).
  const keyed = boot({ ...PEOPLE_PAGE, hash: "#keep-help" });
  keyed.reply({ status: 200, body: { sites: [] } });
  await keyed.signIn(KEY);
  check("keep help: signed in with a key at #keep-help, the same line shows", keyed.$("status").textContent === KEEP_HELP_ACCOUNT, keyed.$("status").textContent);

  // A guest key in this tab: the Keep my sites button is right here.
  const guest = boot({ ...PEOPLE_PAGE, hash: "#keep-help" });
  guest.reply({ status: 200, body: { sites: [] } });
  await guest.signIn("ap_trial_" + "A".repeat(43));
  check(
    "keep help: signed in as the guest, it points at Keep my sites on this page",
    guest.$("status").textContent === "To keep your guest sites, choose Keep my sites below before your guest time ends." &&
      guest.$("keep-row").hidden === false,
    guest.$("status").textContent,
  );

  // Without the fragment: the usual count.
  const plain = boot({ ...PEOPLE_PAGE, sessionLogin: true, replies: [{ status: 200, body: { sites: [SITES[0]] } }] });
  await settle();
  check("keep help: without #keep-help, nothing extra", plain.$("status").textContent === "You have 1 site.", plain.$("status").textContent);

  // The agent dashboard never says it, fragment or not.
  const agents = boot({ pathname: "/agents/dashboard", signinPaths: ["/agents/login", "/agents/dashboard"], hash: "#keep-help" });
  agents.reply({ status: 200, body: { sites: [] } });
  await agents.signIn(KEY);
  check("keep help: never on the agent dashboard", agents.$("status").textContent === "You have 0 sites.", agents.$("status").textContent);

  // Signed out at #keep-help: the sign-in card shows (its note is CSS :target), no status line.
  const out = boot({ ...PEOPLE_PAGE, sessionLogin: true, hash: "#keep-help", replies: [NO_SESSION] });
  await settle();
  check(
    "keep help: signed out at #keep-help, the sign-in shows and the status line stays empty",
    !signedIn(out) && out.$("signin").hidden === false && out.$("status").textContent === "" && out.$("error").textContent === "",
    out.$("status").textContent,
  );
}

const API_NEXT_STEP = "This key has the free-trial limits. To have them lifted, ask the operator of this server.";

async function peoplesPlan() {
  const kept = { kind: "kept", sites: { used: 0, limit: 3 }, updates: { used: 0, limit: 10 }, next_step: API_NEXT_STEP };
  const words = (text) => /\bkey\b|operator/i.test(text);

  // A free account with a contact address: the API's next_step is replaced, the address is a link.
  const withMail = boot({ people: true, contact: "x@example.com" });
  withMail.account.replies.push({ status: 200, body: kept });
  withMail.reply({ status: 200, body: { sites: [] } });
  await withMail.signIn(KEY);
  const plan = withMail.$("plan");
  const link = plan.querySelector("a");
  check(
    "people's plan: a free account ends with Need more sites? Contact us at the address",
    plan.textContent === "Free account · 0 of 3 sites · 0 of 10 updates. Need more sites? Contact us at x@example.com." &&
      plan.textContent.endsWith("Need more sites? Contact us at x@example.com."),
    plan.textContent,
  );
  check(
    "people's plan: the address is a mailto link with the address as its text",
    link !== null && link.getAttribute("href") === "mailto:x@example.com" && link.textContent === "x@example.com",
    link ? link.getAttribute("href") : "no link",
  );
  check("people's plan: never key or operator", !words(plan.textContent), plan.textContent);

  // A guest whose time ran out: the people's page says so without the API's "trial key".
  const ended = boot({ people: true });
  ended.reply({ status: 401, body: { error: { code: "key_expired", message: "Trial key expired. Create a new one." } } });
  await ended.signIn("ap_trial_" + "A".repeat(43));
  check(
    "people's plan: an ended guest time reads in people's words",
    ended.$("error").textContent === "Your guest time has ended, and its sites are gone. Try again as a guest, or sign in with your email." &&
      !words(ended.$("error").textContent),
    ended.$("error").textContent,
  );

  // Without a contact address.
  const noMail = boot({ people: true });
  noMail.account.replies.push({ status: 200, body: kept });
  noMail.reply({ status: 200, body: { sites: [] } });
  await noMail.signIn(KEY);
  check(
    "people's plan: without an address it is just Contact us",
    noMail.$("plan").textContent.endsWith("Need more sites? Contact us.") && noMail.$("plan").querySelector("a") === null &&
      !words(noMail.$("plan").textContent),
    noMail.$("plan").textContent,
  );

  // A full account with a next step from the API: a people's version, no key or operator.
  const full = boot({ people: true, contact: "x@example.com" });
  full.account.replies.push({ status: 200, body: { kind: "standard", sites: { used: 1, limit: 10 }, next_step: "Ask the operator for a bigger key." } });
  full.reply({ status: 200, body: { sites: [] } });
  await full.signIn(KEY);
  check(
    "people's plan: a full account's next step becomes Need more? Contact us",
    full.$("plan").textContent === "Pro account · 1 of 10 sites. Need more? Contact us at x@example.com." && !words(full.$("plan").textContent),
    full.$("plan").textContent,
  );

  // The agent dashboard keeps the API's next_step word for word, contact attribute or not.
  const agents = boot({ contact: "x@example.com" });
  agents.account.replies.push({ status: 200, body: kept });
  agents.reply({ status: 200, body: { sites: [] } });
  await agents.signIn(KEY);
  check(
    "people's plan: the agent dashboard still shows the API's next_step unchanged",
    agents.$("plan").textContent === "Kept free key · 0 of 3 sites · 0 of 10 updates. " + API_NEXT_STEP,
    agents.$("plan").textContent,
  );
}

async function trialCountdown() {
  const page = boot();
  const plan = page.$("plan");
  const expiry = page.$("expiry");
  page.account.replies.push({
    status: 200,
    body: {
      kind: "trial",
      expires_at: "2026-11-27T13:00:00Z",
      expires_in: 3577,
      sites: { used: 0, limit: 3 },
      updates: { used: 0, limit: 10 },
      next_step: "This free key and its sites expire at 2026-11-27T13:00:00Z. To keep the sites, use \"Keep it\" on http://localhost:8001/ before then.",
    },
  });
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn("ap_trial_" + "A".repeat(43));
  check("countdown: the plan line doesn't repeat the trial's expiry", plan.textContent === "Signed in as a guest · 0 of 3 sites · 0 of 10 updates.", plan.textContent);
  check("countdown: a trial key shows minutes and seconds left", !expiry.hidden && expiry.textContent === "Expires in 59:37", expiry.textContent);
  check("countdown: one timer runs, every second", page.intervals.size === 1 && [...page.intervals.values()][0].ms === 1000);
  page.advance(1);
  check("countdown: it ticks down", expiry.textContent === "Expires in 59:36", expiry.textContent);
  page.advance(3536);
  check("countdown: under a minute it shows 0:ss", expiry.textContent === "Expires in 0:40", expiry.textContent);
  page.advance(40);
  check("countdown: at zero it says the key has expired and stops", expiry.textContent === "This free key has expired." && page.intervals.size === 0);

  // Refresh starts one fresh countdown, never a second timer next to the old one.
  page.account.replies.push({ status: 200, body: { kind: "trial", expires_in: 7322, sites: { used: 1, limit: 3 } } });
  page.reply({ status: 200, body: { sites: [SITES[0]] } });
  await page.$("refresh").fire("click");
  await settle();
  check("countdown: over an hour it shows h:mm:ss", expiry.textContent === "Expires in 2:02:02", expiry.textContent);
  check("countdown: a refresh leaves exactly one timer", page.intervals.size === 1);

  await page.$("sign-out").fire("click");
  await settle();
  check("countdown: signing out stops the timer and hides it", page.intervals.size === 0 && expiry.hidden && expiry.textContent === "");

  // Keys that never expire show no countdown and start no timer.
  const full = boot();
  full.account.replies.push({ status: 200, body: { kind: "standard", expires_in: null, sites: { used: 0, limit: 10 } } });
  full.reply({ status: 200, body: { sites: [] } });
  await full.signIn(KEY);
  check("countdown: a full key has none", full.$("expiry").hidden && full.intervals.size === 0);
}

// Remembering the key in this tab

const stored = (page) => [...page.sessionStorage.items];
const signedIn = (page) => !page.$("sites").hidden && page.$("signin").hidden;

async function rememberIsTheDefault() {
  const page = boot();
  const { $ } = page;
  check("remember: the box starts ticked", $("remember").checked === true);
  page.reply({ status: 200, body: { sites: SITES } });
  await page.signIn(KEY);
  const items = stored(page);
  check(
    "remember: by default sign-in keeps the key in sessionStorage under one name, never in localStorage",
    signedIn(page) && items.length === 1 && items[0][1] === KEY && page.localStorage.items.size === 0,
    { session: items, local: [...page.localStorage.items] },
  );

  // Unticked before signing in (a shared computer): nothing is stored at all.
  const shared = boot();
  await shared.setRemember(false);
  shared.reply({ status: 200, body: { sites: SITES } });
  await shared.signIn(KEY);
  check(
    "remember: with the box unticked sign-in leaves sessionStorage and localStorage empty",
    signedIn(shared) && shared.sessionStorage.items.size === 0 && shared.localStorage.items.size === 0,
    { session: stored(shared), local: [...shared.localStorage.items] },
  );
}

async function rememberAcrossAReload() {
  const page = boot();
  const { $ } = page;
  await page.setRemember(true);
  page.reply({ status: 200, body: { sites: SITES } });
  await page.signIn(KEY);
  const items = stored(page);
  check(
    "remember: with the box ticked the key is stored in sessionStorage under exactly one name",
    signedIn(page) && items.length === 1 && items[0][1] === KEY && !items[0][0].includes(KEY),
    items,
  );
  check("remember: the key input is still cleared after sign-in", $("api-key").value === "");
  const leaks = keyLeaks(page, KEY, { sessionStorageAllowed: true });
  check("[b] with the box ticked the key is still in no element, title, cookie or localStorage", leaks.length === 0, "key found in: " + leaks.join(", "));

  const reloaded = boot({ sessionStorage: page.sessionStorage, replies: [{ status: 200, body: { sites: SITES } }] });
  await settle();
  check(
    "remember: a fresh page with that sessionStorage signs in by itself with one list call",
    reloaded.calls.length === 1 &&
      reloaded.calls[0].url === "/v1/sites" &&
      reloaded.calls[0].options.method === "GET" &&
      reloaded.calls[0].options.headers.Authorization === "Bearer " + KEY &&
      signedIn(reloaded) &&
      reloaded.$("status").textContent === "You have 3 sites.",
    { calls: reloaded.calls.length, status: reloaded.$("status").textContent, error: reloaded.$("error").textContent },
  );
  check(
    "remember: after the restore the box is ticked and focus is on the list heading",
    reloaded.$("remember").checked === true && reloaded.document.activeElement === reloaded.$("sites-title"),
  );
  check("remember: the restore keeps the key stored", stored(reloaded).length === 1);

  await reloaded.$("sign-out").fire("click");
  await settle();
  check(
    "remember: sign-out clears sessionStorage",
    reloaded.sessionStorage.items.size === 0 && reloaded.$("status").textContent === "Signed out.",
  );
  const again = boot({ sessionStorage: reloaded.sessionStorage });
  await settle();
  check("remember: after sign-out a reload sends nothing and shows the sign-in form", again.calls.length === 0 && !again.$("signin").hidden);
}

async function rememberedKeyRevoked() {
  const session = createEnvironment().sessionStorage;
  const first = boot({ sessionStorage: session });
  await first.setRemember(true);
  first.reply({ status: 200, body: { sites: [] } });
  await first.signIn(KEY);
  const name = stored(first)[0] && stored(first)[0][0];

  const page = boot({ sessionStorage: session, replies: [UNAUTHORIZED] });
  await settle();
  check(
    "remember: 401 on restore clears storage and shows the invalid-key message",
    page.calls.length === 1 &&
      session.items.size === 0 &&
      page.$("error").textContent === INVALID_KEY &&
      !page.$("signin").hidden &&
      page.document.activeElement === page.$("api-key"),
    { stored: stored(page), error: page.$("error").textContent },
  );

  // A 401 later on, from Refresh, clears it too.
  session.setItem(name, KEY);
  const later = boot({ sessionStorage: session, replies: [{ status: 200, body: { sites: [] } }] });
  await settle();
  later.reply(UNAUTHORIZED);
  await later.$("refresh").fire("click");
  await settle();
  check("remember: a 401 on any later call clears storage", signedIn(later) === false && session.items.size === 0);

  // Something that isn't a key is dropped without a request.
  session.setItem(name, "not-a-key");
  const odd = boot({ sessionStorage: session });
  await settle();
  check("remember: a stored value that isn't a key sends nothing and is removed", odd.calls.length === 0 && session.items.size === 0);
}

async function rememberUntick() {
  const session = createEnvironment().sessionStorage;
  const first = boot({ sessionStorage: session });
  await first.setRemember(true);
  first.reply({ status: 200, body: { sites: [] } });
  await first.signIn(KEY);

  // The API can't be reached on reload: still signed out, the key is kept for a retry.
  const page = boot({ sessionStorage: session, replies: ["network"] });
  await settle();
  check(
    "remember: a network failure on restore stays signed out and keeps the stored key",
    page.$("error").textContent === UNREACHABLE && !signedIn(page) && session.items.size === 1 && page.$("remember").checked,
  );
  await page.setRemember(false);
  check("remember: unticking the box clears sessionStorage", session.items.size === 0);
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(KEY);
  check("remember: signing in with the box unticked stores nothing", signedIn(page) && session.items.size === 0);
}

async function rememberWithRefusingStorage(what, options) {
  const page = boot(options);
  const { $ } = page;
  check(`remember: with ${what} the page loads and sends nothing`, page.calls.length === 0 && !$("signin").hidden && $("error").textContent === "");
  await page.setRemember(true);
  page.reply({ status: 200, body: { sites: SITES } });
  await page.signIn(KEY);
  check(
    `remember: with ${what} sign-in still works with the box ticked`,
    signedIn(page) && page.document.activeElement === $("sites-title") && $("status").textContent === "You have 3 sites.",
    { status: $("status").textContent, error: $("error").textContent },
  );
  page.reply({ status: 200, body: { sites: [] } });
  await $("refresh").fire("click");
  await settle();
  await $("sign-out").fire("click");
  await settle();
  check(
    `remember: with ${what} Refresh and sign-out still work`,
    page.calls.length === 2 && page.calls[1].options.headers.Authorization === "Bearer " + KEY && $("status").textContent === "Signed out." && !signedIn(page),
  );
}

const STANDARD_PLAN = { status: 200, body: { kind: "standard", sites: { used: 0, limit: 10 }, updates: { used: 0, limit: null } } };
const TRIAL_PLAN = {
  status: 200,
  body: { kind: "trial", expires_in: 3000, sites: { used: 0, limit: 3 }, updates: { used: 0, limit: 10 } },
};

async function siteNames() {
  const page = boot();
  const { $ } = page;
  const field = $("publish-name");
  const line = () => $("publish-name-check").textContent;
  const type = async (value) => {
    field.value = value;
    await field.fire("input");
    await settle();
  };
  const runChecks = async () => {
    page.runTimers();
    await settle();
  };
  check("names: the field is hidden before sign-in", $("publish-name-row").hidden === true);
  page.account.replies.push(STANDARD_PLAN);
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(KEY);
  check("names: a full key sees the Site name field", $("publish-name-row").hidden === false);
  check("names: an empty field says the name comes from the title", $("publish-address").textContent.includes("title"));

  await pick($("publish-folder"), [
    textFile("site/index.html", "<!doctype html><title>  Ünïcode Café — Amir’s Notes &amp; Things </title><h1>x</h1>"),
  ]);
  await settle();
  check("names: picking a folder fills the field from its <title>", field.value === "unicode-cafe-amirs-notes", field.value);
  check(
    "names: the full address shows at once",
    $("publish-address").textContent === "Address: http://unicode-cafe-amirs-notes.localhost:8001/",
    $("publish-address").textContent,
  );
  check("names: nothing is checked before the pause", page.names.calls.length === 0 && page.timeouts.size === 1);
  page.names.replies.push({ status: 200, body: { name: "unicode-cafe-amirs-notes", available: true } });
  await runChecks();
  check(
    "names: after the pause one GET /v1/names/{name} with the key",
    page.names.calls.length === 1 &&
      page.names.calls[0].url === "/v1/names/unicode-cafe-amirs-notes" &&
      carriesKey(page.names.calls[0], KEY),
  );
  check("names: an available name says so", line() === "Available.", line());

  await type("Taken");
  await type("Taken-One ");
  check("names: typing restarts the pause (one timer, no request yet)", page.timeouts.size === 1 && page.names.calls.length === 1);
  page.names.replies.push({ status: 200, body: { name: "taken-one", available: false, suggestion: "taken-one-2" } });
  await runChecks();
  check("names: the typed name is checked trimmed and lowercased", page.names.calls[1].url === "/v1/names/taken-one");
  check("names: a taken name offers the suggestion", line() === "Not available. Try taken-one-2", line());
  const use = $("publish-name-check").querySelector("button.suggestion");
  page.names.replies.push({ status: 200, body: { name: "taken-one-2", available: true } });
  if (use) await use.fire("click");
  await runChecks();
  check("names: the suggestion button fills the field and checks it", field.value === "taken-one-2" && line() === "Available.", { value: field.value, line: line() });

  await type("my site");
  check("names: a name that breaks the rules shows them, with nothing sent", line().startsWith("A site name is 3 to 30") && page.timeouts.size === 0);
  await type("caf\u00e9-site");
  check("names: non-ASCII is refused like on the server", line().startsWith("A site name is 3 to 30"));

  // A late answer for an older name never overwrites the line.
  await type("first-name");
  page.names.replies.push({ status: 200, body: { name: "first-name", available: true } });
  page.runTimers();
  field.value = "second-name";
  await field.fire("input");
  await settle();
  check("names: a stale answer is dropped", line() === "", line());

  await type("my-chosen-name");
  await pick($("publish-folder"), [textFile("other/index.html", "<title>Another Title</title>")]);
  await settle();
  check("names: a typed name stays when another folder is picked", field.value === "my-chosen-name");

  const published = { id: "55555555-5555-4555-8555-555555555555", slug: "my-chosen-name", url: "http://my-chosen-name.localhost:8001/", version: 1 };
  page.reply({ status: 201, body: published }, { status: 200, body: { sites: [] } });
  page.account.replies.push(STANDARD_PLAN);
  await $("publish-button").fire("click");
  await settle();
  const post = page.calls.find((call) => call.url === "/v1/sites" && call.options.method === "POST");
  check("names: Publish sends the chosen name", post && bodyOf(post).name === "my-chosen-name" && bodyOf(post).files.length === 1, post && bodyOf(post));
  check("names: after publishing the field is empty again", field.value === "" && line() === "");

  page.timeouts.clear();
  await pick($("publish-folder"), [textFile("plain/index.html", "<p>no title here</p>")]);
  await settle();
  check("names: a page with no title leaves the field empty", field.value === "");
  page.reply({ status: 409, body: { error: { code: "name_unavailable", message: "That site name is not available." } } });
  await $("publish-button").fire("click");
  await settle();
  const second = page.calls.filter((call) => call.url === "/v1/sites" && call.options.method === "POST")[1];
  check("names: an empty field sends no name", second && !("name" in bodyOf(second)), second && bodyOf(second));
  check("names: a refused name is shown and Publish stays enabled", $("error").textContent === "That site name is not available." && !$("publish-button").disabled);
  check("names: [b] the key is nowhere on the page", keyLeaks(page, KEY, { sessionStorageAllowed: true }).length === 0);

  await $("sign-out").fire("click");
  await settle();
  check("names: signing out hides and empties the field", $("publish-name-row").hidden === true && field.value === "");
}

async function guestsCantChooseNames() {
  const page = boot();
  const { $ } = page;
  page.account.replies.push(TRIAL_PLAN);
  page.reply({ status: 200, body: { sites: [] } });
  await page.signIn(TRIAL_KEY);
  check("names: a guest key doesn't see the field", $("publish-name-row").hidden === true);
  await pick($("publish-folder"), [textFile("site/index.html", "<title>Guest Page</title>")]);
  await settle();
  page.runTimers();
  await settle();
  check("names: a guest's folder fills nothing and checks nothing", $("publish-name").value === "" && page.names.calls.length === 0);
  page.reply({ status: 201, body: { id: "66666666-6666-4666-8666-666666666666", slug: "calm-river-4821", url: "http://calm-river-4821.localhost:8001/", version: 1 } }, { status: 200, body: { sites: [] } });
  await $("publish-button").fire("click");
  await settle();
  const post = page.calls.find((call) => call.url === "/v1/sites" && call.options.method === "POST");
  check("names: a guest's publish sends no name", post && !("name" in bodyOf(post)));
}

async function renameASite() {
  const page = boot();
  const { $ } = page;
  const site = { id: "77777777-7777-4777-8777-777777777777", slug: "first-name", url: "http://first-name.localhost:8001/", version: 1, created_at: "2026-12-01T08:00:00Z", updated_at: "2026-12-01T08:00:00Z" };
  page.account.replies.push(STANDARD_PLAN);
  page.reply({ status: 200, body: { sites: [site] } });
  await page.signIn(KEY);
  const card = () => $("site-list").children[0];
  const find = (tag, text) => [...card().walk()].find((n) => n.tagName === tag && (text === undefined || n.textContent === text));
  const renameButton = find("BUTTON", "Rename");
  check("rename: a full key sees Rename on each site", renameButton && renameButton.hidden === false);
  await renameButton.fire("click");
  await settle();
  const form = find("FORM");
  const input = form && [...form.walk()].find((n) => n.tagName === "INPUT");
  const save = form && [...form.walk()].find((n) => n.tagName === "BUTTON" && n.textContent === "Rename");
  const lines = () => [...form.walk()].filter((n) => n.tagName === "P").map((n) => n.textContent);
  check("rename: the form opens with the current name, labelled", form && input.value === "first-name" && [...form.walk()].some((n) => n.tagName === "LABEL" && n.getAttribute("for") === input.id));
  check("rename: the current name isn't checked and can't be sent", lines().includes("That's its name now.") && save.disabled && page.timeouts.size === 0, lines());
  check("rename: the form says the old address redirects", lines().some((t) => t.includes("90 days")));

  input.value = " Second-Name";
  await input.fire("input");
  await settle();
  check("rename: the new address shows at once", lines().includes("Address: http://second-name.localhost:8001/") && !save.disabled, lines());
  page.names.replies.push({ status: 200, body: { name: "second-name", available: true } });
  page.runTimers();
  await settle();
  check("rename: the new name is checked after the pause", page.names.calls.at(-1).url === "/v1/names/second-name" && lines().includes("Available."), lines());

  page.reply({ status: 409, body: { error: { code: "name_unavailable", message: "That site name is not available." } } });
  await form.fire("submit");
  await settle();
  const patch = page.calls.at(-1);
  check(
    "rename: Rename sends PATCH /v1/sites/{id} with the name and the key",
    patch.url === "/v1/sites/" + site.id && patch.options.method === "PATCH" && bodyOf(patch) && bodyOf(patch).name === "second-name" &&
      Object.keys(bodyOf(patch)).join() === "name" && carriesKey(patch, KEY) && patch.options.headers["Content-Type"] === "application/json",
    patch && { url: patch.url, method: patch.options.method, body: bodyOf(patch) },
  );
  check("rename: a refused name is shown and the form stays usable", $("error").textContent === "That site name is not available." && !save.disabled && !input.disabled);

  const renamed = { ...site, slug: "second-name", url: "http://second-name.localhost:8001/" };
  page.reply({ status: 200, body: { id: site.id, slug: "second-name", url: renamed.url, version: 1 } }, { status: 200, body: { sites: [renamed] } });
  await form.fire("submit");
  await settle();
  check("rename: success reloads the list and says where the old address goes", card().querySelector("h3").textContent === "second-name" && $("status").textContent.startsWith("Renamed to second-name."), $("status").textContent);

  await find("BUTTON", "Rename").fire("click");
  await settle();
  const second = find("FORM");
  await [...second.walk()].find((n) => n.tagName === "BUTTON" && n.textContent === "Cancel").fire("click");
  check("rename: Cancel puts the buttons back", find("FORM") === undefined && find("BUTTON", "Rename") !== undefined);
  check("rename: [b] the key is nowhere on the page", keyLeaks(page, KEY, { sessionStorageAllowed: true }).length === 0);
}

async function guestsCantRename() {
  const page = boot();
  const { $ } = page;
  page.account.replies.push(TRIAL_PLAN);
  page.reply({ status: 200, body: { sites: [{ id: "88888888-8888-4888-8888-888888888888", slug: "calm-river-4821", url: "http://calm-river-4821.localhost:8001/", version: 1 }] } });
  await page.signIn(TRIAL_KEY);
  const rename = [...$("site-list").walk()].find((n) => n.tagName === "BUTTON" && n.textContent === "Rename");
  check("rename: a guest key never sees Rename", rename && rename.hidden === true);
}

// A plan chosen on /pricing (/login?plan=pro|scale[&billing=annual]): remembered for the tab,
// one note after signing in to an account, then forgotten. Only pro|scale and
// monthly|annual are understood, and only on the people's page.
async function planChoice() {
  const kept = { kind: "kept", account_id: "acct_ABC", sites: { used: 0, limit: 3 }, updates: { used: 0, limit: 10 } };
  const standard = { kind: "standard", account_id: "acct_STD", sites: { used: 1, limit: 10 }, updates: { used: 0, limit: null } };
  const note = (page) => {
    const next = page.$("plan").nextElementSibling;
    return next && next.id === "plan-choice" ? next : null;
  };
  const stored = (page) => page.sessionStorage.getItem("agentack.plan");

  const pro = boot({ people: true, contact: "x@example.com", search: "?plan=pro&billing=annual" });
  check("plan: ?plan=pro&billing=annual is remembered for the tab", stored(pro) === "pro:annual", stored(pro));
  pro.account.replies.push({ status: 200, body: kept });
  pro.reply({ status: 200, body: { sites: [] } });
  await pro.signIn(KEY);
  const shown = note(pro);
  check(
    "plan: after sign-in one note names the plan and the billing period",
    shown !== null && shown.textContent.startsWith("You chose Pro (annual). We'll switch your account and email you when it's done."),
    shown ? shown.textContent : "no note",
  );
  const link = shown && shown.querySelector("a");
  const href = link ? link.getAttribute("href") : "";
  const [to, query] = href.split("?");
  const params = new URLSearchParams(query || "");
  check(
    "plan: Send my request is a mailto to the contact with the plan, billing and account in subject and body",
    link !== null && link.textContent === "Send my request" && to === "mailto:x@example.com" &&
      params.get("subject") === "Upgrade request: Pro (annual)" &&
      /Pro plan, billed yearly/.test(params.get("body")) && /Billing: annual/.test(params.get("body")) &&
      /Account ID: acct_ABC/.test(params.get("body")),
    href,
  );
  check("plan: the choice is forgotten once the note is shown", stored(pro) === null, stored(pro));
  pro.account.replies.push({ status: 200, body: kept });
  pro.reply({ status: 200, body: { sites: [] } });
  await pro.$("refresh").fire("click");
  await settle();
  check("plan: a later reload of the plan line keeps the one note", note(pro) !== null && note(pro) === shown);
  await pro.$("sign-out").fire("click");
  await settle();
  check("plan: signing out takes the note away", note(pro) === null);

  const bad = boot({ people: true, contact: "x@example.com", search: "?plan=gold&billing=annual" });
  check("plan: anything but pro or scale is ignored", stored(bad) === null, stored(bad));
  const odd = boot({ people: true, search: "?plan=scale&billing=weekly" });
  check("plan: an unknown billing period means monthly", stored(odd) === "scale:monthly", stored(odd));
  const agents = boot({ search: "?plan=pro" });
  check("plan: the agent dashboard ignores ?plan=", stored(agents) === null, stored(agents));

  const already = boot({ people: true, contact: "x@example.com", search: "?plan=pro" });
  already.account.replies.push({ status: 200, body: standard });
  already.reply({ status: 200, body: { sites: [] } });
  await already.signIn(KEY);
  check(
    "plan: a standard account choosing Pro is told it is already on Pro, with nothing to send",
    note(already) !== null && note(already).textContent === "Your account is already on Pro." && note(already).querySelector("a") === null,
    note(already) ? note(already).textContent : "no note",
  );
  check("plan: and the choice is forgotten", stored(already) === null);

  const up = boot({ people: true, contact: "x@example.com", search: "?plan=scale" });
  up.account.replies.push({ status: 200, body: standard });
  up.reply({ status: 200, body: { sites: [] } });
  await up.signIn(KEY);
  check(
    "plan: a Pro account choosing Scale gets the request",
    note(up) !== null && note(up).textContent.startsWith("You chose Scale (monthly).") && note(up).querySelector("a") !== null,
    note(up) ? note(up).textContent : "no note",
  );

  const guest = boot({ people: true, contact: "x@example.com", search: "?plan=pro" });
  guest.account.replies.push({ status: 200, body: { kind: "trial", sites: { used: 0, limit: 3 }, expires_in: 600 } });
  guest.reply({ status: 200, body: { sites: [] } });
  await guest.signIn("ap_trial_" + "A".repeat(43));
  check("plan: a guest sees no note yet and the choice waits for the kept account", note(guest) === null && stored(guest) === "pro:monthly");

  const noMail = boot({ people: true, search: "?plan=scale&billing=annual" });
  noMail.account.replies.push({ status: 200, body: kept });
  noMail.reply({ status: 200, body: { sites: [] } });
  await noMail.signIn(KEY);
  check(
    "plan: without a contact address the note says to contact the operator, with no link",
    note(noMail) !== null && note(noMail).textContent ===
      "You chose Scale (annual). We'll switch your account and email you when it's done. To finish, contact the operator of this AgenTack server." &&
      note(noMail).querySelector("a") === null,
    note(noMail) ? note(noMail).textContent : "no note",
  );
}

const SCENARIOS = [
  ["sign in, list, copy, delete", signInListCopyDelete],
  ["publish and update from folders", publishAndUpdateFromFolders],
  ["site names", siteNames],
  ["site names: guests", guestsCantChooseNames],
  ["rename", renameASite],
  ["rename: guests", guestsCantRename],
  ["unverified sign-in: network failure", () => unverifiedSignIn("a network failure", "network", UNREACHABLE)],
  [
    "unverified sign-in: HTTP 500",
    () => unverifiedSignIn("a 500", { status: 500, body: { error: { code: "internal_error", message: "internal error" } } }, "internal error"),
  ],
  ["plan line", planLine],
  ["trial countdown", trialCountdown],
  ["people's words", peoplesWords],
  ["keep help after a guest site's Keep link", keepHelp],
  ["the people's plan line", peoplesPlan],
  ["plan chosen on /pricing", planChoice],
  ["reload with a key", reloadWithAKey],
  ["agents: addresses", agentAddresses],
  ["email: session", emailSession],
  ["email: link", emailLink],
  ["guest: key form", keyFormFoldsAway],
  ["trial: key in the fragment", trialKeyFromFragment],
  ["trial: bad fragment", trialBadFragment],
  ["keep: dashboard button", keepButton],
  ["trial: typed key, then expired", trialKeyTypedAndExpired],
  ["remember: on by default", rememberIsTheDefault],
  ["remember: across a reload", rememberAcrossAReload],
  ["remember: revoked key", rememberedKeyRevoked],
  ["remember: untick", rememberUntick],
  ["remember: storage that throws", () => rememberWithRefusingStorage("a sessionStorage that throws", { sessionStorage: refusingStorage })],
  ["remember: storage access that throws", () => rememberWithRefusingStorage("a sessionStorage global that throws on access", { storageAccessThrows: true })],
];

for (const [name, run] of SCENARIOS) {
  try {
    await run();
  } catch (err) {
    check(`scenario "${name}" ran to the end`, false, String((err && err.stack) || err));
  }
}

// A request with a key sends no cookie (credentials omit); one without a key is an email
// sign-in request and may send this origin's cookie only (same-origin), never more.
const REQUIRED = { cache: "no-store", redirect: "error", referrerPolicy: "no-referrer" };
const offending = allCalls.filter(
  (call) =>
    !call.options ||
    Object.entries(REQUIRED).some(([k, v]) => call.options[k] !== v) ||
    call.options.credentials !==
      (call.url === "/auth/keep" || !(call.options.headers && call.options.headers.Authorization) ? "same-origin" : "omit"),
);
check(
  "[c] every request uses cache no-store, redirect error, referrerPolicy no-referrer, and credentials omit with a key or same-origin without",
  allCalls.length > 0 && offending.length === 0,
  offending.slice(0, 3).map((call) => ({ url: call.url, method: call.options && call.options.method, credentials: call.options && call.options.credentials, auth: Boolean(call.options && call.options.headers && call.options.headers.Authorization) })),
);
check(
  "every request goes to a relative /v1/ URL, or to /auth/email, /auth/keep or /auth/logout",
  allCalls.every((call) => call.url.startsWith("/v1/") || ["/auth/email", "/auth/keep", "/auth/logout"].includes(call.url)),
);
check("remember: localStorage is never read or written, on any page", localStorageTouches.length === 0, localStorageTouches.slice(0, 5));

console.log(`${passed} of ${passed + failed} checks passed`);
process.exit(failed ? 1 : 0);

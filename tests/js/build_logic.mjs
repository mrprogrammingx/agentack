// Behavioural checks of app/ui/build.js (the /build page) in a fake DOM, with plain Node
// (no npm packages).
//
//   node tests/js/build_logic.mjs app/ui/build.js
//
// Prints one PASS or FAIL line per check and a summary line, and exits 1 on any failure.
// tests/test_build_logic.py runs it under pytest. The fake fetch answers AgenTack's
// same-origin calls (/v1/account, /v1/build-tokens) and the build service's
// (https://build.example.com), shaped exactly like agentack-agents' docs/API.md: POST
// /v1/build streams Server-Sent Events, GET /v1/chats/{id} and GET /v1/chats answer JSON.
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { FakeElement, pick } from "./fake_dom.mjs";
import { decode, readSvg } from "./qr_decode.mjs";

const SCRIPT = fs.readFileSync(process.argv[2], "utf8");
// /build loads /qr.js (the QR code encoder) before /build.js.
const QR_SCRIPT = fs.readFileSync(path.join(path.dirname(process.argv[2]), "qr.js"), "utf8");
const BUILD = "https://build.example.com";
const SITES = "https://*.sites.example.com"; // data-sites-frame, as pages.py writes it
const SANDBOX = "allow-scripts allow-forms allow-popups";
const BUILD_POST = "POST " + BUILD + "/v1/build";
const CHATS = "GET " + BUILD + "/v1/chats?limit=10";
const KEY = "ap_" + "K".repeat(43);
const TOKEN_1 = "ap_bt_" + "a".repeat(43);
const TOKEN_2 = "ap_bt_" + "b".repeat(43);
const CHAT = "Xq3vT9wL0pZr7sKd2mNb8cYh4jFa6eGu"; // token_urlsafe(24): 32 characters
const CHAT_GET = "GET " + BUILD + "/v1/chats/" + CHAT;
const SITE = "https://padaria-sol.sites.example.com/";
const DRAFT_0 = BUILD + "/preview/tok0.sig_A-1/index.html";
const DRAFT_1 = BUILD + "/preview/tok1.sig_B-2/index.html";
const ACCOUNT = {
  account_id: "acct_" + "x".repeat(22),
  kind: "kept",
  sites: { used: 1, limit: 3 },
  updates: { used: 2, limit: 10 },
};

let passed = 0;
let failed = 0;
function check(label, ok, detail) {
  if (ok) {
    passed++;
    console.log("PASS  " + label);
  } else {
    failed++;
    console.log("FAIL  " + label + (detail === undefined ? "" : "  -- " + JSON.stringify(detail)));
  }
}

// The /build page's elements, as app/ui/pages.py build_page() declares them.
const PAGE = [
  ["build", "section", { "data-build-url": BUILD, "data-sites-frame": SITES, "data-login-path": "/login", "data-max-chars": "4000", "data-max-photos": "3", "data-max-photo-bytes": "6000000" }],
  ["build-signin", "div"],
  ["build-signin-note", "p", {}, { hidden: true }],
  ["build-chat", "div", {}, { hidden: true, className: "build-studio" }],
  ["build-limits", "p", {}, { hidden: true }],
  ["build-log", "ol"],
  ["build-status", "p"],
  ["build-error", "p"],
  ["build-form", "form"],
  ["build-message", "textarea"],
  ["build-photo-input", "input", { type: "file", accept: "image/png,image/jpeg,image/webp" }],
  ["build-photo-add", "button"],
  ["build-photos", "ul"],
  ["build-photo-error", "p"],
  ["build-send", "button"],
  ["build-new", "button", {}, { hidden: true }],
  ["build-history", "section", {}, { hidden: true }],
  ["build-chats", "ul"],
  ["build-more", "button", {}, { hidden: true }],
  ["build-preview", "section", {}, { hidden: true }],
  ["build-scroll", "div"],
  ["build-views", "div", {}, { hidden: true }],
  ["build-view-chat", "button", { "aria-pressed": "true" }],
  ["build-view-preview", "button", { "aria-pressed": "false" }],
  ["build-width-desktop", "button", { "aria-pressed": "true" }],
  ["build-width-phone", "button", { "aria-pressed": "false" }],
  ["build-page", "select", {}, { disabled: true }],
  ["build-reload", "button"],
  ["build-open", "a", { target: "_blank", rel: "noopener noreferrer" }, { hidden: true }],
  ["build-preview-note", "p"],
  ["build-frame-box", "div", {}, { className: "build-frame-box" }],
  ["build-frame", "iframe", { sandbox: SANDBOX, referrerpolicy: "no-referrer" }, { hidden: true }],
  ["build-address", "p"],
  ["build-qr", "button", { "aria-expanded": "false", "aria-controls": "build-qr-pop" }, { hidden: true }],
  ["build-qr-pop", "div", { role: "dialog" }, { hidden: true }],
  ["build-site", "section", {}, { hidden: true }],
];

function storage(initial) {
  const items = new Map(Object.entries(initial || {}));
  return {
    getItem: (k) => (items.has(k) ? items.get(k) : null),
    setItem: (k, v) => items.set(k, String(v)),
    removeItem: (k) => items.delete(k),
    items,
  };
}

function json(status, body, headers) {
  return { status, body, headers: headers || {} };
}

const ERR = (status, code, headers) => json(status, { error: { code, message: "service words for " + code } }, headers);

// A stream as service.py sends it: "event: x\ndata: {...}\n\n", with ": ping\n\n" comments
// where an event is the string "ping". Split mid-event, so the parser must join chunks.
function sse(events) {
  const text = events
    .map((e) => (e === "ping" ? ": ping\n\n" : "event: " + e[0] + "\ndata: " + JSON.stringify(e[1]) + "\n\n"))
    .join("");
  const bytes = new TextEncoder().encode(text);
  const third = Math.floor(bytes.length / 3);
  return {
    status: 200,
    stream: [bytes.slice(0, third), bytes.slice(third, 2 * third), bytes.slice(2 * third)],
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform" },
  };
}

function response(reply) {
  const lower = Object.fromEntries(Object.entries(reply.headers || {}).map(([k, v]) => [k.toLowerCase(), v]));
  const res = {
    status: reply.status,
    headers: { get: (name) => (name.toLowerCase() in lower ? lower[name.toLowerCase()] : null) },
    json: async () => {
      if (reply.body === undefined) throw new SyntaxError("no JSON");
      return reply.body;
    },
    body: null,
  };
  if (reply.stream) {
    const chunks = reply.stream.slice();
    res.body = {
      getReader: () => ({
        read: async () => (chunks.length ? { done: false, value: chunks.shift() } : { done: true, value: undefined }),
      }),
    };
  }
  return res;
}

async function flush() {
  for (let i = 0; i < 80; i++) await new Promise((r) => setImmediate(r));
}

// A photo as the browser gives it: name, type, size and its bytes.
function photo(name, type, size) {
  const bytes = new Uint8Array(size).map((_, i) => i % 251);
  return { name, type, size, arrayBuffer: async () => bytes.buffer.slice(0) };
}

// A fresh page. replies: "METHOD url" -> list of answers (each used once, in order). With
// nothing queued, "Your builds" (GET /v1/chats) answers an empty list; anything else fails
// like a network error.
// A small IndexedDB with one database the way compose.js leaves it: open() -> onsuccess,
// transaction(store).objectStore(store).get/put/delete, then tx.oncomplete. Every read and
// delete is recorded. broken: open() fails, as in browsers that block IndexedDB.
function fakeIndexedDB(records, broken) {
  const stores = new Map(Object.entries(records || {}).map(([k, v]) => [k, new Map(Object.entries(v))]));
  const log = [];
  const later = (fn) => setImmediate(fn);
  return {
    log,
    stores,
    open(name, version) {
      log.push(["open", name, version]);
      const request = { result: null };
      later(() => {
        if (broken) {
          request.onerror && request.onerror();
          return;
        }
        const db = {
          closed: false,
          createObjectStore(store) {
            stores.set(name + "/" + store, new Map());
          },
          transaction(store, mode) {
            const map = stores.get(name + "/" + store) || new Map();
            stores.set(name + "/" + store, map);
            const tx = {};
            let pending = 0;
            const done = () => later(() => {
              if (pending === 0 && tx.oncomplete) tx.oncomplete();
            });
            tx.objectStore = () => ({
              get(key) {
                log.push(["get", key, mode]);
                const r = {};
                pending++;
                later(() => {
                  r.result = map.get(key);
                  r.onsuccess && r.onsuccess();
                  pending--;
                  done();
                });
                return r;
              },
              put(value, key) {
                log.push(["put", key]);
                map.set(key, value);
                done();
              },
              delete(key) {
                log.push(["delete", key]);
                pending++;
                later(() => {
                  map.delete(key);
                  pending--;
                  done();
                });
              },
            });
            return tx;
          },
          close() {
            this.closed = true;
          },
        };
        request.result = db;
        if (!stores.has(name + "/photos")) {
          request.onupgradeneeded && request.onupgradeneeded();
        }
        request.onsuccess && request.onsuccess();
      });
      return request;
    },
  };
}

// A photo as IndexedDB gives it back: a Blob with its size and bytes.
function blob(size) {
  const bytes = new Uint8Array(size).map((_, i) => i % 251);
  return { size, arrayBuffer: async () => bytes.buffer.slice(0) };
}

async function page({ search = "", session = {}, replies = {}, now = Date.UTC(2026, 11, 2, 12), idb = {}, idbBroken = false, clipboardFails = false, execCopy = null } = {}) {
  // What the page draws on a canvas (the QR code's PNG), and the files it saves.
  const canvases = [];
  const saved = [];
  const document = {
    activeElement: null,
    byId: {},
    listeners: {},
    getElementById(id) {
      return this.byId[id] || null;
    },
    createElement(tag) {
      const node = new FakeElement(tag, document);
      if (tag === "canvas") {
        const fills = [];
        node.getContext = () => ({
          fillStyle: "",
          fillRect(x, y, w, h) {
            fills.push([this.fillStyle, x, y, w, h]);
          },
        });
        node.toBlob = (done, type) => done({ type, canvas: node, fills });
        canvases.push(node);
      }
      return node;
    },
    addEventListener(type, handler) {
      (this.listeners[type] ||= []).push(handler);
    },
  };
  // The old way to copy (a selected field), only when a check asks for it.
  const execCopied = [];
  if (execCopy !== null) {
    document.execCommand = (command) => {
      const field = document.body.children.find((n) => n.tagName === "TEXTAREA" && n.selected);
      if (command === "copy" && field && execCopy) execCopied.push(field.value);
      return command === "copy" && execCopy;
    };
  }
  document.body = new FakeElement("body", document);
  const bodyAppend = document.body.append.bind(document.body);
  document.body.append = (...nodes) => {
    for (const n of nodes) {
      if (n.tagName === "A") n.click = () => saved.push({ href: n.href, download: n.getAttribute("download") });
      if (n.tagName === "TEXTAREA") n.select = () => (n.selected = true);
    }
    bodyAppend(...nodes);
  };
  for (const [id, tag, attrs = {}, props = {}] of PAGE) {
    const el = new FakeElement(tag, document);
    el.id = id;
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    Object.assign(el, props);
    document.byId[id] = el;
  }
  // Every attribute the script sets on the frame, in order.
  const frameWrites = [];
  const frame = document.byId["build-frame"];
  const set = frame.setAttribute.bind(frame);
  frame.setAttribute = (name, value) => {
    frameWrites.push([name, String(value)]);
    set(name, value);
  };
  const remove = frame.removeAttribute.bind(frame);
  frame.removeAttribute = (name) => {
    frameWrites.push([name, null]);
    remove(name);
  };
  const calls = [];
  const queues = Object.fromEntries(Object.entries(replies).map(([k, v]) => [k, v.slice()]));
  function fetch(url, options) {
    calls.push({ url, options });
    const key = (options.method || "GET") + " " + url;
    const queue = queues[key] || [];
    let reply = queue.shift();
    if (!reply && key === CHATS) reply = json(200, { chats: [], next_cursor: null });
    if (!reply || reply === "network") return Promise.reject(new TypeError("Failed to fetch"));
    return Promise.resolve(response(reply));
  }
  const timers = [];
  const clock = { now };
  class FakeDate extends Date {
    static now() {
      return clock.now;
    }
  }
  const blobs = { made: [], revoked: [], byUrl: {} };
  class FakeURL extends URL {
    static createObjectURL(file) {
      const url = "blob:https://www.example.com/" + (blobs.made.length + 1);
      blobs.made.push([url, file.name]);
      blobs.byUrl[url] = file;
      return url;
    }
    static revokeObjectURL(url) {
      blobs.revoked.push(url);
    }
  }
  const history = [];
  const location = { pathname: "/build", search };
  const indexedDB = fakeIndexedDB(idb, idbBroken);
  const copied = [];
  const window = {
    navigator: {
      clipboard: {
        writeText: async (text) => {
          if (clipboardFails) throw new Error("NotAllowedError");
          copied.push(text);
        },
      },
    },
    indexedDB,
    sessionStorage: storage(session),
    location,
    history: {
      replaceState(_state, _title, url) {
        history.push(url);
        const [path, query] = url.split("?");
        location.pathname = path;
        location.search = query ? "?" + query : "";
      },
    },
  };
  const context = {
    document,
    window,
    fetch,
    URL: FakeURL,
    URLSearchParams,
    TextDecoder,
    Blob: class {
      constructor(parts, options) {
        this.parts = parts;
        this.type = (options && options.type) || "";
      }
    },
    JSON,
    Date: FakeDate,
    Math,
    Array,
    Uint8Array,
    String,
    btoa,
    console,
    setTimeout: (fn, ms) => {
      timers.push({ fn, ms });
      return timers.length;
    },
    clearTimeout: (id) => {
      if (timers[id - 1]) timers[id - 1].fn = null;
    },
  };
  vm.createContext(context);
  vm.runInContext(QR_SCRIPT, context);
  // Every text the page asks qr.js to encode.
  const encoded = [];
  const encode = window.AgentackQR.encode;
  window.AgentackQR.encode = (text) => {
    encoded.push(text);
    return encode(text);
  };
  vm.runInContext(SCRIPT, context);
  await flush();
  const $ = (id) => document.byId[id];
  const p = {
    $,
    calls,
    timers,
    clock,
    history,
    blobs,
    frameWrites,
    indexedDB,
    encoded,
    copied,
    execCopied,
    saved,
    canvases,
    document,
    session: window.sessionStorage,
    location,
    work: () => calls.filter((c) => !c.url.startsWith(BUILD + "/v1/chats?")),
    builds: () => calls.filter((c) => c.url === BUILD + "/v1/build"),
    bodies: () => calls.filter((c) => c.url === BUILD + "/v1/build").map((c) => JSON.parse(c.options.body)),
    mints: () => calls.filter((c) => c.url === "/v1/build-tokens"),
    async send(text) {
      $("build-message").value = text;
      await $("build-form").fire("submit");
      await flush();
    },
    async click(el) {
      await el.fire("click");
      await flush();
    },
    async pickPhotos(files) {
      await pick($("build-photo-input"), files);
      await flush();
    },
    async runTimers() {
      const due = timers.splice(0).filter((t) => t.fn);
      for (const t of due) t.fn();
      await flush();
    },
    items: () => $("build-log").children,
    logText: () => $("build-log").children.map((li) => li.textContent),
    progress: () => $("build-log").children.filter((li) => li.className === "from-progress").map((li) => li.textContent),
    find: (root, test) => {
      for (const node of root.walk()) if (test(node)) return node;
      return null;
    },
    all: (root, test) => [...root.walk()].filter(test),
    card: () => $("build-log").children.find((li) => li.className.includes("build-question-item")),
    summary: () => $("build-log").children.find((li) => li.className.includes("build-summary")),
    frameSrc: () => $("build-frame").getAttribute("src"),
  };
  return p;
}

const MINT = (token, seconds = 3600) => json(201, { token, expires_at: "2026-12-02T13:00:00Z", expires_in: seconds });
const SIGNED_IN = { "GET /v1/account": [json(200, ACCOUNT)] };
const PUBLISHED = (version = 1, url = SITE) => ["published", { url, site_id: "11111111-1111-4111-8111-111111111111", version }];
const QUESTIONS = [
  {
    id: "name",
    text: "What is the bakery called?",
    options: [
      { value: "padaria_sol", label: "Padaria Sol", description: "A name the builder suggests" },
      { value: "no_name", label: "No name yet", description: "" },
    ],
    recommended: "padaria_sol",
    allow_custom: true,
  },
  {
    id: "goal",
    text: "What should visitors do?",
    options: [
      { value: "visit", label: "Visit the shop", description: "Hours and a map" },
      { value: "order_ahead", label: "Order ahead", description: "A menu with prices" },
      { value: "follow", label: "Follow the news", description: "" },
    ],
    recommended: "order_ahead",
    allow_custom: false,
  },
];
const SUMMARY = {
  text: "A warm two-page site with a menu.",
  made_up: [{ what: "Opening hours", value: "Mon–Sat 7:00–19:00" }, { what: "Address", value: "Rua <Falsa> 1" }],
  suggestions: [{ label: "Add real shop details", message: "Use these hours: Mon–Fri 8:00–18:00" }],
};
// A whole first build, in docs/API.md's order, with one fix round.
const FIRST_BUILD = [
  ["chat", { chat_id: CHAT }],
  ["planning", {}],
  ["plan", { summary: "A warm bakery site.", pages: ["Home", "Menu"], style: "warm and rustic" }],
  ["building", {}],
  ["file", { path: "index.html", round: 0 }],
  ["file", { path: "styles.css", round: 0 }],
  ["file", { path: "menu.html", round: 0 }],
  ["preview", { url: DRAFT_0, round: 0 }],
  "ping",
  ["checking", {}],
  ["checks", { problems: ["menu.html links to a missing page <x>"] }],
  ["reviewing", {}],
  ["review", { issues: ["The menu has no prices"], round: 0 }],
  ["fixing", { n_issues: 2, round: 1 }],
  ["file", { path: "menu.html", round: 1 }],
  ["file", { path: "about/team.html", round: 1 }],
  ["preview", { url: DRAFT_1, round: 1 }],
  ["checking", {}],
  ["checks", { problems: [] }],
  ["reviewing", {}],
  ["review", { issues: [], round: 1 }],
  ["summary", SUMMARY],
  ["preview", { url: SITE, round: 1 }],
  PUBLISHED(1),
];

// 1. Signed out
{
  const p = await page({ replies: { "GET /v1/account": [ERR(401, "unauthorized")] } });
  check("signed out: the sign-in card shows and the chat hides", p.$("build-signin").hidden === false && p.$("build-chat").hidden === true);
  check("signed out: no build token is asked for, no builds are listed", p.calls.length === 1);
  await p.send("a site");
  check("signed out: Send does nothing", p.calls.length === 1, p.calls.map((c) => c.url));
}

// 2. A whole build: every event, the preview of each round, the summary, the live site
{
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [
        sse(FIRST_BUILD),
        sse([["chat", { chat_id: CHAT }], ["planning", {}], ["plan", { summary: "Bluer.", pages: ["Home"], style: "blue" }], ["building", {}],
          ["file", { path: "styles.css", round: 0 }], ["preview", { url: BUILD + "/preview/tok2/index.html", round: 0 }], ["checking", {}],
          ["checks", { problems: [] }], ["reviewing", {}], ["review", { issues: [], round: 0 }],
          ["summary", { text: "Now blue.", made_up: [], suggestions: [] }], ["preview", { url: SITE, round: 0 }], PUBLISHED(2)]),
        sse([["chat", { chat_id: CHAT }], ["renamed", { url: "https://sweet-lisbon.sites.example.com/", site_id: "s", name: "sweet-lisbon" }]]),
      ],
    },
  });
  check("session: the chat shows", p.$("build-chat").hidden === false && p.$("build-signin").hidden === true);
  const limits = p.$("build-limits").textContent;
  check("session: the limits show as a short pill", !p.$("build-limits").hidden && limits === "1 of 3 sites · 2 of 10 updates", limits);
  const limitsTitle = p.$("build-limits").getAttribute("title");
  check("session: the limits are explained in full in its title", limitsTitle.includes("You have 1 of 3 sites.") && limitsTitle.includes("Updates used: 2 of 10"), limitsTitle);
  const account = p.calls[0];
  check("session: AgenTack calls send the cookie, no Authorization, no referrer, no redirects",
    account.options.credentials === "same-origin" && !("Authorization" in account.options.headers) &&
    account.options.referrerPolicy === "no-referrer" && account.options.redirect === "error" && account.options.cache === "no-store");
  check("preview: hidden before any draft", p.$("build-preview").hidden === true && p.frameSrc() === null);
  await p.send("  A website for my bakery  ");
  const mint = p.mints()[0];
  check("send: a build token is asked for with POST from this page", mint && mint.options.method === "POST" && mint.options.credentials === "same-origin");
  const [start] = p.builds();
  check("send: POST /v1/build gets the token as a Bearer, no cookies, no referrer",
    start && start.options.method === "POST" && start.options.headers.Authorization === "Bearer " + TOKEN_1 &&
    start.options.credentials === "omit" && start.options.mode === "cors" && start.options.referrerPolicy === "no-referrer" &&
    start.options.redirect === "error" && start.options.headers.Accept === "text/event-stream" &&
    start.options.headers["Content-Type"] === "application/json");
  check("send: a new chat sends the trimmed message and chat_id null, nothing else",
    start && start.options.body === JSON.stringify({ message: "A website for my bakery", chat_id: null }), start && start.options.body);
  check("send: the box is emptied", p.$("build-message").value === "");
  const feed = p.progress();
  const expected = [
    "Planning your site…",
    "Plan: A warm bakery site.",
    "Pages: Home, Menu",
    "Style: warm and rustic",
    "Writing the site…",
    "Writing index.html…",
    "Writing styles.css…",
    "Writing menu.html…",
    "A first draft is in the preview.",
    "Checking the code…",
    "The checks found 1 problem:menu.html links to a missing page <x>",
    "Reviewing the site…",
    "The review asks for changes:The menu has no prices",
    "Fixing (round 1): 2 issues to fix…",
    "Writing menu.html…",
    "Writing about/team.html…",
    "The fixed draft (round 1) is in the preview.",
    "Checking the code…",
    "The checks passed.",
    "Reviewing the site…",
    "The review approved the site.",
  ];
  check("stream: every event is one short line in the chat, in order", JSON.stringify(feed) === JSON.stringify(expected), feed);
  check("events: plan shows its summary, pages and style", feed.includes("Plan: A warm bakery site.") && feed.includes("Pages: Home, Menu") && feed.includes("Style: warm and rustic"));
  check("events: file shows Writing <file>…", feed.includes("Writing index.html…") && feed.includes("Writing about/team.html…"));
  const problems = p.items().find((li) => li.textContent.startsWith("The checks found"));
  check("events: checks lists each problem as text", problems && problems.children[0].tagName === "UL" && problems.children[0].children[0].textContent === "menu.html links to a missing page <x>");
  check("events: review lists each issue", p.items().some((li) => li.textContent === "The review asks for changes:The menu has no prices"));
  check("events: fixing shows the round and the issue count", feed.includes("Fixing (round 1): 2 issues to fix…"));
  check("events: ping comments are skipped", !p.logText().some((t) => t.includes("ping")));
  // The summary card
  const summary = p.summary();
  check("summary: the text shows", summary && summary.children[0].textContent === "A warm two-page site with a menu.");
  const madeUp = summary && p.find(summary, (n) => n.className === "build-made-up");
  check("summary: a clear Made up (please check) list, as text",
    madeUp && madeUp.children[0].tagName === "H3" && madeUp.children[0].textContent === "Made up (please check)" &&
    madeUp.children[2].children.map((li) => li.textContent).join("|") === "Opening hours: Mon–Sat 7:00–19:00|Address: Rua <Falsa> 1",
    madeUp && madeUp.textContent);
  const suggestion = summary && p.find(summary, (n) => n.tagName === "BUTTON");
  check("summary: each suggestion is a button with its label", suggestion && suggestion.textContent === "Add real shop details" && suggestion.getAttribute("type") === "button");
  // The result
  const log = p.logText();
  check("published: the chat shows the request and the site link", log[0] === "A website for my bakery" && log.at(-1) === "Your site is live: " + SITE, log);
  const link = p.items().at(-1).children[0];
  check("published: the link opens in a new tab with noopener noreferrer",
    link && link.tagName === "A" && link.href === SITE && link.getAttribute("target") === "_blank" && link.getAttribute("rel") === "noopener noreferrer");
  check("chat event: the chat id goes in the address", p.history.at(-1) === "/build?chat=" + CHAT, p.history);
  check("chat event: New chat shows", p.$("build-new").hidden === false);
  // The preview through the build
  const srcs = p.frameWrites.filter(([n]) => n === "src").map(([, v]) => v);
  check("preview: each round's draft is loaded, then the live site",
    JSON.stringify(srcs) === JSON.stringify([DRAFT_0, DRAFT_1, SITE]), srcs);
  check("preview: the frame's sandbox is never changed and never gains allow-same-origin",
    p.$("build-frame").getAttribute("sandbox") === SANDBOX && !p.frameWrites.some(([n]) => n !== "src"));
  check("preview: shown beside the chat", p.$("build-preview").hidden === false && p.$("build-chat").className === "build-studio has-preview" && p.$("build-frame").hidden === false);
  check("published: the preview shows the live site with an Open site link",
    p.$("build-open").hidden === false && p.$("build-open").href === SITE && p.$("build-preview-note").textContent === "Your live site, version 1.");
  const options = p.$("build-page").children.map((o) => o.value);
  check("preview: the page picker lists the .html files, home first", JSON.stringify(options) === JSON.stringify(["index.html", "about/team.html", "menu.html"]) && p.$("build-page").disabled === false, options);
  p.$("build-page").value = "about/team.html";
  await p.$("build-page").fire("change");
  check("preview: picking a page loads it from the live site", p.frameSrc() === SITE + "about/team.html", p.frameSrc());
  await p.click(p.$("build-width-phone"));
  check("preview: the phone width switch", p.$("build-frame-box").className === "build-frame-box is-phone" &&
    p.$("build-width-phone").getAttribute("aria-pressed") === "true" && p.$("build-width-desktop").getAttribute("aria-pressed") === "false");
  await p.click(p.$("build-width-desktop"));
  check("preview: and back to desktop", p.$("build-frame-box").className === "build-frame-box" && p.$("build-width-desktop").getAttribute("aria-pressed") === "true");
  const before = p.frameWrites.length;
  await p.click(p.$("build-reload"));
  check("preview: Reload loads the same page again", p.frameWrites.length === before + 1 && p.frameSrc() === SITE + "about/team.html");
  check("preview: the phone Chat/Preview switch shows once there is a preview", p.$("build-views").hidden === false);
  await p.click(p.$("build-view-preview"));
  check("preview: on a phone, Preview shows the preview alone", p.$("build-chat").getAttribute("data-view") === "preview" &&
    p.$("build-view-preview").getAttribute("aria-pressed") === "true" && p.$("build-view-chat").getAttribute("aria-pressed") === "false");
  await p.click(p.$("build-view-chat"));
  check("preview: and Chat goes back to the chat", p.$("build-chat").getAttribute("data-view") === "chat" && p.$("build-view-chat").getAttribute("aria-pressed") === "true");
  // A suggestion fills the box; nothing is sent until Send.
  const sentBefore = p.builds().length;
  await p.click(suggestion);
  check("suggestions: a click puts the message in the box to edit, and sends nothing",
    p.$("build-message").value === "Use these hours: Mon–Fri 8:00–18:00" && p.builds().length === sentBefore && p.$("build-message") === p.$("build-message").ownerDocument.activeElement);
  await p.send("make it blue");
  const follow = p.builds()[1];
  check("follow-up: same route, with the chat id", follow && follow.options.body === JSON.stringify({ message: "make it blue", chat_id: CHAT }), follow && follow.options.body);
  check("follow-up: a new version says so", p.logText().at(-1) === "Updated (version 2): " + SITE, p.logText());
  check("follow-up: the token is reused while it has time left", p.mints().length === 1);
  check("follow-up: the button and box are usable again", p.$("build-send").disabled === false && p.$("build-message").disabled === false);
  await p.send("call it sweet-lisbon");
  check("renamed: the new address shows as a link", p.logText().at(-1) === "Renamed. Your site is now at https://sweet-lisbon.sites.example.com/", p.logText());
  check("renamed: the preview and Open site follow the new address", p.$("build-open").href === "https://sweet-lisbon.sites.example.com/" && p.frameSrc().startsWith("https://sweet-lisbon.sites.example.com/"));
  await p.click(p.$("build-new"));
  check("new chat: clears the chat, the preview and the address", p.logText().length === 0 && p.history.at(-1) === "/build" &&
    p.$("build-new").hidden === true && p.$("build-preview").hidden === true && p.frameSrc() === null);
  check("new chat: the Chat/Preview switch goes away", p.$("build-views").hidden === true && p.$("build-chat").getAttribute("data-view") === "chat");
}

// 3. Questions: the card, submit, skip, write your own
async function askedPage(more = []) {
  return page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["planning", {}], ["questions", { questions: QUESTIONS }]]), ...more],
    },
  });
}
const AFTER_ANSWERS = sse([["chat", { chat_id: CHAT }], ["planning", {}], ["plan", { summary: "S", pages: ["Home"], style: "x" }], ["building", {}], ["summary", { text: "Done.", made_up: [], suggestions: [] }], PUBLISHED(1)]);
{
  const p = await askedPage([AFTER_ANSWERS]);
  await p.send("a website for my bakery");
  const card = p.card();
  check("questions: the stream ends on a card, nothing is built", card && p.builds().length === 1 && p.$("build-preview").hidden === true &&
    p.$("build-status").textContent.includes("Answer the questions"));
  const fieldsets = p.all(card, (n) => n.tagName === "FIELDSET");
  check("questions: one fieldset per question, its text as the legend",
    fieldsets.length === 2 && fieldsets[0].children[0].tagName === "LEGEND" && fieldsets[0].children[0].textContent === "What is the bakery called?");
  const radios = p.all(fieldsets[1], (n) => n.tagName === "INPUT" && n.getAttribute("type") === "radio");
  check("questions: a radio per option, one group per question", radios.length === 3 && radios.every((r) => r.getAttribute("name") === radios[0].getAttribute("name")) &&
    p.all(fieldsets[0], (n) => n.getAttribute && n.getAttribute("type") === "radio")[0].getAttribute("name") !== radios[0].getAttribute("name"));
  const labels = p.all(fieldsets[1], (n) => n.tagName === "LABEL");
  check("questions: each label is tied to its radio", labels.every((l, i) => l.getAttribute("for") === radios[i].id && radios[i].id));
  check("questions: the recommended option is marked and preselected",
    radios[1].checked === true && radios[0].checked === false && labels[1].textContent === "Order ahead (recommended)" && labels[0].textContent === "Visit the shop");
  const hint = p.find(fieldsets[1], (n) => n.className === "hint");
  check("questions: descriptions show under the label and describe the radio",
    hint && hint.textContent === "Hours and a map" && radios[0].getAttribute("aria-describedby") === hint.id);
  check("questions: Write your own only where allowed",
    p.all(fieldsets[0], (n) => n.tagName === "INPUT" && n.getAttribute("type") === "text").length === 1 &&
    p.all(fieldsets[1], (n) => n.tagName === "INPUT" && n.getAttribute("type") === "text").length === 0);
  check("questions: the first chosen answer gets the focus", p.$("build-log").ownerDocument.activeElement === p.all(fieldsets[0], (n) => n.getAttribute && n.getAttribute("type") === "radio")[0]);
  // Pick "Visit the shop" instead of the recommended one, keep "Padaria Sol".
  radios[0].checked = true;
  radios[1].checked = false;
  const form = p.find(card, (n) => n.tagName === "FORM");
  await form.fire("submit");
  await flush();
  const body = p.builds()[1] && p.builds()[1].options.body;
  check("questions: submit sends chat_id and the option values, nothing else",
    body === JSON.stringify({ chat_id: CHAT, answers: { name: "padaria_sol", goal: "visit" } }), body);
  check("questions: the answers show in the chat, the card is put away",
    p.logText().includes("My answers: Padaria Sol; Visit the shop") && card.className.includes("is-answered") &&
    p.all(card, (n) => n.tagName === "INPUT" || n.tagName === "BUTTON").every((n) => n.disabled === true));
  check("questions: answering starts the build", p.logText().at(-1) === "Your site is live: " + SITE);
}
{
  const p = await askedPage([AFTER_ANSWERS]);
  await p.send("a website for my bakery");
  const skip = p.find(p.card(), (n) => n.tagName === "BUTTON" && n.textContent === "Skip");
  check("questions: Skip says what it does", skip && skip.getAttribute("aria-label") === "Skip the questions and use the recommended answers");
  await p.click(skip);
  check("questions: skip sends answers \"skip\"", p.builds()[1] && p.builds()[1].options.body === JSON.stringify({ chat_id: CHAT, answers: "skip" }), p.builds()[1] && p.builds()[1].options.body);
}
{
  const p = await askedPage([AFTER_ANSWERS]);
  await p.send("a website for my bakery");
  const card = p.card();
  const own = p.find(card, (n) => n.tagName === "INPUT" && n.getAttribute("type") === "text");
  const ownRadio = own.parentNode.children[0];
  check("questions: the own answer field has a label and a 200 limit", own.getAttribute("aria-label") === "Your own answer: What is the bakery called?" && own.getAttribute("maxlength") === "200");
  ownRadio.checked = true;
  p.all(card, (n) => n.getAttribute && n.getAttribute("type") === "radio" && n.value === "padaria_sol")[0].checked = false;
  const form = p.find(card, (n) => n.tagName === "FORM");
  await form.fire("submit");
  await flush();
  const error = p.find(card, (n) => n.className === "error");
  check("questions: write your own, left empty, asks for it and sends nothing", p.builds().length === 1 && error.textContent.includes("Write your own answer") && error.getAttribute("role") === "alert");
  own.value = "  Pão da Avó  ";
  await own.fire("input");
  check("questions: typing chooses Write your own", ownRadio.checked === true);
  await form.fire("submit");
  await flush();
  check("questions: write your own sends the person's text",
    p.builds()[1] && p.builds()[1].options.body === JSON.stringify({ chat_id: CHAT, answers: { name: "Pão da Avó", goal: "order_ahead" } }), p.builds()[1] && p.builds()[1].options.body);
}
{
  const p = await askedPage([ERR(409, "not_waiting")]);
  p.calls.length; // the chat is read again after not_waiting
  await p.send("a website for my bakery");
  const card = p.card();
  await p.click(p.find(card, (n) => n.tagName === "BUTTON" && n.textContent === "Skip"));
  check("questions: not_waiting is explained and the chat is read again",
    p.$("build-error").textContent.includes("already answered") && p.calls.some((c) => c.url === BUILD + "/v1/chats/" + CHAT) && !p.logText().some((t) => t.startsWith("Skip the questions")));
}
{
  const p = await askedPage([ERR(503, "busy", { "Retry-After": "120" }), AFTER_ANSWERS]);
  await p.send("a website for my bakery");
  const card = p.card();
  await p.click(p.find(card, (n) => n.tagName === "BUTTON" && n.textContent === "Skip"));
  check("questions: an error before the build leaves the card usable to try again",
    p.$("build-error").textContent.includes("busy") && p.all(card, (n) => n.tagName === "BUTTON").every((n) => n.disabled === false));
}
{
  const p = await askedPage([sse([["chat", { chat_id: CHAT }], ["planning", {}], PUBLISHED(1)])]);
  await p.send("a website for my bakery");
  const card = p.card();
  await p.send("never mind, a site for my yoga studio");
  check("questions: a message instead of answers goes as a message and puts the card away",
    p.builds()[1].options.body === JSON.stringify({ message: "never mind, a site for my yoga studio", chat_id: CHAT }) && card.className.includes("is-answered"));
}

// 4. Photos
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [ERR(422, "image_invalid"), sse([["chat", { chat_id: CHAT }], PUBLISHED(1)])] },
  });
  await p.pickPhotos([photo("Logo Final.PNG", "image/png", 300), photo("shop.jpg", "image/jpeg", 600)]);
  const list = p.$("build-photos").children;
  check("photos: each picked photo is listed with a thumbnail", list.length === 2 && list[0].children[0].tagName === "IMG" &&
    list[0].children[0].getAttribute("src") === "blob:https://www.example.com/1" && list[0].children[0].getAttribute("alt") === "");
  check("photos: the name and size are there as text", list[1].textContent.startsWith("shop.jpg (1 KB)") && list[1].getAttribute("title") === "shop.jpg");
  const role = p.find(list[0], (n) => n.tagName === "SELECT");
  check("photos: a role for each (photo, logo or a caption), photo first",
    role.children.map((o) => o.value).join(",") === "photo,logo,caption" && role.value === "photo" && p.find(list[0], (n) => n.tagName === "LABEL").getAttribute("for") === role.id);
  role.value = "logo";
  const role2 = p.find(list[1], (n) => n.tagName === "SELECT");
  role2.value = "caption";
  await role2.fire("change");
  const caption = p.find(list[1], (n) => n.tagName === "INPUT");
  check("photos: Caption… shows a caption field of up to 80 characters", caption.hidden === false && caption.getAttribute("maxlength") === "80");
  await p.send("a bakery");
  check("photos: an empty caption is asked for, nothing is sent", p.builds().length === 0 && p.$("build-photo-error").textContent.includes("Write a short caption for shop.jpg"));
  caption.value = "our shop front";
  await p.send("a bakery");
  const sent = p.bodies()[0];
  const expectB64 = (n) => Buffer.from(new Uint8Array(n).map((_, i) => i % 251)).toString("base64");
  check("photos: sent as images with name, role and standard base64, after message and chat_id",
    sent && JSON.stringify(Object.keys(sent)) === JSON.stringify(["message", "chat_id", "images"]) &&
    JSON.stringify(sent.images) === JSON.stringify([
      { name: "Logo Final.PNG", role: "logo", data: expectB64(300) },
      { name: "shop.jpg", role: "our shop front", data: expectB64(600) },
    ]), sent && sent.images && sent.images.map((i) => [i.name, i.role]));
  check("photos: an error before the build keeps the photos and the message",
    p.$("build-error").textContent.includes("couldn't be read") && p.$("build-photos").children.length === 2 && p.$("build-message").value === "a bakery");
  await p.send("a bakery");
  check("photos: the chat line says how many were sent", p.logText()[0] === "a bakery (with 2 photos)", p.logText());
  check("photos: once the build starts they are cleared and their blob: URLs revoked",
    p.$("build-photos").children.length === 0 && p.blobs.revoked.length === 2);
}
{
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)] } });
  await p.pickPhotos([photo("a.gif", "image/gif", 10), photo("notes.txt", "", 10), photo("empty.webp", "image/webp", 0)]);
  check("photos: only PNG, JPG and WebP, never empty, each explained",
    p.$("build-photos").children.length === 0 &&
    ["a.gif isn't a PNG, JPG or WebP image.", "notes.txt isn't a PNG, JPG or WebP image.", "empty.webp is empty."].every((t) => p.$("build-photo-error").textContent.includes(t)),
    p.$("build-photo-error").textContent);
  check("photos: the file input is reset after each pick", p.$("build-photo-input").value === "");
  await p.pickPhotos([photo("big.jpg", "image/jpeg", 5000000), photo("bigger.png", "image/png", 1500000), photo("ok.webp", "", 900000)]);
  check("photos: up to 6 MB in all, checked before reading anything",
    p.$("build-photos").children.length === 2 && p.$("build-photo-error").textContent === "bigger.png is too big: your photos can be up to 6 MB in all.",
    p.$("build-photo-error").textContent);
  await p.pickPhotos([photo("c.png", "image/png", 10), photo("d.png", "image/png", 10)]);
  check("photos: at most 3", p.$("build-photos").children.length === 3 && p.$("build-photo-error").textContent.includes("up to 3 photos, so d.png was left out"));
  const remove = p.find(p.$("build-photos").children[0], (n) => n.tagName === "BUTTON");
  check("photos: × names its photo", remove.textContent === "×" && remove.getAttribute("aria-label") === "Remove big.jpg");
  await p.click(remove);
  check("photos: Remove takes it out and frees its blob: URL", p.$("build-photos").children.length === 2 && p.blobs.revoked.includes("blob:https://www.example.com/1"));
}
for (const [code, words] of [["payload_too_large", "too big to send together"], ["image_too_large", "can't be made small enough"], ["image_invalid", "PNG, JPG or WebP"]]) {
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [ERR(code === "payload_too_large" ? 413 : 422, code)] } });
  await p.pickPhotos([photo("a.png", "image/png", 10)]);
  await p.send("x");
  check("photos: " + code + " is explained", p.$("build-error").textContent.includes(words), p.$("build-error").textContent);
}
{
  const p = await askedPage([AFTER_ANSWERS]);
  await p.pickPhotos([photo("a.png", "image/png", 10)]);
  await p.send("a website for my bakery");
  check("photos: sent with the first message", p.bodies()[0].images.length === 1);
}

// 5. Preview rules: only the build service's /preview/ URLs and the sites; refusals
for (const [label, url] of [
  ["another origin", "https://evil.example.com/preview/tok/index.html"],
  ["the build service outside /preview/", BUILD + "/v1/chats"],
  ["a look-alike host", "https://build.example.com.evil.example/preview/tok/index.html"],
  ["javascript:", "javascript:alert(1)//" + BUILD + "/preview/t/index.html"],
]) {
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["building", {}], ["preview", { url, round: 0 }], ["failed", { code: "internal_error" }]])] },
  });
  await p.send("x");
  check("preview: never loads " + label, p.frameSrc() === null && p.$("build-preview").hidden === true && p.frameWrites.length === 0);
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["building", {}],
      ["file", { path: "../../v1/x.html", round: 0 }], ["file", { path: "/abs.html", round: 0 }], ["file", { path: "ok.html", round: 0 }],
      ["preview", { url: DRAFT_0, round: 0 }], ["failed", { code: "llm_timeout" }]])] },
  });
  await p.send("x");
  check("preview: the page picker skips unsafe paths", p.$("build-page").children.map((o) => o.value).join(",") === "index.html,ok.html");
  p.$("build-page").value = "ok.html";
  await p.$("build-page").fire("change");
  check("preview: a draft page stays under its preview link", p.frameSrc() === BUILD + "/preview/tok0.sig_A-1/ok.html", p.frameSrc());
  check("failed: the draft stays, marked as not published", p.$("build-preview-note").textContent === "This draft wasn't published." && p.$("build-error").textContent.includes("didn't answer in time"));
  check("preview: no Open site link for a draft", p.$("build-open").hidden === true);
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["building", {}],
      ["preview", { url: DRAFT_0, round: 0 }], ["reviewing", {}], ["refused", { reason: "I can't build <that>." }], ["preview", { url: DRAFT_1, round: 1 }]])] },
  });
  await p.send("something bad");
  const item = p.items().at(-1);
  check("refused: the reason shows as plain text, marked",
    item.textContent === "I can't build <that>." && item.className.includes("is-problem") && item.children.length === 0);
  check("refused: the draft shown before is taken away at once",
    p.frameSrc() === null && p.$("build-frame").hidden === true && p.$("build-preview").hidden === true && p.$("build-open").hidden === true);
  check("refused: nothing after it is handled", !p.frameWrites.some(([n, v]) => v === DRAFT_1));
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["planning", {}], ["refused", { reason: "No." }]])] },
  });
  await p.send("something bad");
  check("refused: a refused build never shows a preview", !p.frameWrites.some(([n, v]) => n === "src" && v !== null) && p.$("build-preview").hidden === true);
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], PUBLISHED(1, "https://elsewhere.example.com/")])] },
  });
  await p.send("x");
  check("published: a live address outside the sites is linked, never framed",
    !p.frameWrites.some(([n, v]) => n === "src" && v !== null) && p.$("build-open").hidden === false && p.$("build-open").href === "https://elsewhere.example.com/");
}
{
  const p = await page({
    replies: {
      "GET /v1/account": [json(200, { ...ACCOUNT, kind: "trial" })],
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["preview", { url: DRAFT_0, round: 0 }], PUBLISHED(1)])],
    },
  });
  await p.send("x");
  check("guest: the draft shows, but the live guest site is only linked (it refuses frames)",
    p.frameWrites.some(([, v]) => v === DRAFT_0) && p.frameSrc() === null && p.$("build-frame").hidden === true &&
    p.$("build-open").href === SITE && p.$("build-preview-note").textContent.includes("Guest sites can't be shown inside another page"));
}
{
  // Reload after 25 minutes asks for a fresh draft link.
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1), MINT(TOKEN_2)],
      [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["preview", { url: DRAFT_0, round: 0 }], ["failed", { code: "shutdown" }]])],
      [CHAT_GET]: [json(200, { chat_id: CHAT, created_at: "x", updated_at: "x", messages: [], site: null, build: { running: false }, questions: null,
        draft: { url: BUILD + "/preview/fresh/index.html", round: 0 } })],
    },
  });
  await p.send("x");
  await p.click(p.$("build-reload"));
  check("reload: a fresh draft is just loaded again", p.frameSrc() === DRAFT_0 && !p.calls.some((c) => c.url.endsWith("/v1/chats/" + CHAT)));
  p.clock.now += 26 * 60 * 1000;
  await p.click(p.$("build-reload"));
  check("reload: after 25 minutes it gets the chat's fresh draft link", p.frameSrc() === BUILD + "/preview/fresh/index.html", p.frameSrc());
}

// 6. Tokens: refresh before expiry, and one retry after a 401
{
  const done = () => sse([["chat", { chat_id: "c1" }], PUBLISHED(1)]);
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1), MINT(TOKEN_2)], [BUILD_POST]: [done(), done(), done()] } });
  await p.send("first");
  p.clock.now += 44 * 60 * 1000; // 16 minutes left: still fine
  await p.send("second");
  check("refresh: 16 minutes left keeps the token", p.mints().length === 1);
  p.clock.now += 2 * 60 * 1000; // 14 minutes left: too little for a build
  await p.send("third");
  check("refresh: under 15 minutes left gets a new token first",
    p.mints().length === 2 && p.builds().at(-1).options.headers.Authorization === "Bearer " + TOKEN_2);
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1), MINT(TOKEN_2)], [BUILD_POST]: [ERR(401, "unauthorized"), sse([["chat", { chat_id: "c1" }], PUBLISHED(1)])] },
  });
  await p.send("a site");
  const [first, second] = p.builds();
  check("401: one fresh token and one retry",
    first.options.headers.Authorization === "Bearer " + TOKEN_1 && second && second.options.headers.Authorization === "Bearer " + TOKEN_2 &&
    p.logText().at(-1) === "Your site is live: " + SITE, p.logText());
}
{
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1), MINT(TOKEN_2)], [BUILD_POST]: [ERR(401, "unauthorized"), ERR(401, "unauthorized")] } });
  await p.send("a site");
  check("401 twice: stops and says the sign-in ended", p.builds().length === 2 && p.$("build-error").textContent.includes("sign-in has ended"));
  check("401 twice: the message goes back in the box", p.$("build-message").value === "a site" && p.logText().length === 0);
}

// 7. The service's errors and failure codes, in friendly words
for (const [label, reply, expect] of [
  ["rate_limited", ERR(429, "rate_limited", { "Retry-After": "120" }), "Please try again in about 2 minutes"],
  ["rate_limited until midnight", ERR(429, "rate_limited", { "Retry-After": "36000" }), "about 10 hours"],
  ["busy", ERR(503, "busy", { "Retry-After": "60" }), "The builder is busy"],
  ["guest_builds_off", ERR(403, "guest_builds_off"), "isn't open to guests yet"],
  ["build_running", ERR(409, "build_running"), "already running in this chat"],
  ["not_found", ERR(404, "not_found"), "wasn't found"],
  ["agentack_unavailable", ERR(502, "agentack_unavailable"), "couldn't reach AgenTack"],
  ["validation_error", ERR(422, "validation_error"), "couldn't read that request"],
  ["an unknown code", ERR(500, "boom"), "service words for boom"],
  ["no JSON", json(502, undefined), "Something went wrong with the build"],
  ["network", "network", "Could not reach the builder"],
]) {
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [reply] } });
  await p.send("a site");
  const error = p.$("build-error").textContent;
  check("errors: " + label + " is explained", error.includes(expect), error);
}
for (const [code, expect] of [
  ["quota_exhausted", "AI allowance"],
  ["shutdown", "restarted before your build finished"],
  ["rate_limited", "a lot of builds recently"],
  ["llm_timeout", "didn't answer in time"],
  ["llm_unreachable", "didn't answer in time"],
  ["llm_invalid_output", "couldn't use"],
  ["llm_http_500", "AI service had a problem"],
  ["agentack_timeout", "couldn't reach AgenTack to publish"],
  ["agentack_unreachable", "couldn't reach AgenTack to publish"],
  ["site_limit_reached", "as many sites as it may have"],
  ["trial_limit", "upload rules"],
  ["internal_error", "Something went wrong with the build"],
]) {
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: "c3" }], ["planning", {}], ["failed", { code, status: 422 }]])] },
  });
  await p.send("x");
  check("failed: " + code + " is explained", p.$("build-error").textContent.includes(expect), p.$("build-error").textContent);
}
{
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["published", { url: "javascript:alert(1)", site_id: "s", version: 1 }]])] } });
  await p.send("x");
  check("published: a non-http link is never made a link", !p.items().some((li) => li.children.length) && p.logText()[1] === "The site was published." && p.frameWrites.length === 0);
}
{
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [sse([["chat", { chat_id: "c4" }], ["building", {}], "ping"])],
      ["GET " + BUILD + "/v1/chats/c4"]: [json(200, {
        chat_id: "c4", created_at: "x", updated_at: "x",
        messages: [{ role: "user", text: "x", at: "x" }, { role: "service", text: "Published version 1: " + SITE, at: "x" }],
        site: { id: "s", url: SITE, version: 1 }, build: { running: false }, questions: null, draft: null,
      })],
    },
  });
  await p.send("x");
  check("cut off: says it may still be working and checks again", p.$("build-error").textContent.includes("may still be working") && p.timers.some((t) => t.fn && t.ms === 10000));
  await p.runTimers();
  check("cut off: the check finds the finished site", p.logText().includes("Your site: " + SITE) && p.frameSrc() === SITE, p.logText());
}

// 8. Coming back to a chat
{
  const running = {
    chat_id: CHAT, created_at: "x", updated_at: "x",
    messages: [{ role: "user", text: "A bakery", at: "x" }],
    site: null, build: { running: true, stage: "fixing" }, questions: null, draft: { url: DRAFT_1, round: 1 },
  };
  const finished = {
    ...running,
    messages: [...running.messages,
      { role: "service", text: SUMMARY.text, at: "x", made_up: SUMMARY.made_up, suggestions: SUMMARY.suggestions },
      { role: "service", text: "Published version 1: " + SITE, at: "x" }],
    site: { id: "s", url: SITE, version: 1 }, build: { running: false }, draft: null,
  };
  const p = await page({
    search: "?chat=" + CHAT,
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [CHAT_GET]: [json(200, running), json(200, { ...running, draft: { url: BUILD + "/preview/other/index.html", round: 1 } }), json(200, finished)] },
  });
  const get = p.calls.find((c) => c.url === BUILD + "/v1/chats/" + CHAT);
  check("return: the chat is fetched with the token", get && get.options.method === "GET" && get.options.headers.Authorization === "Bearer " + TOKEN_1 && get.options.credentials === "omit");
  check("return: a running build shows its stage", p.$("build-status").textContent === "Fixing what the checks found…" && p.logText()[0] === "A bakery", p.$("build-status").textContent);
  check("return: the draft shows in the preview", p.frameSrc() === DRAFT_1 && p.$("build-preview-note").textContent.startsWith("Draft after fix round 1"));
  check("return: it checks again in 10 seconds", p.timers.some((t) => t.fn && t.ms === 10000));
  await p.runTimers();
  check("return: the same round's draft is not reloaded on each check", p.frameWrites.filter(([n]) => n === "src").length === 1);
  await p.runTimers();
  check("return: the finished site shows, with its summary card",
    p.logText()[2] === "Published version 1: " + SITE && p.logText().at(-1) === "Your site: " + SITE && p.summary() &&
    p.find(p.summary(), (n) => n.textContent === "Made up (please check)") && p.frameSrc() === SITE, p.logText());
  check("return: no more checks once done", !p.timers.some((t) => t.fn));
}
{
  const p = await page({
    search: "?chat=" + CHAT,
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [CHAT_GET]: [json(200, {
        chat_id: CHAT, created_at: "x", updated_at: "x", site: null, build: { running: false }, draft: null,
        messages: [{ role: "user", text: "a website for my bakery", at: "x" }, { role: "service", text: "A few questions before building.", at: "x", questions: QUESTIONS }],
        questions: QUESTIONS,
      })],
      [BUILD_POST]: [AFTER_ANSWERS],
    },
  });
  check("return: a waiting chat shows its question card", p.card() && p.logText()[1] === "A few questions before building." && p.$("build-status").textContent.includes("Answer the questions"));
  await p.click(p.find(p.card(), (n) => n.tagName === "BUTTON" && n.textContent === "Skip"));
  check("return: and the answers go to that chat", p.builds()[0] && p.builds()[0].options.body === JSON.stringify({ chat_id: CHAT, answers: "skip" }));
}
{
  const p = await page({
    search: "?chat=" + CHAT,
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [CHAT_GET]: [json(200, {
        chat_id: CHAT, created_at: "x", updated_at: "x", site: null, build: { running: false }, questions: null, draft: null,
        messages: [{ role: "user", text: "A bank login page", at: "x" }, { role: "service", text: "Refused: That looks like a phishing page.", at: "x" },
          { role: "user", text: "A bakery", at: "x" }, { role: "service", text: "Failed: llm_http_502", at: "x" }],
      })],
    },
  });
  const log = p.logText();
  check("return: service summaries show, failures in plain words",
    log[1] === "Refused: That looks like a phishing page." && log[3].includes("AI service had a problem") && p.items()[3].className.includes("is-problem") && p.$("build-preview").hidden, log);
}
{
  const p = await page({ search: "?chat=nope", replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], ["GET " + BUILD + "/v1/chats/nope"]: [ERR(404, "not_found")] } });
  check("return: an unknown chat says so and leaves the address", p.$("build-error").textContent.includes("wasn't found") && p.history.at(-1) === "/build");
}
{
  const p = await page({ search: "?chat=../../v1/x", replies: SIGNED_IN });
  check("return: a malformed chat id is ignored", !p.work().some((c) => c.url.startsWith(BUILD)));
}
{
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [ERR(409, "build_running")] } });
  await p.send("x");
  check("build_running in a new chat: nothing to poll", !p.timers.some((t) => t.fn));
}

// 9. "Your builds"
{
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [CHATS]: [json(200, {
        chats: [
          { chat_id: CHAT, title: "A website for my <bakery>", created_at: "x", updated_at: "x", site: { id: "s", url: SITE, version: 2 }, build: { running: false }, waiting_for_answers: false },
          { chat_id: "c2", title: "A yoga studio", created_at: "x", updated_at: "x", site: null, build: { running: true, stage: "file" }, waiting_for_answers: false },
          { chat_id: "../bad", title: "bad", site: null, build: { running: false }, waiting_for_answers: false },
          { chat_id: "c3", title: "Evil", site: { id: "s", url: "javascript:alert(1)", version: 1 }, build: { running: false }, waiting_for_answers: false },
          { chat_id: "c5", title: "A florist", site: null, build: { running: false }, waiting_for_answers: true },
        ],
        next_cursor: "cur sor/1",
      })],
      ["GET " + BUILD + "/v1/chats?limit=10&cursor=cur%20sor%2F1"]: [json(200, {
        chats: [{ chat_id: "c9", title: "Older", created_at: "x", updated_at: "x", site: null, build: { running: false }, waiting_for_answers: false }],
        next_cursor: null,
      })],
    },
  });
  const list = p.calls.find((c) => c.url === BUILD + "/v1/chats?limit=10");
  check("builds: listed with the token, GET, no cookies", list && list.options.method === "GET" && list.options.headers.Authorization === "Bearer " + TOKEN_1 && list.options.credentials === "omit");
  const items = p.$("build-chats").children;
  check("builds: shown with their titles as text, a bad id skipped", !p.$("build-history").hidden && items.length === 4 &&
    items[0].children[0].textContent === "A website for my <bakery>", items.map((i) => i.textContent));
  check("builds: each title opens its chat on /build", items[0].children[0].href === "/build?chat=" + CHAT && items[1].children[0].href === "/build?chat=c2");
  check("builds: a finished one links its site, a running one says so", items[0].children[1].href === SITE &&
    items[0].children[1].getAttribute("rel") === "noopener noreferrer" && items[1].textContent.endsWith("Building now"));
  check("builds: a non-http site is not a link", items[2].children.length === 1);
  check("builds: a chat waiting for answers says so", items[3].textContent === "A florist · Waiting for your answers");
  check("builds: Show more appears with a cursor", p.$("build-more").hidden === false);
  await p.click(p.$("build-more"));
  check("builds: Show more sends the cursor and adds the page", p.$("build-chats").children.length === 5 && p.$("build-chats").children[4].textContent === "Older" && p.$("build-more").hidden === true,
    p.$("build-chats").children.map((i) => i.textContent));
}
{
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)] } });
  check("builds: hidden while there are none", p.$("build-history").hidden === true);
}

// 10. Signed in with the dashboard's key for this tab
{
  const p = await page({
    session: { "agentack.dashboard.key": KEY },
    replies: { "GET /v1/account": [json(200, { ...ACCOUNT, kind: "trial" })], "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [ERR(403, "guest_builds_off")] },
  });
  const [account] = p.calls;
  check("key: AgenTack calls carry the key and no cookie", account.options.headers.Authorization === "Bearer " + KEY && account.options.credentials === "omit");
  check("key: a guest is invited to try, never told it can't", p.$("build-limits").textContent.startsWith("Guest · ") &&
    p.$("build-limits").getAttribute("title").includes("As a guest you can try the AI builder") && !p.$("build-limits").getAttribute("title").includes("can't build"));
  await p.pickPhotos([photo("a.png", "image/png", 10)]);
  await p.send("x");
  check("key: the token is minted with the key", p.mints()[0].options.headers.Authorization === "Bearer " + KEY);
  check("key: the key never goes to the build service", p.calls.filter((c) => c.url.startsWith(BUILD)).every((c) => !JSON.stringify(c.options).includes(KEY)));
  check("key: guest_builds_off is explained", p.$("build-error").textContent.includes("isn't open to guests yet"));
}
{
  const p = await page({ session: { "agentack.dashboard.key": KEY }, replies: { "GET /v1/account": [ERR(401, "unauthorized"), json(200, ACCOUNT)] } });
  check("key: a dead key falls back to the email session", p.calls[1].url === "/v1/account" && p.calls[1].options.credentials === "same-origin" && p.$("build-chat").hidden === false);
}

// 11. Input checks, AgenTack's own limit, and the source
{
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)] } });
  const before = p.calls.length;
  await p.send("   ");
  check("input: an empty message sends nothing", p.calls.length === before && p.$("build-error").textContent.includes("Describe the site"));
  await p.send("x".repeat(4001));
  check("input: over 4000 characters sends nothing", p.calls.length === before && p.$("build-error").textContent.includes("4000"));
}
{
  const p = await page({
    // The first answer goes to "Your builds" on load, which then stays hidden quietly.
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [ERR(429, "rate_limited", { "Retry-After": "600" }), ERR(429, "rate_limited", { "Retry-After": "600" })] },
  });
  check("tokens: no token on load just leaves Your builds hidden", p.$("build-history").hidden === true && p.$("build-error").textContent === "");
  await p.send("a site");
  check("tokens: AgenTack's token limit is explained and nothing is sent to the builder",
    p.$("build-error").textContent.includes("about 10 minutes") && p.builds().length === 0 && p.logText().length === 0, p.$("build-error").textContent);
}
// 12. The home page's hand-off (compose.js): text in sessionStorage, photos in IndexedDB
const HANDOFF = "agentack.build.handoff";
const HANDOFF_STORE = "agentack-handoff/photos";
const NOW = Date.UTC(2026, 11, 2, 12);
const ASK = "A site for my <bakery>, with the menu";
const handoff = (extra) => ({ [HANDOFF]: JSON.stringify({ text: ASK, photos: false, at: NOW - 5000, ...extra }) });
const neverInAUrl = (p, words) => p.calls.every((c) => !c.url.includes(words) && !c.url.includes(encodeURIComponent(words))) &&
  p.history.every((h) => !h.includes(words) && !h.includes(encodeURIComponent(words))) && !p.location.search.includes(encodeURIComponent(words));
{
  const p = await page({
    session: handoff(),
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["planning", {}], PUBLISHED(1)])] },
  });
  check("handoff: the home page's text is read once, deleted, and sent on a new chat",
    p.bodies().length === 1 && JSON.stringify(p.bodies()[0]) === JSON.stringify({ message: ASK, chat_id: null }) &&
    p.session.getItem(HANDOFF) === null && p.logText()[0] === ASK, p.bodies());
  check("handoff: without photos, IndexedDB is never opened", p.indexedDB.log.length === 0, p.indexedDB.log);
  check("handoff: the text never appears in a URL", neverInAUrl(p, ASK) && p.history.at(-1) === "/build?chat=" + CHAT, p.history);
}
{
  const files = [{ name: "logo.png", type: "image/png", data: blob(300) }, { name: "shop.webp", type: "image/webp", data: blob(600) }];
  const p = await page({
    session: handoff({ photos: true }),
    idb: { [HANDOFF_STORE]: { next: { at: NOW - 5000, files } } },
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], PUBLISHED(1)])] },
  });
  const sent = p.bodies()[0];
  const expectB64 = (n) => Buffer.from(new Uint8Array(n).map((_, i) => i % 251)).toString("base64");
  check("handoff: photos are read from IndexedDB, deleted, checked again and sent",
    sent && sent.message === ASK && JSON.stringify(sent.images) === JSON.stringify([
      { name: "logo.png", role: "photo", data: expectB64(300) }, { name: "shop.webp", role: "photo", data: expectB64(600) }]) &&
    !p.indexedDB.stores.get(HANDOFF_STORE).has("next") &&
    JSON.stringify(p.indexedDB.log.filter((e) => e[0] !== "open")) === JSON.stringify([["get", "next", "readwrite"], ["delete", "next"]]),
    [sent && sent.images && sent.images.map((i) => i.name), p.indexedDB.log]);
  check("handoff: the photos never appear in a URL", neverInAUrl(p, "logo.png") && p.session.getItem(HANDOFF) === null);
}
{
  const files = [
    { name: "a.png", type: "image/png", data: blob(10) }, { name: "b.gif", type: "image/gif", data: blob(10) },
    { name: "big.jpg", type: "image/jpeg", data: blob(6000001) },
  ];
  const p = await page({ session: handoff({ photos: true }), idb: { [HANDOFF_STORE]: { next: { at: NOW - 5000, files } } }, replies: { ...SIGNED_IN } });
  check("handoff: photos that break the rules are left out and explained, and nothing is sent until they choose",
    p.builds().length === 0 && p.$("build-photos").children.length === 1 && p.$("build-message").value === ASK &&
    p.$("build-photo-error").textContent.includes("b.gif isn't a PNG, JPG or WebP image.") && p.$("build-photo-error").textContent.includes("big.jpg is too big") &&
    !p.indexedDB.stores.get(HANDOFF_STORE).has("next"), p.$("build-photo-error").textContent);
}
{
  const p = await page({ session: handoff({ photos: true }), replies: { ...SIGNED_IN } });
  check("handoff: photos that didn't come along are asked for, and nothing is sent",
    p.builds().length === 0 && p.$("build-message").value === ASK && p.$("build-photo-error").textContent.includes("didn't come along"));
}
{
  const p = await page({ session: handoff({ photos: true }), idbBroken: true, replies: { ...SIGNED_IN } });
  check("handoff: a browser without IndexedDB keeps the text and asks for the photos", p.builds().length === 0 && p.$("build-message").value === ASK &&
    p.$("build-photo-error").textContent.includes("didn't come along") && p.session.getItem(HANDOFF) === null);
}
{
  const p = await page({ session: handoff({ at: NOW - 31 * 60 * 1000 }), replies: { ...SIGNED_IN } });
  check("handoff: a request older than 30 minutes is deleted unread", p.builds().length === 0 && p.$("build-message").value === "" && p.session.getItem(HANDOFF) === null);
}
{
  const p = await page({ session: { [HANDOFF]: "{not json" }, replies: { ...SIGNED_IN } });
  check("handoff: a malformed one is deleted and ignored", p.builds().length === 0 && p.session.getItem(HANDOFF) === null && p.$("build-error").textContent === "");
}
{
  const p = await page({ session: handoff(), replies: { "GET /v1/account": [ERR(401, "unauthorized")] } });
  check("handoff: signed out, it waits in this tab and the sign-in card says so",
    p.session.getItem(HANDOFF) !== null && p.$("build-signin-note").hidden === false && p.builds().length === 0 && p.indexedDB.log.length === 0);
}
{
  const p = await page({ replies: { "GET /v1/account": [ERR(401, "unauthorized")] } });
  check("handoff: without one, the sign-in card has no note", p.$("build-signin-note").hidden === true);
}
{
  const p = await page({ search: "?chat=" + CHAT, session: handoff(), replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [CHAT_GET]: [json(200, { chat_id: CHAT, messages: [], build: { running: false } })] } });
  check("handoff: coming back to a chat leaves the request alone", p.builds().length === 0 && p.session.getItem(HANDOFF) !== null);
}

// 13. The prompt box: Enter, the photo button, the current step
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["planning", {}], ["building", {}], PUBLISHED(1)])] },
  });
  const key = async (k, shift) => {
    const event = { key: k, shiftKey: !!shift, isComposing: false, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
    for (const h of p.$("build-message").listeners.keydown || []) await h(event);
    await flush();
    return event;
  };
  p.$("build-message").value = "a bakery";
  const shifted = await key("Enter", true);
  check("composer: Shift+Enter makes a new line and sends nothing", p.builds().length === 0 && !shifted.defaultPrevented);
  await p.click(p.$("build-photo-add"));
  check("composer: the photo button opens the file picker", p.$("build-photo-input").clicks === 1);
  const entered = await key("Enter");
  check("composer: Enter sends", p.builds().length === 1 && entered.defaultPrevented && p.bodies()[0].message === "a bakery");
  check("progress: once the build ends no step shows as running", p.$("build-log").children.every((li) => li.getAttribute("data-current") === null));
}
{
  // A build cut off mid-way: the last step is the running one, and only it.
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["planning", {}], ["building", {}]])] },
  });
  const seen = [];
  const log = p.$("build-log");
  const append = log.append.bind(log);
  log.append = (...nodes) => {
    append(...nodes);
    seen.push(log.children.filter((li) => li.getAttribute("data-current") !== null).map((li) => li.textContent));
  };
  await p.send("a bakery");
  check("progress: the current step is marked (a small spinner), and only it",
    JSON.stringify(seen.slice(1)) === JSON.stringify([["Planning your site…"], ["Writing the site…"]]), seen);
}

// 14. The live site's QR code, the preview's address bar
// The text a QR image on the page encodes, read back by tests/js/qr_decode.mjs.
function qrText(img) {
  const src = img && img.getAttribute("src");
  const prefix = "data:image/svg+xml;charset=utf-8,";
  if (!src || !src.startsWith(prefix)) return null;
  return decode(readSvg(decodeURIComponent(src.slice(prefix.length))).grid).text;
}
const qrImg = (p, box) => p.find(box, (n) => n.tagName === "IMG");
const button = (p, box, text) => p.find(box, (n) => n.tagName === "BUTTON" && n.textContent === text);
const RENAMED = "https://sweet-lisbon.sites.example.com/";
const HINT = "Scan it to open your site on a phone. Print it on your menu, flyer or shop window, or share it.";
const GUEST_NOTE = "Guest sites stay online for 1 hour. Sign in with your email to keep it.";
const noDraftEncoded = (p) => p.encoded.every((t) => !t.includes("/preview/") && !t.startsWith(BUILD));
{
  // A draft that never became a site: no QR anywhere, and the bar never shows its link.
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["preview", { url: DRAFT_1, round: 1 }], ["failed", { code: "timeout" }]])] },
  });
  await p.send("a bakery");
  const bar = p.$("build-address");
  check("qr: never built from a preview or draft URL",
    p.encoded.length === 0 && p.$("build-site").hidden === true && p.$("build-qr").hidden === true && p.$("build-qr-pop").hidden === true, p.encoded);
  check("address: a draft shows Draft and the round as a pill, never its link",
    bar.children.length === 1 && bar.children[0].className === "build-tag is-draft" && bar.textContent.startsWith("Draft · round 1") &&
    !/preview|tok1|https?:/.test(bar.textContent + (bar.getAttribute("title") || "")), bar.textContent);
  check("address: a failed draft says it wasn't published", bar.textContent === "Draft · round 1 · not published", bar.textContent);
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["preview", { url: DRAFT_0, round: 0 }]])] },
  });
  await p.send("a bakery");
  check("address: the first draft is just Draft", p.$("build-address").textContent === "Draft" && p.encoded.length === 0);
}
{
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [
        sse(FIRST_BUILD),
        sse([["chat", { chat_id: CHAT }], ["preview", { url: BUILD + "/preview/tok2/index.html", round: 0 }], ["summary", { text: "Blue.", made_up: [], suggestions: [] }], ["preview", { url: SITE, round: 0 }], PUBLISHED(2)]),
        sse([["chat", { chat_id: CHAT }], ["renamed", { url: RENAMED, site_id: "s", name: "sweet-lisbon" }]]),
      ],
    },
  });
  await p.send("A website for my bakery");
  const card = p.$("build-site");
  check("qr: the live card shows after published, and its QR opens the live address",
    card.hidden === false && qrText(qrImg(p, card)) === SITE && p.encoded.length > 0 && p.encoded.every((t) => t === SITE), p.encoded);
  check("qr: the card has the address, the one line, Download, SVG and Copy link",
    p.find(card, (n) => n.tagName === "H3" && n.textContent === "Your site is live") &&
    p.find(card, (n) => n.tagName === "A" && n.textContent === "padaria-sol.sites.example.com" && n.href === SITE) &&
    p.find(card, (n) => n.textContent === HINT) && button(p, card, "Download") && button(p, card, "SVG") && button(p, card, "Copy link"));
  check("qr: no guest note for an email account", !p.find(card, (n) => n.textContent === GUEST_NOTE));
  check("qr: the image says what it opens", qrImg(p, card).getAttribute("alt") === "QR code that opens padaria-sol.sites.example.com");
  const bar = p.$("build-address");
  check("address: a live site shows its address without https:// and a v1 pill",
    bar.children[0].textContent === "padaria-sol.sites.example.com" && bar.children[1].className === "build-tag" && bar.children[1].textContent === "v1", bar.textContent);
  p.$("build-page").value = "menu.html";
  await p.$("build-page").fire("change");
  check("address: another page adds its path", bar.children[0].textContent === "padaria-sol.sites.example.com/menu.html", bar.textContent);
  p.$("build-page").value = "index.html";
  await p.$("build-page").fire("change");
  // Download: a PNG drawn module by module, then an SVG
  await p.click(button(p, card, "Download"));
  const png = p.saved.at(-1);
  const blob = png && p.blobs.byUrl[png.href];
  const fills = blob ? blob.fills : [];
  const scale = fills[1] ? fills[1][3] : 0;
  const n = fills[0] ? fills[0][3] / scale : 0;
  const grid = Array.from({ length: n - 8 }, () => new Array(n - 8).fill(false));
  for (const [color, x, y] of fills.slice(1)) if (color === "#000000") grid[y / scale - 4][x / scale - 4] = true;
  let pngText = null;
  try {
    pngText = decode(grid).text;
  } catch (err) {
    pngText = String(err);
  }
  check("download: Download saves padaria-sol-qr.png, a PNG of the same code with its quiet zone",
    png && png.download === "padaria-sol-qr.png" && blob.type === "image/png" && fills[0][0] === "#ffffff" && fills[0][1] === 0 && pngText === SITE, [png, pngText]);
  await p.click(button(p, card, "SVG"));
  const svgFile = p.saved.at(-1);
  const svgBlob = svgFile && p.blobs.byUrl[svgFile.href];
  check("download: SVG saves padaria-sol-qr.svg that reads back to the address",
    svgFile && svgFile.download === "padaria-sol-qr.svg" && svgBlob.type === "image/svg+xml" && decode(readSvg(svgBlob.parts.join("")).grid).text === SITE);
  check("download: the earlier file's blob: URL is freed, and the links leave the page",
    p.blobs.revoked.includes(png.href) && !p.document.body.children.some((c) => c.tagName === "A"));
  await p.click(button(p, card, "Copy link"));
  check("copy: Copy link copies the live address and says so", p.copied.length === 1 && p.copied[0] === SITE &&
    button(p, card, "Copied") && p.find(card, (n) => n.textContent === "Link copied."));
  // The preview bar's QR button and its popover
  const toggle = p.$("build-qr");
  const pop = p.$("build-qr-pop");
  check("popover: the QR button shows beside Open site once the site is live", toggle.hidden === false && pop.hidden === true);
  await p.click(toggle);
  check("popover: it opens with the same QR, address, Download and Copy link",
    pop.hidden === false && toggle.getAttribute("aria-expanded") === "true" && qrText(qrImg(p, pop)) === SITE &&
    p.find(pop, (n) => n.textContent === HINT) && button(p, pop, "Download") && button(p, pop, "Copy link"));
  for (const h of pop.listeners.keydown || []) await h({ key: "Escape" });
  check("popover: Escape closes it and gives focus back to the button", pop.hidden === true && toggle.getAttribute("aria-expanded") === "false" && p.document.activeElement === toggle);
  await p.click(toggle);
  for (const h of p.document.listeners.click || []) await h({ target: p.$("build-log") });
  check("popover: a click elsewhere closes it", pop.hidden === true);
  await p.click(toggle);
  for (const h of p.document.listeners.click || []) await h({ target: qrImg(p, pop) });
  check("popover: a click inside keeps it open", pop.hidden === false);
  // A follow-up: version 2, then a rename
  await p.send("make it blue");
  check("address: a new version shows v2", bar.children[1] && bar.children[1].textContent === "v2", bar.textContent);
  check("qr: the card comes back after the update, same address", card.hidden === false && qrText(qrImg(p, card)) === SITE);
  await p.send("call it sweet-lisbon");
  check("qr: it updates after renamed", qrText(qrImg(p, card)) === RENAMED && qrText(qrImg(p, pop)) === RENAMED &&
    p.find(card, (n) => n.tagName === "A" && n.textContent === "sweet-lisbon.sites.example.com"));
  check("address: after renamed, the new address keeps the version pill", bar.children[0].textContent === "sweet-lisbon.sites.example.com" && bar.children[1].textContent === "v2");
  await p.click(button(p, card, "Download"));
  check("download: after renamed, the file takes the new name", p.saved.at(-1).download === "sweet-lisbon-qr.png");
  await p.click(button(p, card, "Copy link"));
  check("copy: after renamed, the new address is copied", p.copied.at(-1) === RENAMED);
  check("qr: only published addresses were ever encoded", noDraftEncoded(p) && p.encoded.every((t) => t === SITE || t === RENAMED), [...new Set(p.encoded)]);
  await p.click(p.$("build-new"));
  check("qr: New chat takes the card, the button and the popover away",
    card.hidden === true && card.children.length === 0 && toggle.hidden === true && pop.hidden === true && p.$("build-address").textContent === "");
}
{
  const p = await page({
    clipboardFails: true,
    replies: {
      "GET /v1/account": [json(200, { ...ACCOUNT, kind: "trial" })],
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], ["preview", { url: DRAFT_0, round: 0 }], PUBLISHED(1)])],
    },
  });
  await p.send("x");
  const card = p.$("build-site");
  check("guest: the card adds the guest note, and the QR still shows",
    p.find(card, (n) => n.textContent === GUEST_NOTE) && qrText(qrImg(p, card)) === SITE && noDraftEncoded(p));
  await p.click(p.$("build-qr"));
  check("guest: the popover has the guest note too", p.find(p.$("build-qr-pop"), (n) => n.textContent === GUEST_NOTE));
  await p.click(button(p, card, "Copy link"));
  check("copy: when the browser refuses, it says so and nothing claims Copied",
    !button(p, card, "Copied") && p.find(card, (n) => n.textContent.startsWith("Couldn't copy here.")));
}
{
  const p = await page({
    clipboardFails: true,
    execCopy: true,
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], PUBLISHED(1)])] },
  });
  await p.send("x");
  const card = p.$("build-site");
  await p.click(button(p, card, "Copy link"));
  check("copy: when the Clipboard API is refused, a selected field copies the address instead",
    p.execCopied.length === 1 && p.execCopied[0] === SITE && button(p, card, "Copied") && !p.document.body.children.some((n) => n.tagName === "TEXTAREA"));
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], PUBLISHED(1, "https://elsewhere.example.com/")])] },
  });
  await p.send("x");
  check("qr: an address outside the sites gets no QR code", p.encoded.length === 0 && p.$("build-site").hidden === true && p.$("build-qr").hidden === true);
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], PUBLISHED(1, BUILD + "/preview/tok0.sig_A-1/")])] },
  });
  await p.send("x");
  check("qr: a /preview/ link given as published is never encoded", p.encoded.length === 0 && p.$("build-site").hidden === true);
}
{
  const p = await page({
    replies: {
      ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [sse([["chat", { chat_id: CHAT }], PUBLISHED(1)]), sse([["chat", { chat_id: CHAT }], ["planning", {}], ["refused", { reason: "No." }]])],
    },
  });
  await p.send("x");
  await p.send("something bad");
  check("qr: a refused follow-up takes the card away with the preview", p.$("build-site").hidden === true && p.$("build-qr").hidden === true);
}
{
  // Coming back: the chat's site (what `published` gave) gets the card once nothing runs.
  const running = {
    chat_id: CHAT, created_at: "x", updated_at: "x", messages: [{ role: "user", text: "A bakery", at: "x" }],
    site: { id: "s", url: SITE, version: 3 }, build: { running: true, stage: "fixing" }, questions: null, draft: { url: DRAFT_1, round: 1 },
  };
  const p = await page({
    search: "?chat=" + CHAT,
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [CHAT_GET]: [json(200, running), json(200, { ...running, build: { running: false }, draft: null })] },
  });
  check("return: while a build runs the card waits, and the bar shows the draft",
    p.$("build-site").hidden === true && p.$("build-address").textContent === "Draft · round 1" && noDraftEncoded(p));
  await p.runTimers();
  check("return: once done, the card shows the site's QR and the bar its version",
    p.$("build-site").hidden === false && qrText(qrImg(p, p.$("build-site"))) === SITE && p.$("build-address").textContent === "padaria-sol.sites.example.comv3");
}

check("source: never innerHTML, eval, EventSource or localStorage", !/innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|EventSource\(|localStorage/.test(SCRIPT));
check("source: never touches the frame's sandbox or adds allow-same-origin", !/sandbox|allow-same-origin|srcdoc/.test(SCRIPT.replace(/^\s*\/\/.*$/gm, "")));
check("source: the QR code is made in the page: no QR service, no request with the address",
  !/qrserver|chart\.googleapis|quickchart|cdn\./i.test(SCRIPT + QR_SCRIPT) && !/fetch\(|XMLHttpRequest|sendBeacon/.test(QR_SCRIPT));
check("source: no inline styles", !/\.style\.|\.style\s*=(?!=)|setAttribute\("style"/.test(SCRIPT));
check("source: calls only the service's real routes", /"\/v1\/build"/.test(SCRIPT) && /"\/v1\/chats/.test(SCRIPT) && !/\/messages/.test(SCRIPT));

console.log(passed + " of " + (passed + failed) + " checks passed");
process.exit(failed ? 1 : 0);

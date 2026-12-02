// Behavioural checks of app/ui/build.js (the /build page) in a fake DOM, with plain Node
// (no npm packages).
//
//   node tests/js/build_logic.mjs app/ui/build.js
//
// Prints one PASS or FAIL line per check and a summary line, and exits 1 on any failure.
// tests/test_build_logic.py runs it under pytest. The fake fetch answers AgenTack's
// same-origin calls (/v1/account, /v1/build-tokens) and the build service's
// (https://build.example.com), shaped like agentack-agents' API (docs/DESIGN.md "Build with
// AI"): POST /v1/build streams Server-Sent Events, GET /v1/chats/{id} and GET /v1/chats
// answer JSON.
import fs from "node:fs";
import vm from "node:vm";
import { FakeElement } from "./fake_dom.mjs";

const SCRIPT = fs.readFileSync(process.argv[2], "utf8");
const BUILD = "https://build.example.com";
const BUILD_POST = "POST " + BUILD + "/v1/build";
const CHATS = "GET " + BUILD + "/v1/chats?limit=10";
const KEY = "ap_" + "K".repeat(43);
const TOKEN_1 = "ap_bt_" + "a".repeat(43);
const TOKEN_2 = "ap_bt_" + "b".repeat(43);
const CHAT = "Xq3vT9wL0pZr7sKd2mNb8cYh4jFa6eGu"; // token_urlsafe(24): 32 characters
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
  ["build", "section", { "data-build-url": BUILD, "data-login-path": "/login", "data-max-chars": "4000" }],
  ["build-signin", "div"],
  ["build-chat", "div", {}, { hidden: true }],
  ["build-limits", "p", {}, { hidden: true }],
  ["build-log", "ol"],
  ["build-steps", "ol", {}, { hidden: true }],
  ["build-status", "p"],
  ["build-error", "p"],
  ["build-form", "form"],
  ["build-message", "textarea"],
  ["build-send", "button"],
  ["build-new", "button", {}, { hidden: true }],
  ["build-history", "section", {}, { hidden: true }],
  ["build-chats", "ul"],
  ["build-more", "button", {}, { hidden: true }],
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
    headers: { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache, no-transform" },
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
  for (let i = 0; i < 60; i++) await new Promise((r) => setImmediate(r));
}

// A fresh page. replies: "METHOD url" -> list of answers (each used once, in order). With
// nothing queued, "Your builds" (GET /v1/chats) answers an empty list; anything else fails
// like a network error.
async function page({ search = "", session = {}, replies = {}, now = Date.UTC(2026, 11, 2, 12) } = {}) {
  const document = {
    activeElement: null,
    byId: {},
    getElementById(id) {
      return this.byId[id] || null;
    },
    createElement(tag) {
      return new FakeElement(tag, document);
    },
  };
  for (const [id, tag, attrs = {}, props = {}] of PAGE) {
    const el = new FakeElement(tag, document);
    el.id = id;
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    Object.assign(el, props);
    document.byId[id] = el;
  }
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
  const history = [];
  const location = { pathname: "/build", search };
  const window = {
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
    URL,
    URLSearchParams,
    TextDecoder,
    JSON,
    Date: FakeDate,
    Math,
    console,
    setTimeout: (fn, ms) => {
      timers.push({ fn, ms });
      return timers.length;
    },
    clearTimeout: (id) => {
      if (timers[id - 1]) timers[id - 1].fn = null;
    },
  };
  vm.runInNewContext(SCRIPT, context);
  await flush();
  const $ = (id) => document.byId[id];
  return {
    $,
    calls,
    timers,
    clock,
    history,
    // Calls other than the "Your builds" list.
    work: () => calls.filter((c) => !c.url.startsWith(BUILD + "/v1/chats?")),
    builds: () => calls.filter((c) => c.url === BUILD + "/v1/build"),
    mints: () => calls.filter((c) => c.url === "/v1/build-tokens"),
    async send(text) {
      $("build-message").value = text;
      await $("build-form").fire("submit");
      await flush();
    },
    async runTimers() {
      const due = timers.splice(0).filter((t) => t.fn);
      for (const t of due) t.fn();
      await flush();
    },
    logText: () => $("build-log").children.map((li) => li.textContent),
    steps: () => $("build-steps").children.map((li) => li.textContent + "|" + li.className),
  };
}

const MINT = (token, seconds = 3600) => json(201, { token, expires_at: "2026-12-02T13:00:00Z", expires_in: seconds });
// A whole first build, as pipeline.py yields it: a fix round, then published.
const FIRST_BUILD = [
  ["chat", { chat_id: CHAT }],
  ["planning", {}],
  ["building", {}],
  "ping",
  ["checking", {}],
  ["reviewing", {}],
  ["fixing", { n_issues: 3, round: 1 }],
  ["checking", {}],
  ["reviewing", {}],
  ["published", { url: "https://my-bakery.example.com/", site_id: "11111111-1111-4111-8111-111111111111", version: 1 }],
];
const SIGNED_IN = { "GET /v1/account": [json(200, ACCOUNT)] };

// 1. Signed out
{
  const p = await page({ replies: { "GET /v1/account": [ERR(401, "unauthorized")] } });
  check("signed out: the sign-in card shows and the chat hides", p.$("build-signin").hidden === false && p.$("build-chat").hidden === true);
  check("signed out: no build token is asked for, no builds are listed", p.calls.length === 1);
  await p.send("a site");
  check("signed out: Send does nothing", p.calls.length === 1, p.calls.map((c) => c.url));
}

// 2. A whole build with the email session, then a follow-up and a rename
{
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [
        sse(FIRST_BUILD),
        sse([["chat", { chat_id: CHAT }], ["planning", {}], ["building", {}], ["checking", {}], ["reviewing", {}],
          ["published", { url: "https://my-bakery.example.com/", site_id: "11111111-1111-4111-8111-111111111111", version: 2 }]]),
        sse([["chat", { chat_id: CHAT }], ["renamed", { url: "https://sweet-lisbon.example.com/", site_id: "11111111-1111-4111-8111-111111111111", name: "sweet-lisbon" }]]),
      ],
    },
  });
  check("session: the chat shows", p.$("build-chat").hidden === false && p.$("build-signin").hidden === true);
  const limits = p.$("build-limits").textContent;
  check("session: the limits are explained", !p.$("build-limits").hidden && limits.includes("1 of 3 sites") && limits.includes("2 of 10"), limits);
  const account = p.calls[0];
  check("session: AgenTack calls send the cookie, no Authorization, no referrer, no redirects",
    account.options.credentials === "same-origin" && !("Authorization" in account.options.headers) &&
    account.options.referrerPolicy === "no-referrer" && account.options.redirect === "error" && account.options.cache === "no-store");
  await p.send("  A website for my bakery  ");
  const mint = p.mints()[0];
  check("send: a build token is asked for with POST from this page", mint && mint.options.method === "POST" && mint.options.credentials === "same-origin");
  const [start] = p.builds();
  check("send: POST /v1/build gets the token as a Bearer, no cookies, no referrer",
    start && start.options.method === "POST" && start.options.headers.Authorization === "Bearer " + TOKEN_1 &&
    start.options.credentials === "omit" && start.options.mode === "cors" && start.options.referrerPolicy === "no-referrer" &&
    start.options.redirect === "error" && start.options.headers.Accept === "text/event-stream" &&
    start.options.headers["Content-Type"] === "application/json");
  check("send: a new chat sends the trimmed message and chat_id null",
    start && start.options.body === JSON.stringify({ message: "A website for my bakery", chat_id: null }), start && start.options.body);
  check("send: the box is emptied", p.$("build-message").value === "");
  check("stream: every stage shows, fixing with its round, all done at the end",
    JSON.stringify(p.steps()) === JSON.stringify([
      "Planning|is-done", "Building|is-done", "Checking|is-done", "Reviewing|is-done",
      "Fixing (round 1)|is-done", "Checking|is-done", "Reviewing|is-done",
    ]), p.steps());
  const log = p.logText();
  check("published: the chat shows the request and the site link", log[0] === "A website for my bakery" && log[1] === "Your site is live: https://my-bakery.example.com/", log);
  const link = p.$("build-log").children[1].children[0];
  check("published: the link opens in a new tab with noopener noreferrer",
    link && link.tagName === "A" && link.href === "https://my-bakery.example.com/" && link.getAttribute("target") === "_blank" && link.getAttribute("rel") === "noopener noreferrer");
  check("chat event: the chat id goes in the address", p.history.at(-1) === "/build?chat=" + CHAT, p.history);
  check("chat event: New chat shows", p.$("build-new").hidden === false);
  await p.send("make it blue");
  const follow = p.builds()[1];
  check("follow-up: same route, with the chat id", follow && follow.options.body === JSON.stringify({ message: "make it blue", chat_id: CHAT }), follow && follow.options.body);
  check("follow-up: a new version says so", p.logText().at(-1) === "Updated (version 2): https://my-bakery.example.com/", p.logText());
  check("follow-up: the token is reused while it has time left", p.mints().length === 1);
  check("follow-up: the button and box are usable again", p.$("build-send").disabled === false && p.$("build-message").disabled === false);
  await p.send("call it sweet-lisbon");
  check("renamed: the new address shows as a link", p.logText().at(-1) === "Renamed. Your site is now at https://sweet-lisbon.example.com/", p.logText());
  await p.$("build-new").fire("click");
  check("new chat: clears the chat and the address", p.logText().length === 0 && p.history.at(-1) === "/build" && p.$("build-new").hidden === true);
  await p.send("another site");
  check("new chat: the next message starts a new chat (chat_id null)", JSON.parse(p.builds().at(-1).options.body).chat_id === null);
}

// 3. A new token before the old one runs out, and after a 401
{
  const done = () => sse([["chat", { chat_id: "c1" }], ["published", { url: "https://a.example.com/", site_id: "s", version: 1 }]]);
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1), MINT(TOKEN_2)],
      [BUILD_POST]: [done(), done(), done()],
    },
  });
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
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1), MINT(TOKEN_2)],
      [BUILD_POST]: [ERR(401, "unauthorized"), sse([["chat", { chat_id: "c1" }], ["published", { url: "https://a.example.com/", site_id: "s", version: 1 }]])],
    },
  });
  await p.send("a site");
  const [first, second] = p.builds();
  check("401: one fresh token and one retry",
    first.options.headers.Authorization === "Bearer " + TOKEN_1 && second && second.options.headers.Authorization === "Bearer " + TOKEN_2 &&
    p.logText().at(-1) === "Your site is live: https://a.example.com/", p.logText());
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1), MINT(TOKEN_2)], [BUILD_POST]: [ERR(401, "unauthorized"), ERR(401, "unauthorized")] },
  });
  await p.send("a site");
  check("401 twice: stops and says the sign-in ended", p.builds().length === 2 && p.$("build-error").textContent.includes("sign-in has ended"));
}

// 4. The service's JSON errors, in friendly words
for (const [label, reply, expect] of [
  ["rate_limited", ERR(429, "rate_limited", { "Retry-After": "120" }), "Please try again in about 2 minutes"],
  ["rate_limited until midnight", ERR(429, "rate_limited", { "Retry-After": "36000" }), "about 10 hours"],
  ["busy", ERR(503, "busy", { "Retry-After": "60" }), "The builder is busy"],
  ["guest_builds_off", ERR(403, "guest_builds_off"), "isn't open to guests yet"],
  ["build_running", ERR(409, "build_running"), "already running in this chat"],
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

// 5. The outcomes refused and failed, an unsafe link, a cut-off stream
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: "c2" }], ["planning", {}], ["refused", { reason: "I can't build <that>." }]])] },
  });
  await p.send("something bad");
  const item = p.$("build-log").children[1];
  check("refused: the reason shows as plain text, marked, steps cleared",
    item.textContent === "I can't build <that>." && item.className.includes("is-problem") && item.children.length === 0 && p.$("build-steps").hidden);
}
for (const [code, expect] of [
  ["quota_exhausted", "AI allowance"],
  ["shutdown", "restarted before your build finished"],
  ["site_limit_reached", "as many sites as it may have"],
  ["internal_error", "Something went wrong with the build"],
]) {
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["chat", { chat_id: "c3" }], ["planning", {}], ["failed", { code, status: 422 }]])] },
  });
  await p.send("x");
  check("failed: " + code + " is explained", p.$("build-error").textContent.includes(expect), p.$("build-error").textContent);
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [sse([["published", { url: "javascript:alert(1)", site_id: "s", version: 1 }]])] },
  });
  await p.send("x");
  check("published: a non-http link is never made a link", !p.$("build-log").children.some((li) => li.children.length) && p.logText()[1] === "The site was published.");
}
{
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [sse([["chat", { chat_id: "c4" }], ["building", {}], "ping"])],
      ["GET " + BUILD + "/v1/chats/c4"]: [json(200, {
        chat_id: "c4", created_at: "2026-12-02T12:00:00+00:00", updated_at: "2026-12-02T12:04:00+00:00",
        messages: [{ role: "user", text: "x", at: "2026-12-02T12:00:00+00:00" }, { role: "service", text: "Published version 1: https://c4.example.com/", at: "2026-12-02T12:04:00+00:00" }],
        site: { id: "s", url: "https://c4.example.com/", version: 1 }, build: { running: false },
      })],
    },
  });
  await p.send("x");
  check("cut off: says it may still be working and checks again", p.$("build-error").textContent.includes("may still be working") && p.timers.some((t) => t.fn && t.ms === 10000));
  await p.runTimers();
  check("cut off: the check finds the finished site", p.logText().includes("Your site: https://c4.example.com/"), p.logText());
}

// 6. Coming back to a chat
{
  const running = {
    chat_id: CHAT, created_at: "2026-12-02T12:00:00+00:00", updated_at: "2026-12-02T12:01:00+00:00",
    messages: [{ role: "user", text: "A bakery", at: "2026-12-02T12:00:00+00:00" }],
    site: null, build: { running: true, stage: "fixing" },
  };
  const finished = {
    ...running,
    messages: [...running.messages, { role: "service", text: "Published version 1: https://bakery.example.com/", at: "2026-12-02T12:05:00+00:00" }],
    site: { id: "s", url: "https://bakery.example.com/", version: 1 }, build: { running: false },
  };
  const p = await page({
    search: "?chat=" + CHAT,
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], ["GET " + BUILD + "/v1/chats/" + CHAT]: [json(200, running), json(200, finished)] },
  });
  const get = p.calls.find((c) => c.url === BUILD + "/v1/chats/" + CHAT);
  check("return: the chat is fetched with the token", get && get.options.method === "GET" && get.options.headers.Authorization === "Bearer " + TOKEN_1 && get.options.credentials === "omit");
  check("return: a running build shows its stage", JSON.stringify(p.steps()) === JSON.stringify(["Fixing|is-current"]) && p.logText()[0] === "A bakery", p.steps());
  check("return: it checks again in 10 seconds", p.timers.some((t) => t.fn && t.ms === 10000));
  await p.runTimers();
  check("return: the finished site shows", p.logText().join("\n") === "A bakery\nPublished version 1: https://bakery.example.com/\nYour site: https://bakery.example.com/", p.logText());
  check("return: no more checks once done", !p.timers.some((t) => t.fn));
}
{
  const p = await page({
    search: "?chat=" + CHAT,
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      ["GET " + BUILD + "/v1/chats/" + CHAT]: [json(200, {
        chat_id: CHAT, created_at: "x", updated_at: "x", site: null, build: { running: false },
        messages: [{ role: "user", text: "A bank login page", at: "x" }, { role: "service", text: "Refused: That looks like a phishing page.", at: "x" },
          { role: "user", text: "A bakery", at: "x" }, { role: "service", text: "Failed: quota_exhausted", at: "x" }],
      })],
    },
  });
  const log = p.logText();
  check("return: service summaries show, failures in plain words",
    log[1] === "Refused: That looks like a phishing page." && log[3].includes("AI allowance") && p.$("build-log").children[3].className.includes("is-problem"), log);
}
{
  const p = await page({
    search: "?chat=nope",
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], ["GET " + BUILD + "/v1/chats/nope"]: [ERR(404, "not_found")] },
  });
  check("return: an unknown chat says so and leaves the address", p.$("build-error").textContent.includes("wasn't found") && p.history.at(-1) === "/build");
}
{
  const p = await page({ search: "?chat=../../v1/x", replies: SIGNED_IN });
  check("return: a malformed chat id is ignored", !p.work().some((c) => c.url.startsWith(BUILD)));
}
{
  const p = await page({
    replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)], [BUILD_POST]: [ERR(409, "build_running")] },
  });
  await p.send("x");
  check("build_running in a new chat: nothing to poll", !p.timers.some((t) => t.fn));
}

// 7. "Your builds"
{
  const p = await page({
    replies: {
      ...SIGNED_IN,
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [CHATS]: [json(200, {
        chats: [
          { chat_id: CHAT, title: "A website for my <bakery>", created_at: "x", updated_at: "x", site: { id: "s", url: "https://my-bakery.example.com/", version: 2 }, build: { running: false } },
          { chat_id: "c2", title: "A yoga studio", created_at: "x", updated_at: "x", site: null, build: { running: true, stage: "building" } },
          { chat_id: "../bad", title: "bad", site: null, build: { running: false } },
          { chat_id: "c3", title: "Evil", site: { id: "s", url: "javascript:alert(1)", version: 1 }, build: { running: false } },
        ],
        next_cursor: "cur sor/1",
      })],
      ["GET " + BUILD + "/v1/chats?limit=10&cursor=cur%20sor%2F1"]: [json(200, {
        chats: [{ chat_id: "c9", title: "Older", created_at: "x", updated_at: "x", site: null, build: { running: false } }],
        next_cursor: null,
      })],
    },
  });
  const list = p.calls.find((c) => c.url === BUILD + "/v1/chats?limit=10");
  check("builds: listed with the token, GET, no cookies", list && list.options.method === "GET" && list.options.headers.Authorization === "Bearer " + TOKEN_1 && list.options.credentials === "omit");
  const items = p.$("build-chats").children;
  check("builds: shown with their titles as text, a bad id skipped", !p.$("build-history").hidden && items.length === 3 &&
    items[0].children[0].textContent === "A website for my <bakery>", items.map((i) => i.textContent));
  check("builds: each title opens its chat on /build", items[0].children[0].href === "/build?chat=" + CHAT && items[1].children[0].href === "/build?chat=c2");
  check("builds: a finished one links its site, a running one says so", items[0].children[1].href === "https://my-bakery.example.com/" &&
    items[0].children[1].getAttribute("rel") === "noopener noreferrer" && items[1].textContent.endsWith("Building now"));
  check("builds: a non-http site is not a link", items[2].children.length === 1);
  check("builds: Show more appears with a cursor", p.$("build-more").hidden === false);
  await p.$("build-more").fire("click");
  await new Promise((r) => setImmediate(r));
  await p.runTimers();
  check("builds: Show more sends the cursor and adds the page", p.$("build-chats").children.length === 4 && p.$("build-chats").children[3].textContent === "Older" && p.$("build-more").hidden === true,
    p.$("build-chats").children.map((i) => i.textContent));
}
{
  const p = await page({ replies: { ...SIGNED_IN, "POST /v1/build-tokens": [MINT(TOKEN_1)] } });
  check("builds: hidden while there are none", p.$("build-history").hidden === true);
}

// 8. Signed in with the dashboard's key for this tab
{
  const p = await page({
    session: { "agentack.dashboard.key": KEY },
    replies: {
      "GET /v1/account": [json(200, { ...ACCOUNT, kind: "trial" })],
      "POST /v1/build-tokens": [MINT(TOKEN_1)],
      [BUILD_POST]: [ERR(403, "guest_builds_off")],
    },
  });
  const [account] = p.calls;
  check("key: AgenTack calls carry the key and no cookie", account.options.headers.Authorization === "Bearer " + KEY && account.options.credentials === "omit");
  check("key: a guest is invited to try, never told it can't", p.$("build-limits").textContent.includes("As a guest you can try the AI builder") && !p.$("build-limits").textContent.includes("can't build"));
  await p.send("x");
  check("key: the token is minted with the key", p.mints()[0].options.headers.Authorization === "Bearer " + KEY);
  check("key: the key never goes to the build service", p.calls.filter((c) => c.url.startsWith(BUILD)).every((c) => !JSON.stringify(c.options).includes(KEY)));
  check("key: guest_builds_off is explained", p.$("build-error").textContent.includes("isn't open to guests yet"));
}
{
  const p = await page({
    session: { "agentack.dashboard.key": KEY },
    replies: { "GET /v1/account": [ERR(401, "unauthorized"), json(200, ACCOUNT)] },
  });
  check("key: a dead key falls back to the email session", p.calls[1].url === "/v1/account" && p.calls[1].options.credentials === "same-origin" && p.$("build-chat").hidden === false);
}

// 9. Input checks, AgenTack's own limit, and the source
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
check("source: never innerHTML, eval, EventSource or localStorage", !/innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|EventSource\(|localStorage/.test(SCRIPT));
check("source: calls only the service's real routes", /"\/v1\/build"/.test(SCRIPT) && !/\/messages/.test(SCRIPT));

console.log(passed + " of " + (passed + failed) + " checks passed");
process.exit(failed ? 1 : 0);

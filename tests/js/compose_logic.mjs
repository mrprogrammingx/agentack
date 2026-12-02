// Behavioural checks of app/ui/compose.js (the home page's prompt box) in a fake DOM, with
// plain Node (no npm packages).
//
//   node tests/js/compose_logic.mjs app/ui/compose.js
//
// Prints one PASS or FAIL line per check and a summary line, and exits 1 on any failure.
// tests/test_build_logic.py runs it under pytest. What it checks: an empty box does
// nothing; send and Enter go to /build with the text in sessionStorage and the photos in
// IndexedDB, never in an address; Shift+Enter doesn't send; the photo rules and chips.
import fs from "node:fs";
import vm from "node:vm";
import { FakeElement, pick } from "./fake_dom.mjs";

const SCRIPT = fs.readFileSync(process.argv[2], "utf8");
const HANDOFF = "agentack.build.handoff";
const NOW = Date.UTC(2026, 11, 2, 12);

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

async function flush() {
  for (let i = 0; i < 40; i++) await new Promise((r) => setImmediate(r));
}

// fake_dom.mjs has no firstChild or insertBefore; compose.js puts the thumbnail first.
Object.defineProperty(FakeElement.prototype, "firstChild", { get() { return this.childNodes[0] || null; } });
FakeElement.prototype.insertBefore = function (node, before) {
  const adopted = this._adopt(node);
  const i = before ? this.childNodes.indexOf(before) : -1;
  if (i === -1) this.childNodes.push(adopted);
  else this.childNodes.splice(i, 0, adopted);
};

function photo(name, type, size) {
  return { name, type, size };
}

// The home page's elements, as app/ui/pages.py composer("home", ...) declares them.
const PAGE = [
  ["home-form", "form", { "data-max-chars": "4000", "data-max-photos": "3", "data-max-photo-bytes": "6000000" }],
  ["home-message", "textarea"],
  ["home-photos", "ul"],
  ["home-photo-input", "input", { type: "file", accept: "image/png,image/jpeg,image/webp" }],
  ["home-photo-add", "button"],
  ["home-send", "button"],
  ["home-photo-error", "p"],
];

async function page({ idbBroken = false, storageBroken = false } = {}) {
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
  for (const [id, tag, attrs = {}] of PAGE) {
    const el = new FakeElement(tag, document);
    el.id = id;
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    document.byId[id] = el;
  }
  const items = new Map();
  const sessionStorage = {
    getItem: (k) => (items.has(k) ? items.get(k) : null),
    setItem: (k, v) => {
      if (storageBroken) throw new Error("SecurityError");
      items.set(k, String(v));
    },
    removeItem: (k) => items.delete(k),
  };
  const idb = { records: new Map(), log: [] };
  const indexedDB = {
    open(name, version) {
      idb.log.push(["open", name, version]);
      const request = {};
      setImmediate(() => {
        if (idbBroken) {
          request.onerror && request.onerror();
          return;
        }
        request.result = {
          createObjectStore(store) {
            idb.log.push(["create", store]);
          },
          transaction(store, mode) {
            const tx = {
              objectStore: () => ({
                put(value, key) {
                  idb.log.push(["put", store, key, mode]);
                  idb.records.set(key, value);
                  setImmediate(() => tx.oncomplete && tx.oncomplete());
                },
              }),
            };
            return tx;
          },
          close() {},
        };
        request.onupgradeneeded && request.onupgradeneeded();
        request.onsuccess && request.onsuccess();
      });
      return request;
    },
  };
  const assigned = [];
  const listeners = {};
  const window = {
    sessionStorage,
    indexedDB,
    location: { assign: (url) => assigned.push(url), pathname: "/", search: "" },
    addEventListener: (type, fn) => ((listeners[type] ||= []).push(fn)),
  };
  class FakeFileReader {
    addEventListener(type, fn) {
      this["on" + type] = fn;
    }
    readAsDataURL(file) {
      setImmediate(() => {
        this.result = "data:" + file.type + ";base64,AAAA";
        this.onload && this.onload();
      });
    }
  }
  class FakeDate extends Date {
    static now() {
      return NOW;
    }
  }
  vm.runInNewContext(SCRIPT, { document, window, FileReader: FakeFileReader, Date: FakeDate, Array, JSON, Math, parseInt, Promise, console });
  await flush();
  const $ = (id) => document.byId[id];
  return {
    $,
    items,
    idb,
    assigned,
    listeners,
    async submit(text) {
      $("home-message").value = text;
      const event = await $("home-form").fire("submit");
      await flush();
      return event;
    },
    async key(k, shift) {
      const event = { key: k, shiftKey: !!shift, isComposing: false, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
      for (const h of $("home-message").listeners.keydown || []) await h(event);
      await flush();
      return event;
    },
    async pickPhotos(files) {
      await pick($("home-photo-input"), files);
      await flush();
    },
  };
}

const ASK = "A site for my <bakery>, with the menu & hours";

{
  const p = await page();
  const event = await p.submit("   ");
  check("empty: an empty box does nothing", event.defaultPrevented && p.assigned.length === 0 && p.items.size === 0 && p.idb.log.length === 0 &&
    p.$("home-message").ownerDocument.activeElement === p.$("home-message"));
}
{
  const p = await page();
  const event = await p.submit("  " + ASK + "\n");
  const stored = JSON.parse(p.items.get(HANDOFF) || "null");
  check("send: goes to /build, exactly, with nothing in the address", event.defaultPrevented && JSON.stringify(p.assigned) === JSON.stringify(["/build"]));
  check("send: the text waits in sessionStorage with the time, no photos", stored && stored.text === ASK && stored.photos === false && stored.at === NOW, stored);
  check("send: without photos, IndexedDB is never opened", p.idb.log.length === 0);
  check("send: the button is off while leaving", p.$("home-send").disabled === true);
  for (const fn of p.listeners.pageshow || []) fn();
  check("back: coming back with the Back button makes the box usable again", p.$("home-send").disabled === false);
}
{
  const p = await page();
  p.$("home-message").value = "a bakery";
  const shifted = await p.key("Enter", true);
  check("keys: Shift+Enter makes a new line and sends nothing", !shifted.defaultPrevented && p.assigned.length === 0);
  const entered = await p.key("Enter");
  check("keys: Enter sends", entered.defaultPrevented && JSON.stringify(p.assigned) === JSON.stringify(["/build"]));
}
{
  const p = await page();
  await p.$("home-photo-add").fire("click");
  check("photos: the + button opens the file picker", p.$("home-photo-input").clicks === 1);
  await p.pickPhotos([photo("logo.png", "image/png", 300), photo("a.gif", "image/gif", 10), photo("empty.webp", "image/webp", 0)]);
  const chips = p.$("home-photos").children;
  check("photos: each good photo is a chip with a thumbnail and ×, the rest explained",
    chips.length === 1 && chips[0].children[0].tagName === "IMG" && chips[0].children[0].getAttribute("src").startsWith("data:image/png;base64,") &&
    p.$("home-photo-error").textContent.includes("a.gif isn't a PNG, JPG or WebP image.") && p.$("home-photo-error").textContent.includes("empty.webp is empty."),
    p.$("home-photo-error").textContent);
  await p.pickPhotos([photo("big.jpg", "image/jpeg", 5000000), photo("bigger.png", "image/png", 1500000), photo("c.png", "image/png", 10), photo("d.png", "image/png", 10)]);
  check("photos: up to 6 MB in all and at most 3", p.$("home-photos").children.length === 3 &&
    p.$("home-photo-error").textContent.includes("bigger.png is too big") && p.$("home-photo-error").textContent.includes("up to 3 photos, so d.png was left out"),
    p.$("home-photo-error").textContent);
  check("photos: the file input is reset after each pick", p.$("home-photo-input").value === "");
  const x = p.$("home-photos").children[1].children.find((n) => n.tagName === "BUTTON");
  check("photos: × names its photo", x.textContent === "×" && x.getAttribute("aria-label") === "Remove big.jpg");
  await x.fire("click");
  check("photos: × takes it out", p.$("home-photos").children.length === 2 && p.$("home-photos").textContent.indexOf("big.jpg") === -1);
  await p.submit(ASK);
  const record = p.idb.records.get("next");
  check("send: the photos wait in IndexedDB as Blobs with their names, then /build opens",
    record && record.at === NOW && record.files.map((f) => f.name).join(",") === "logo.png,c.png" && record.files[0].data.size === 300 &&
    JSON.parse(p.items.get(HANDOFF)).photos === true && JSON.stringify(p.assigned) === JSON.stringify(["/build"]) &&
    JSON.stringify(p.idb.log[0]) === JSON.stringify(["open", "agentack-handoff", 1]), [record, p.idb.log]);
}
{
  const p = await page({ idbBroken: true });
  await p.pickPhotos([photo("logo.png", "image/png", 300)]);
  await p.submit(ASK);
  check("send: without IndexedDB the text still goes; /build asks for the photos", JSON.parse(p.items.get(HANDOFF)).photos === true && p.assigned.length === 1);
}
{
  const p = await page({ storageBroken: true });
  await p.submit(ASK);
  check("send: when the browser blocks sessionStorage, it stays and says so", p.assigned.length === 0 && p.$("home-photo-error").textContent.includes("won't let the page pass your request on") &&
    p.$("home-send").disabled === false);
}
check("source: the text never goes in an address", !/location\.(href|search|hash)\s*=|[?&](q|prompt|text|message)=|encodeURIComponent|URLSearchParams|history\./.test(SCRIPT));
check("source: never innerHTML, eval or localStorage", !/innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|localStorage/.test(SCRIPT));
check("source: no inline styles", !/\.style\.|\.style\s*=(?!=)|setAttribute\("style"/.test(SCRIPT));
check("source: no fetch and no other origin", !/fetch\(|XMLHttpRequest|https?:\/\//.test(SCRIPT));

console.log(passed + " of " + (passed + failed) + " checks passed");
process.exit(failed ? 1 : 0);

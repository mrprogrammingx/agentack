// A small fake DOM for running app/ui/dashboard.js in plain Node (no npm packages).
// It models only what the dashboard uses, and models it the way browsers behave where it
// matters: setting a file input's value to "" empties its file list, a file input's value
// can't be set to anything else, and only pick() (the user) can give it files.

export class FakeElement {
  constructor(tag, document) {
    this.tagName = tag.toUpperCase();
    this.ownerDocument = document;
    this.childNodes = [];
    this.parentNode = null;
    this.attributes = {};
    this.listeners = {};
    this.hidden = false;
    this.disabled = false;
    this.className = "";
    this.id = "";
    this._value = "";
    this._files = [];
  }

  // Tree

  get children() {
    return this.childNodes.filter((n) => n instanceof FakeElement);
  }
  get textContent() {
    return this.childNodes.map((n) => (n instanceof FakeElement ? n.textContent : String(n))).join("");
  }
  set textContent(value) {
    for (const n of this.childNodes) if (n instanceof FakeElement) n.parentNode = null;
    this.childNodes = value === "" ? [] : [String(value)];
  }
  _adopt(node) {
    if (node instanceof FakeElement) {
      if (node.parentNode) node.remove();
      node.parentNode = this;
      return node;
    }
    return String(node);
  }
  append(...nodes) {
    for (const n of nodes) this.childNodes.push(this._adopt(n));
  }
  replaceChildren(...nodes) {
    this.textContent = "";
    this.append(...nodes);
  }
  remove() {
    if (!this.parentNode) return;
    const parent = this.parentNode;
    parent.childNodes = parent.childNodes.filter((n) => n !== this);
    this.parentNode = null;
  }
  after(other) {
    const parent = this.parentNode;
    if (other.parentNode) other.remove();
    parent.childNodes.splice(parent.childNodes.indexOf(this) + 1, 0, other);
    other.parentNode = parent;
  }
  replaceWith(other) {
    const parent = this.parentNode;
    const index = parent.childNodes.indexOf(this);
    if (other.parentNode) other.remove();
    parent.childNodes[index] = other;
    other.parentNode = parent;
    this.parentNode = null;
  }
  get nextElementSibling() {
    const siblings = this.parentNode ? this.parentNode.children : [];
    return siblings[siblings.indexOf(this) + 1] || null;
  }
  get previousElementSibling() {
    const siblings = this.parentNode ? this.parentNode.children : [];
    return siblings[siblings.indexOf(this) - 1] || null;
  }
  *walk() {
    yield this;
    for (const child of this.children) yield* child.walk();
  }
  matches(selector) {
    return selector.split(",").some((part) => {
      const [tag, cls] = part.trim().split(".");
      return this.tagName === tag.toUpperCase() && (!cls || this.className.split(" ").includes(cls));
    });
  }
  contains(node) {
    for (let n = node; n; n = n.parentNode) if (n === this) return true;
    return false;
  }
  querySelector(selector) {
    for (const child of this.children) {
      if (child.matches(selector)) return child;
      const found = child.querySelector(selector);
      if (found) return found;
    }
    return null;
  }

  // Attributes and state

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }
  getAttribute(name) {
    return name in this.attributes ? this.attributes[name] : null;
  }
  removeAttribute(name) {
    delete this.attributes[name];
  }
  get isFileInput() {
    return this.tagName === "INPUT" && this.attributes.type === "file";
  }
  get value() {
    if (this.isFileInput) return this._files.length ? "C:\\fakepath\\" + this._files[0].name : "";
    return this._value;
  }
  set value(v) {
    if (this.isFileInput) {
      if (v !== "") throw new Error("InvalidStateError: a file input's value can only be set to the empty string");
      // Empties the list in place, so a reference kept from before is empty too.
      this._files.length = 0;
      return;
    }
    this._value = String(v);
  }
  get files() {
    // The same list until the user picks again (see pick()); no setter on purpose.
    return this.isFileInput ? this._files : null;
  }

  // Events and focus

  addEventListener(type, handler) {
    (this.listeners[type] ||= []).push(handler);
  }
  async fire(type) {
    const event = { defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
    for (const handler of this.listeners[type] || []) await handler(event);
    return event;
  }
  focus() {
    this.ownerDocument.activeElement = this;
  }
  click() {
    this.clicks = (this.clicks || 0) + 1;
  }
}

// What a user does: pick files in a file input, which then fires "change".
export async function pick(input, files) {
  if (!input.isFileInput) throw new Error("pick() needs a file input");
  input._files = files.slice();
  await input.fire("change");
}

class FakeStorage {
  constructor() {
    this.items = new Map();
  }
  setItem(k, v) {
    this.items.set(String(k), String(v));
  }
  getItem(k) {
    return this.items.has(String(k)) ? this.items.get(String(k)) : null;
  }
  removeItem(k) {
    this.items.delete(String(k));
  }
  clear() {
    this.items.clear();
  }
}

// The dashboard page's elements, as the HTML in app/ui/pages.py declares them.
const PAGE = [
  ["signin", "section"],
  ["key-signin", "details", {}, { open: false }],
  ["email-start", "button"],
  ["email-form", "form", {}, { hidden: true }],
  ["email", "input", { type: "email" }],
  ["email-submit", "button"],
  ["email-sent", "div", {}, { hidden: true }],
  ["email-sent-to", "strong"],
  ["email-again", "button"],
  ["email-terms", "input", { type: "checkbox" }, { checked: false }],
  ["email-terms-error", "p"],
  ["signin-form", "form"],
  ["api-key", "input", { type: "password" }],
  ["remember", "input", { type: "checkbox" }, { checked: true }],
  ["status", "p"],
  ["error", "p"],
  ["sites", "section", {}, { hidden: true }],
  ["sites-title", "h2"],
  ["refresh", "button"],
  ["sign-out", "button"],
  ["plan", "p", {}, { hidden: true }],
  ["expiry", "p", {}, { hidden: true }],
  ["publish", "div", { "data-address": "http://<slug>.localhost:8001/" }],
  ["publish-folder", "input", { type: "file" }],
  ["publish-summary", "div"],
  ["publish-name-row", "div", {}, { hidden: true }],
  ["publish-name", "input", { type: "text" }],
  ["publish-address", "p"],
  ["publish-name-check", "p"],
  ["publish-button", "button", {}, { disabled: true }],
  ["publish-result", "p"],
  ["empty", "p", {}, { hidden: true }],
  ["site-list", "ul"],
  ["keep-row", "p", {}, { hidden: true }],
  ["keep-sites", "button"],
  [
    "keep-dialog",
    "dialog",
    {},
    {
      open: false,
      showModal() {
        this.open = true;
      },
      close() {
        this.open = false;
      },
    },
  ],
  ["keep-form", "form"],
  ["keep-email", "input", { type: "email" }],
  ["keep-send", "button"],
  ["keep-cancel", "button"],
  ["keep-dialog-status", "p"],
  ["keep-dialog-error", "p"],
  ["keep-terms", "input", { type: "checkbox" }, { checked: false }],
  ["keep-terms-error", "p"],
];

export function createEnvironment() {
  const cookieWrites = [];
  const document = {
    activeElement: null,
    title: "Dashboard · AgenTack",
    byId: {},
    getElementById(id) {
      return this.byId[id] || null;
    },
    createElement(tag) {
      return new FakeElement(tag, document);
    },
    get cookie() {
      return cookieWrites.join("; ");
    },
    set cookie(value) {
      cookieWrites.push(String(value));
    },
  };
  const root = new FakeElement("body", document);
  for (const [id, tag, attrs = {}, props = {}] of PAGE) {
    const el = new FakeElement(tag, document);
    el.id = id;
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    Object.assign(el, props);
    document.byId[id] = el;
    root.append(el);
  }
  return {
    document,
    root,
    $: (id) => document.byId[id],
    localStorage: new FakeStorage(),
    sessionStorage: new FakeStorage(),
    cookieWrites,
  };
}

export function makeFetch() {
  const calls = [];
  const replies = [];
  // GET /v1/account (the plan line) is answered from its own queue and recorded on its own,
  // so the checks of the other requests see the same calls, in the same order, as before.
  // With nothing queued it answers 404, and the plan line stays hidden.
  const accountCalls = [];
  const accountReplies = [];
  // GET /v1/names/{name} (the site name check) likewise has its own queue; with nothing
  // queued it answers 404.
  const namesCalls = [];
  const namesReplies = [];
  function fetch(url, options) {
    if (url.startsWith("/v1/names/")) {
      namesCalls.push({ url, options });
      const answer = namesReplies.shift() || { status: 404, body: { error: { code: "not_found", message: "x" } } };
      return Promise.resolve({ status: answer.status, json: async () => answer.body });
    }
    if (url === "/v1/account") {
      accountCalls.push({ url, options });
      const answer = accountReplies.shift() || { status: 404, body: { error: { code: "not_found", message: "x" } } };
      if (answer === "network") return Promise.reject(new TypeError("Failed to fetch"));
      return Promise.resolve({ status: answer.status, json: async () => answer.body });
    }
    calls.push({ url, options });
    const reply = replies.shift();
    if (!reply || reply === "network") return Promise.reject(new TypeError("Failed to fetch"));
    return Promise.resolve({
      status: reply.status,
      json: async () => {
        if (reply.body === undefined) throw new SyntaxError("Unexpected end of JSON input");
        return reply.body;
      },
    });
  }
  return { fetch, calls, replies, accountCalls, accountReplies, namesCalls, namesReplies };
}

export function fakeFile(relativePath, bytes, name) {
  return {
    name: name || relativePath.split("/").pop(),
    webkitRelativePath: relativePath,
    size: bytes.length,
    arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength),
  };
}

export function sizedFile(relativePath, size) {
  return {
    name: relativePath.split("/").pop(),
    webkitRelativePath: relativePath,
    size,
    arrayBuffer: async () => new Uint8Array(size).buffer,
  };
}

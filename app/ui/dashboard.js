// AgentPages dashboard. Served from the API origin; talks only to /v1/ on that origin.
// The API key lives in one variable inside this closure, for this tab only. Every node is
// built with createElement, textContent and setAttribute; text from the server is shown
// with textContent only.
(function () {
  "use strict";

  const KEY_FORMAT = /^ap_[A-Za-z0-9_-]{43}$/;
  const INVALID_KEY = "That key is invalid or was revoked.";
  const UNREACHABLE = "Could not reach the API.";

  let apiKey = null;

  const els = {
    signin: document.getElementById("signin"),
    form: document.getElementById("signin-form"),
    input: document.getElementById("api-key"),
    status: document.getElementById("status"),
    error: document.getElementById("error"),
    sites: document.getElementById("sites"),
    heading: document.getElementById("sites-title"),
    refresh: document.getElementById("refresh"),
    signOut: document.getElementById("sign-out"),
    empty: document.getElementById("empty"),
    list: document.getElementById("site-list"),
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

  // Requests. Every call passes a literal /v1/ path straight to fetch.

  function requestOptions(method) {
    return {
      method: method,
      headers: { Authorization: "Bearer " + apiKey, Accept: "application/json" },
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
      referrerPolicy: "no-referrer",
    };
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

  function serverMessage(result, fallback) {
    const error = result.body && result.body.error;
    if (error && typeof error.message === "string" && error.message) {
      return error.message;
    }
    return fallback;
  }

  // Signing in and out

  function showSignedOut(errorText) {
    apiKey = null;
    els.list.replaceChildren();
    els.sites.hidden = true;
    els.signin.hidden = false;
    clearMessages();
    if (errorText) {
      fail(errorText);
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
    apiKey = candidate;
    const loaded = await loadSites();
    if (loaded) {
      els.signin.hidden = true;
      els.sites.hidden = false;
      els.heading.focus();
    } else if (apiKey !== null) {
      // Not verified (network or server error): don't keep it.
      apiKey = null;
      els.input.focus();
    }
  }

  // Listing

  async function loadSites() {
    if (apiKey === null) {
      return false;
    }
    clearMessages();
    say("Loading your sites…");
    els.list.setAttribute("aria-busy", "true");
    const result = await settle(fetch("/v1/sites", requestOptions("GET")));
    els.list.removeAttribute("aria-busy");
    if (result.status === 401) {
      showSignedOut(INVALID_KEY);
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
    say(count === 1 ? "You have 1 site." : "You have " + count + " sites.");
    return true;
  }

  function render(sites) {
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
    meta.append(
      "Version " + String(site.version) + " · ",
      timeNode("created", site.created_at),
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
    const remove = button("Delete", "danger");
    remove.setAttribute("aria-label", "Delete " + slug);
    remove.addEventListener("click", function () {
      askToDelete(item, actions, remove, site);
    });
    actions.append(remove);
    item.append(actions);
    return item;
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

  // Two-step delete: the row's buttons are swapped for a question with two buttons.
  function askToDelete(item, actions, deleteButton, site) {
    const slug = String(site.slug);
    clearMessages();
    const question = document.createElement("div");
    question.className = "actions";
    const text = document.createElement("p");
    text.className = "meta";
    text.textContent = "Delete " + slug + "? This can't be undone.";
    const yes = button("Yes, delete it", "danger");
    const no = button("Cancel", "secondary");
    no.addEventListener("click", function () {
      question.replaceWith(actions);
      deleteButton.focus();
    });
    yes.addEventListener("click", function () {
      yes.disabled = true;
      no.disabled = true;
      deleteSite(item, site);
    });
    question.append(text, yes, no);
    actions.replaceWith(question);
    no.focus();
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
      showSignedOut(INVALID_KEY);
      return;
    }
    if (result.status === 404) {
      await loadSites();
      if (apiKey !== null) {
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

  els.form.addEventListener("submit", signIn);
  els.refresh.addEventListener("click", function () {
    loadSites();
  });
  els.signOut.addEventListener("click", function () {
    showSignedOut("");
    say("Signed out.");
  });
})();

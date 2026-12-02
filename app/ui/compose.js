// The home page's prompt box. Served from this origin as /compose.js, only with a build URL;
// the page has no inline script. Typing and pressing send (or Enter; Shift+Enter makes a new
// line) takes people to /build, which starts the build with what they typed. Nothing goes in
// an address: the text waits in sessionStorage (this tab only) and the photos in IndexedDB,
// and /build (build.js) reads both once and deletes them. An empty box does nothing.
//
// Photos follow /build's rules (PNG, JPG or WebP; at most data-max-photos, data-max-photo-bytes
// in all), are checked before anything is read, and show as small chips with a remove button.
// /build checks them again.
(function () {
  "use strict";

  const form = document.getElementById("home-form");
  if (!form) {
    return;
  }
  // The same names as build.js reads (pages.BUILD_HANDOFF_KEY, BUILD_HANDOFF_DB).
  const HANDOFF_KEY = "agentack.build.handoff";
  const HANDOFF_DB = "agentack-handoff";
  const HANDOFF_STORE = "photos";
  const HANDOFF_RECORD = "next";
  // Always this page's own /build: never an address taken from anywhere else.
  const BUILD_PATH = "/build";
  const MAX_CHARS = parseInt(form.getAttribute("data-max-chars") || "", 10) || 4000;
  const MAX_PHOTOS = parseInt(form.getAttribute("data-max-photos") || "", 10) || 3;
  const MAX_PHOTO_BYTES = parseInt(form.getAttribute("data-max-photo-bytes") || "", 10) || 6000000;
  const PHOTO_TYPES = ["image/png", "image/jpeg", "image/webp"];
  const PHOTO_EXTENSION = /\.(png|jpe?g|webp)$/i;

  const els = {
    message: document.getElementById("home-message"),
    add: document.getElementById("home-photo-add"),
    input: document.getElementById("home-photo-input"),
    chips: document.getElementById("home-photos"),
    error: document.getElementById("home-photo-error"),
    send: document.getElementById("home-send"),
  };

  let photos = []; // { file, item }
  let leaving = false;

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

  function showError(text) {
    els.error.textContent = text;
  }

  function sizeWords(bytes) {
    return bytes >= 1000000 ? (Math.round(bytes / 100000) / 10) + " MB" : Math.max(1, Math.round(bytes / 1000)) + " KB";
  }

  function isPhoto(file) {
    if (PHOTO_TYPES.indexOf(file.type) !== -1) {
      return true;
    }
    return !file.type && PHOTO_EXTENSION.test(file.name || "");
  }

  function photoBytes() {
    return photos.reduce((sum, p) => sum + p.file.size, 0);
  }

  // The thumbnail is a data: URL (the home page's CSP allows data: images, not blob:).
  function thumbnail(file, item) {
    if (typeof FileReader !== "function") {
      return;
    }
    const reader = new FileReader();
    reader.addEventListener("load", function () {
      const url = reader.result;
      if (typeof url === "string" && /^data:image\/(png|jpeg|webp);base64,/.test(url) && item.parentNode) {
        const img = el("img");
        img.setAttribute("src", url);
        img.setAttribute("alt", "");
        item.insertBefore(img, item.firstChild);
      }
    });
    reader.readAsDataURL(file);
  }

  function removePhoto(photo) {
    photos = photos.filter((p) => p !== photo);
    photo.item.remove();
    showError("");
  }

  function addPhoto(file) {
    const name = typeof file.name === "string" && file.name ? file.name : "photo";
    const photo = { file: file, item: el("li", "composer-chip") };
    photo.item.setAttribute("title", name);
    photo.item.append(el("span", "visually-hidden", name + " (" + sizeWords(file.size) + ")"));
    const remove = el("button", "composer-chip-x", "×");
    remove.type = "button";
    remove.setAttribute("type", "button");
    remove.setAttribute("aria-label", "Remove " + name);
    remove.addEventListener("click", function () {
      removePhoto(photo);
      els.add.focus();
    });
    photo.item.append(remove);
    els.chips.append(photo.item);
    photos.push(photo);
    thumbnail(file, photo.item);
  }

  // The count, the type and the size, all before anything is read.
  function pickPhotos() {
    showError("");
    const problems = [];
    for (const file of Array.from(els.input.files || [])) {
      const name = file.name || "That file";
      if (photos.length >= MAX_PHOTOS) {
        problems.push("You can add up to " + MAX_PHOTOS + " photos, so " + name + " was left out.");
      } else if (!isPhoto(file)) {
        problems.push(name + " isn't a PNG, JPG or WebP image.");
      } else if (!file.size) {
        problems.push(name + " is empty.");
      } else if (photoBytes() + file.size > MAX_PHOTO_BYTES) {
        problems.push(name + " is too big: your photos can be up to " + sizeWords(MAX_PHOTO_BYTES) + " in all.");
      } else {
        addPhoto(file);
      }
    }
    showError(problems.join(" "));
    try {
      els.input.value = "";
    } catch (err) {
      // Picking the same file again then needs a reload; nothing else breaks.
    }
  }

  // Puts the photos in IndexedDB for /build (any earlier ones are replaced). Resolves to
  // true once they are written, false if this browser can't.
  function storePhotos(files) {
    return new Promise(function (resolve) {
      let request;
      try {
        request = window.indexedDB.open(HANDOFF_DB, 1);
      } catch (err) {
        resolve(false);
        return;
      }
      request.onupgradeneeded = function () {
        request.result.createObjectStore(HANDOFF_STORE);
      };
      request.onerror = function () {
        resolve(false);
      };
      request.onsuccess = function () {
        const db = request.result;
        try {
          const tx = db.transaction(HANDOFF_STORE, "readwrite");
          const record = {
            at: Date.now(),
            files: files.map((f) => ({ name: f.name || "photo", type: f.type || "", data: f })),
          };
          tx.objectStore(HANDOFF_STORE).put(record, HANDOFF_RECORD);
          tx.oncomplete = function () {
            db.close();
            resolve(true);
          };
          tx.onerror = tx.onabort = function () {
            db.close();
            resolve(false);
          };
        } catch (err) {
          db.close();
          resolve(false);
        }
      };
    });
  }

  async function send(event) {
    if (event) {
      event.preventDefault();
    }
    if (leaving) {
      return;
    }
    const text = els.message.value.trim();
    if (!text) {
      els.message.focus();
      return;
    }
    if (Array.from(text).length > MAX_CHARS) {
      showError("Please keep it under " + MAX_CHARS + " characters.");
      return;
    }
    leaving = true;
    els.send.disabled = true;
    const files = photos.map((p) => p.file);
    // Photos first; when they can't be kept, /build finds none where it expects some and
    // asks for them again instead of starting.
    if (files.length) {
      await storePhotos(files);
    }
    try {
      window.sessionStorage.setItem(HANDOFF_KEY, JSON.stringify({ text: text, photos: files.length > 0, at: Date.now() }));
    } catch (err) {
      leaving = false;
      els.send.disabled = false;
      showError("This browser won't let the page pass your request on. Open Build with AI from the menu and type it there.");
      return;
    }
    window.location.assign(BUILD_PATH);
  }

  // Back from /build (the browser's page cache keeps this page as it was): usable again.
  window.addEventListener("pageshow", function () {
    leaving = false;
    els.send.disabled = false;
  });
  form.addEventListener("submit", send);
  els.message.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      send(event);
    }
  });
  els.add.addEventListener("click", function () {
    els.input.click();
  });
  els.input.addEventListener("change", pickPhotos);
})();

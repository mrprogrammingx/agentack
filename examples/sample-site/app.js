/* AgenTack sample site: classic script, no modules, no fetches to its own files
   (a sandboxed page cannot do that, and the lab below proves it). */
(function () {
  "use strict";

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- Your address ---------- */
  (function address() {
    var where = document.getElementById("where");
    var note = document.getElementById("where-note");
    // Its own host (<name>.<domain>), or under /s/<name>/ on servers that keep path mode.
    // A site name: 3-30 of a-z, 0-9 and "-" (or an old 16-character slug).
    var label = "([a-z][a-z0-9-]{1,28}[a-z0-9]|[a-z2-7]{16})";
    var own = new RegExp("^" + label + "\\.([^.]+\\.[^.]+|localhost)$").test(location.hostname);
    var m = location.pathname.match(new RegExp("/s/" + label + "/"));
    if (own || m) {
      where.textContent = own ? location.host + "/" : "/s/" + m[1] + "/";
      note.textContent = "the first part is this site's name";
    } else {
      where.textContent = "not on AgenTack yet";
      note.textContent = "publish this folder to get its own address";
    }
  })();

  /* ---------- Hero: a quiet particle field that leans away from the pointer ---------- */
  (function hero() {
    var canvas = document.getElementById("sky");
    if (!canvas || !canvas.getContext) return;
    var ctx = canvas.getContext("2d");
    var host = canvas.parentElement;
    var parts = [];
    var pointer = { x: -9999, y: -9999 };
    var w = 0, h = 0, raf = 0, running = false;

    function spark() {
      var v = getComputedStyle(document.documentElement).getPropertyValue("--spark").trim();
      return v || "252, 211, 77";
    }

    function resize() {
      var dpr = Math.min(window.devicePixelRatio || 1, 2);
      var r = host.getBoundingClientRect();
      w = r.width; h = r.height;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      var n = Math.round(Math.min(90, Math.max(26, (w * h) / 13000)));
      parts = [];
      for (var i = 0; i < n; i++) {
        parts.push({
          x: Math.random() * w, y: Math.random() * h,
          vx: (Math.random() - 0.5) * 0.28, vy: (Math.random() - 0.5) * 0.28,
          r: 1 + Math.random() * 1.8
        });
      }
      draw();
    }

    function step() {
      for (var i = 0; i < parts.length; i++) {
        var p = parts[i];
        var dx = p.x - pointer.x, dy = p.y - pointer.y, d2 = dx * dx + dy * dy;
        if (d2 < 14000) { var f = (1 - d2 / 14000) * 0.9; var d = Math.sqrt(d2) || 1; p.x += (dx / d) * f; p.y += (dy / d) * f; }
        p.x += p.vx; p.y += p.vy;
        if (p.x < -10) p.x = w + 10; else if (p.x > w + 10) p.x = -10;
        if (p.y < -10) p.y = h + 10; else if (p.y > h + 10) p.y = -10;
      }
    }

    function draw() {
      var c = spark();
      ctx.clearRect(0, 0, w, h);
      for (var i = 0; i < parts.length; i++) {
        var a = parts[i];
        ctx.fillStyle = "rgba(" + c + ", 0.85)";
        ctx.beginPath(); ctx.arc(a.x, a.y, a.r, 0, 6.2832); ctx.fill();
        for (var j = i + 1; j < parts.length; j++) {
          var b = parts[j], dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy;
          if (d2 < 9000) {
            ctx.strokeStyle = "rgba(" + c + "," + (0.22 * (1 - d2 / 9000)).toFixed(3) + ")";
            ctx.lineWidth = 1;
            ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
          }
        }
      }
    }

    function loop() { if (!running) return; step(); draw(); raf = requestAnimationFrame(loop); }
    function start() { if (reduceMotion || running) return; running = true; raf = requestAnimationFrame(loop); }
    function stop() { running = false; cancelAnimationFrame(raf); }

    host.addEventListener("pointermove", function (e) {
      var r = host.getBoundingClientRect();
      pointer.x = e.clientX - r.left; pointer.y = e.clientY - r.top;
    });
    host.addEventListener("pointerleave", function () { pointer.x = pointer.y = -9999; });
    document.addEventListener("visibilitychange", function () { if (document.hidden) stop(); else start(); });
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (es) { if (es[0].isIntersecting) start(); else stop(); }).observe(host);
    } else { start(); }
    window.addEventListener("resize", resize);
    resize();
  })();

  /* ---------- Sandbox lab ---------- */
  var CHECKS = [
    {
      id: "origin", title: "Opaque origin", expect: "blocked",
      ask: "Does this page share an origin with anything else?",
      run: function () {
        var o = String(window.origin);
        return Promise.resolve({ blocked: o === "null", detail: "window.origin is " + JSON.stringify(o) });
      },
      good: "No. Its origin is null, so no other site (or this site's neighbours) can be confused with it.",
      odd: "It has a real origin here, so you are probably viewing this file outside AgenTack."
    },
    {
      id: "storage", title: "localStorage", expect: "blocked",
      ask: "Can this page keep data in your browser?",
      run: function () {
        try { window.localStorage.setItem("ap-lab", "1"); window.localStorage.removeItem("ap-lab"); return Promise.resolve({ blocked: false, detail: "setItem worked" }); }
        catch (e) { return Promise.resolve({ blocked: true, detail: e.name + " thrown" }); }
      },
      good: "No. Storage is closed to sandboxed pages, so a hosted page cannot read or leave anything behind.",
      odd: "Storage worked here, so this page is not sandboxed in this tab."
    },
    {
      id: "cookies", title: "Cookies", expect: "blocked",
      ask: "Can this page read or set cookies?",
      run: function () {
        try { document.cookie = "ap_lab=1; path=/"; var ok = document.cookie.indexOf("ap_lab=1") !== -1; document.cookie = "ap_lab=; Max-Age=0; path=/"; return Promise.resolve({ blocked: !ok, detail: ok ? "a cookie was stored" : "write ignored" }); }
        catch (e) { return Promise.resolve({ blocked: true, detail: e.name + " thrown" }); }
      },
      good: "No. AgenTack never sets cookies, and a sandboxed page cannot use them.",
      odd: "A cookie was stored here, so this page is not sandboxed in this tab."
    },
    {
      id: "fetch", title: "fetch() of its own files", expect: "blocked",
      ask: "Can this page fetch style.css from its own folder?",
      run: function () {
        return fetch("style.css", { cache: "no-store" }).then(
          function () { return { blocked: false, detail: "the request succeeded" }; },
          function (e) { return { blocked: true, detail: e.name + ": request refused" }; }
        );
      },
      good: "No. Requests carry Origin: null and the server sends no CORS headers. Inline your data instead.",
      odd: "The request worked, so this page is not running in the AgenTack sandbox."
    },
    {
      id: "scripts", title: "JavaScript", expect: "allowed",
      ask: "Can this page run its own script?",
      run: function () { return Promise.resolve({ blocked: false, detail: "you are reading its output" }); },
      good: "Yes. The sandbox allows scripts, forms and popups, so sites can be fully interactive.",
      odd: "Scripts did not run as expected."
    }
  ];

  var grid = document.getElementById("checks");
  var verdict = document.getElementById("verdict");

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function buildCards() {
    grid.textContent = "";
    return CHECKS.map(function (c, i) {
      var card = el("article", "card check");
      var head = el("div", "check-head");
      head.appendChild(el("h3", null, c.title));
      var pill = el("span", "pill", "checking");
      head.appendChild(pill);
      card.appendChild(head);
      card.appendChild(el("p", null, c.ask));
      var why = el("p", null, "");
      card.appendChild(why);
      card.appendChild(el("p", "detail mono", ""));
      grid.appendChild(card);
      return { card: card, pill: pill, why: why, detail: card.lastChild, index: i };
    });
  }

  function runLab() {
    var cards = buildCards();
    var matches = 0, done = 0;
    verdict.textContent = "Running checks…";
    CHECKS.forEach(function (c, i) {
      var ui = cards[i];
      Promise.resolve().then(function () { return c.run(); }).catch(function (e) {
        return { blocked: true, detail: String(e && e.name || e) };
      }).then(function (r) {
        var observed = r.blocked ? "blocked" : "allowed";
        var ok = observed === c.expect;
        if (ok) matches++;
        var delay = reduceMotion ? 0 : 140 * i;
        setTimeout(function () {
          ui.card.classList.add("in");
          ui.pill.textContent = ok ? (r.blocked ? "Blocked, as designed" : "Allowed, as designed") : (r.blocked ? "Blocked" : "Allowed");
          ui.pill.className = "pill " + (ok ? "good" : "odd");
          ui.why.textContent = ok ? c.good : c.odd;
          ui.detail.textContent = r.detail;
          done++;
          if (done === CHECKS.length) {
            verdict.textContent = matches === CHECKS.length
              ? "All " + CHECKS.length + " promises hold. This page really is sandboxed."
              : matches + " of " + CHECKS.length + " match. " + (location.protocol === "file:" ? "You opened this file from disk, so it is not sandboxed. Publish it to see the real thing." : "This page is not running under the AgenTack sandbox.");
          }
        }, delay);
      });
    });
  }
  document.getElementById("replay").addEventListener("click", runLab);
  runLab();

  /* ---------- Copy buttons ---------- */
  function copyText(text) {
    var viaApi = (navigator.clipboard && navigator.clipboard.writeText)
      ? navigator.clipboard.writeText(text).then(function () { return true; }, function () { return false; })
      : Promise.resolve(false);
    return viaApi.then(function (ok) {
      if (ok) return true;
      try {
        var ta = document.createElement("textarea");
        ta.value = text; ta.setAttribute("readonly", "");
        ta.style.position = "fixed"; ta.style.opacity = "0";
        document.body.appendChild(ta); ta.select();
        var done = document.execCommand("copy");
        ta.remove();
        return done;
      } catch (e) { return false; }
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-copy]"), function (btn) {
    btn.addEventListener("click", function () {
      copyText(btn.getAttribute("data-copy")).then(function (ok) {
        var old = btn.textContent;
        btn.textContent = ok ? "Copied" : "Press Ctrl+C";
        if (!ok) { var pre = btn.nextElementSibling; if (pre && window.getSelection) { var r = document.createRange(); r.selectNodeContents(pre); var s = window.getSelection(); s.removeAllRanges(); s.addRange(r); } }
        setTimeout(function () { btn.textContent = old; }, 1600);
      });
    });
  });

  /* ---------- Tabs ---------- */
  (function tabs() {
    var list = document.querySelector('[role="tablist"]');
    if (!list) return;
    var tabsEls = Array.prototype.slice.call(list.querySelectorAll('[role="tab"]'));
    function select(t, focus) {
      tabsEls.forEach(function (x) {
        var on = x === t;
        x.setAttribute("aria-selected", on ? "true" : "false");
        x.tabIndex = on ? 0 : -1;
        document.getElementById(x.getAttribute("aria-controls")).hidden = !on;
      });
      if (focus) t.focus();
    }
    tabsEls.forEach(function (t, i) {
      t.addEventListener("click", function () { select(t, false); });
      t.addEventListener("keydown", function (e) {
        var n = null;
        if (e.key === "ArrowRight") n = tabsEls[(i + 1) % tabsEls.length];
        else if (e.key === "ArrowLeft") n = tabsEls[(i - 1 + tabsEls.length) % tabsEls.length];
        else if (e.key === "Home") n = tabsEls[0];
        else if (e.key === "End") n = tabsEls[tabsEls.length - 1];
        if (n) { e.preventDefault(); select(n, true); }
      });
    });
  })();

  /* ---------- Error explorer ----------
     These are the real status codes and messages the API returns (checked against a running API).
     The block between the markers is plain JSON so a test can parse it. */
  /*SCENARIOS*/
  var SCENARIOS = [
    {"id":"nokey","label":"No API key","request":"POST /v1/sites  (no Authorization header)","status":401,"body":{"error":{"code":"unauthorized","message":"missing API key"}},"why":"Auth runs first, before the request body is even read."},
    {"id":"dotdot","label":"A path that climbs out","request":"POST /v1/sites  files[0].path = \"../evil.html\"","status":422,"body":{"error":{"code":"path_invalid","message":"segment '..' is not allowed: '../evil.html'"}},"why":"Paths are relative, visible and bounded. Dots, absolute paths, backslashes and hidden files are rejected."},
    {"id":"exe","label":"A file type that is not allowed","request":"POST /v1/sites  files[1].path = \"run.exe\"","status":415,"body":{"error":{"code":"unsupported_media_type","message":"extension 'exe' is not allowed: 'run.exe'"}},"why":"Only html, css, js, svg, png, jpg, jpeg, webp, ico, txt and json are served."},
    {"id":"noindex","label":"No index.html","request":"POST /v1/sites  files = [ \"about.html\" ]","status":422,"body":{"error":{"code":"index_missing","message":"index.html is required at the root"}},"why":"Every site needs an index.html at its top level, so its address always shows something."},
    {"id":"toomany","label":"101 files","request":"POST /v1/sites  files = [ 101 entries ]","status":422,"body":{"error":{"code":"too_many_files","message":"101 files; the limit is 100"}},"why":"A site has at most 100 files, counted before any other work is done."},
    {"id":"other","label":"Someone else's site","request":"PUT /v1/sites/<an id owned by another key>","status":404,"body":{"error":{"code":"not_found","message":"not found"}},"why":"A site you do not own looks exactly like one that does not exist (never 403), so ids cannot be probed."},
    {"id":"eleventh","label":"An 11th site","request":"POST /v1/sites  (key already owns 10)","status":422,"body":{"error":{"code":"site_limit_reached","message":"this key already owns 10 sites"}},"why":"Ten sites per key. Delete one, or update an existing site instead."},
    {"id":"huge","label":"A 6 MiB request","request":"POST /v1/sites  Content-Length: 6291456","status":413,"body":{"error":{"code":"payload_too_large","message":"request body is over 5242880 bytes"}},"why":"The body is counted while it streams, so the API stops reading as soon as it passes 5 MiB."},
    {"id":"ctype","label":"Not sent as JSON","request":"POST /v1/sites  Content-Type: text/plain","status":415,"body":{"error":{"code":"unsupported_media_type","message":"Content-Type must be application/json"}},"why":"Requests and responses are JSON."},
    {"id":"badjson","label":"Broken JSON","request":"POST /v1/sites  body: {\"files\": [","status":400,"body":{"error":{"code":"bad_request","message":"request body is not valid JSON"}},"why":"Syntax errors are 400. Valid JSON with the wrong shape is a 422 validation_error."}
  ];
  /*END*/

  (function explorer() {
    var box = document.getElementById("choices");
    var out = document.getElementById("exp");
    if (!box || !out) return;
    var buttons = [];

    function show(s) {
      buttons.forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-id") === s.id ? "true" : "false"); });
      out.textContent = "";
      out.appendChild(el("div", "req", "> " + s.request));
      var line = el("div");
      line.appendChild(el("span", "status", String(s.status)));
      line.appendChild(el("span", "dim", s.body.error.code));
      out.appendChild(line);
      out.appendChild(el("div", null, JSON.stringify(s.body, null, 2)));
      out.appendChild(el("div", "why", s.why));
    }

    SCENARIOS.forEach(function (s) {
      var b = el("button", "choice", s.label);
      b.type = "button";
      b.setAttribute("data-id", s.id);
      b.setAttribute("aria-pressed", "false");
      b.addEventListener("click", function () { show(s); });
      box.appendChild(b);
      buttons.push(b);
    });
  })();

  /* ---------- Hue slider ---------- */
  (function hue() {
    var input = document.getElementById("hue");
    var label = document.getElementById("hue-label");
    if (!input) return;

    function lin(c) { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
    function hslToRgb(h, s, l) {
      s /= 100; l /= 100;
      var k = function (n) { return (n + h / 30) % 12; };
      var a = s * Math.min(l, 1 - l);
      var f = function (n) { return l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1))); };
      return [255 * f(0), 255 * f(8), 255 * f(4)];
    }
    function lum(rgb) { return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]); }
    function ratio(a, b) { var hi = Math.max(a, b), lo = Math.min(a, b); return (hi + 0.05) / (lo + 0.05); }

    /* The page is dark-only. Lightness is measured against the lightest surface (a card). */
    var CARD_BG = lum([24, 27, 31]);

    /* Every hue stays readable: pick black or white for text on the accent, and nudge the
       lightness of accent-coloured text until it reaches 4.6:1 on the card surface. */
    function apply() {
      var h = Number(input.value);
      var sat = 96, l = 62;
      var accent = lum(hslToRgb(h, sat, l));
      var ink = ratio(accent, 1) >= ratio(accent, 0) ? "#ffffff" : "#000000";
      var t = l;
      for (var i = 0; i < 45 && ratio(lum(hslToRgb(h, sat, t)), CARD_BG) < 4.6; i++) t += 2;
      var root = document.documentElement.style;
      root.setProperty("--hue", String(h));
      root.setProperty("--accent-ink", ink);
      root.setProperty("--accent-text", "hsl(" + h + " " + sat + "% " + Math.min(100, t) + "%)");
      label.textContent = "--hue: " + h;
    }
    input.addEventListener("input", apply);
  })();
})();

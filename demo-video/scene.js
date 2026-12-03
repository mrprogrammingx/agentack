// AgenTack demo video: one scene, drawn by seek(t) from the time alone.
// No CSS animations, transitions or timers, so every frame is exact and repeatable;
// render.mjs calls seek() for each frame and screenshots it.
(function () {
  "use strict";

  const params = new URLSearchParams(location.search);
  const LAYOUT = params.get("layout") === "tall" ? "tall" : "wide";
  const RENDER = params.has("render");
  const W = LAYOUT === "tall" ? 1080 : 1920;
  const H = LAYOUT === "tall" ? 1920 : 1080;
  const DURATION = 58.5;
  const FPS = 30;
  const HOST = "golden-crust-bakery.agentack.site";

  // ---------- timing helpers ----------
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
  const lerp = (a, b, p) => a + (b - a) * p;
  const E = {
    lin: (x) => x,
    inOut: (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2),
    out: (x) => 1 - Math.pow(1 - x, 3),
    out5: (x) => 1 - Math.pow(1 - x, 5),
    in: (x) => x * x * x,
    back: (x) => { const c1 = 1.25, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); },
    sine: (x) => -(Math.cos(Math.PI * x) - 1) / 2,
  };
  const prog = (t, a, b, e = E.inOut) => e(clamp((t - a) / (b - a)));
  // 0 -> 1 between a and a+d, back to 0 between b and b+d
  const window_ = (t, a, b, d = 0.5, e = E.inOut) => prog(t, a, a + d, e) * (1 - prog(t, b, b + d, e));
  function kf(t, keys, ease = E.inOut) {
    if (t <= keys[0][0]) return keys[0][1];
    for (let i = 0; i < keys.length - 1; i++) {
      const [t0, v0] = keys[i], [t1, v1] = keys[i + 1];
      if (t <= t1) {
        const p = ease((t - t0) / (t1 - t0));
        if (typeof v0 === "number") return lerp(v0, v1, p);
        const o = {};
        for (const k in v0) o[k] = lerp(v0[k], v1[k] ?? v0[k], p);
        return o;
      }
    }
    return keys[keys.length - 1][1];
  }
  // A seeded random, so "random" sparks land the same way in every render.
  function rng(seed) { return () => ((seed = (seed * 16807) % 2147483647) / 2147483647); }

  function tf(o) {
    const c = o.center === false ? "" : "translate(-50%,-50%) ";
    return c + `translate3d(${(o.x || 0).toFixed(2)}px,${(o.y || 0).toFixed(2)}px,${(o.z || 0).toFixed(2)}px)` +
      ` rotateX(${(o.rx || 0).toFixed(3)}deg) rotateY(${(o.ry || 0).toFixed(3)}deg) rotateZ(${(o.rz || 0).toFixed(3)}deg)` +
      ` scale(${(o.s ?? 1).toFixed(4)})`;
  }
  function put(el, o) {
    const op = o.o ?? 1;
    el.style.transform = tf(o);
    el.style.opacity = op.toFixed(3);
    el.style.visibility = op < 0.003 ? "hidden" : "visible";
    if ("blur" in o) el.style.filter = o.blur > 0.05 ? `blur(${o.blur.toFixed(2)}px)` : "none";
  }

  // ---------- art ----------
  const I = {
    lock: '<svg class="icon" viewBox="0 0 24 24" style="width:15px;height:15px"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>',
    send: '<svg class="icon" viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg>',
    img: '<svg class="icon" viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="M21 15l-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/></svg>',
    desk: '<svg class="icon" viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/></svg>',
    phone: '<svg class="icon" viewBox="0 0 24 24"><rect x="6" y="2" width="12" height="20" rx="2"/><path d="M11 18h2"/></svg>',
    reload: '<svg class="icon" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>',
    qr: '<svg class="icon" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM20 14v.01M14 20h.01M17 20h4v-3"/></svg>',
    check: '<svg viewBox="0 0 22 22"><circle cx="11" cy="11" r="11" fill="#1fa2a6"/><path d="M6.5 11.5l3 3 6-6.5" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    spin: '<svg viewBox="0 0 22 22"><circle cx="11" cy="11" r="9" fill="none" stroke="#d9e4e6" stroke-width="3"/><path d="M11 2a9 9 0 0 1 9 9" fill="none" stroke="#1fa2a6" stroke-width="3" stroke-linecap="round"/></svg>',
    tick: '<svg viewBox="0 0 16 16" width="15" height="15"><path d="M3 8.5l3 3 7-7.5" fill="none" stroke="#0d6e72" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    cursor: '<svg viewBox="0 0 34 34"><path d="M6 3 L6 27 L12 21.5 L16.2 31 L20.4 29.2 L16.3 20 L24.5 20 Z" fill="#0f1e35" stroke="#ffffff" stroke-width="2" stroke-linejoin="round"/></svg>',
  };

  const BREAD = '<svg viewBox="0 0 280 190"><defs><linearGradient id="crust" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#eab06a"/><stop offset="0.6" stop-color="#c97a34"/><stop offset="1" stop-color="#9b5420"/></linearGradient></defs>' +
    '<ellipse cx="140" cy="170" rx="118" ry="12" fill="rgba(74,42,20,0.16)"/>' +
    '<path d="M24 120 C24 52 80 22 140 22 C200 22 256 52 256 120 C256 152 236 166 140 166 C44 166 24 152 24 120 Z" fill="url(#crust)"/>' +
    '<g fill="none" stroke="#f6d39b" stroke-width="7" stroke-linecap="round"><path d="M74 70 C92 84 102 104 104 126"/><path d="M124 56 C142 72 152 98 152 128"/><path d="M178 60 C194 78 202 100 202 124"/></g>' +
    '<g fill="#f3dcae" opacity="0.8"><circle cx="64" cy="108" r="2.4"/><circle cx="214" cy="104" r="2.4"/><circle cx="168" cy="144" r="2.4"/><circle cx="96" cy="146" r="2.4"/></g></svg>';
  const WHEAT = '<svg viewBox="0 0 28 28"><path d="M14 26V8" stroke="var(--s-accent)" stroke-width="2.2" stroke-linecap="round"/>' +
    '<g fill="var(--s-accent)"><ellipse cx="10" cy="11" rx="3" ry="5" transform="rotate(-30 10 11)"/><ellipse cx="18" cy="11" rx="3" ry="5" transform="rotate(30 18 11)"/>' +
    '<ellipse cx="10" cy="18" rx="3" ry="5" transform="rotate(-30 10 18)"/><ellipse cx="18" cy="18" rx="3" ry="5" transform="rotate(30 18 18)"/><ellipse cx="14" cy="5" rx="2.6" ry="4.4"/></g></svg>';
  const ICONS = [
    '<svg viewBox="0 0 34 34"><path d="M4 22 C4 12 10 8 17 8 C24 8 30 12 30 22 C30 26 26 27 17 27 C8 27 4 26 4 22Z" fill="#d48a43"/><path d="M11 13l3 6M17 11l2 8M23 13l1 6" stroke="#f6d39b" stroke-width="2" stroke-linecap="round"/></svg>',
    '<svg viewBox="0 0 34 34"><path d="M3 22 C6 12 12 9 17 9 C22 9 28 12 31 22 C26 20 22 24 17 24 C12 24 8 20 3 22Z" fill="#e0a052"/><path d="M12 12l2 10M17 10v13M22 12l-2 10" stroke="#b86b2b" stroke-width="1.8" stroke-linecap="round"/></svg>',
    '<svg viewBox="0 0 34 34"><circle cx="17" cy="17" r="12" fill="#d9964e"/><path d="M17 17 m0 -1 a1 1 0 1 1 1 1 a3 3 0 1 1 -3 -3 a5 5 0 1 1 5 5 a7 7 0 1 1 -7 -7" fill="none" stroke="#f6d39b" stroke-width="2" stroke-linecap="round"/></svg>',
    '<svg viewBox="0 0 34 34"><rect x="6" y="8" width="22" height="19" rx="7" fill="#8a5a33"/><g fill="#e8c592"><circle cx="12" cy="14" r="1.4"/><circle cx="18" cy="13" r="1.4"/><circle cx="23" cy="16" r="1.4"/><circle cx="14" cy="20" r="1.4"/><circle cx="21" cy="21" r="1.4"/></g></svg>',
  ];
  const MENU = [
    ["Sourdough loaf", "Slow-proved over two days", "$7"],
    ["Butter croissant", "Flaky, baked every hour", "$3.50"],
    ["Cinnamon roll", "Brown sugar and cardamom", "$4"],
    ["Rye and seeds", "Dark, dense, good for days", "$6.50"],
  ];

  function siteHTML(mobile, blue) {
    const cards = MENU.map((m, i) => {
      const left = mobile ? (i % 2) * 168 + 18 : 44 + i * 212;
      const top = mobile ? Math.floor(i / 2) * 142 : 0;
      return `<div class="s-card" data-b="card${i}" style="left:${left}px;top:${top}px"><div class="ic">${ICONS[i]}</div>` +
        `<span class="pr">${m[2]}</span><b>${m[0]}</b><p>${m[1]}</p></div>`;
    }).join("");
    const panelW = mobile ? 320 : 405;
    return `<div class="site${mobile ? " mobile" : ""}${blue ? " blue" : ""} p3">` +
      `<div class="s-bgfill" data-b="bg"></div>` +
      `<div class="blk s-nav" data-b="nav"><div class="s-brand">${WHEAT}<span>Golden Crust</span></div>` +
      `<div class="s-links"><span>Menu</span><span>Hours</span><span>Visit</span></div><span class="s-btn">Order ahead</span></div>` +
      `<div class="blk s-hero p3" data-b="hero"><div class="s-art" data-b="art"><div class="disc"></div>${BREAD}</div>` +
      `<div class="s-hero-text" data-b="htext"><p class="s-eyebrow">Baked fresh every morning</p><h2>Golden Crust Bakery</h2>` +
      `<p class="s-lead">Sourdough, flaky pastries and good coffee on Linden Street.</p>` +
      `<div class="s-ctas"><span class="s-btn">See the menu</span><span class="s-btn ghost">Opening hours</span></div></div></div>` +
      `<div class="blk s-mh" data-b="mh"><h3>Today’s menu</h3><span>Baked this morning</span></div>` +
      `<div class="blk s-cards p3">${cards}</div>` +
      `<div class="s-panel" data-b="hours" style="left:${mobile ? 18 : 44}px;width:${panelW}px${mobile ? ";top:780px" : ""}"><h4>Opening hours</h4><p>Tue–Fri 7:00–18:00 · Sat–Sun 8:00–15:00</p><p class="m">Closed on Mondays</p></div>` +
      (mobile ? "" : `<div class="s-panel" data-b="visit" style="left:${44 + panelW + 26}px;width:${panelW}px"><h4>Visit us</h4><p>12 Linden Street</p><p class="m">Cakes to order: ask at the counter</p></div>` +
        `<div class="blk s-foot" data-b="foot">© Golden Crust Bakery · Made with AgenTack</div>`) +
      `</div>`;
  }

  // ---------- the DOM ----------
  document.body.classList.add(LAYOUT);
  if (RENDER) document.body.classList.add("render");
  const stage = document.getElementById("stage");
  stage.style.width = W + "px";
  stage.style.height = H + "px";

  const qr = window.AgentackQR && window.AgentackQR.encode("https://" + HOST);
  const qrSvg = qr ? window.AgentackQR.svg(qr, 1).replace(/^[\s\S]*?(<svg)/, "$1") : "";

  const R = rng(7);
  let orbs = "";
  const ORBS = [];
  for (let i = 0; i < 9; i++) {
    const o = { x: (R() - 0.5) * 3200, y: (R() - 0.5) * 1900, z: -1200 - R() * 1600, r: 140 + R() * 260, tile: i % 3 === 0, ph: R() * 6.28 };
    ORBS.push(o);
    orbs += o.tile
      ? `<div class="tile" style="width:${o.r * 1.3}px;height:${o.r}px"></div>`
      : `<div class="orb" style="width:${o.r}px;height:${o.r}px;background:radial-gradient(circle at 35% 30%, ${i % 2 ? "rgba(127,230,234,0.55)" : "rgba(31,162,166,0.35)"}, rgba(127,230,234,0) 70%)"></div>`;
  }
  const SPARKS = [];
  let sparks = "";
  const SR = rng(42);
  const SPARK_COLORS = ["#1fa2a6", "#7fe6ea", "#1b2f4e", "#39c3c7", "#ffd27a"];
  for (let i = 0; i < 46; i++) {
    const a = SR() * Math.PI * 2, v = 380 + SR() * 520;
    SPARKS.push({ vx: Math.cos(a) * v * 1.4, vy: Math.sin(a) * v - 260, vz: (SR() - 0.3) * 500, spin: (SR() - 0.5) * 900, d: SR() * 0.15 });
    const s = 8 + SR() * 12;
    sparks += `<i class="spark" style="width:${s}px;height:${s * (SR() > 0.5 ? 1 : 0.45)}px;background:${SPARK_COLORS[i % 5]}"></i>`;
  }

  // The logo: app/ui/brand/originals/agentack-logo-original.jpg with its ground made
  // transparent (make-assets.py), cut into clean slices that fly in and lock together:
  // the mark in vertical slats, then the wordmark letter by letter. Cuts are in the
  // 1640x470 image's pixels; the logo is drawn 1100 px wide.
  const LOGO_SRC = "assets/logo-hd.png";
  const LS = 1100 / 1640;
  const MARK_CUTS = [0, 92, 184, 276, 368, 460, 555];
  const WORD_CUTS = [555, 730, 855, 992, 1122, 1248, 1355, 1485, 1640];
  const slice = (x0, x1, depth) => {
    let html = "";
    for (let k = depth; k >= 0; k--) {
      const st = k ? `transform:translateZ(${-k * 1.8}px);filter:brightness(${0.55 + 0.06 * (depth - k)})` : "";
      html += `<div class="cut" style="${st}"><img src="${LOGO_SRC}" alt="" style="left:${-x0 * LS}px"></div>`;
    }
    return `<div class="piece p3" style="left:${x0 * LS}px;width:${(x1 - x0) * LS}px">${html}</div>`;
  };
  const markPieces = MARK_CUTS.slice(0, -1).map((x, i) => slice(x, MARK_CUTS[i + 1], 5)).join("");
  const wordPieces = WORD_CUTS.slice(0, -1).map((x, i) => slice(x, WORD_CUTS[i + 1], 0)).join("");
  const ICON = '<img src="../app/ui/icons/apple-touch-icon.png" alt="" style="width:100%;height:100%;display:block;border-radius:22%">';
  const tagline = "Build a website by describing it".split(" ").map((w) => `<span>${w}</span>`).join(" ");
  const closer = ["Ask.", "Build.", "Live."].map((w) => `<span>${w}</span>`).join(" ");

  stage.innerHTML = `
  <div class="layer" id="bgglow">
    <div class="glow" id="g1" style="width:900px;height:700px;background:rgba(127,230,234,0.55)"></div>
    <div class="glow" id="g2" style="width:800px;height:600px;background:rgba(31,162,166,0.30)"></div>
    <div class="glow" id="g3" style="width:1000px;height:600px;background:rgba(27,47,78,0.12)"></div>
  </div>
  <div id="world" style="left:${W / 2}px;top:${H / 2}px">
    <div id="floor"></div>
    ${orbs}
    <div class="glow" id="logoglow" style="left:0;top:0;width:1000px;height:520px;background:radial-gradient(closest-side, rgba(127,230,234,0.9), rgba(31,162,166,0.35) 55%, transparent);filter:blur(40px)"></div>
    <div id="logo" class="p3"><div id="mark" class="p3">${markPieces}</div><div id="wordmark" class="p3">${wordPieces}</div></div>
    <div class="headline p3" id="tagline" style="font-size:${LAYOUT === "tall" ? 58 : 66}px">${tagline}</div>
    <div class="headline" id="url" style="font-size:40px;font-weight:700;color:var(--ag-teal-ink);letter-spacing:-0.01em">agentack.app</div>
    <div class="headline p3" id="closer" style="font-size:${LAYOUT === "tall" ? 84 : 76}px">${closer}</div>

    <div id="win" class="p3">
      <div class="win-plate"></div>
      <div class="win-bar"><span class="dots"><i></i><i></i><i></i></span>
        <span class="urlbar">${I.lock}<span><b>agentack.app</b>/build</span></span></div>
      <div class="win-body p3">
        <div id="chat" class="p3">
          <div class="chat-top"><h1>Build with AI</h1><span class="ghost">New chat</span></div>
          <div id="log" class="p3">
            <div class="item welcome" id="welcome"><div class="mark">${ICON}</div><p class="wt">What should your site be?</p>
              <p>Describe it in a sentence or two, add photos if you like, and watch it take shape.</p></div>
            <div class="item bubble-row" id="b1"><div class="bubble">A website for my bakery</div></div>
            <div class="item" id="think"><span class="typing"><i></i><i></i><i></i></span></div>
            <div class="item say" id="say1"><span class="av">${ICON}</span><span>Lovely. A few quick questions first:</span></div>
            <div class="item q-card" id="q1"><p class="ql"><span class="n">1</span>What is the bakery called?</p>
              <div class="field" id="namefield"><span id="nametext"></span><span class="caret" id="namecaret"></span><span class="ph" id="nameph">Your bakery’s name</span></div></div>
            <div class="item q-card" id="q2"><p class="ql"><span class="n">2</span>What should the site do first?</p>
              <div class="chips"><span class="chip" id="c2" style="width:214px"><span class="ck">${I.tick}</span>Menu and opening hours</span><span class="chip">Take orders</span><span class="chip">Our story</span></div></div>
            <div class="item q-card" id="q3"><p class="ql"><span class="n">3</span>Which style fits?</p>
              <div class="chips"><span class="chip" id="c3" style="width:168px"><span class="ck">${I.tick}</span>Warm and rustic</span><span class="chip">Clean and modern</span><span class="chip">Bold</span></div></div>
            <div class="item" id="cont"><span class="btn" id="contbtn">Continue</span></div>
            <div class="item bubble-row" id="b2"><div class="bubble" style="max-width:552px;font-size:16px">Golden Crust Bakery · Menu and hours · Warm and rustic</div></div>
            ${["Planning your site", "Writing <code>index.html</code>", "Checking the code", "Reviewing the site", "The review approved the site."]
              .map((s, i) => `<div class="item prog" id="p${i}"><span class="ico"><span class="sp">${I.spin}</span><span class="ok">${I.check}</span></span><span class="txt">${s}</span></div>`).join("")}
            <div class="item live-card" id="livecard"><div class="qr-box" id="qrbox">${qrSvg}</div>
              <div><h3>Your site is live</h3><span class="addr">${HOST}</span>
              <div class="row"><span class="btn">Copy link</span><span class="btn light">Download</span></div></div></div>
            <div class="item bubble-row" id="b3"><div class="bubble">Make it blue</div></div>
            <div class="item prog" id="p5"><span class="ico"><span class="sp">${I.spin}</span><span class="ok">${I.check}</span></span><span class="txt">Writing <code>index.html</code></span></div>
            <div class="item say" id="say2"><span class="av">${ICON}</span><span>Updated (version 2): <b style="color:var(--ag-teal-ink)">${HOST}</b></span></div>
          </div>
          <div class="dock">
            <div class="composer" id="composer"><div class="ring" id="ring"></div>
              <div class="ta"><span id="typed"></span><span class="caret" id="caret"></span><span class="ph" id="ph">A page for my bakery with the menu and opening hours</span></div>
              <div class="bar"><span class="cbtn">${I.img}</span><span class="cbtn send" id="sendbtn">${I.send}</span></div></div>
            <p class="composer-note">A build takes 5 to 10 minutes; you can leave and come back. Ask for changes in the same chat.</p>
          </div>
        </div>
        <div id="prev" class="p3">
          <div class="prev-bar"><span class="dots"><i></i><i></i><i></i></span>
            <div class="prev-addr p3"><div id="a0"><span class="tag muted">Draft preview</span></div>
              <div id="a1"><span class="tag muted">First draft</span></div>
              <div id="a2">${HOST}<span class="verpill p3"><span class="tag" id="v1">v1</span><span class="tag" id="v2">v2</span></span></div></div>
            <div class="prev-tools"><span class="on">${I.desk}</span><span>${I.phone}</span><span>${I.reload}</span><span>${I.qr}</span></div>
            <span class="open-site" id="opensite">Open site</span></div>
          <div id="frame" class="p3">
            <div class="frame-bg"></div>
            <div class="frame-note" id="fnote">Your draft preview shows here</div>
            <div id="skel"></div>
            <div id="siteW" class="abs p3" style="inset:0">${siteHTML(false, false)}</div>
            <div id="siteB" class="abs" style="inset:0">${siteHTML(false, true)}</div>
            <div class="sweep-edge" id="edge1"></div>
            <div id="sheen"><i></i></div>
          </div>
        </div>
        <div id="qrpop">${qrSvg}</div>
        <div id="cursor">${I.cursor}<div class="ripple" id="ripple"></div></div>
      </div>
    </div>

    <div id="phone" class="p3">
      <div class="ph-body"></div>
      <div class="ph-screen">
        <div class="ph-island"></div>
        <div class="ph-status"><span>9:41</span><span>●●●</span></div>
        <div class="ph-site" id="phW">${siteHTML(true, false)}</div>
        <div class="ph-site" id="phB">${siteHTML(true, true)}</div>
        <div class="sweep-edge" id="edge2" style="height:100%;top:0"></div>
        <div class="ph-url">${I.lock}${HOST}</div>
      </div>
      <div class="ph-shine"></div>
    </div>

    <div id="livepill"><span class="live"><i></i>Live</span><span class="host">golden-crust-bakery<em>.agentack.site</em></span></div>
    <div id="sparks" class="p3" style="position:absolute;left:0;top:0">${sparks}</div>
  </div>
  <div class="layer" id="capwrap"><div id="caption"><span class="num" id="capnum">1</span><span id="captext"></span></div></div>
  <div class="layer" id="vignette"></div>
  <div class="layer" id="fade"></div>`;

  const $ = (id) => document.getElementById(id);
  const world = $("world");
  const els = {};
  ["g1", "g2", "g3", "floor", "logoglow", "logo", "wordmark", "tagline", "url", "closer", "win", "chat", "prev", "log", "welcome", "b1", "think", "say1",
    "q1", "q2", "q3", "cont", "contbtn", "b2", "livecard", "b3", "p5", "say2", "namefield", "nametext", "namecaret", "nameph", "c2", "c3",
    "composer", "ring", "typed", "caret", "ph", "sendbtn", "a0", "a1", "a2", "v1", "v2", "opensite", "frame", "fnote", "skel", "siteW", "siteB",
    "edge1", "edge2", "sheen", "qrpop", "qrbox", "cursor", "ripple", "phone", "phW", "phB", "livepill", "sparks", "caption", "capnum", "captext", "fade"]
    .forEach((id) => (els[id] = $(id)));
  const progs = [0, 1, 2, 3, 4, 5].map((i) => $("p" + i));
  const orbEls = [...world.querySelectorAll(":scope > .orb, :scope > .tile")];
  const sparkEls = [...els.sparks.children];
  const pieceEls = [...document.getElementById("mark").children];
  const letters = [...els.wordmark.children];
  const tagWords = [...els.tagline.children];
  const closeWords = [...els.closer.children];
  const blocks = {};
  els.siteW.querySelectorAll("[data-b]").forEach((b) => (blocks[b.dataset.b] = b));

  // Skeleton outlines of the site, shown just before the blocks drop in.
  const SKEL = [[0, 0, 920, 62], [44, 100, 470, 210], [566, 88, 300, 240], [44, 362, 832, 36], [44, 410, 832, 164], [44, 590, 832, 92], [0, 690, 920, 46]];
  els.skel.innerHTML = SKEL.map(([x, y, w, h]) => `<div class="skel" style="left:${x}px;top:${y}px;width:${w}px;height:${h}px"></div>`).join("");
  const skelEls = [...els.skel.children];

  // ---------- layout: the same world, framed for 16:9 or 9:16 ----------
  const L = LAYOUT === "wide" ? {
    logoScale: 1, logoY: -60, tagY: 150,
    cam: [
      [0, { x: 0, y: 0, z: -120 }], [4.6, { x: 0, y: 0, z: 60 }], [6.6, { x: -470, y: 10, z: 560 }],
      [14.6, { x: -470, y: 20, z: 600 }], [22.6, { x: -460, y: 30, z: 560 }],
      [25, { x: 90, y: 0, z: 30 }], [30, { x: 250, y: 0, z: 220 }], [34.6, { x: 270, y: 0, z: 250 }],
      [37, { x: 120, y: -30, z: -190 }], [42.8, { x: 140, y: -30, z: -170 }],
      [44.2, { x: 120, y: -10, z: -190 }], [49.4, { x: 140, y: -10, z: -170 }], [51.5, { x: 0, y: 0, z: 0 }], [58.5, { x: 0, y: 0, z: 110 }],
    ],
    phone: { x: 640, y: -10, z: 420 }, pill: { x: 330, y: -450, z: 220 }, sparkAt: { x: 330, y: -450, z: 220 },
  } : {
    logoScale: 0.78, logoY: -120, tagY: 120,
    cam: [
      [0, { x: 0, y: 0, z: -120 }], [4.6, { x: 0, y: 0, z: 60 }], [6.6, { x: -480, y: 60, z: 760 }],
      [14.6, { x: -480, y: 60, z: 800 }], [22.6, { x: -480, y: 40, z: 780 }],
      [25, { x: 300, y: 30, z: 200 }], [30, { x: 300, y: 20, z: 240 }], [34.6, { x: 300, y: 20, z: 250 }],
      [37, { x: 300, y: 100, z: -60 }], [42.8, { x: 300, y: 100, z: -40 }],
      [44.2, { x: -460, y: 200, z: 700 }], [45.8, { x: -460, y: 200, z: 700 }], [46.8, { x: 300, y: 100, z: -60 }],
      [49.4, { x: 300, y: 100, z: -50 }], [51.5, { x: 0, y: 0, z: 0 }], [58.5, { x: 0, y: 0, z: 110 }],
    ],
    phone: { x: 380, y: 230, z: 560 }, pill: { x: 300, y: -580, z: 360 }, sparkAt: { x: 300, y: -580, z: 360 },
  };

  // Cursor path inside the window body (x, y), with clicks.
  const CUR = [
    [7.6, { x: 520, y: 470 }], [8.7, { x: 190, y: 708 }], [11.9, { x: 196, y: 712 }], [12.35, { x: 546, y: 748 }],
    [13.6, { x: 470, y: 560 }], [16.4, { x: 170, y: 284 }], [18.2, { x: 176, y: 288 }], [18.7, { x: 140, y: 414 }],
    [19.5, { x: 112, y: 544 }], [20.35, { x: 92, y: 615 }], [21.6, { x: 260, y: 640 }],
    [43.3, { x: 470, y: 520 }], [43.95, { x: 190, y: 708 }], [44.95, { x: 196, y: 712 }], [45.2, { x: 546, y: 748 }], [46.4, { x: 470, y: 600 }],
  ];
  const CLICKS = [8.8, 12.45, 16.5, 18.8, 19.6, 20.45, 44.0, 45.25];
  const CURSOR_ON = [[7.6, 21.8], [43.2, 46.4]];

  const CAPS = [
    [6.2, 14.6, "Describe the website you want", "r"],
    [15.2, 22.6, "It asks a few questions, then gets to work", "r"],
    [23.2, 34.6, "Your site takes shape, checked and reviewed"],
    [35.4, 42.8, LAYOUT === "tall" ? "Live at its own address, on any phone" : "Live at its own address, with a QR code"],
    [43.4, 49.4, "Ask for changes in the same chat"],
  ];

  function typed(t, a, text, cps) {
    return text.slice(0, Math.floor(clamp((t - a) * cps, 0, text.length)));
  }

  // ---------- seek ----------
  function seek(t) {
    // camera, with a slow handheld drift
    const c = kf(t, L.cam, E.inOut);
    const dr = { rx: Math.sin(t * 0.31 + 1) * 0.9, ry: Math.sin(t * 0.23) * 1.6 };
    world.style.transform = `translateZ(${c.z.toFixed(2)}px) rotateX(${dr.rx.toFixed(3)}deg) rotateY(${dr.ry.toFixed(3)}deg) translate3d(${(-c.x).toFixed(2)}px,${(-c.y).toFixed(2)}px,0)`;

    // background glows and parallax shapes
    els.g1.style.transform = `translate(${W * 0.15 + Math.sin(t * 0.2) * 120}px, ${H * 0.55 + Math.cos(t * 0.17) * 80}px)`;
    els.g2.style.transform = `translate(${W * 0.55 + Math.cos(t * 0.15) * 140}px, ${H * 0.62 + Math.sin(t * 0.21) * 70}px)`;
    els.g3.style.transform = `translate(${W * 0.3 + Math.sin(t * 0.12) * 100}px, ${-H * 0.05}px)`;
    put(els.floor, { y: 1100, z: -600, rx: 90, center: false, o: 0.7 });
    ORBS.forEach((o, i) => put(orbEls[i], { x: o.x + Math.sin(t * 0.25 + o.ph) * 60, y: o.y + Math.cos(t * 0.2 + o.ph) * 40, z: o.z, rz: o.tile ? 12 + Math.sin(t * 0.1 + o.ph) * 6 : 0, blur: o.tile ? 6 : 0 }));

    // ---- 1. logo build, and again at the close ----
    const ls = L.logoScale;
    const exit = prog(t, 4.5, 5.7, E.in);
    const back = prog(t, 50.0, 51.6, E.out);
    const inClose = t > 49;
    const logoY = inClose ? L.logoY - 40 : L.logoY;
    put(els.logo, {
      x: 0, y: logoY + (inClose ? 0 : -260 * exit), z: inClose ? -200 * (1 - back) : -700 * exit,
      s: ls * (inClose ? 0.82 : 1), o: inClose ? back : 1 - exit, blur: inClose ? 8 * (1 - back) : 10 * exit,
    });
    pieceEls.forEach((el, i) => {
      const start = inClose ? 50.0 + i * 0.08 : 0.25 + i * 0.14;
      const a = prog(t, start, start + 1.5, E.out5);
      const k = 1 - a, side = i % 2 ? 1 : -1;
      put(el, { center: false, y: side * 170 * k, z: 700 * k, ry: -70 * k, rx: side * 35 * k, rz: side * 8 * k, o: clamp(a * 2.5) });
    });
    letters.forEach((el, i) => {
      const start = (inClose ? 50.5 : 1.25) + i * 0.08;
      const a = prog(t, start, start + 0.9, E.out5);
      put(el, { center: false, y: 70 * (1 - a), z: -260 * (1 - a), rx: -85 * (1 - a), o: clamp(a * 1.6) });
    });
    const glowA = (inClose ? back : prog(t, 0.2, 2.2) * (1 - exit)) * (1 + 0.35 * window_(t, 55.3, 56.3, 0.4, E.sine)); // a soft pulse as the voice says the name
    put(els.logoglow, { y: logoY + 10, z: -120, s: (0.7 + 0.3 * glowA + Math.sin(t * 1.3) * 0.02) * ls, o: 0.75 * glowA });
    put(els.tagline, { y: L.tagY + 20 - 240 * exit, z: -500 * exit, o: 1 - exit, blur: 8 * exit });
    tagWords.forEach((el, i) => {
      const a = prog(t, 2.6 + i * 0.12, 3.5 + i * 0.12, E.out5);
      put(el, { center: false, y: 40 * (1 - a), o: a, blur: 10 * (1 - a) });
    });
    put(els.url, { y: L.tagY + 6, o: prog(t, 51.2, 52.0, E.out), blur: 6 * (1 - prog(t, 51.2, 52.0)) });
    put(els.closer, { y: L.tagY + 100, o: inClose ? 1 : 0 });
    closeWords.forEach((el, i) => {
      const a = prog(t, 51.7 + i * 0.35, 52.5 + i * 0.35, E.out5);
      put(el, { center: false, y: 50 * (1 - a), z: -150 * (1 - a), rx: -50 * (1 - a), o: a, blur: 8 * (1 - a) });
    });

    // ---- 2. the browser window ----
    const wIn = prog(t, 4.9, 7.6, E.out5);
    const wOut = prog(t, 49.2, 50.8, E.in);
    const tilt = kf(t, [[7.6, -7], [14, -4], [22.6, -3], [25, 0], [34.6, 0], [37, -3], [49, -2]], E.inOut);
    put(els.win, {
      x: 0, y: 1100 * (1 - wIn) * 0.3 - 0 + 300 * wOut, z: -1800 * (1 - wIn) - 1600 * wOut,
      rx: 18 * (1 - wIn) + 6 * wOut, ry: 38 * (1 - wIn) + tilt, rz: -6 * (1 - wIn),
      o: clamp(wIn * 1.5) * (1 - wOut), blur: 10 * (1 - wIn) + 12 * wOut,
    });
    // depth of field: soften whatever the camera is not looking at
    const prevBlur = 3.5 * (1 - prog(t, 22.4, 23.6)) * prog(t, 6, 7.5);
    const chatBlur = 2.6 * window_(t, 25.0, 34.4, 1.2);
    els.chat.style.filter = chatBlur > 0.05 ? `blur(${chatBlur.toFixed(2)}px)` : "none";
    els.prev.style.filter = prevBlur > 0.05 ? `blur(${prevBlur.toFixed(2)}px)` : "none";

    // chat scroll (items above the top fade away instead of clipping, so the cards stay 3D)
    const scroll = kf(t, [[43.0, 0], [44.0, 360]], E.inOut);
    const item = (el, y, o, extra = {}) => {
      const sy = y - scroll;
      const vis = clamp((sy + 30) / 60);
      put(el, Object.assign({ center: false, y: sy, o: o * vis }, extra));
    };

    // welcome, message, typing dots
    item(els.welcome, 150, 1 - prog(t, 12.5, 13.1), { s: 1 - 0.05 * prog(t, 12.5, 13.1) });
    const b1 = prog(t, 12.55, 13.2, E.out5);
    item(els.b1, 20 + 70 * (1 - b1), b1, { s: 0.9 + 0.1 * b1 });
    const thinking = window_(t, 13.2, 14.5, 0.25);
    item(els.think, 92, thinking);
    [...els.think.firstChild.children].forEach((d, i) => (d.style.transform = `translateY(${(-5 * Math.max(0, Math.sin(t * 9 - i * 0.9))).toFixed(2)}px)`));

    const cardsOut = prog(t, 20.9, 21.5, E.in);
    item(els.say1, 90, prog(t, 14.6, 15.0) * (1 - cardsOut));
    [["q1", 130, 15.1], ["q2", 260, 15.45], ["q3", 390, 15.8]].forEach(([id, y, s], i) => {
      const a = prog(t, s, s + 0.9, E.back);
      const ai = prog(t, s, s + 0.9, E.out5);
      item(els[id], y, clamp(ai * 1.6) * (1 - cardsOut), {
        z: 520 * (1 - ai) - 260 * cardsOut, rx: -38 * (1 - ai), ry: (i - 1) * 16 * (1 - ai), x: (i - 1) * 60 * (1 - ai), s: 0.94 + 0.06 * a,
      });
    });
    const contA = prog(t, 16.3, 16.8, E.out);
    item(els.cont, 522, contA * (1 - cardsOut), { z: -200 * cardsOut });
    els.contbtn.style.transform = `scale(${1 - 0.06 * window_(t, 20.4, 20.5, 0.06)})`;

    // name field typing, chips picked
    const name = typed(t, 16.75, "Golden Crust Bakery", 13.5);
    els.nametext.textContent = name;
    els.nameph.style.display = name ? "none" : "inline";
    const fieldFocus = t > 16.5 && t < 18.7;
    els.namecaret.style.opacity = fieldFocus && Math.floor(t * 2.2) % 2 === 0 ? 1 : 0;
    els.namefield.style.borderColor = fieldFocus ? "#1fa2a6" : "";
    els.namefield.style.boxShadow = fieldFocus ? "0 0 0 3px rgba(31,162,166,0.18)" : "none";
    [["c2", 18.8], ["c3", 19.6]].forEach(([id, at]) => {
      const a = prog(t, at, at + 0.35, E.out);
      const el = els[id];
      el.style.borderColor = a > 0 ? `rgba(27,47,78,${0.3 + 0.7 * a})` : "";
      el.style.background = a > 0 ? `rgba(223,244,244,${a})` : "#fff";
      el.style.fontWeight = a > 0.5 ? "600" : "500";
      el.firstChild.style.width = (16 * a).toFixed(2) + "px";
      el.style.transform = `scale(${1 + 0.06 * window_(t, at - 0.02, at + 0.1, 0.12)})`;
    });

    const b2 = prog(t, 21.35, 21.95, E.out5);
    item(els.b2, 92 + 50 * (1 - b2), b2);

    // progress lines
    const P = [[22.0, 23.0, 150], [23.1, 31.2, 192], [31.3, 32.4, 234], [32.5, 33.6, 276], [33.7, 33.7, 318], [45.6, 47.3, 664]];
    P.forEach(([a, d, y], i) => {
      const inA = prog(t, a, a + 0.45, E.out5);
      item(progs[i], y + 16 * (1 - inA), inA, { x: -20 * (1 - inA) });
      const done = t >= d;
      const sp = progs[i].querySelector(".sp"), ok = progs[i].querySelector(".ok");
      sp.style.display = done ? "none" : "block";
      sp.firstChild.style.transform = `rotate(${(t * 400) % 360}deg)`;
      const pop = prog(t, d, d + 0.35, E.back);
      ok.style.display = done ? "block" : "none";
      ok.firstChild.style.transform = `scale(${pop.toFixed(3)})`;
      progs[i].classList.toggle("done", done && i !== 4 && i !== 5);
    });

    // live card and the QR popping out
    const lc = prog(t, 35.1, 35.9, E.back);
    const lci = prog(t, 35.1, 35.9, E.out5);
    item(els.livecard, 372 + 40 * (1 - lci), lci, { z: 200 * (1 - lci), rx: -20 * (1 - lc), s: 0.9 + 0.1 * lc });
    const qOut = prog(t, 36.0, 36.9, E.back) * (1 - prog(t, 39.6, 40.5, E.inOut));
    const qrBase = { x: 42 + 18 + 75, y: 70 + 372 + 18 + 75 - scroll };
    const qShow = t > 36.0 && t < 40.5;
    els.qrbox.style.visibility = qShow ? "hidden" : "visible";
    put(els.qrpop, {
      x: qrBase.x + 160 * qOut, y: qrBase.y - 150 * qOut, z: 330 * qOut, ry: -18 * qOut + Math.sin(t * 2) * 4 * qOut, rx: 8 * qOut,
      s: 1 + 0.55 * qOut, o: qShow ? 1 : 0,
    });

    // "Make it blue"
    const b3 = prog(t, 45.35, 45.95, E.out5);
    item(els.b3, 600 + 60 * (1 - b3), b3);
    const s2 = prog(t, 47.9, 48.4, E.out5);
    item(els.say2, 712 + 16 * (1 - s2), s2);

    // composer: focus, typing, send
    const t1 = typed(t, 9.2, "A website for my bakery", 9.5);
    const t2 = typed(t, 44.15, "Make it blue", 14);
    let text = "", focus = false;
    if (t >= 8.8 && t < 12.5) { text = t1; focus = true; }
    if (t >= 44.0 && t < 45.3) { text = t2; focus = true; }
    els.typed.textContent = text;
    els.ph.style.display = text ? "none" : "inline";
    els.caret.style.opacity = focus && Math.floor(t * 2.2) % 2 === 0 ? 1 : 0;
    els.ring.style.opacity = focus ? 1 : 0;
    els.sendbtn.style.transform = `scale(${1 - 0.12 * (window_(t, 12.42, 12.52, 0.08) + window_(t, 45.22, 45.32, 0.08))})`;

    // cursor
    const on = CURSOR_ON.reduce((m, [a, b]) => Math.max(m, window_(t, a, b, 0.3)), 0);
    const cp = kf(t, CUR, E.inOut);
    const press = CLICKS.reduce((m, c) => Math.max(m, window_(t, c - 0.06, c + 0.04, 0.06)), 0);
    put(els.cursor, { center: false, x: cp.x - 6, y: cp.y - 3, z: 40, s: 1 - 0.14 * press, o: on });
    const rip = CLICKS.reduce((m, c) => (t >= c && t < c + 0.5 ? (t - c) / 0.5 : m), -1);
    els.ripple.style.opacity = rip >= 0 ? (1 - rip).toFixed(3) : 0;
    els.ripple.style.transform = `translate(6px,3px) scale(${rip >= 0 ? 0.3 + 1.2 * E.out(rip) : 0})`;

    // ---- preview: address bar ----
    const live = t >= 35.0;
    els.a0.style.opacity = t < 23.2 ? 1 : 0;
    els.a1.style.opacity = t >= 23.2 && !live ? 1 : 0;
    const la = prog(t, 35.0, 35.5, E.out);
    els.a2.style.opacity = la;
    els.a2.style.transform = `translateY(${(10 * (1 - la)).toFixed(2)}px)`;
    els.opensite.style.opacity = la;
    const flip = prog(t, 47.6, 48.2, E.back);
    els.v1.style.transform = `rotateX(${(180 * flip).toFixed(2)}deg)`;
    els.v2.style.transform = `rotateX(${(180 * flip - 180).toFixed(2)}deg)`;

    // ---- 4. the site, block by block ----
    els.fnote.style.opacity = (1 - prog(t, 23.0, 23.5)).toFixed(3);
    skelEls.forEach((s, i) => (s.style.opacity = (prog(t, 23.2 + i * 0.08, 23.6 + i * 0.08) * (1 - prog(t, 31, 31.6))).toFixed(3)));
    const DROP = { bg: 23.9, nav: 24.3, art: 25.0, htext: 25.5, mh: 26.8, card0: 27.3, card1: 27.65, card2: 28.0, card3: 28.35, hours: 29.3, visit: 29.7, foot: 30.4 };
    for (const k in DROP) {
      const el = blocks[k];
      if (!el) continue;
      const a = prog(t, DROP[k], DROP[k] + 1.0, E.out5);
      const bk = prog(t, DROP[k], DROP[k] + 1.0, E.back);
      if (k === "bg") { el.style.opacity = a.toFixed(3); continue; }
      const card = k.startsWith("card");
      put(el, {
        center: false, y: -90 * (1 - bk), z: 620 * (1 - a), rx: (card ? -35 : -22) * (1 - a), rz: card ? (Number(k[4]) - 1.5) * 6 * (1 - a) : 0,
        o: clamp(a * 2),
      });
      if (k === "art") el.style.transformOrigin = "50% 100%";
    }
    els.siteW.style.opacity = t > 23 ? 1 : 0;
    // sheen when it goes live, and the blue sweep
    const sh = prog(t, 34.9, 35.9, E.inOut);
    els.sheen.firstChild.style.left = (-250 + 1400 * sh).toFixed(1) + "px";
    els.sheen.style.opacity = sh > 0 && sh < 1 ? 1 : 0;
    const sw = prog(t, 46.2, 47.6, E.inOut);
    const sweep = (el, edge, w) => {
      const e = sw * (w + 160) - 80;
      el.style.clipPath = `polygon(0 0, ${e + 40}px 0, ${e - 40}px 100%, 0 100%)`;
      el.style.visibility = sw > 0 ? "visible" : "hidden";
      edge.style.left = e + "px";
      edge.style.opacity = sw > 0 && sw < 1 ? 1 : 0;
    };
    sweep(els.siteB, els.edge1, 920);
    sweep(els.phB, els.edge2, 356);

    // ---- 5. live: pill, sparks, phone ----
    const pa = prog(t, 35.4, 36.3, E.back);
    const pai = prog(t, 35.4, 36.3, E.out5);
    const pOut = prog(t, 42.6, 43.3, E.in);
    put(els.livepill, {
      x: L.pill.x, y: L.pill.y + 60 * (1 - pai) - 80 * pOut, z: L.pill.z - 300 * (1 - pai) + 100 * pOut,
      rx: 30 * (1 - pa), s: 0.8 + 0.2 * pa, o: pai * (1 - pOut), blur: 6 * pOut,
    });
    els.livepill.querySelector(".live i").style.boxShadow = `0 0 0 ${(4 + 4 * Math.sin(t * 5)).toFixed(2)}px rgba(31,191,114,0.25)`;
    const st = t - 35.5;
    put(els.sparks, { center: false, x: L.sparkAt.x, y: L.sparkAt.y, z: L.sparkAt.z, o: st > 0 && st < 2.4 ? 1 : 0 });
    SPARKS.forEach((s, i) => {
      const u = Math.max(0, st - s.d);
      const fade = 1 - clamp(u / 2.0);
      put(sparkEls[i], { center: false, x: s.vx * u * (1 - u * 0.18), y: s.vy * u + 420 * u * u, z: s.vz * u, rz: s.spin * u, rx: s.spin * u * 0.5, o: u > 0 ? fade : 0 });
    });
    const phi = prog(t, 36.8, 38.6, E.out5);
    const pho = prog(t, 49.0, 50.4, E.in);
    put(els.phone, {
      x: L.phone.x + 700 * (1 - phi) + 400 * pho, y: L.phone.y + 200 * (1 - phi) + Math.sin(t * 0.9) * 10, z: L.phone.z - 200 * pho,
      ry: -55 * (1 - phi) - 14 + Math.sin(t * 0.6) * 3, rx: 6 * (1 - phi) + 3, rz: 8 * (1 - phi) + 2,
      o: clamp(phi * 1.5) * (1 - pho), blur: 6 * (1 - phi) + 10 * pho,
    });

    // ---- captions ----
    let cap = null;
    CAPS.forEach((cpn, i) => { if (t >= cpn[0] - 0.1 && t <= cpn[1] + 0.6) cap = [i, ...cpn]; });
    if (cap) {
      const [i, a, b, s, side] = cap;
      els.caption.classList.toggle("right", side === "r");
      const ca = prog(t, a, a + 0.6, E.out5) * (1 - prog(t, b, b + 0.5, E.in));
      els.capnum.textContent = String(i + 1);
      els.captext.textContent = s;
      els.caption.style.opacity = ca.toFixed(3);
      els.caption.style.transform = `translateY(${(24 * (1 - ca)).toFixed(2)}px)`;
      els.caption.style.filter = ca < 0.98 ? `blur(${(6 * (1 - ca)).toFixed(2)}px)` : "none";
    } else {
      els.caption.style.opacity = 0;
    }
    els.fade.style.opacity = (1 - prog(t, 0, 0.7, E.out)).toFixed(3);
  }

  window.DURATION = DURATION;
  window.FPS = FPS;
  window.STAGE = { width: W, height: H };
  window.seek = seek;
  window.sceneReady = Promise.all([
    document.fonts ? document.fonts.ready : null,
    ...[...document.images].map((img) => img.decode().catch(() => { throw new Error("image failed: " + img.src); })),
  ]).then(() => true);

  // ---------- preview player ----------
  const scrub = document.getElementById("scrub");
  const label = document.getElementById("time");
  const swap = document.getElementById("swap");
  swap.href = LAYOUT === "tall" ? "?layout=wide" : "?layout=tall";
  swap.textContent = LAYOUT === "tall" ? "Horizontal" : "Vertical";
  let playing = false, t0 = 0, start = 0;
  const startT = parseFloat(params.get("t") || "0");
  function show(t) { seek(t); scrub.value = t; label.textContent = t.toFixed(2) + " s"; }
  function fit() {
    if (RENDER) return;
    const s = Math.min(innerWidth / W, (innerHeight - 52) / H);
    stage.style.transform = `scale(${s})`;
    document.body.style.height = "100vh";
  }
  addEventListener("resize", fit);
  fit();
  show(startT);
  scrub.addEventListener("input", () => { playing = false; document.getElementById("play").textContent = "Play"; show(parseFloat(scrub.value)); });
  document.getElementById("play").addEventListener("click", (e) => {
    playing = !playing;
    e.target.textContent = playing ? "Pause" : "Play";
    if (playing) { t0 = parseFloat(scrub.value) >= DURATION - 0.05 ? 0 : parseFloat(scrub.value); start = performance.now(); requestAnimationFrame(tick); }
  });
  function tick(now) {
    if (!playing) return;
    const t = t0 + (now - start) / 1000;
    if (t >= DURATION) { show(DURATION); playing = false; document.getElementById("play").textContent = "Play"; return; }
    show(t);
    requestAnimationFrame(tick);
  }
})();

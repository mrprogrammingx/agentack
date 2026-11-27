// Google Analytics 4 and Microsoft Clarity for the two home pages and /dashboard.
// Never served on users' sites (/s/...). The ids come from data attributes on this
// script's own tag (data-ga-id, data-clarity-id), set from AGENTPAGES_GA_ID and
// AGENTPAGES_CLARITY_ID; there is no id in this file. Nothing loads on local hosts.
// <body data-analytics="ga-only"> (the dashboard) gets GA4 page views and no Clarity.
(function () {
  var tag = document.currentScript;
  var GA_ID = (tag && tag.getAttribute("data-ga-id")) || "";
  var CLARITY_ID = (tag && tag.getAttribute("data-clarity-id")) || "";
  if (!/^G-[A-Z0-9]{4,20}$/.test(GA_ID)) return;
  if (/^(localhost|127\.0\.0\.1|\[::1\]|testserver)$/.test(location.hostname) || location.protocol === "file:") return;
  var s = document.createElement("script");
  s.async = true;
  // Our own data layer name (gtag's l= parameter), so it can't collide with anything else.
  s.src = "https://www.googletagmanager.com/gtag/js?id=" + GA_ID + "&l=apLayer";
  document.head.appendChild(s);
  window.apLayer = window.apLayer || [];
  window.gtag = function () { window.apLayer.push(arguments); };
  window.gtag("js", new Date());
  window.gtag("config", GA_ID);
  if (document.body && document.body.dataset.analytics === "ga-only") return;
  if (!/^[a-z0-9]{4,20}$/.test(CLARITY_ID)) return;
  (function (c, l, a, r, i, tg, y) {
    c[a] = c[a] || function () { (c[a].q = c[a].q || []).push(arguments); };
    tg = l.createElement(r); tg.async = 1; tg.src = "https://www.clarity.ms/tag/" + i;
    y = l.getElementsByTagName(r)[0]; y.parentNode.insertBefore(tg, y);
  })(window, document, "clarity", "script", CLARITY_ID);
})();

// Event helper: fire-and-forget. Never awaited, never throws, never blocks a click or form.
// Callers pass only fixed event names and fixed enum strings; never keys, emails or URLs.
window.apTrack = function (name, params) {
  try {
    params = params || {};
    if (typeof window.gtag === "function") window.gtag("event", name, params);
    if (typeof window.clarity === "function") {
      window.clarity("event", name);
      var vals = Object.keys(params).map(function (k) { return String(params[k]); });
      if (vals.length) window.clarity("set", name, vals);
    }
  } catch (e) {}
};

// Links marked data-track="<event>" report a click. The click itself is left alone: the
// link navigates as usual, with or without analytics.
(function () {
  var LINK_EVENTS = { read_api_click: 1, open_dashboard_click: 1 };
  document.addEventListener("click", function (event) {
    try {
      var link = event.target && event.target.closest ? event.target.closest("a[data-track]") : null;
      var name = link && link.getAttribute("data-track");
      if (name && LINK_EVENTS[name] === 1) window.apTrack(name);
    } catch (e) {}
  }, true);
})();

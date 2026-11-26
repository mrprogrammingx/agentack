"""The "Demo site" banner and noindex for trial sites. Stdlib only; no DB.

The banner is a fixed bar inside a Declarative Shadow DOM (<template shadowrootmode>), so
the HTML parser builds it with no script: a CSP that blocks inline script, or a JS error,
can't make it disappear, and the site's CSS can't reach inside it. The host element's
own inline styles are all !important, which beat any !important rule in the site's
stylesheets. A tiny inline script turns "expires at 14:05 UTC" into a live "expires in
47 min" and puts the bar back if the site's own script removes or restyles it; without
it the static text and the bar stay. A determined site script can still fight it (for
example by hiding <html>): the banner is hard to hide, not impossible.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html import escape

ROBOTS = "noindex, nofollow"
BANNER_HEIGHT_PX = 36
_BODY_OPEN = re.compile(rb"<body\b[^>]*>", re.I)
_HEAD_OPEN = re.compile(rb"<head\b[^>]*>", re.I)
_META_ROBOTS = f'<meta name="robots" content="{ROBOTS}">'.encode()

# Every property that could hide or move the host, pinned with !important.
_HOST_STYLE = (
    "all:initial!important;display:block!important;position:fixed!important;top:0!important;"
    "left:0!important;right:0!important;width:100%!important;height:{h}px!important;"
    "z-index:2147483647!important;visibility:visible!important;opacity:1!important;"
    "transform:none!important;clip-path:none!important;filter:none!important;"
    "margin:0!important;padding:0!important;pointer-events:auto!important;"
    "contain:layout paint!important"
).format(h=BANNER_HEIGHT_PX)
_SPACER_STYLE = (
    "all:initial!important;display:block!important;height:{h}px!important;"
    "margin:0!important;padding:0!important"
).format(h=BANNER_HEIGHT_PX)
# Inside the shadow root the site's CSS doesn't apply; a fixed dark bar reads on any page.
_SHADOW_CSS = (
    ":host{all:initial}"
    ".bar{box-sizing:border-box;height:%dpx;display:flex;align-items:center;justify-content:center;"
    "gap:.75em;padding:0 12px;background:#1d1930;color:#fbf6ec;border-bottom:2px solid #c2410c;"
    "font:500 13px/1.2 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;white-space:nowrap;overflow:hidden}"
    ".msg{overflow:hidden;text-overflow:ellipsis}"
    "a{color:#fdba74;font-weight:700;text-decoration:none;flex:none}"
    "a:hover,a:focus-visible{text-decoration:underline}"
    "a:focus-visible{outline:2px solid #fdba74;outline-offset:2px}"
    "@media (max-width:480px){.long{display:none}}"
) % BANNER_HEIGHT_PX
# Counts down from data-expires, and puts the bar (and its spacer) back if the site's own
# script removes it, hides it with the hidden attribute or rewrites its inline style. On
# any error the static text and the parser-built bar stay as they are.
_SCRIPT = (
    "(function(){try{var h=document.getElementById('agentpages-demo');if(!h)return;"
    "var s=h.nextElementSibling,hs=h.getAttribute('style'),ss=s&&s.getAttribute('style');"
    "var e=Date.parse(h.getAttribute('data-expires'));"
    "function u(){try{var t=h.shadowRoot&&h.shadowRoot.getElementById('t');if(!t)return;"
    "var m=Math.ceil((e-Date.now())/60000);"
    "t.textContent=m>1?'expires in '+m+' min':m===1?'expires in 1 min':'expired';}catch(x){}}"
    "function k(){var p=document.body||document.documentElement;"
    "if(!h.isConnected)p.insertBefore(h,p.firstChild);"
    "if(s&&!s.isConnected)h.after(s);"
    "if(h.getAttribute('style')!==hs)h.setAttribute('style',hs);"
    "if(s&&s.getAttribute('style')!==ss)s.setAttribute('style',ss);"
    "if(h.hidden)h.hidden=false;}"
    "new MutationObserver(k).observe(document.documentElement,{childList:true,subtree:true,"
    "attributes:true,attributeFilter:['style','hidden']});"
    "u();setInterval(u,30000);}catch(x){}})();"
)


def static_expiry(expires_at: str) -> str:
    moment = datetime.strptime(expires_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return f"expires at {moment:%H:%M} UTC"


def banner_html(expires_at: str, home_href: str = "/#try") -> bytes:
    return (
        f'<agentpages-demo id="agentpages-demo" data-expires="{escape(expires_at)}" style="{_HOST_STYLE}">'
        '<template shadowrootmode="open">'
        f"<style>{_SHADOW_CSS}</style>"
        '<div class="bar" role="note" aria-label="Demo site notice">'
        '<span class="msg">Demo site<span class="long"> · made with AgentPages</span> · '
        f'<span id="t">{escape(static_expiry(expires_at))}</span></span>'
        f'<a href="{escape(home_href)}" target="_top">Make your own →</a>'
        "</div></template></agentpages-demo>"
        f'<div aria-hidden="true" style="{_SPACER_STYLE}"></div>'
        f"<script>{_SCRIPT}</script>"
    ).encode("utf-8")


def inject(page: bytes, expires_at: str) -> bytes:
    """The page with meta robots in <head> and the banner right after <body>. Without a
    <body> tag the banner goes first; without a <head> tag the meta goes before it."""
    banner = banner_html(expires_at)
    body = _BODY_OPEN.search(page)
    head = _HEAD_OPEN.search(page)
    if head is not None and (body is None or head.end() <= body.start()):
        page = page[: head.end()] + _META_ROBOTS + page[head.end() :]
        body = _BODY_OPEN.search(page)
        meta = b""
    else:
        meta = _META_ROBOTS
    if body is not None:
        return page[: body.end()] + meta + banner + page[body.end() :]
    return meta + banner + page

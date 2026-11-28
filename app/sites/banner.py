"""The "Demo site" banner, noindex and the locked-down CSP for trial sites. Stdlib only.

The banner is a fixed bar inside a Declarative Shadow DOM (<template shadowrootmode>), so
the HTML parser builds it with no script, and the site's CSS can't reach inside it; the
host's inline styles are all !important. Its place in the page comes from a real HTML
tokenizer (app.storage.htmlscan), not a regex, so "<body>" inside a script string, a
comment or a template can't move it.

The real protection is the CSP header on every trial-site response (trial_csp): no
script runs except the banner's own inline script, allowed by its SHA-256 hash, so page
scripts can't replace MutationObserver, empty the shadow root or remove the bar; and no
form can submit, nothing can be fetched or framed. Pure CSS can still cover the bar (a
later fixed element with the same z-index); the bar is a visible warning, the CSP and
the upload rules are the protection.
"""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime
from html import escape
from urllib.parse import quote

from app.storage import htmlscan

ROBOTS = "noindex, nofollow"
BANNER_HEIGHT_PX = 36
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
    "a.report{color:#cbc3d9;font-weight:500}"
    "@media (max-width:480px){.long,.make{display:none}}"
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
# Computed from the script itself, so editing the script can never silently break the CSP.
SCRIPT_HASH = "sha256-" + base64.b64encode(hashlib.sha256(_SCRIPT.encode("utf-8")).digest()).decode()


def trial_csp() -> str:
    """The sandbox every site gets (minus forms), plus: only the banner's script, no
    forms, fetches, frames, workers or plugins, and no embedding. Static content (images,
    CSS including inline styles, fonts, media) may come from the site or any https URL."""
    return (
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox; "
        "default-src 'none'; "
        f"script-src '{SCRIPT_HASH}'; "
        "style-src 'self' 'unsafe-inline' https:; "
        "img-src 'self' data: https:; "
        "font-src 'self' data: https:; "
        "media-src 'self' https:; "
        "form-action 'none'; connect-src 'none'; object-src 'none'; base-uri 'none'; "
        "frame-src 'none'; child-src 'none'; worker-src 'none'; manifest-src 'none'; "
        "frame-ancestors 'none'"
    )


def static_expiry(expires_at: str) -> str:
    moment = datetime.strptime(expires_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return f"expires at {moment:%H:%M} UTC"


def report_href(abuse_email: str, site_url: str) -> str:
    subject = quote(f"Abuse report: {site_url}")
    body = quote(f"Site: {site_url}\n\nWhat is wrong with it:\n")
    return f"mailto:{abuse_email}?subject={subject}&body={body}"


def banner_html(expires_at: str, home_href: str = "/#try", report: str | None = None, keep: bool = True) -> bytes:
    report_link = (
        f'<a class="report" href="{escape(report)}" target="_top">Report abuse</a>' if report else ""
    )
    return (
        f'<agentpages-demo id="agentpages-demo" data-expires="{escape(expires_at)}" style="{_HOST_STYLE}">'
        '<template shadowrootmode="open">'
        f"<style>{_SHADOW_CSS}</style>"
        '<div class="bar" role="note" aria-label="Demo site notice">'
        '<span class="msg">Demo site<span class="long"> · made with AgentPages</span> · '
        f'<span id="t">{escape(static_expiry(expires_at))}</span></span>'
        + ('<a class="keep" href="/#keep" target="_top">Keep this site →</a>' if keep else "")
        + f'<a class="make" href="{escape(home_href)}" target="_top">Make your own →</a>'
        f"{report_link}"
        "</div></template></agentpages-demo>"
        f'<div aria-hidden="true" style="{_SPACER_STYLE}"></div>'
        f"<script>{_SCRIPT}</script>"
    ).encode("utf-8")


def inject(page: bytes, expires_at: str, report: str | None = None, keep: bool = True) -> bytes:
    """The page with meta robots and the banner, placed by the HTML tokenizer:
    - the banner right after the real <body> start tag, so it is body's first element;
    - without one, right after </head>, else right after the doctype, else first; never
      before <!DOCTYPE>, which would put the page in quirks mode;
    - meta robots right after <head>, or just before the banner when there is no <head>."""
    found = htmlscan.scan(page)
    banner = banner_html(expires_at, report=report, keep=keep)
    meta = _META_ROBOTS
    if found.body_start_end is not None:
        at = found.body_start_end
    elif found.head_end_end is not None:
        at = found.head_end_end
    else:
        at = found.doctype_end
    if found.head_start_end is not None and found.head_start_end <= at:
        head = found.head_start_end
        return page[:head] + meta + page[head:at] + banner + page[at:]
    return page[:at] + meta + banner + page[at:]

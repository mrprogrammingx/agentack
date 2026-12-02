"""Where users' sites live: the one place a site's address is built, and the sites
server's reading of the Host header. Stdlib only: the sites server imports it.

Two modes, chosen by AGENTACK_SITES_DOMAIN (README "Site addresses"):

- Subdomains (the domain set, e.g. "example.com", or "localhost:8001" locally): a site
  lives at <scheme>://<slug>.<domain>/, the scheme taken from AGENTACK_SITES_BASE_URL.
  Each site is its own origin, so root-absolute links (href="/style.css") work.
- Paths (the domain empty, the default): a site lives at <AGENTACK_SITES_BASE_URL>/s/<slug>/.

AGENTACK_SITES_BASE_URL stays the sites host in both modes: its home page, /guest and
static files, and in subdomain mode the 301 from every old /s/<slug>/ link.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from app.names import is_site_label

# Shown wherever the pages describe a site's address ("https://<slug>.example.com/").
SLUG_PLACEHOLDER = "<slug>"


def site_url(slug: str, sites_base_url: str, sites_domain: str = "") -> str:
    """A site's public address, ending in "/". The only function that builds one.

    slug is a slug the server made (or SLUG_PLACEHOLDER for the pages' examples); nothing
    here comes from a request."""
    base = sites_base_url.rstrip("/")
    if not sites_domain:
        return f"{base}/s/{slug}/"
    scheme = urlsplit(base).scheme or "https"
    return f"{scheme}://{slug}.{sites_domain}/"


def host_name(host: str) -> str:
    """A Host header (or a configured host) in lowercase, without its port: "Example.com:8001"
    → "example.com", "[::1]:8001" → "[::1]". The same function reads both sides of every
    comparison, so a port can never make two equal names differ."""
    host = host.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    name, colon, port = host.rpartition(":")
    return name if colon and port.isdigit() else host


def sites_apex_url(sites_base_url: str, api_base_url: str, sites_domain: str) -> str:
    """https://<sites domain> (no trailing slash) when the sites server serves its own pages
    for people there: sites on their own subdomains, and the bare domain neither the sites
    host (AGENTACK_SITES_BASE_URL) nor the product (AGENTACK_API_BASE_URL). Else ""."""
    if not sites_domain:
        return ""
    apex = host_name(sites_domain)
    taken = {host_name(urlsplit(url).netloc) for url in (sites_base_url, api_base_url) if url}
    if apex in taken:
        return ""
    scheme = urlsplit(sites_base_url).scheme or "https"
    return f"{scheme}://{sites_domain.strip().lower()}"


def slug_for_host(host: str, sites_domain: str) -> str | None:
    """The site name a request's Host names, or None: exactly one label that is a valid site
    name (an old slug or a chosen name), directly under the sites domain ("<name>.example.com").
    Two labels ("a.b.example.com"), a reserved name, any other label and every other host are
    None."""
    if not sites_domain:
        return None
    name, suffix = host_name(host), "." + host_name(sites_domain)
    if not name.endswith(suffix):
        return None
    label = name[: -len(suffix)]
    if not is_site_label(label):
        return None
    return label


def sites_frame_source(sites_base_url: str, sites_domain: str = "") -> str:
    """The CSP source that matches every site's address, for /build's frame-src: with
    subdomains "<scheme>://*.<domain>" (the port kept), else the sites host's origin, since
    every site lives under it at /s/<slug>/. Built from settings only, like site_url()."""
    base = urlsplit(sites_base_url.rstrip("/"))
    scheme = base.scheme or "https"
    if sites_domain:
        return f"{scheme}://*.{sites_domain.strip().lower()}"
    return f"{scheme}://{base.netloc.lower()}"

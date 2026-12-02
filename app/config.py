"""Settings read from the environment: the AGENTACK_* variables, plus the trial-key
variables (TURNSTILE_*, TRIAL_*, IP_HASH_SALT).

Defaults match .env.example. Each process loads its settings once, and the data dir
is resolved at that moment, so later symlink tricks can't move it.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import UTC, tzinfo
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app import founder


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    api_host: str
    api_port: int
    sites_host: str
    sites_port: int
    api_base_url: str
    sites_base_url: str
    # Where users' sites live (README "Site addresses"): "example.com" puts each site at
    # <scheme>://<slug>.example.com/ (scheme from sites_base_url); "localhost:8001" does the
    # same locally. Empty (default): the old path mode, <sites_base_url>/s/<slug>/.
    sites_domain: str = ""
    # Free trial keys ("Try it free" on the sites home page). The API issues them only
    # when TURNSTILE_SECRET_KEY is set (and then IP_HASH_SALT is required); the sites page
    # shows the button only when TURNSTILE_SITE_KEY is set. The secret and the salt are
    # given only to the API; the sites server gets the public site key and the TTL.
    turnstile_site_key: str = ""
    turnstile_secret_key: str = ""
    trial_key_ttl_minutes: int = 60
    trial_keys_per_ip_per_day: int = 3
    ip_hash_salt: str = ""
    # The request header that carries the visitor's IP, set by the proxy in front of the
    # API (CF-Connecting-IP behind Cloudflare). Empty: the TCP peer address is used.
    client_ip_header: str = ""
    # Shown as "Report abuse" (a mailto link) in the trial-site banner; empty: no link.
    abuse_email: str = ""
    # Upload rules for trial keys only (standard keys never get them).
    trial_max_sites: int = 3
    trial_max_files: int = 20
    trial_max_site_bytes: int = 2 * 1024 * 1024
    trial_max_file_bytes: int = 512 * 1024
    trial_max_updates: int = 10
    # "Keep it": a trial key becomes a kept key (still restricted) for an email address.
    # Off: no "Keep your site" card or banner link, the keep endpoint answers 503, and the
    # pages say "(coming soon)".
    keep_enabled: bool = True
    # "Need JavaScript or forms? Ask for a full key." links here (else the abuse address).
    contact_email: str = ""
    # How often the purger service deletes expired trial sites (agentack purge-expired --loop).
    purge_interval_seconds: int = 300
    # The /admin operator pages and actions. Empty: /admin doesn't exist (404). Must be at least
    # ADMIN_PASSWORD_MIN_LENGTH characters (try: openssl rand -base64 24).
    admin_password: str = ""
    # AGENTACK_ADMIN_TIMEZONE: an IANA zone (e.g. Europe/Berlin) the /admin pages show times
    # in, with UTC in brackets. Display only: everything is stored and compared in UTC.
    # Empty (default): UTC. An unknown name stops the API at startup.
    admin_timezone: str = ""
    # Analytics on the two home pages (GA4 + Clarity) and /dashboard (GA4 only). Empty
    # GA id: no analytics anywhere. Empty Clarity id: GA4 only. Users' sites never get it.
    ga_id: str = ""
    clarity_id: str = ""
    # The footer's "Privacy" link. Empty (default): AgenTack's own /privacy page. Set it
    # only to point at a policy hosted elsewhere.
    privacy_url: str = ""
    # Let search engines index sites published with standard (full) keys. Off (default):
    # every user site is sent with X-Robots-Tag: noindex, so people's sites never rank
    # under the AgenTack name. Trial and kept sites are always noindex, nofollow.
    index_user_sites: bool = False
    # The hosted agentack-mcp endpoint (Streamable HTTP), e.g. https://mcp.example.com/mcp.
    # Shown on the home page, /docs and llms.txt. Empty (default): those pages don't mention it.
    mcp_url: str = ""
    # The project's source repository, linked as "GitHub" in the API home page header.
    # Empty (default): the link is left out.
    github_url: str = ""
    # The AI site builder (README "Build with AI"): the separate build service's address,
    # e.g. https://build.example.com. Set: the /build page exists, the dashboard and the home
    # page link to it, its CSP may connect there, and the Privacy page describes it. Empty
    # (default): none of that.
    build_url: str = ""
    # Who the build service sends people's requests to, named on the Privacy page, e.g.
    # "Google (Gemini) and OpenRouter". Plain text. Read only while build_url is set.
    build_providers: str = ""
    # The internal key endpoint for agentack-mcp (POST /internal/v1/accounts/key), served by
    # a separate app on its own port, reachable only on the Docker network. Empty secret: that
    # app does not start. A secret: only in .env, only the API (try: openssl rand -hex 32).
    internal_secret: str = ""
    internal_port: int = 8002
    # Email sign-in for people (/login): the magic link goes out through Resend. Both empty:
    # email sign-in is off ("Continue with email" shows as coming soon), except on a
    # localhost API URL, where the link is printed to the log for local testing. It also
    # needs IP_HASH_SALT (the hourly limits count salted IP hashes). The key is a secret:
    # only in .env, only the API.
    resend_api_key: str = ""
    mail_from: str = ""
    # Who runs AgenTack, named on /about, /privacy, /terms and in the footer. All optional:
    # an empty value leaves its line out. The country is also the Terms' governing law.
    operator_name: str = ""
    operator_country: str = ""
    operator_address: str = ""
    # "Meet the founder" on /about and a Person in the Organization JSON-LD (README "About,
    # Privacy and Terms"). No name: no section, no Person. The bio is plain text (paragraphs
    # split on blank lines or a literal "\n\n"), escaped when shown. Links: https only. The
    # photo is a file path (JPEG, PNG or WebP, at most 500 KB) read once at startup.
    founder_name: str = ""
    founder_role: str = ""
    founder_bio: tuple[str, ...] = ()
    founder_links: tuple[str, ...] = ()
    founder_photo: str = ""


def _env(name: str, default: str) -> str:
    value = os.environ.get(name, "")
    return value if value else default


def _env_int(name: str, default: int) -> int:
    raw = _env(name, str(default))
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _env_positive_int(name: str, default: int) -> int:
    value = _env_int(name, default)
    if value < 1:
        raise ValueError(f"{name} must be at least 1, got {value}")
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name, "1" if default else "0").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


_GA_ID_RE = re.compile(r"G-[A-Z0-9]{4,20}")
_CLARITY_ID_RE = re.compile(r"[a-z0-9]{4,20}")


def _env_match(name: str, pattern: re.Pattern[str], what: str) -> str:
    value = _env(name, "").strip()
    if value and not pattern.fullmatch(value):
        raise ValueError(f"{name} must be {what}, got {value!r}")
    return value


def load_zone(name: str) -> tzinfo:
    """The admin display time zone: UTC for an empty name, else the IANA zone (from the
    system's zoneinfo, or the tzdata package). ValueError for a name it doesn't know."""
    if not name:
        return UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(
            f"AGENTACK_ADMIN_TIMEZONE must be an IANA time zone name like Europe/Berlin, got {name!r}"
        ) from None


def _env_timezone(name: str) -> str:
    value = _env(name, "").strip()
    load_zone(value)
    return value


def _env_url(name: str) -> str:
    value = _env(name, "").strip()
    if value and not re.fullmatch(r"https?://[^\s\"'<>]+", value):
        raise ValueError(f"{name} must be an http(s) URL, got {value!r}")
    return value


# An http(s) origin with an optional plain path: what the page's fetch() calls and its CSP
# names, so nothing that could break out of a CSP source (";", ",", spaces, quotes) gets in.
_BUILD_URL_RE = re.compile(r"https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~-]+)*/?")


def _env_build_url() -> str:
    value = _env("AGENTACK_BUILD_URL", "").strip()
    if value and not _BUILD_URL_RE.fullmatch(value):
        raise ValueError(
            "AGENTACK_BUILD_URL must be an http(s) address like https://build.example.com "
            f"(an optional path, no query), got {value!r}"
        )
    return value.rstrip("/")


def _env_text(name: str, limit: int) -> str:
    value = _env(name, "").strip()
    if len(value) > limit:
        raise ValueError(f"{name} must be at most {limit} characters, got {len(value)}")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise ValueError(f"{name} must not contain control characters")
    return value


# One or more DNS labels, lowercase, and an optional port: "example.com", "localhost:8001".
_SITES_DOMAIN_RE = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?::[0-9]{1,5})?"
)


def _env_sites_domain() -> str:
    value = _env("AGENTACK_SITES_DOMAIN", "").strip().lower()
    if value and not _SITES_DOMAIN_RE.fullmatch(value):
        raise ValueError(
            "AGENTACK_SITES_DOMAIN must be a domain name with an optional port, like example.com "
            f"or localhost:8001 (no scheme, no slash), got {value!r}"
        )
    return value


def load_settings() -> Settings:
    return Settings(
        data_dir=Path(_env("AGENTACK_DATA_DIR", "./data")).expanduser().resolve(),
        api_host=_env("AGENTACK_API_HOST", "127.0.0.1"),
        api_port=_env_int("AGENTACK_API_PORT", 8000),
        sites_host=_env("AGENTACK_SITES_HOST", "127.0.0.1"),
        sites_port=_env_int("AGENTACK_SITES_PORT", 8001),
        api_base_url=_env("AGENTACK_API_BASE_URL", "http://localhost:8000").rstrip("/"),
        sites_base_url=_env("AGENTACK_SITES_BASE_URL", "http://localhost:8001").rstrip("/"),
        sites_domain=_env_sites_domain(),
        turnstile_site_key=_env("TURNSTILE_SITE_KEY", "").strip(),
        turnstile_secret_key=_env("TURNSTILE_SECRET_KEY", "").strip(),
        trial_key_ttl_minutes=_env_positive_int("TRIAL_KEY_TTL_MINUTES", 60),
        trial_keys_per_ip_per_day=_env_positive_int("TRIAL_KEYS_PER_IP_PER_DAY", 3),
        ip_hash_salt=_env("IP_HASH_SALT", ""),
        client_ip_header=_env("AGENTACK_CLIENT_IP_HEADER", "").strip(),
        purge_interval_seconds=_env_positive_int("PURGE_INTERVAL_SECONDS", 300),
        abuse_email=_env("AGENTACK_ABUSE_EMAIL", "").strip(),
        trial_max_sites=_env_positive_int("TRIAL_MAX_SITES", 3),
        trial_max_files=_env_positive_int("TRIAL_MAX_FILES", 20),
        trial_max_site_bytes=_env_positive_int("TRIAL_MAX_SITE_BYTES", 2 * 1024 * 1024),
        trial_max_file_bytes=_env_positive_int("TRIAL_MAX_FILE_BYTES", 512 * 1024),
        trial_max_updates=_env_positive_int("TRIAL_MAX_UPDATES", 10),
        keep_enabled=_env_bool("AGENTACK_KEEP_ENABLED", True),
        contact_email=_env("AGENTACK_CONTACT_EMAIL", "").strip(),
        admin_password=_env("ADMIN_PASSWORD", "").strip(),
        admin_timezone=_env_timezone("AGENTACK_ADMIN_TIMEZONE"),
        ga_id=_env_match("AGENTACK_GA_ID", _GA_ID_RE, "a GA4 measurement id like G-ABC123"),
        clarity_id=_env_match("AGENTACK_CLARITY_ID", _CLARITY_ID_RE, "a Clarity project id (lowercase letters and digits)"),
        privacy_url=_env_url("AGENTACK_PRIVACY_URL"),
        index_user_sites=_env_bool("AGENTACK_INDEX_USER_SITES", False),
        mcp_url=_env_url("AGENTACK_MCP_URL"),
        github_url=_env_url("AGENTACK_GITHUB_URL"),
        build_url=_env_build_url(),
        build_providers=" ".join(_env_text("AGENTACK_BUILD_PROVIDERS", 200).split()),
        internal_secret=_env("AGENTACK_INTERNAL_SECRET", "").strip(),
        internal_port=_env_int("AGENTACK_INTERNAL_PORT", 8002),
        resend_api_key=_env("AGENTACK_RESEND_API_KEY", "").strip(),
        mail_from=_env("AGENTACK_MAIL_FROM", "").strip(),
        operator_name=_env("AGENTACK_OPERATOR_NAME", "").strip(),
        operator_country=_env("AGENTACK_OPERATOR_COUNTRY", "").strip(),
        operator_address=_env("AGENTACK_OPERATOR_ADDRESS", "").strip(),
        founder_name=" ".join(_env_text("AGENTACK_FOUNDER_NAME", founder.NAME_MAX).split()),
        founder_role=" ".join(_env_text("AGENTACK_FOUNDER_ROLE", founder.ROLE_MAX).split()),
        founder_bio=founder.parse_bio(_env_text("AGENTACK_FOUNDER_BIO", founder.BIO_MAX)),
        founder_links=founder.parse_links(_env("AGENTACK_FOUNDER_LINKS", "")),
        founder_photo=_env("AGENTACK_FOUNDER_PHOTO", "").strip(),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()

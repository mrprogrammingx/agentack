"""What free trial keys (and kept keys) may do: the one source for both the API, which
enforces it, and the pages, which explain it. Stdlib only, so the sites server can import
it (it must never import DB or API code).
"""

from __future__ import annotations

from dataclasses import dataclass

# Types that can't carry script or phishing tricks. (Every key is also bound by the global
# list in app.storage.mime.)
# Trial sites add fonts and GIF/AVIF images, but not video (the per-file limit is small).
TRIAL_EXTENSIONS = frozenset({"html", "css", "png", "jpg", "jpeg", "webp", "gif", "avif", "ico", "txt", "json",
                              "woff2", "woff", "ttf", "otf"})

# What the upload rules and the trial CSP refuse, in the words the pages use.
NOT_ALLOWED = ("JavaScript", "forms", "password fields", "redirects", "iframes", "SVG files")

# How long an emailed link (sign-in, "Keep my sites") works: app.api.email_login enforces it,
# and the pages that explain keeping a guest site quote it.
EMAIL_LINK_MINUTES = 15

# Where the pages explain the rules; trial upload errors link here.
RULES_ANCHOR = "trial-rules"


@dataclass(frozen=True)
class TrialLimits:
    max_sites: int = 3
    max_files: int = 20
    max_site_bytes: int = 2 * 1024 * 1024
    max_file_bytes: int = 512 * 1024
    max_updates: int = 10


def limits_from(settings) -> TrialLimits:
    return TrialLimits(
        max_sites=settings.trial_max_sites,
        max_files=settings.trial_max_files,
        max_site_bytes=settings.trial_max_site_bytes,
        max_file_bytes=settings.trial_max_file_bytes,
        max_updates=settings.trial_max_updates,
    )


def size_words(n: int) -> str:
    """2097152 → "2 MB", 524288 → "512 KB"; never rounds up past the real limit."""
    if n % (1024 * 1024) == 0:
        return f"{n // (1024 * 1024)} MB"
    if n % 1024 == 0:
        return f"{n // 1024} KB"
    return f"{n:,} bytes"


def extensions() -> list[str]:
    return sorted(TRIAL_EXTENSIONS)


def rules_url(sites_base_url: str) -> str:
    return f"{sites_base_url.rstrip('/')}/#{RULES_ANCHOR}"

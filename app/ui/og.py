"""The share images (Open Graph and Twitter cards, 1200 x 630): one per page people share.

Each card is the AgenTack logo, the page's title and one short line, drawn from this fixed
text by scripts/make_og_cards.py into app/ui/media/og/<name>.png. The API host serves them
at /og/<name>.png (both hosts' pages point there with absolute URLs). Pages without a card
of their own keep the shared one (OG_IMAGE_PATH). Stdlib only: the app never draws them.
"""

from __future__ import annotations

from pathlib import Path

OG_DIR = Path(__file__).resolve().parent / "media" / "og"
OG_PREFIX = "/og/"

# (key, file name, title, line). key is the page's path on the API host, or "site:" and
# its path on the bare sites domain. Keep a title under about 34 characters and a line under
# about 48, so each fits one line on the card.
OG_CARDS: tuple[tuple[str, str, str, str], ...] = (
    ("/", "home", "Get a website made with AI", "Describe it, or ask your own AI agent"),
    ("/pricing", "pricing", "Plans and pricing", "Free to start, then Pro or Scale"),
    ("/ai-website-builder", "ai-website-builder", "AI website builder", "Describe your site, get a live link"),
    ("/connect", "connect", "Connect your AI app to AgenTack", "Claude, ChatGPT, Gemini CLI, Cursor, VS Code"),
    ("/personal-website", "personal-website", "A personal website with AI", "Written by your AI, live with a link"),
    ("/cv-portfolio", "cv-portfolio", "Turn your CV into a website", "A one-page portfolio with a live link"),
    ("/publish-ai-website", "publish-ai-website", "Put an AI-made site online", "Every way, compared by approach"),
    ("site:/", "sites-home", "Your AI made the website", "Put it online in a minute"),
    ("site:/from-chatgpt", "from-chatgpt", "Made it with ChatGPT?", "Turn its HTML into a live website"),
    ("site:/from-claude", "from-claude", "Made it with Claude?", "Put the artifact or folder online"),
    ("site:/from-gemini", "from-gemini", "Made it with Gemini?", "Put the page it wrote online"),
    ("site:/from-grok", "from-grok", "Made it with Grok?", "Turn its code block into a website"),
    ("site:/from-cursor", "from-cursor", "Built it in Cursor?", "Put the folder online with a link"),
    ("site:/site-names", "site-names", "Choosing a site name", "The rules, defaults and renaming"),
)
_BY_KEY = {key: (name, title, line) for key, name, title, line in OG_CARDS}


def og_path(name: str) -> str:
    return f"{OG_PREFIX}{name}.png"


def og_card(key: str) -> tuple[str, str] | None:
    """(path on the API host, alt text) of the page's own card, or None for the shared one."""
    if key not in _BY_KEY:
        return None
    name, title, line = _BY_KEY[key]
    return og_path(name), f"{title}: {line}. The AgenTack logo on a light card."


def og_bytes() -> dict[str, bytes]:
    """name -> PNG, for every card drawn so far (a missing file is a 404, never a crash)."""
    return {name: (OG_DIR / f"{name}.png").read_bytes() for _, name, _, _ in OG_CARDS if (OG_DIR / f"{name}.png").is_file()}

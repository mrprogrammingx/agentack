"""Site names: what may name a site, the filter every new name goes through, and the names
the server picks when none is given (README "Site names").

A site's name is the first label of its address (<name>.<domain>) or the part after /s/.
Two shapes are valid, and is_site_label() is the one check every reader uses (the storage
layout, the sites server's Host routing and /s/ links):

- the old random slug, 16 characters of [a-z2-7] (every site made before names existed);
- a name: 3 to 30 characters of [a-z0-9-], starting with a letter, ending with a letter or
  a digit, with no "--" (which also rules out "xn--" punycode labels).

Stdlib only: the sites server imports it. Only the API reads the filter list, and it is
read once, on first use.
"""

from __future__ import annotations

import re
import secrets
import unicodedata
from dataclasses import dataclass
from functools import cache
from html.parser import HTMLParser
from pathlib import Path

from app.name_words import ADJECTIVES, NOUNS

OLD_SLUG_RE = re.compile(r"[a-z2-7]{16}")
NAME_MIN = 3
NAME_MAX = 30
_NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,28}[a-z0-9]")

# Labels no site may have. They name services under the sites domain (www, api, mcp, the
# mail senders), and "expired" and "trial" are directories inside data/slugs/ (layout.py):
# a site named after one would be the directory. The sites server never routes them, even
# if a pointer file existed, and no name the server picks or accepts is one.
RESERVED_LABELS = frozenset(
    {
        "www", "api", "mcp", "sites", "admin", "app", "mail", "static", "status", "send", "rsend",
        "expired", "trial", "moved",
        # The sites host can be agents.<domain> (the page for developers and agents): a site
        # with its name would be served there instead, since a site's name is checked first.
        "agent", "agents",
    }
)

NAME_RULES = (
    "a site name is 3 to 30 characters: lowercase letters a-z, digits and hyphens. It starts "
    "with a letter, ends with a letter or a digit, and has no two hyphens in a row."
)

# How long the name of a deleted site stays unavailable to every key but the one that had it.
RELEASE_DAYS = 90

# How many times one site may be renamed in any 24 hours (PATCH /v1/sites/{id}).
RENAMES_PER_DAY = 5

BLOCKLIST = Path(__file__).with_name("names_blocklist.txt")
# Terms this long or longer block anywhere in a name; shorter ones only as a whole part, so
# "class", "assistant" and "upsilon" stay fine.
_ANYWHERE_MIN = 5
_LOOKALIKES = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "@": "a"})
_NOT_LETTER = re.compile(r"[^a-z]")


def is_name(label: str) -> bool:
    """True for a label in the name shape (not the old slug shape), reserved or not."""
    return bool(_NAME_RE.fullmatch(label)) and "--" not in label


def is_site_label(label: str) -> bool:
    """True if label can name a site: an old slug or a name, and never a reserved label.
    Says nothing about whether a site has it."""
    if label in RESERVED_LABELS:
        return False
    return bool(OLD_SLUG_RE.fullmatch(label)) or is_name(label)


def normalize(raw: str) -> str | None:
    """A requested name, trimmed and lowercased, or None if it isn't a valid name then.
    Nothing else is changed: "My Site" is refused, never turned into "my-site". Only ASCII
    is lowercased, so no Unicode letter can lowercase into an ASCII one."""
    name = raw.strip()
    if not name.isascii():
        return None
    name = name.lower()
    return name if is_name(name) else None


# The filter


@dataclass(frozen=True)
class _Filter:
    # Every term, matched as a whole word or a run of whole words ("sign-in" is "signin").
    terms: frozenset[str]
    # Terms of _ANYWHERE_MIN letters or more that also block inside a word, except those
    # the list marks "=": ordinary words in phishing ("account", "wallet") would otherwise
    # block "accountant" and "wallet-art"-like names.
    anywhere: re.Pattern[str] | None
    allowed: tuple[str, ...]


def _letters(text: str, *, mapped: bool) -> str:
    """Lowercase letters only: digits mapped to the letters they look like (mapped=True) or
    dropped, then everything that isn't a-z dropped (hyphens, spaces, other digits)."""
    text = text.lower()
    if mapped:
        text = text.translate(_LOOKALIKES)
    return _NOT_LETTER.sub("", text)


@cache
def _filter() -> _Filter:
    terms: set[str] = set()
    unused: set[str] = set()
    whole_only: set[str] = set()
    allowed: list[str] = []
    for line in BLOCKLIST.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            allowed.append(_letters(line[1:], mapped=False))
            continue
        target = unused if line.startswith("-") else terms
        # Terms are read like names, so "office365" matches "office365" and "0ffice365".
        term = _letters(line.removeprefix("-").removeprefix("="), mapped=True)
        if len(term) >= NAME_MIN:
            target.add(term)
            if line.startswith("="):
                whole_only.add(term)
    terms -= unused
    long_terms = sorted((t for t in terms - whole_only if len(t) >= _ANYWHERE_MIN), key=len, reverse=True)
    anywhere = re.compile("|".join(map(re.escape, long_terms))) if long_terms else None
    # Longest first, so "specialis" goes before any word it contains.
    return _Filter(frozenset(terms), anywhere, tuple(sorted(filter(None, allowed), key=len, reverse=True)))


def is_blocked(name: str) -> bool:
    """True if a new name may not be used: reserved, or a filter term in it. Checked on every
    new name, chosen or picked. Callers never say why: one answer for every reason."""
    if name in RESERVED_LABELS:
        return True
    f = _filter()
    # Every run of whole words: "sign-in-now" holds "signin", "a-s-s" holds "ass", but
    # "accountant-portfolio" holds no "account". At most 15 words, so at most 120 runs.
    parts = name.split("-")
    runs = ("".join(parts[i:j]) for i in range(len(parts)) for j in range(i + 1, len(parts) + 1))
    for text in runs:
        for mapped in (True, False):
            if _letters(text, mapped=mapped) in f.terms:
                return True
    if f.anywhere is None:
        return False
    for mapped in (True, False):
        letters = _letters(name, mapped=mapped)
        for word in f.allowed:
            letters = letters.replace(word, "")
        if f.anywhere.search(letters):
            return True
    return False


# Names the server picks


def trim(name: str, limit: int) -> str:
    """name cut to at most limit characters, at a hyphen where there is one."""
    if len(name) <= limit:
        return name
    cut = name[: limit + 1]
    cut = cut[: cut.rindex("-")] if "-" in cut else name[:limit]
    return cut.strip("-")


# Letters NFKD doesn't take apart into ASCII.
_SPELLED_OUT = str.maketrans(
    {"ß": "ss", "æ": "ae", "Æ": "ae", "ø": "o", "Ø": "o", "œ": "oe", "Œ": "oe", "đ": "d", "Đ": "d",
     "ł": "l", "Ł": "l", "þ": "th", "Þ": "th", "ð": "d", "Ð": "d", "ı": "i"}
)


def from_text(text: str) -> str | None:
    """A name made from a page title: ASCII where that's trivial (accents dropped, the rest
    left out), lowercase, every run of other characters one hyphen, starting at the first
    letter, cut to 30 at a hyphen. None if no valid name is left. The dashboard does the same
    in the browser (app/ui/dashboard.js nameFromTitle) to prefill its field."""
    text = re.sub(r"['’]", "", text).translate(_SPELLED_OUT)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    name = re.sub(r"[^a-z0-9]+", "-", text)
    name = re.sub(r"^[^a-z]+", "", name).strip("-")
    name = trim(name, NAME_MAX)
    return name if is_name(name) else None


class _TitleParser(HTMLParser):
    """Collects the text of the first <title> and of the first <h1>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: list[str] | None = None
        self.h1: list[str] | None = None
        self._open: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title" and self.title is None:
            self.title = self._open = []
        elif tag == "h1" and self.h1 is None:
            self.h1 = self._open = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("title", "h1"):
            self._open = None

    def handle_data(self, data: str) -> None:
        if self._open is not None:
            self._open.append(data)


def from_html(page: bytes) -> str | None:
    """A name from an index.html: its <title>, or else its first <h1> (tags and entities
    taken out). None if neither gives a valid name."""
    parser = _TitleParser()
    try:
        parser.feed(page[: 256 * 1024].decode("utf-8", errors="replace"))
        parser.close()
    except Exception:  # a page is the user's; a name from it is only a nicety
        return None
    for parts in (parser.title, parser.h1):
        if parts:
            name = from_text(" ".join("".join(parts).split()))
            if name:
                return name
    return None


def numbered(name: str) -> list[str]:
    """name, then name-2 ... name-9 (each still at most 30 characters)."""
    base = trim(name, NAME_MAX - 2)
    return [name, *(f"{base}-{n}" for n in range(2, 10))]


def random_name() -> str:
    """A readable random name: adjective-noun-NNNN, e.g. "calm-river-4821"."""
    return f"{secrets.choice(ADJECTIVES)}-{secrets.choice(NOUNS)}-{1000 + secrets.randbelow(9000)}"

"""A real HTML tokenizer (stdlib html.parser) for trial sites: where to inject the banner,
and which upload rules a page breaks. Shared by the API and the sites server; no DB.

Pages are decoded as Latin-1, which maps every byte to exactly one character, so offsets in
the text are byte offsets in the file, and tags (ASCII) parse the same whatever the real
encoding. html.parser already treats <script> and <style> content as raw text, and handles
comments, attribute values and declarations; <template> content is skipped here by depth,
since a <body> inside a template never becomes the document's body.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit

_DANGEROUS_AUTOCOMPLETE = ("password", "cc-number", "one-time-code")


@dataclass
class Scan:
    doctype_end: int = 0  # just after <!DOCTYPE ...>, or 0
    head_start_end: int | None = None  # just after <head ...>
    head_end_end: int | None = None  # just after </head>
    body_start_end: int | None = None  # just after <body ...>
    violations: list[tuple[str, str]] = field(default_factory=list)  # (reason, message)

    def add(self, reason: str, message: str) -> None:
        if all(r != reason for r, _ in self.violations):
            self.violations.append((reason, message))


class _Scanner(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.scan = Scan()
        self._text = text
        self._line_starts = [0]
        for i, ch in enumerate(text):
            if ch == "\n":
                self._line_starts.append(i + 1)
        self._template_depth = 0

    def _offset(self) -> int:
        line, col = self.getpos()
        return self._line_starts[line - 1] + col

    def _tag_end(self, start: int) -> int:
        """Just after the ">" that closes the tag or declaration starting at start."""
        close = self._text.find(">", start)
        return len(self._text) if close < 0 else close + 1

    def handle_decl(self, decl: str) -> None:
        if decl.lower().startswith("doctype") and self.scan.doctype_end == 0:
            self.scan.doctype_end = self._tag_end(self._offset())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        end = self._offset() + len(self.get_starttag_text() or "")
        if tag == "template":
            self._template_depth += 1
        if self._template_depth == 0:
            if tag == "head" and self.scan.head_start_end is None:
                self.scan.head_start_end = end
            elif tag == "body" and self.scan.body_start_end is None:
                self.scan.body_start_end = end
        self._check(tag, dict(attrs))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._check(tag, dict(attrs))

    def handle_endtag(self, tag: str) -> None:
        if tag == "template" and self._template_depth:
            self._template_depth -= 1
        elif tag == "head" and self._template_depth == 0 and self.scan.head_end_end is None:
            self.scan.head_end_end = self._tag_end(self._offset())

    # Upload rules for trial sites (inside templates too: they can be cloned into the page).

    def _check(self, tag: str, attrs: dict[str, str | None]) -> None:
        add = self.scan.add
        if tag == "script":
            add("script", "pages on trial sites can't contain <script> tags; JavaScript doesn't run on trial sites")
        elif tag == "form":
            add("form", "pages on trial sites can't contain <form> tags")
        elif tag in ("iframe", "object", "embed", "frame", "frameset", "applet"):
            add("embed", f"pages on trial sites can't contain <{tag}> tags")
        elif tag == "input":
            kind = (attrs.get("type") or "").strip().lower()
            auto = (attrs.get("autocomplete") or "").lower()
            if kind == "password" or any(word in auto for word in _DANGEROUS_AUTOCOMPLETE):
                add("credentials", "pages on trial sites can't ask for passwords, card numbers or one-time codes")
        elif tag == "meta" and (attrs.get("http-equiv") or "").strip().lower() == "refresh":
            if _refresh_leaves_site(attrs.get("content") or ""):
                add("redirect", "pages on trial sites can't redirect to another site with <meta http-equiv=\"refresh\">")


def _refresh_leaves_site(content: str) -> bool:
    """True when a meta refresh's URL is absolute, scheme-relative or has a scheme."""
    _, sep, rest = content.partition(";")
    if not sep:
        _, sep, rest = content.partition(",")
    if not sep:
        return False
    target = rest.strip()
    if target[:4].lower() == "url=" or target[:4].lower() == "url ":
        target = target[4:].lstrip(" =")
    target = target.strip().strip("'\"").strip()
    if not target:
        return False
    if target.startswith("//") or target.startswith("\\"):
        return True
    parts = urlsplit(target)
    return bool(parts.scheme or parts.netloc)


def scan(page: bytes) -> Scan:
    text = page.decode("latin-1")
    scanner = _Scanner(text)
    scanner.feed(text)
    scanner.close()
    return scanner.scan

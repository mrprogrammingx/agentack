"""The sign-in email for /login: Resend's HTTP API in production, the log for local tests.

Stdlib only (urllib), called through run_in_threadpool. Neither the address nor the link
is ever logged by the Resend mailer. The console mailer prints the link (never the
address) and is used only when the API runs on a localhost URL, so it can't run on a
public server. The wording matches agentack-mcp's sign-in email.
"""

from __future__ import annotations

import html
import json
import logging
import sys
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger("agentack.api")

RESEND_URL = "https://api.resend.com/emails"
SUBJECT = "Sign in to AgenTack"
MAIL_TIMEOUT = 10.0


class MailError(Exception):
    """The email could not be sent. The message never holds the address or the link."""


def render(link: str, minutes: int) -> tuple[str, str]:
    """(text, html) bodies of the sign-in email."""
    text = (
        "Sign in to AgenTack\n\n"
        f"Open this link to sign in:\n{link}\n\n"
        f"The link expires in {minutes} minutes and works once, in the browser where you asked for it.\n\n"
        "If you didn't ask to sign in, ignore this email: nothing happens without the link.\n"
    )
    safe = html.escape(link, quote=True)
    body = (
        '<!doctype html><html><body style="font-family:sans-serif;line-height:1.5;color:#1b2f4e">'
        "<p><strong>Sign in to AgenTack</strong></p>"
        f'<p><a href="{safe}">Sign in</a></p>'
        f'<p style="color:#4a5a70">Or paste this link into your browser:<br>{safe}</p>'
        f'<p style="color:#4a5a70">The link expires in {minutes} minutes and works once, in the browser '
        "where you asked for it.</p>"
        '<p style="color:#4a5a70">If you didn\'t ask to sign in, ignore this email: nothing happens without the link.</p>'
        "</body></html>"
    )
    return text, body


KEEP_SUBJECT = "Confirm your email to keep your AgenTack sites"


def render_keep(link: str, minutes: int) -> tuple[str, str]:
    """(text, html) bodies of the "Keep my sites" confirmation email."""
    text = (
        "Keep your AgenTack sites\n\n"
        f"Open this link to confirm your email and keep your sites:\n{link}\n\n"
        f"The link expires in {minutes} minutes and works once, in the browser where you asked for it. "
        "Confirm before your guest time runs out.\n\n"
        "If you didn't ask for this, ignore this email: nothing happens without the link.\n"
    )
    safe = html.escape(link, quote=True)
    body = (
        '<!doctype html><html><body style="font-family:sans-serif;line-height:1.5;color:#1b2f4e">'
        "<p><strong>Keep your AgenTack sites</strong></p>"
        f'<p><a href="{safe}">Confirm and keep my sites</a></p>'
        f'<p style="color:#4a5a70">Or paste this link into your browser:<br>{safe}</p>'
        f'<p style="color:#4a5a70">The link expires in {minutes} minutes and works once, in the browser '
        "where you asked for it. Confirm before your guest time runs out.</p>"
        '<p style="color:#4a5a70">If you didn\'t ask for this, ignore this email: nothing happens without the link.</p>'
        "</body></html>"
    )
    return text, body


class Mailer(Protocol):
    def send_sign_in(self, to: str, link: str, minutes: int) -> None: ...

    def send_keep(self, to: str, link: str, minutes: int) -> None: ...


class ResendMailer:
    def __init__(self, api_key: str, mail_from: str, *, url: str = RESEND_URL, timeout: float = MAIL_TIMEOUT) -> None:
        self._api_key = api_key
        self.mail_from = mail_from
        self.url = url
        self.timeout = timeout

    def __repr__(self) -> str:
        return f"ResendMailer(mail_from={self.mail_from!r}, api_key='***')"

    def send_sign_in(self, to: str, link: str, minutes: int) -> None:
        self._send(to, SUBJECT, *render(link, minutes))

    def send_keep(self, to: str, link: str, minutes: int) -> None:
        self._send(to, KEEP_SUBJECT, *render_keep(link, minutes))

    def _send(self, to: str, subject: str, text: str, body: str) -> None:
        payload = json.dumps(
            {"from": self.mail_from, "to": [to], "subject": subject, "text": text, "html": body}
        ).encode("utf-8")
        request = Request(
            self.url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "User-Agent": "agentack-api",
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:  # noqa: S310 (fixed https URL)
                status = response.status
        except HTTPError as exc:
            raise MailError(f"Resend answered {exc.code}") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise MailError(f"could not reach Resend ({type(exc).__name__})") from None
        if status >= 300:
            raise MailError(f"Resend answered {status}")


class ConsoleMailer:
    """Local testing only: prints the link instead of sending it."""

    def send_sign_in(self, to: str, link: str, minutes: int) -> None:
        print(f"[agentack console mail] {SUBJECT}: {link} (expires in {minutes} minutes)", file=sys.stderr, flush=True)

    def send_keep(self, to: str, link: str, minutes: int) -> None:
        print(f"[agentack console mail] {KEEP_SUBJECT}: {link} (expires in {minutes} minutes)", file=sys.stderr, flush=True)

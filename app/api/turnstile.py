"""Cloudflare Turnstile: server-side check of the token the sites home page gets from the
invisible widget. Stdlib only (urllib); called through run_in_threadpool.

https://developers.cloudflare.com/turnstile/get-started/server-side-validation/
"""

from __future__ import annotations

import json
import logging
from typing import Protocol
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger("agentpages.api")

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
# Cloudflare documents tokens of up to 2048 characters.
MAX_TOKEN_LENGTH = 2048


class TurnstileUnavailable(Exception):
    """Cloudflare could not be asked (network error, timeout, unreadable reply)."""


class Verifier(Protocol):
    def verify(self, token: str, remote_ip: str | None) -> bool: ...


class TurnstileVerifier:
    def __init__(self, secret_key: str, url: str = SITEVERIFY_URL, timeout: float = 8.0) -> None:
        self._secret_key = secret_key
        self._url = url
        self._timeout = timeout

    def verify(self, token: str, remote_ip: str | None) -> bool:
        """True only if Cloudflare says this token is valid and unspent."""
        fields = {"secret": self._secret_key, "response": token}
        if remote_ip:
            fields["remoteip"] = remote_ip
        request = Request(
            self._url,
            data=urlencode(fields).encode("ascii"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:  # noqa: S310 (fixed https URL)
                reply = json.loads(response.read(64 * 1024))
        except (URLError, OSError, ValueError) as exc:
            logger.warning("Turnstile siteverify failed: %s", type(exc).__name__)
            raise TurnstileUnavailable from None
        if not isinstance(reply, dict):
            raise TurnstileUnavailable
        if reply.get("success") is True:
            return True
        # Error codes only (e.g. invalid-input-response, timeout-or-duplicate); never the token.
        codes = reply.get("error-codes")
        logger.info("Turnstile rejected a token: %s", codes if isinstance(codes, list) else "?")
        return False

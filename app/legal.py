"""Who runs AgenTack and which version of the Terms and Privacy Policy is current.

Stdlib only, so both servers can import it. Every name, country and address comes from the
server's settings (AGENTACK_OPERATOR_*); nothing identifying is written in the code.
"""

from __future__ import annotations

from dataclasses import dataclass

# The date the Terms of Service and the Privacy Policy last changed in substance: shown as
# "Last updated" on both pages, and the version people accept when they make an account
# (stored on the account). Bump it when either page changes in substance; accounts that
# accepted an older version are asked again at their next email sign-in.
LEGAL_VERSION = "2026-12-03"

ABOUT_PATH = "/about"
PRIVACY_PATH = "/privacy"
TERMS_PATH = "/terms"


@dataclass(frozen=True)
class Legal:
    """What the About, Privacy and Terms pages and the footer say about who runs AgenTack.
    Any field may be empty; the pages then leave that line out."""

    operator_name: str = ""
    operator_country: str = ""
    operator_address: str = ""
    # CONTACT_EMAIL, else ABUSE_EMAIL (as TrialInfo does).
    contact_email: str = ""
    # ABUSE_EMAIL, else CONTACT_EMAIL: where abuse reports go.
    abuse_email: str = ""
    # AGENTACK_PRIVACY_URL: when set, the footer's Privacy link goes there (as it always did).
    privacy_url: str = ""

    @classmethod
    def from_settings(cls, settings) -> Legal:
        return cls(
            operator_name=settings.operator_name,
            operator_country=settings.operator_country,
            operator_address=settings.operator_address,
            contact_email=settings.contact_email or settings.abuse_email,
            abuse_email=settings.abuse_email or settings.contact_email,
            privacy_url=settings.privacy_url,
        )

    @property
    def privacy_href(self) -> str:
        return self.privacy_url or PRIVACY_PATH


NO_LEGAL = Legal()


def accepted(value: object) -> bool:
    """The agreement a sign-in request carries: true, or the current LEGAL_VERSION. An older
    version, false, a missing value or anything else is not an agreement."""
    return value is True or value == LEGAL_VERSION

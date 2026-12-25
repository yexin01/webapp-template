"""Scholarly works configuration (DEC-018, SCH-01): the mode, the index, its key, the operator's contact address, and
the bounds on cost."""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.reservations import Reservation


class ScholarProviderName(StrEnum):
    OPENALEX = "openalex"
    CROSSREF = "crossref"
    SEMANTIC_SCHOLAR = "semantic_scholar"


# One address, written with the letters, digits and marks that need no quoting: it goes in a header, between brackets.
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")
_MAX_ADDRESS_LENGTH = 254


class ScholarSettings(BaseModel):
    scholar_mode: Mode = Mode.MOCK
    scholar_provider: ScholarProviderName = ScholarProviderName.OPENALEX
    # Optional outside production: every index answers without one, from an allowance its callers share.
    scholar_api_key: SecretStr | None = None
    # The operator's own address, which Crossref asks a client to name: personal data, sent to that index only, in a
    # header, and kept out of the logs as a key is (SCH-06).
    scholar_contact_email: SecretStr | None = None
    # For all attempts of one search or lookup together. Waits to connect and for the answer's headers can pass it:
    # each is bounded by the time left, not their sum (adapters/http.py).
    scholar_timeout_seconds: float = Field(default=15.0, gt=0, le=30)
    # A lookup counts as a search.
    scholar_searches_per_user_per_minute: int = Field(default=20, ge=1, le=600)
    scholar_searches_per_user_per_day: int = Field(default=500, ge=1, le=1_000_000)
    scholar_searches_global_per_day: int = Field(default=5_000, ge=1, le=1_000_000)
    # Calls to the index in flight at once per API instance, on threads of their own. Crossref takes fewer from a
    # caller it does not know (adapters/crossref.py), and then the fewer hold.
    scholar_max_concurrent_searches: int = Field(default=4, ge=1, le=16)


def scholar_problems(s: ScholarSettings, core: CoreSettings) -> list[str]:
    """What startup refuses (SCH-01). Outside production nothing is needed: each index answers a caller it does not
    know. In production the chosen index needs what makes its allowance the application's own."""
    problems = mode_problems("SCHOLAR_MODE", s.scholar_mode, core.app_env)
    key, address = secret(s.scholar_api_key), secret(s.scholar_contact_email)
    # Both go in a header: a space or a line break would be refused there, with the value in the error.
    if not all("!" <= c <= "~" for c in key):
        problems.append("SCHOLAR_API_KEY must be printable ASCII without spaces or line breaks")
    if address and not (len(address) <= _MAX_ADDRESS_LENGTH and _ADDRESS.fullmatch(address)):
        problems.append("SCHOLAR_CONTACT_EMAIL must be one email address, such as ops@example.com")
    if s.scholar_mode is Mode.LIVE:
        problems += production_needs(s)
    return problems


def production_needs(s: ScholarSettings) -> list[str]:
    """What the chosen index still needs for production (``SCHOLAR_MODE=live``), as the pages named in its adapter
    say: nothing, or one sentence that names the setting."""
    provider, key, address = s.scholar_provider, secret(s.scholar_api_key), secret(s.scholar_contact_email)
    when = f"when SCHOLAR_MODE is live and SCHOLAR_PROVIDER is {provider.value}"
    if provider is ScholarProviderName.CROSSREF:
        if key or address:
            return []
        return [
            f"SCHOLAR_CONTACT_EMAIL is required {when} (or SCHOLAR_API_KEY, with Crossref's Metadata Plus). Crossref "
            "asks a client to name an address it can write to, and takes one call at a time from one that does not"
        ]
    if key:
        return []
    shared = "one network address" if provider is ScholarProviderName.OPENALEX else "every caller without one"
    return [f"SCHOLAR_API_KEY is required {when}. Without a key the index's allowance is shared by {shared}"]


def scholar_reservations(s: ScholarSettings) -> list[Reservation]:
    """The request threads searches for scholarly works may hold: none are counted, as the reason says."""
    return [
        Reservation(
            "SCHOLAR_MAX_CONCURRENT_SEARCHES",
            0,
            "the routes call the index on threads of their own (OwnThreads), and a tool's search on the thread its "
            "caller already has; a module that searches from a request holds a request thread that is not counted",
        )
    ]

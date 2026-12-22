"""Web search configuration (DEC-017, WEB-01): the mode, the provider, its key, and the bounds on cost."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.reservations import Reservation


class SearchProviderName(StrEnum):
    TAVILY = "tavily"
    BRAVE = "brave"
    EXA = "exa"


class WebSearchSettings(BaseModel):
    websearch_mode: Mode = Mode.MOCK
    websearch_provider: SearchProviderName = SearchProviderName.TAVILY
    websearch_api_key: SecretStr | None = None
    # For all attempts of one search together. Waits to connect and for the answer's headers can pass it: each is
    # bounded by the time left, not their sum (adapters/http.py).
    websearch_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    websearch_searches_per_user_per_minute: int = Field(default=10, ge=1, le=600)
    websearch_searches_per_user_per_day: int = Field(default=200, ge=1, le=1_000_000)
    websearch_searches_global_per_day: int = Field(default=1_000, ge=1, le=1_000_000)
    # Calls to the provider in flight at once per API instance, on threads of their own.
    websearch_max_concurrent_searches: int = Field(default=4, ge=1, le=16)


def websearch_problems(s: WebSearchSettings, core: CoreSettings) -> list[str]:
    problems = mode_problems("WEBSEARCH_MODE", s.websearch_mode, core.app_env)
    key = secret(s.websearch_api_key)
    if s.websearch_mode in (Mode.SANDBOX, Mode.LIVE) and not key:
        problems.append("WEBSEARCH_API_KEY is required when WEBSEARCH_MODE is sandbox or live")
    # A key goes in a header: a space or a line break would be refused there, with the key in the error.
    elif not all("!" <= c <= "~" for c in key):
        problems.append("WEBSEARCH_API_KEY must be printable ASCII without spaces or line breaks")
    return problems


def websearch_reservations(s: WebSearchSettings) -> list[Reservation]:
    """The request threads web searches may hold: none are counted, as the reason says."""
    return [
        Reservation(
            "WEBSEARCH_MAX_CONCURRENT_SEARCHES",
            0,
            "the route searches on threads of its own (OwnThreads), and a tool's search on the thread its caller "
            "already has; a module that searches from a request holds a request thread that is not counted",
        )
    ]

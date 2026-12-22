"""Settings of the scrape pack: reading web pages a user names."""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.reservations import Reservation

# What a site sees: "Name/1.0", printable ASCII. The part before "/" is the name robots.txt rules are matched by.
_PRODUCT = re.compile(r"[A-Za-z_-]{1,64}")


class ScrapeProviderName(StrEnum):
    DIRECT = "direct"
    FIRECRAWL = "firecrawl"


class ScrapeSettings(BaseModel):
    scrape_mode: Mode = Mode.MOCK
    scrape_provider: ScrapeProviderName = ScrapeProviderName.DIRECT
    scrape_api_key: SecretStr | None = None
    scrape_user_agent: str = "PageReader/1.0"
    # One deadline for a whole read: robots.txt, redirects and the page.
    scrape_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    # Of a page, after decompression; more is cut and the answer says so.
    scrape_max_bytes: int = Field(default=2_000_000, ge=10_000, le=10_000_000)
    scrape_pages_per_user_per_minute: int = Field(default=20, ge=1, le=600)
    scrape_pages_per_user_per_day: int = Field(default=1_000, ge=1, le=1_000_000)
    scrape_pages_global_per_day: int = Field(default=5_000, ge=1, le=1_000_000)
    # Reads in flight at once per API instance. Each holds a thread of its own.
    scrape_max_concurrent_pages: int = Field(default=4, ge=1, le=16)

    @property
    def scrape_product_token(self) -> str:
        return self.scrape_user_agent.split("/", 1)[0].strip()


def scrape_problems(s: ScrapeSettings, core: CoreSettings) -> list[str]:
    problems = mode_problems("SCRAPE_MODE", s.scrape_mode, core.app_env)
    agent = s.scrape_user_agent
    if not (agent.isascii() and agent.isprintable() and _PRODUCT.fullmatch(s.scrape_product_token)):
        problems.append(
            "SCRAPE_USER_AGENT must be printable ASCII that begins with a name of letters, - or _ (PageReader/1.0)"
        )
    calls = s.scrape_mode in (Mode.SANDBOX, Mode.LIVE)
    key = secret(s.scrape_api_key)
    if calls and s.scrape_provider is ScrapeProviderName.FIRECRAWL and not key:
        problems.append(
            "SCRAPE_API_KEY is required when SCRAPE_PROVIDER is firecrawl and SCRAPE_MODE is sandbox or live"
        )
    # A key goes in a header: a space or a line break would be refused there.
    elif not all("!" <= c <= "~" for c in key):
        problems.append("SCRAPE_API_KEY must be printable ASCII without spaces or line breaks")
    return problems


def scrape_reservations(s: ScrapeSettings) -> list[Reservation]:
    """The request threads page reads may hold: none, as the reason says."""
    return [
        Reservation(
            "SCRAPE_MAX_CONCURRENT_PAGES",
            0,
            "page reads run on threads of their own, at most this many per instance, not on request threads",
        )
    ]

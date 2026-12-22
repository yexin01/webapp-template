"""What a page read returns, its limits and its permission. No frameworks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import DependencyUnavailableError, InvalidRequestError

# A page read spends the caller's and everyone's allowance, so it is a permission of its own (SCR-05).
SCRAPE_RUN = Permission("scrape:run", personal=True, org_roles=ALL_ROLES)

MAX_ADDRESS = 2_048  # characters of an address: what ``PublicHttp`` takes

# The most of a page that is answered, and the most of the links and pages that are listed (SCR-02, SCR-06).
MAX_MARKDOWN = 100_000
MAX_LINKS = 500
MAX_SITE_PAGES = 200

_WORD = re.compile(r"[^\W_]+(?:['\u2019.-][^\W_]+)*")
_LINK_TARGET = re.compile(r"\]\([^()\s]*\)")


def count_words(markdown: str) -> int:
    """The words of the text, not those of the addresses its links point at."""
    return len(_WORD.findall(_LINK_TARGET.sub("]", markdown)))


class NoPageError(InvalidRequestError):
    """The site answered, and there is no page of it to read."""

    def __init__(self, message: str, site_status: int) -> None:
        super().__init__(message)
        self.site_status = site_status  # for the log line


class SiteFailedError(DependencyUnavailableError):
    """The site answered that it cannot give the page just now."""

    def __init__(self, message: str, site_status: int) -> None:
        super().__init__(message)
        self.site_status = site_status


@dataclass(frozen=True, slots=True)
class Link:
    url: str
    text: str


@dataclass(frozen=True, slots=True)
class PageContent:
    """A page as a provider read it. ``status`` and ``received`` (bytes) are for the log line, not for the answer."""

    final_url: str
    title: str
    description: str
    language: str
    markdown: str
    links: tuple[Link, ...]
    truncated: bool
    needs_javascript: bool
    status: int
    received: int


@dataclass(frozen=True, slots=True)
class ScrapedPage:
    url: str
    final_url: str
    title: str
    description: str
    language: str
    markdown: str
    words: int
    links: tuple[Link, ...]
    truncated: bool
    # The page holds almost no text without running its scripts, which the ``direct`` provider does not do.
    needs_javascript: bool
    fetched_at: datetime


class PageSource(StrEnum):
    """Where a list of a site's pages came from."""

    SITEMAP = "sitemap"
    LINKS = "links"  # the site names no pages in a sitemap: these are what its start page links to


@dataclass(frozen=True, slots=True)
class SitePages:
    url: str
    source: PageSource
    pages: tuple[str, ...]
    truncated: bool  # the site names more pages than are listed

"""What a page read returns, its limits and its permission. No frameworks."""

from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import BudgetExceededError, DependencyUnavailableError, InvalidRequestError
from app.kernel.web_address import web_address

# A page read spends the caller's and everyone's allowance, so it is a permission of its own (SCR-05).
SCRAPE_RUN = Permission("scrape:run", personal=True, org_roles=ALL_ROLES)

MAX_ADDRESS = 2_048  # characters of an address: what ``PublicHttp`` takes

# The most of a page that is answered, and the most of the links and pages that are listed (SCR-02, SCR-06).
MAX_MARKDOWN = 100_000
MAX_LINKS = 500
MAX_SITE_PAGES = 200

_WORD = re.compile(r"[^\W_]+(?:['\u2019.-][^\W_]+)*")
_LINK_TARGET = re.compile(r"\]\([^()\s]*\)")
# What ``cut_markdown`` reads of a line: an escape, a run of backticks, and the two ends of a link.
_MARKS = re.compile(r"\\.|`+|\[|\]\([^()\s]*\)")
_RUN = re.compile(r"`+")


def destination(address: str) -> str:
    """A web address as the destination of a link is written, where a parenthesis could end it."""
    return address.replace("(", "%28").replace(")", "%29")


def page_form(address: str) -> str:
    """The form in which two addresses are one page: an address's one form, without what follows "#", and as a link
    writes it, so that what is compared is what a reader is shown."""
    return destination((web_address(address) or address).partition("#")[0])


def count_words(markdown: str) -> int:
    """The words of the text, not those of the addresses its links point at."""
    return len(_WORD.findall(_LINK_TARGET.sub("]", markdown)))


def cut_markdown(markdown: str, limit: int) -> str:
    """The first ``limit`` characters of ``markdown`` at most, never ending inside code or a link.

    Cut in the middle, a piece of code is an opening mark without its end, and what it held is read as markup again:
    an image that the page only showed as code would be loaded (SCR-07). Neither goes over the end of a line, so only
    the line of the cut is read.
    """
    if len(markdown) <= limit:
        return markdown
    start = markdown.rfind("\n", 0, limit) + 1
    end = markdown.find("\n", limit)
    line = markdown[start : None if end < 0 else end]
    room, at, link = limit - start, 0, None
    within, beyond = _runs(line, room)
    while (mark := _MARKS.search(line, at)) and mark.start() < room:
        at = mark.end()
        if mark[0].startswith("`"):
            length = len(mark[0])
            starts = within.get(length, [])
            following = bisect_left(starts, at)
            # Code ends at the next run of as many backticks; with none, the mark is plain text.
            if following < len(starts) and starts[following] + length <= room:
                at = starts[following] + length
            elif following < len(starts) or length in beyond:
                room = mark.start()
                break
        elif mark[0] == "[":
            link = mark.start()
        elif mark[0].startswith("]"):
            if at <= room:
                link = None
        elif at > room:  # an escape, which is not parted either
            room = mark.start()
    if link is not None and "](" in line[link:]:
        room = min(room, link)
    return markdown[: start + room]


def _runs(line: str, room: int) -> tuple[dict[int, list[int]], set[int]]:
    """Where the runs of backticks of ``line`` start, by their length, and the lengths of those that start at ``room``
    or past it, where only their being there matters.

    Read once: a search for the end of each piece of code would read the rest of the line again for every mark that has
    none.
    """
    within: dict[int, list[int]] = {}
    beyond: set[int] = set()
    for run in _RUN.finditer(line):
        if run.start() < room:
            within.setdefault(len(run[0]), []).append(run.start())
        else:
            beyond.add(len(run[0]))
    return within, beyond


class OwnDayUsedUpError(BudgetExceededError):
    """The caller's own pages of the day are used up, and others still have theirs. A job that reads for many people
    goes on with the next one; everyone's day used up is a plain ``BudgetExceededError``, which ends such a run."""


class NoPageError(InvalidRequestError):
    """The site answered, and there is no page of it to read."""

    def __init__(self, message: str, site_status: int | None) -> None:
        super().__init__(message)
        self.site_status = site_status  # for the log line


class SiteFailedError(DependencyUnavailableError):
    """The site answered that it cannot give the page just now."""

    def __init__(self, message: str, site_status: int | None) -> None:
        super().__init__(message)
        self.site_status = site_status


class ProviderUnavailableError(DependencyUnavailableError):
    """The provider that reads the pages cannot answer just now, which says nothing about the site.

    Every other ``DependencyUnavailableError`` of a read is about the page asked for: its site cannot be reached or
    fails, or no answer about it came within the time of one read. Time that runs out after an attempt the provider
    refused, or that did not reach it, is the provider's failure."""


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
    truncated: bool  # there may be more: the site names more than are listed, or not all of it was read

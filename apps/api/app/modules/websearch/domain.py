"""Web search rules (WEB-02, WEB-04): what a search may ask for, and what of a provider's answer is kept.

What a provider returns is text from strangers. A result is kept only with an ``http(s)`` address that has a host and
no credentials, in the one form the kernel gives an address, and its title and snippet become plain text of bounded
length. Standard library and kernel only.
"""

from __future__ import annotations

import contextlib
import html
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from urllib.parse import urlsplit, urlunsplit

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.text import one_line, visible
from app.kernel.web_address import canonical_host, web_address

# Anyone signed in may search: a search reads nothing of a tenant, and its cost is bounded by limits.
WEB_SEARCH_RUN = Permission("websearch:run", personal=True, org_roles=ALL_ROLES)

MAX_QUERY_LENGTH = 400
DEFAULT_RESULTS = 8
MAX_RESULTS = 20
MAX_DOMAINS = 10
MAX_TITLE_LENGTH = 300
MAX_SNIPPET_LENGTH = 1_000
# What may be sent as a query or a domain before it is normalized: far more than one can hold, and little enough
# that normalizing it costs nothing.
MAX_RAW_QUERY_LENGTH = 4_000
MAX_RAW_DOMAIN_LENGTH = 300
# What is read of a provider's title or snippet, as a multiple of what is kept of it (the markup is removed from it).
_TEXT_READ_FACTOR = 4
_MAX_DATE_LENGTH = 64


class Freshness(StrEnum):
    """How recent a page must be. Each provider has its own words for these."""

    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


def normalize_query(text: str) -> str:
    """``text`` as it is searched: without the characters that hide or reorder text (``kernel.text.visible``),
    composed (NFC), each run of whitespace one space. "" when nothing of it can be seen."""
    query = " ".join(unicodedata.normalize("NFC", visible(text)).split())
    return query if _shows_something(query) else ""


_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD_DOMAIN = "A domain is a host name such as example.com, without a scheme, a path or a port."


def _without_www(host: str) -> str:
    return host[4:] if host.startswith("www.") and "." in host[4:] else host


def normalize_domain(text: str) -> str:
    """A host name to include or exclude, in the one spelling a result's host has too
    (``kernel.web_address.canonical_host``), and without "www.".

    A scheme, a path, a port, credentials or a wildcard is not a host name: refused, not guessed at.
    """
    if len(text) > MAX_RAW_DOMAIN_LENGTH:
        raise InvalidRequestError(_BAD_DOMAIN)
    name = _without_www(canonical_host(unicodedata.normalize("NFC", text).strip()) or "")
    labels = name.split(".")
    if len(labels) < 2 or not all(_DOMAIN_LABEL.fullmatch(label) for label in labels):
        raise InvalidRequestError(_BAD_DOMAIN)
    return name


@dataclass(frozen=True, slots=True)
class WebSearch:
    """What to search for. Once made it is valid: the query is normalized and counted, the domains are host names.

    Its repr leaves out the query and the domains, which say what a person is interested in (WEB-05).
    """

    query: str = field(repr=False)
    count: int = DEFAULT_RESULTS
    freshness: Freshness | None = None
    include_domains: tuple[str, ...] = field(default=(), repr=False)
    exclude_domains: tuple[str, ...] = field(default=(), repr=False)
    # Whether the mock may repeat the query in the pages it makes up: the page's route says yes. Off otherwise, since a
    # caller whose results a model reads must not get back an address the model wrote (AST-05).
    echo_query: bool = False

    def __post_init__(self) -> None:
        query = normalize_query(self.query) if len(self.query) <= MAX_RAW_QUERY_LENGTH else ""
        if not 1 <= len(query) <= MAX_QUERY_LENGTH:
            raise InvalidRequestError(f"A query has 1 to {MAX_QUERY_LENGTH} characters.")
        if not 1 <= self.count <= MAX_RESULTS:
            raise InvalidRequestError(f"Ask for 1 to {MAX_RESULTS} results.")
        if max(len(self.include_domains), len(self.exclude_domains)) > MAX_DOMAINS:
            raise InvalidRequestError(f"Give at most {MAX_DOMAINS} domains to include and {MAX_DOMAINS} to exclude.")
        object.__setattr__(self, "query", query)
        object.__setattr__(self, "include_domains", tuple(map(normalize_domain, self.include_domains)))
        object.__setattr__(self, "exclude_domains", tuple(map(normalize_domain, self.exclude_domains)))


# -- Text ----------------------------------------------------------------------------------------------------------

# Where a comment, a script or a style element starts.
_HIDDEN_START = re.compile(r"<!--|<(script|style)(?![a-z0-9-])", re.IGNORECASE)
_HIDDEN_END = {
    "": re.compile(r"-->"),
    "script": re.compile(r"</script(?![a-z0-9-])", re.IGNORECASE),
    "style": re.compile(r"</style(?![a-z0-9-])", re.IGNORECASE),
}


# The kinds of characters that show nothing when they stand alone: controls, format characters (the joiners and the
# directional marks among them), combining marks (the variation selectors among them) and spaces. The braille pattern
# without dots is a symbol that is blank.
_SHOWS_NOTHING = frozenset({"Cc", "Cf", "Mn", "Me", "Zs", "Zl", "Zp"})
_BLANK_BRAILLE = "\u2800"


def _shows_something(text: str) -> bool:
    return any(c != _BLANK_BRAILLE and unicodedata.category(c) not in _SHOWS_NOTHING for c in text)


# A tag that a cut splits: what follows it in the value closes it.
_CUT_TAG = re.compile(r"<[a-zA-Z/!?][^<>]*\Z")


def _without_hidden(text: str, *, cut: bool) -> str:
    """``text`` without its comments, scripts and style elements, content included. One that never ends is left as
    text, unless ``text`` was ``cut`` from a longer value: then its end may lie past the cut, and all that follows its
    start goes. In one pass: an end that is missing is looked for once."""
    kept: list[str] = []
    done = position = 0  # what is copied, and where the next start is looked for
    missing: set[str] = set()
    while start := _HIDDEN_START.search(text, position):
        element = (start[1] or "").lower()
        position = start.end()
        if element in missing:
            continue
        end = _HIDDEN_END[element].search(text, position)
        close = -1 if end is None else (end.end() if not element else text.find(">", end.end()) + 1)
        if close <= 0:
            if cut:
                return " ".join([*kept, text[done : start.start()]])
            missing.add(element)
            continue
        kept.append(text[done : start.start()])
        done = position = close
    kept.append(text[done:])
    return " ".join(kept)


# The tags of HTML. Only these are removed, so that "Vec<T>" or "a < b" stay as written.
_BLOCK_ELEMENTS = (
    "address|article|aside|blockquote|body|br|caption|dd|details|dialog|div|dl|dt|figcaption|figure|footer|form|"
    "h[1-6]|head|header|hr|html|li|main|menu|nav|ol|p|pre|section|summary|table|tbody|td|tfoot|th|thead|tr|ul"
)
_INLINE_ELEMENTS = (
    "a|abbr|acronym|b|bdi|bdo|big|button|center|cite|code|col|colgroup|data|del|dfn|em|embed|font|i|iframe|img|input|"
    "ins|kbd|label|legend|link|mark|meta|meter|noscript|object|optgroup|option|output|param|picture|progress|q|rp|"
    "rt|ruby|s|samp|script|select|small|source|span|strike|strong|style|sub|sup|svg|template|textarea|time|title|"
    "track|tt|u|var|video|wbr"
)
_TAG_END = r"(?![a-z0-9-])(?:\s[^<>]*)?/?>"
_BLOCK_TAG = re.compile(rf"</?(?:{_BLOCK_ELEMENTS}){_TAG_END}", re.IGNORECASE)
_INLINE_TAG = re.compile(rf"</?(?:{_INLINE_ELEMENTS}){_TAG_END}", re.IGNORECASE)


def plain_text(value: object, limit: int) -> str:
    """``value`` as plain text on one line, of at most ``limit`` characters (ending in an ellipsis where it was cut).

    HTML tags, comments and scripts go, entities are read, and then what hides or reorders text goes
    (``kernel.text.one_line``), so that writing it as an entity does not keep it. What reads like an entity after that
    stays as it is: the pages show text only. Text of which nothing can be seen is "".
    """
    if not isinstance(value, str):
        return ""
    read = limit * _TEXT_READ_FACTOR
    cut = len(value) > read
    text = _without_hidden(value[:read], cut=cut)
    if cut:
        text = _CUT_TAG.sub("", text)
    text = _INLINE_TAG.sub("", _BLOCK_TAG.sub(" ", text))
    # An entity with a number of thousands of digits, which Python refuses to read, stays as text.
    with contextlib.suppress(ValueError):
        text = html.unescape(text)
    # A joiner or a mark stays with what needs it (``one_line``), and with nothing else it is a name no one can see.
    return one_line(text, limit) if _shows_something(visible(text)) else ""


def parse_published(value: object) -> datetime | None:
    """The date in one of the providers' forms, in UTC: ISO 8601 (one without a zone is UTC) or RFC 2822.

    ``None`` for anything else: a date is never guessed.
    """
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_DATE_LENGTH:
        return None
    text = value.strip()
    try:
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            moment = parsedate_to_datetime(text)
        return moment.replace(tzinfo=moment.tzinfo or UTC).astimezone(UTC)
    except (OverflowError, TypeError, ValueError):  # not a date, or a year past the calendar
        return None


# -- Results -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SearchResult:
    """One page a search found. An adapter makes it with ``from_provider``, which cleans what the provider sent."""

    title: str
    url: str
    snippet: str
    site: str
    published_at: datetime | None = None

    def __post_init__(self) -> None:
        if web_address(self.url) != self.url:
            raise ValueError("a search result needs an http(s) address with a host and no credentials, in its one form")

    @classmethod
    def from_provider(cls, *, url: object, title: object, snippet: object, published: object) -> SearchResult | None:
        """The result made of what a provider sent, or ``None`` when its address cannot be shown."""
        address = web_address(url) if isinstance(url, str) else None
        if address is None:
            return None
        site = _without_www(urlsplit(address).hostname or "")
        return cls(
            title=plain_text(title, MAX_TITLE_LENGTH) or plain_text(site, MAX_TITLE_LENGTH),
            url=address,
            snippet=plain_text(snippet, MAX_SNIPPET_LENGTH),
            site=site,
            published_at=parse_published(published),
        )


# Query parameters that say where a click came from, not which page it is.
_TRACKING_PARAMETERS = frozenset({"gclid", "fbclid"})


def _is_tracking(parameter: str) -> bool:
    name = parameter.partition("=")[0].lower()
    return name.startswith("utm_") or name in _TRACKING_PARAMETERS


def dedupe_key(url: str) -> str:
    """What two addresses of one page share: the address, in its one form already (``SearchResult``), without its
    fragment and tracking parameters."""
    parts = urlsplit(url)
    query = "&".join(p for p in parts.query.split("&") if p and not _is_tracking(p))
    return urlunsplit(parts._replace(query=query, fragment=""))


def _within(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def filter_results(results: Iterable[SearchResult], search: WebSearch) -> tuple[SearchResult, ...]:
    """The results ``search`` asks for: its domain filters applied (a provider may lack one), without duplicates,
    and no more than ``count``. The first of two duplicates stays."""
    kept: dict[str, SearchResult] = {}
    for result in results:
        host = urlsplit(result.url).hostname or ""
        if any(_within(host, d) for d in search.exclude_domains):
            continue
        if search.include_domains and not any(_within(host, d) for d in search.include_domains):
            continue
        kept.setdefault(dedupe_key(result.url), result)
        if len(kept) == search.count:
            break
    return tuple(kept.values())

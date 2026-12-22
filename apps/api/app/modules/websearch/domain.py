"""Web search rules (WEB-02, WEB-04): what a search may ask for, and what of a provider's answer is kept.

What a provider returns is text from strangers. A result is kept only with an ``http(s)`` address that has a host and
no credentials, and its title and snippet become plain text of bounded length. Standard library and kernel only.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from urllib.parse import urlsplit

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError

# Anyone signed in may search: a search reads nothing of a tenant, and its cost is bounded by limits.
WEB_SEARCH_RUN = Permission("websearch:run", personal=True, org_roles=ALL_ROLES)

MAX_QUERY_LENGTH = 400
DEFAULT_RESULTS = 8
MAX_RESULTS = 20
MAX_DOMAINS = 10
MAX_TITLE_LENGTH = 300
MAX_SNIPPET_LENGTH = 1_000
# Longer than any address a page shows, and short enough that no answer is made large by one.
MAX_URL_LENGTH = 2_048
# What is read of a provider's title or snippet before it is cleaned, so that cleaning has a bounded cost.
_MAX_TEXT_READ = 20_000


class Freshness(StrEnum):
    """How recent a page must be. Each provider has its own words for these."""

    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


def normalize_query(text: str) -> str:
    """``text`` as it is searched: without control characters, composed (NFC), each run of whitespace one space."""
    kept = "".join(c for c in text if c.isspace() or unicodedata.category(c) not in ("Cc", "Cs"))
    return " ".join(unicodedata.normalize("NFC", kept).split())


_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD_DOMAIN = "A domain is a host name such as example.com, without a scheme, a path or a port."


def _ascii_host(host: str) -> str:
    """``host`` in its ASCII (IDNA) form, so that one name has one spelling; as it is if it has none."""
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        return host


def _without_www(host: str) -> str:
    return host[4:] if host.startswith("www.") and "." in host[4:] else host


def normalize_domain(text: str) -> str:
    """A host name to include or exclude: lower case, ASCII, without "www." or a final dot.

    A scheme, a path, a port, credentials or a wildcard is not a host name: refused, not guessed at.
    """
    name = unicodedata.normalize("NFC", text).strip().lower().removesuffix(".")
    try:
        name = name.encode("idna").decode("ascii")
    except UnicodeError:
        raise InvalidRequestError(_BAD_DOMAIN) from None
    name = _without_www(name)
    labels = name.split(".")
    if len(name) > 253 or len(labels) < 2 or not all(_DOMAIN_LABEL.fullmatch(label) for label in labels):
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

    def __post_init__(self) -> None:
        query = normalize_query(self.query)
        if not 1 <= len(query) <= MAX_QUERY_LENGTH:
            raise InvalidRequestError(f"A query has 1 to {MAX_QUERY_LENGTH} characters.")
        if not 1 <= self.count <= MAX_RESULTS:
            raise InvalidRequestError(f"Ask for 1 to {MAX_RESULTS} results.")
        if max(len(self.include_domains), len(self.exclude_domains)) > MAX_DOMAINS:
            raise InvalidRequestError(f"Give at most {MAX_DOMAINS} domains to include and {MAX_DOMAINS} to exclude.")
        object.__setattr__(self, "query", query)
        object.__setattr__(self, "include_domains", tuple(map(normalize_domain, self.include_domains)))
        object.__setattr__(self, "exclude_domains", tuple(map(normalize_domain, self.exclude_domains)))


# A host name or an IPv6 address, as ``urlsplit().hostname`` gives them: letters and digits of any script.
_HOST = re.compile(r"[\w.\-]+|[0-9a-f:.]+")


def web_url(value: object) -> str | None:
    """``value`` as a link that may be shown, or ``None``: ``http(s)``, with a host, without credentials.

    Spaces, backslashes and control or formatting characters are refused, since a browser and a parser may read them
    differently.
    """
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url or len(url) > MAX_URL_LENGTH:
        return None
    if any(c.isspace() or c == "\\" or unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in url):
        return None
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises for a port that is not a number from 0 to 65535
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or "@" in parts.netloc or not _HOST.fullmatch(parts.hostname or ""):
        return None
    return url


# -- Text ----------------------------------------------------------------------------------------------------------

# Elements whose tags and content are both dropped, and comments.
_HIDDEN = re.compile(r"<(script|style)\b[^<>]*>.*?</\1\s*>|<!--.*?-->", re.IGNORECASE | re.DOTALL)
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
# The marks, embeddings, overrides and isolates of bidirectional text: they reorder what is around them.
_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def plain_text(value: object, limit: int) -> str:
    """``value`` as plain text of at most ``limit`` characters (ending in an ellipsis where it was cut).

    HTML tags, comments and scripts go, entities are read, and no control or reordering character is left. What
    reads like an entity after that stays as it is: the pages show text only.
    """
    if not isinstance(value, str):
        return ""
    text = _HIDDEN.sub(" ", value[:_MAX_TEXT_READ])
    text = _INLINE_TAG.sub("", _BLOCK_TAG.sub(" ", text))
    text = "".join(
        c
        for c in html.unescape(text)
        if c.isspace() or (unicodedata.category(c) not in ("Cc", "Cs") and c not in _BIDI_CONTROLS)
    )
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def parse_published(value: object) -> datetime | None:
    """The date in one of the providers' forms, in UTC: ISO 8601 (one without a zone is UTC) or RFC 2822.

    ``None`` for anything else: a date is never guessed.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        try:
            moment = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
    try:
        return moment.replace(tzinfo=moment.tzinfo or UTC).astimezone(UTC)
    except (OverflowError, ValueError):  # a year at the edge of the calendar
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
        if web_url(self.url) != self.url:
            raise ValueError("a search result needs an http(s) address with a host and no credentials")

    @classmethod
    def from_provider(cls, *, url: object, title: object, snippet: object, published: object) -> SearchResult | None:
        """The result made of what a provider sent, or ``None`` when its address cannot be shown."""
        address = web_url(url)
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
    """What two addresses of one page share: the address without its fragment and tracking parameters, its scheme
    and host in lower case, and without a default port."""
    parts = urlsplit(url)
    default_port = {"http": 80, "https": 443}.get(parts.scheme)
    port = "" if parts.port in (None, default_port) else f":{parts.port}"
    query = "&".join(p for p in parts.query.split("&") if p and not _is_tracking(p))
    return f"{parts.scheme}://{_ascii_host(parts.hostname or '')}{port}{parts.path or '/'}?{query}"


def _within(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def filter_results(results: Iterable[SearchResult], search: WebSearch) -> tuple[SearchResult, ...]:
    """The results ``search`` asks for: its domain filters applied (a provider may lack one), without duplicates,
    and no more than ``count``. The first of two duplicates stays."""
    kept: dict[str, SearchResult] = {}
    for result in results:
        host = _ascii_host(urlsplit(result.url).hostname or "")
        if search.include_domains and not any(_within(host, d) for d in search.include_domains):
            continue
        if any(_within(host, d) for d in search.exclude_domains):
            continue
        kept.setdefault(dedupe_key(result.url), result)
        if len(kept) == search.count:
            break
    return tuple(kept.values())

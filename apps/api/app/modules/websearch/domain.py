"""Web search rules (WEB-02, WEB-04): what a search may ask for, and what of a provider's answer is kept.

What a provider returns is text from strangers. A result is kept only with an ``http(s)`` address that has a host and
no credentials, and its title and snippet become plain text of bounded length. Standard library and kernel only.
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
from urllib.parse import urlsplit

import idna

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


# -- What a reader cannot see --------------------------------------------------------------------------------------

# The two joiners, which Persian and Indic words and emoji sequences need.
_JOINERS = re.compile("[\u200c\u200d]+")


def _is_invisible(c: str) -> bool:
    """Whether ``c`` shows nothing, or changes how what is around it reads: a control, a surrogate or a format
    character (the joiners apart), and the whole tag and supplementary variation selector blocks, which carry text a
    person cannot see and a model reads."""
    if "\U000e0000" <= c <= "\U000e01ef":
        return True
    return unicodedata.category(c) in ("Cc", "Cf", "Cs") and c not in "\u200c\u200d"


def _visible(text: str) -> str:
    """``text`` without what a reader cannot see. Whitespace stays, for the caller to collapse. A run of joiners is
    one, and a joiner next to an ASCII character goes: no script needs it there, and it could carry a message."""
    kept = "".join(c for c in text if c.isspace() or not _is_invisible(c))

    def joiner(run: re.Match[str]) -> str:
        before = kept[run.start() - 1] if run.start() else " "
        after = kept[run.end()] if run.end() < len(kept) else " "
        return "" if before.isascii() or after.isascii() else run[0][0]

    return _JOINERS.sub(joiner, kept)


def normalize_query(text: str) -> str:
    """``text`` as it is searched: without control or invisible characters, composed (NFC), each run of whitespace
    one space."""
    return " ".join(unicodedata.normalize("NFC", _visible(text)).split())


_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD_DOMAIN = "A domain is a host name such as example.com, without a scheme, a path or a port."


def canonical_host(host: str) -> str | None:
    """The one spelling of a host name, by which filters and duplicates compare: the ASCII name a browser would open
    (UTS 46, non-transitional), in lower case, without a final dot. An ASCII name is that name already, and an IPv6
    address is kept. ``None`` for a name without one: an empty or impossible label, or a character IDNA refuses."""
    if ":" in host:
        return host.lower()
    if host.isascii():
        name = host.lower()
    else:
        try:
            name = idna.encode(host, uts46=True, transitional=False).decode("ascii")
        except idna.IDNAError:
            return None
    name = name.removesuffix(".")
    return name if all(0 < len(label) <= 63 for label in name.split(".")) else None


def _without_www(host: str) -> str:
    return host[4:] if host.startswith("www.") and "." in host[4:] else host


def normalize_domain(text: str) -> str:
    """A host name to include or exclude: lower case, ASCII, without "www." or a final dot.

    A scheme, a path, a port, credentials or a wildcard is not a host name: refused, not guessed at.
    """
    if len(text) > MAX_RAW_DOMAIN_LENGTH:
        raise InvalidRequestError(_BAD_DOMAIN)
    canonical = canonical_host(unicodedata.normalize("NFC", text).strip())
    if canonical is None:
        raise InvalidRequestError(_BAD_DOMAIN)
    name = _without_www(canonical)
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


# What no host name holds (the WHATWG URL standard's forbidden code points), and the joiners, which show nothing.
_NOT_IN_A_HOST = re.compile("[\\x00-\\x20#%/:<>?@\\[\\]\\\\^|\"'`{}\u200c\u200d\\x7f]")
_IPV6 = re.compile(r"[0-9a-fA-F:.]+")


def _host_of(url: str) -> str:
    """The host as the address writes it, without the port. ``urlsplit().hostname`` lower-cases it, which makes a
    final sigma of a capital one at the end of a name: another name than the browser opens."""
    netloc = urlsplit(url).netloc
    if netloc.startswith("["):
        return netloc[1:].partition("]")[0]
    return netloc.partition(":")[0]


def _is_host(host: str) -> bool:
    if ":" in host:
        return _IPV6.fullmatch(host) is not None
    if not host or _NOT_IN_A_HOST.search(host):
        return False
    labels = host.removesuffix(".").split(".")
    return all(labels) and (not host.isascii() or max(map(len, labels)) <= 63)


def web_url(value: object) -> str | None:
    """``value`` as a link that may be shown, or ``None``: ``http(s)``, with a host, without credentials.

    Spaces, backslashes and control or invisible characters are refused, since a browser and a parser may read them
    differently. The joiners are part of some words, so a path may hold them; a host may not.
    """
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url or len(url) > MAX_URL_LENGTH:
        return None
    if any(c.isspace() or c == "\\" or _is_invisible(c) for c in url):
        return None
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises for a port that is not a number from 0 to 65535
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or "@" in parts.netloc or not _is_host(_host_of(url)):
        return None
    return url


# -- Text ----------------------------------------------------------------------------------------------------------

# Where a comment, a script or a style element starts.
_HIDDEN_START = re.compile(r"<!--|<(script|style)(?![a-z0-9-])", re.IGNORECASE)
_HIDDEN_END = {
    "": re.compile(r"-->"),
    "script": re.compile(r"</script(?![a-z0-9-])", re.IGNORECASE),
    "style": re.compile(r"</style(?![a-z0-9-])", re.IGNORECASE),
}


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
    """``value`` as plain text of at most ``limit`` characters (ending in an ellipsis where it was cut).

    HTML tags, comments and scripts go, entities are read, and nothing invisible is left (``_visible``). What reads
    like an entity after that stays as it is: the pages show text only.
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
    text = " ".join(_visible(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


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
        if web_url(self.url) != self.url:
            raise ValueError("a search result needs an http(s) address with a host and no credentials")

    @classmethod
    def from_provider(cls, *, url: object, title: object, snippet: object, published: object) -> SearchResult | None:
        """The result made of what a provider sent, or ``None`` when its address cannot be shown."""
        address = web_url(url)
        if address is None:
            return None
        site = _without_www("".join(c.lower() for c in _host_of(address)).removesuffix("."))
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
    host = _host_of(url)
    return f"{parts.scheme}://{canonical_host(host) or host}{port}{parts.path or '/'}?{query}"


def _within(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def filter_results(results: Iterable[SearchResult], search: WebSearch) -> tuple[SearchResult, ...]:
    """The results ``search`` asks for: its domain filters applied (a provider may lack one), without duplicates,
    and no more than ``count``. The first of two duplicates stays. A filtered search leaves out a result whose host
    has no canonical name: it is neither known to be included nor known not to be excluded."""
    filtered = search.include_domains or search.exclude_domains
    kept: dict[str, SearchResult] = {}
    for result in results:
        if filtered:
            host = canonical_host(_host_of(result.url))
            if host is None or any(_within(host, d) for d in search.exclude_domains):
                continue
            if search.include_domains and not any(_within(host, d) for d in search.include_domains):
                continue
        kept.setdefault(dedupe_key(result.url), result)
        if len(kept) == search.count:
            break
    return tuple(kept.values())

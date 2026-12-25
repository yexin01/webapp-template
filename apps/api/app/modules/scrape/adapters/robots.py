"""``robots.txt`` (RFC 9309, SCR-03): the rules a site gives about what may be read, fetched, parsed and kept.

A site that answers ``4xx`` has no rules, so everything may be read. A site whose server fails to say what its rules
are (``5xx``, any other answer, or none at all) is not read. The rules of a site are kept for ten minutes, in this
process only.
"""

from __future__ import annotations

import re
import string
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import quote, urlsplit

from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.kernel.infrastructure.public_http import BeforeRequest, PublicHttp

MAX_ROBOTS_BYTES = 512_000  # 500 KiB, the least RFC 9309 asks a reader to take
CACHE_SECONDS = 600
_MAX_SITES = 256
_DISALLOWED = "The site's rules (robots.txt) do not allow this page to be read."
_NO_RULES = "The site did not give its rules (robots.txt), so the page was not read. Try again later."
_PRODUCT = re.compile(r"[A-Za-z_-]*")
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")
# The line ends of RFC 9309. ``str.splitlines`` knows more of them, and would read the rest of a comment as a rule.
_LINE_END = re.compile(r"\r\n?|\n")


@dataclass(frozen=True, slots=True)
class _Rule:
    allow: bool
    # The pattern cut at its ``*``: a match finds each piece after the one before, so that a pattern of any number of
    # stars costs no more than the path it is compared with.
    pieces: tuple[str, ...]
    anchored: bool  # it ended with ``$``
    length: int

    def matches(self, path: str) -> bool:
        first, *rest = self.pieces
        if not path.startswith(first):
            return False
        position = len(first)
        if not rest:
            return not self.anchored or position == len(path)
        *middle, last = rest
        for piece in middle:
            found = path.find(piece, position)
            if found < 0:
                return False
            position = found + len(piece)
        if self.anchored:
            return len(path) - len(last) >= position and path.endswith(last)
        return path.find(last, position) >= 0


@dataclass(frozen=True, slots=True)
class Rules:
    """The rules of one site for one crawler, and the sitemaps the site names."""

    rules: tuple[_Rule, ...] = ()
    sitemaps: tuple[str, ...] = ()

    def allows(self, target: str) -> bool:
        """Whether the path and query of an address may be read: the longest rule that matches decides."""
        path = _as_text(_one_form(target))
        if path == "/robots.txt":
            return True
        # The longest wins, and ``True`` sorts after ``False``: of two equally long rules the one that allows wins.
        matching = [(rule.length, rule.allow) for rule in self.rules if rule.matches(path)]
        return not matching or max(matching)[1]


def parse_robots(content: bytes, product: str, *, truncated: bool = False) -> Rules:
    """The rules for ``product``: those of the groups that name it, else those of the groups for everyone."""
    if truncated:
        # The last line may be half of what the site wrote.
        content = content[: max(content.rfind(b"\n"), content.rfind(b"\r")) + 1]
    product = product.lower()
    ours: list[_Rule] = []
    everyones: list[_Rule] = []
    sitemaps: list[str] = []
    named = False  # some group names the product, even if it has no rule
    # Whom the group being read is for: one look for each name, however many a group has.
    group_is_ours = group_is_everyones = in_rules = False
    for line in _LINE_END.split(content.decode("utf-8", errors="replace").removeprefix("\ufeff")):
        key, colon, value = line.split("#", 1)[0].partition(":")
        if not colon:
            continue
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if in_rules:
                group_is_ours = group_is_everyones = in_rules = False
            name = "*" if value.split()[:1] == ["*"] else _product_token(value)
            group_is_ours = group_is_ours or name == product
            group_is_everyones = group_is_everyones or name == "*"
            named = named or name == product
        elif key in ("allow", "disallow"):
            in_rules = True
            rule = _rule(key == "allow", value)
            if rule is None:
                continue
            if group_is_ours:
                ours.append(rule)
            if group_is_everyones:
                everyones.append(rule)
        elif key == "sitemap" and value:
            sitemaps.append(value)  # any other record neither ends a group nor belongs to one
    return Rules(tuple(ours if named else everyones), tuple(sitemaps))


def _product_token(value: str) -> str:
    """The name a ``User-agent`` line gives: its letters, ``-`` and ``_`` up to the first other character."""
    found = _PRODUCT.match(value)
    return found[0].lower() if found else ""


def _rule(allow: bool, pattern: str) -> _Rule | None:
    if not pattern.startswith(("/", "*")):
        return None  # an empty rule rules nothing out, and what is not a path matches none
    pattern = _one_form(pattern)
    anchored = pattern.endswith("$")
    pieces = tuple(_as_text(piece) for piece in pattern.removesuffix("$").split("*"))
    return _Rule(allow, pieces, anchored, len("*".join(pieces)) + anchored)


def _one_form(text: str) -> str:
    """One spelling for a path: escapes of letters, digits and ``-._~`` undone, the others in upper case."""

    def one(found: re.Match[str]) -> str:
        character = chr(int(found[1], 16))
        return character if character in _UNRESERVED else f"%{found[1].upper()}"

    return quote(_ESCAPE.sub(one, text), safe="!$%&'()*+,-./:;=?@_~")


def _as_text(text: str) -> str:
    """``*`` and ``$`` where they are the characters themselves, escaped, as a rule writes them (RFC 9309 §2.2.3).

    In an address they always are; in a rule they are wherever they are no wildcard and do not end it.
    """
    return text.replace("*", "%2A").replace("$", "%24")


class Robots:
    """The rules of the sites this process asks for. Safe to use from several threads."""

    # The files' own sizes: what a parsed rule costs in memory grows with them.
    MAX_REMEMBERED_BYTES: ClassVar[int] = 4_000_000

    def __init__(self, http: PublicHttp, product: str, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._http = http
        self._product = product
        self._clock = clock
        self._lock = threading.Lock()
        self._sites: OrderedDict[str, tuple[float, int, Rules]] = OrderedDict()
        self.remembered_bytes = 0

    def require_allowed(
        self, url: str, *, deadline_seconds: float, before_request: BeforeRequest | None = None
    ) -> None:
        """Raise unless the rules of the site at ``url``, an address in its requested form, allow it.

        ``before_request`` is called before each request made for the rules, as ``PublicHttp.get`` calls it.
        """
        parts = urlsplit(url)
        site = f"{parts.scheme}://{parts.netloc}"
        rules = self.rules(site, deadline_seconds=deadline_seconds, before_request=before_request)
        if not rules.allows(parts.path + (f"?{parts.query}" if parts.query else "")):
            raise InvalidRequestError(_DISALLOWED)

    def rules(self, site: str, *, deadline_seconds: float, before_request: BeforeRequest | None = None) -> Rules:
        """The rules of ``site`` (scheme and host), from memory or from the site."""
        with self._lock:
            known = self._sites.get(site)
            if known is not None and known[0] > self._clock():
                return known[2]
        rules, size = self._fetch(site, deadline_seconds, before_request)
        self._remember(site, size, rules)
        return rules

    def _fetch(self, site: str, deadline_seconds: float, before_request: BeforeRequest | None) -> tuple[Rules, int]:
        page = self._http.get(
            f"{site}/robots.txt",
            accept="text/plain,*/*;q=0.1",
            max_bytes=MAX_ROBOTS_BYTES,
            deadline_seconds=deadline_seconds,
            before_request=before_request,
        )
        if 400 <= page.status < 500:
            return Rules(), 0
        if not 200 <= page.status < 300:
            raise DependencyUnavailableError(_NO_RULES)
        return parse_robots(page.body, self._product, truncated=page.truncated), len(page.body)

    def _remember(self, site: str, size: int, rules: Rules) -> None:
        with self._lock:
            if (before := self._sites.pop(site, None)) is not None:
                self.remembered_bytes -= before[1]
            self._sites[site] = (self._clock() + CACHE_SECONDS, size, rules)
            self.remembered_bytes += size
            while len(self._sites) > _MAX_SITES or self.remembered_bytes > self.MAX_REMEMBERED_BYTES:
                _oldest, (_until, forgotten, _rules) = self._sites.popitem(last=False)
                self.remembered_bytes -= forgotten

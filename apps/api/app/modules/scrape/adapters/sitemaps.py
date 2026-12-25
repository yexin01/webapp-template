"""The pages a site names (SCR-06): those of its sitemaps (the ones ``robots.txt`` names, else ``/sitemap.xml``),
else those its start page links to. Always the same host, at most 200, and every request goes through the direct
reader: a public address, within the site's rules, before one deadline, and one of at most 20 of the listing.
"""

from __future__ import annotations

import contextlib
import time
import zlib
from collections import deque
from collections.abc import Iterable
from urllib.parse import urlsplit
from xml.parsers import expat

from app.kernel.errors import DomainError, InvalidRequestError
from app.modules.scrape.adapters.direct import ACCEPT, DirectReader
from app.modules.scrape.adapters.markdown import read_html
from app.modules.scrape.domain import MAX_SITE_PAGES, PageSource, SitePages

MAX_SITEMAPS = 10  # documents read for one listing, the index included
# Of one listing, robots.txt and every hop of a redirect included: a site decides how many each of its addresses takes.
MAX_REQUESTS = 20
_TOO_MANY = "Listing the pages of this site takes too many requests."
_SITEMAP_ACCEPT = "application/xml,text/xml,*/*;q=0.1"
_NAMESPACE = "http://www.sitemaps.org/schemas/sitemap/0.9"
_MAX_ADDRESS = 2_048
_MAX_DEPTH = 10  # a sitemap is three elements deep, and extensions a few more
_CHECKS_PER_LOOK = 256  # addresses checked between two looks at the clock


class _NoRequestsLeftError(Exception):
    """The listing has made as many requests as it may."""


class _Requests:
    """The requests one listing may still make: ``count`` of ``DirectReader``."""

    def __init__(self) -> None:
        self._left = MAX_REQUESTS

    def __call__(self, _address: str, _seconds_left: float) -> None:
        if self._left == 0:
            raise _NoRequestsLeftError
        self._left -= 1


class SiteReader:
    def __init__(self, reader: DirectReader) -> None:
        self._reader = reader

    def check_url(self, url: str) -> str:
        return self._reader.check_url(url)

    def list_pages(self, url: str) -> SitePages:
        deadline = time.monotonic() + self._reader.timeout_seconds
        count = _Requests()
        try:
            start = self._reader.fetch(url, accept=ACCEPT, deadline=deadline, count=count)
        except _NoRequestsLeftError:
            raise InvalidRequestError(_TOO_MANY) from None
        site = urlsplit(start.url)
        host = site.hostname
        found, more = self._from_sitemaps(f"{site.scheme}://{site.netloc}", host, deadline, count)
        source = PageSource.SITEMAP
        if not found:
            html = start.body.decode("utf-8", errors="replace")  # only the addresses are read from it
            document = read_html(html, start.url, deadline=deadline)
            found, left_out = self._own((link.url for link in document.links), host, deadline)
            more = more or left_out or document.truncated or start.truncated
            source = PageSource.LINKS
        return SitePages(url, source, tuple(found), more)

    def _from_sitemaps(self, site: str, host: str | None, deadline: float, count: _Requests) -> tuple[list[str], bool]:
        """The pages the sitemaps of ``site`` name, and whether there are more than were listed or read."""
        try:
            rules = self._reader.rules(site, deadline=deadline, count=count)
        except _NoRequestsLeftError:
            return [], True
        waiting = deque(self._own(rules.sitemaps or (f"{site}/sitemap.xml",), host, deadline)[0])
        seen = set(waiting)
        pages: dict[str, None] = {}
        read, more = 0, False
        short = False  # a sitemap was longer than what is read of one: it names more than was found in it
        while waiting and len(pages) <= MAX_SITE_PAGES and not more:
            if read == MAX_SITEMAPS or time.monotonic() >= deadline:
                return list(pages)[:MAX_SITE_PAGES], True
            read += 1
            try:
                address = waiting.popleft()
                page = self._reader.fetch(address, accept=_SITEMAP_ACCEPT, deadline=deadline, host=host, count=count)
            except _NoRequestsLeftError:
                more = True
                break
            except DomainError:
                continue  # a sitemap that cannot be read, or that leads to another host, names nothing
            document, cut = _unpacked(page.body, self._reader.max_bytes)
            short = short or cut or page.truncated
            addresses, others = _locations(document)
            own, more = self._own(addresses, host, deadline)
            pages.update(dict.fromkeys(own))
            for other in self._own(others, host, deadline)[0]:
                if other not in seen:
                    seen.add(other)
                    waiting.append(other)
        # Past the deadline some addresses may have been passed over, so the list is not known to be whole.
        more = more or short or len(pages) > MAX_SITE_PAGES or time.monotonic() >= deadline
        return list(pages)[:MAX_SITE_PAGES], more

    def _own(self, addresses: Iterable[str], host: str | None, deadline: float) -> tuple[list[str], bool]:
        """Of ``addresses``, those of web pages on ``host``, once each; and whether some were left out: more than can
        be kept, or the deadline passed. A sitemap can name a hundred thousand."""
        kept: dict[str, None] = {}
        for count, address in enumerate(addresses):
            if count % _CHECKS_PER_LOOK == 0 and time.monotonic() >= deadline:
                return list(kept), True
            try:
                normalized = self._reader.check_url(address)
            except InvalidRequestError:
                continue
            if urlsplit(normalized).hostname == host:
                kept[normalized] = None
                if len(kept) > MAX_SITE_PAGES:
                    return list(kept)[:MAX_SITE_PAGES], True
        return list(kept), False


def _unpacked(body: bytes, limit: int) -> tuple[bytes, bool]:
    """A sitemap sent as a ``.gz`` file, unpacked, no further than ``limit`` bytes; and whether it was cut there."""
    if not body.startswith(b"\x1f\x8b"):
        return body, False
    unpacker = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        document = unpacker.decompress(body, limit)
    except zlib.error:
        return b"", False
    return document, not unpacker.eof


class _NotASitemapError(Exception):
    pass


def _locations(document: bytes) -> tuple[list[str], list[str]]:
    """The pages and the further sitemaps a sitemap names; what was read before it broke off counts."""
    pages: list[str] = []
    sitemaps: list[str] = []
    path: list[str] = []
    text: list[str] = []
    size = 0

    def start(name: str, _attributes: object) -> None:
        nonlocal size
        namespace, _, local = name.rpartition(" ")
        path.append(local if namespace in ("", _NAMESPACE) else "")
        text.clear()
        size = 0
        if len(path) > _MAX_DEPTH:
            raise _NotASitemapError

    def data(piece: str) -> None:
        nonlocal size
        size += len(piece)
        if size <= _MAX_ADDRESS:
            text.append(piece)

    def end(_name: str) -> None:
        tail = path[-2:]
        if tail == ["url", "loc"] or tail == ["sitemap", "loc"]:
            address = "".join(text).strip()
            if address and size <= _MAX_ADDRESS:
                (pages if tail[0] == "url" else sitemaps).append(address)
        path.pop()
        text.clear()

    def refuse(*_declaration: object) -> None:
        raise _NotASitemapError  # a document type can declare entities that grow without limit

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartElementHandler = start
    parser.CharacterDataHandler = data
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = refuse
    # The last two are an encoding the parser cannot use (``Shift_JIS``, ``utf-32``, a name it does not know): the
    # document is then no sitemap it can read, like any other that breaks off.
    with contextlib.suppress(expat.ExpatError, _NotASitemapError, ValueError, LookupError):
        parser.Parse(document, True)
    return pages, sitemaps

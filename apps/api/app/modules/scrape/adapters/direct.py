"""The ``direct`` provider: the API reads the page itself, through ``PublicHttp``, as far as its HTML goes. A page
that draws itself with scripts needs the ``firecrawl`` provider.

Every request, the first and each redirect, is one the site's ``robots.txt`` allows (SCR-03), and all of them
together, the rules included, finish within one deadline (SCR-02).
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

from app.kernel.errors import InvalidRequestError
from app.kernel.infrastructure.public_http import BeforeRequest, Page, PublicHttp
from app.modules.scrape.adapters.markdown import Document, fenced_text, read_html
from app.modules.scrape.adapters.robots import Robots, Rules
from app.modules.scrape.domain import NoPageError, PageContent, SiteFailedError

ACCEPT = "text/html,application/xhtml+xml,text/plain;q=0.9"
_HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_NOT_TEXT = "This address holds no web page: only HTML and text are read."
# How files that are not text begin, whatever the site calls them.
_SIGNATURES = (b"%PDF-", b"\x89PNG", b"GIF87a", b"GIF89a", b"\xff\xd8\xff", b"PK\x03\x04", b"\x1f\x8b", b"\x7fELF")
_BYTE_ORDER_MARKS = ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))
_HEADER_CHARSET = re.compile(r"""(?i);\s*charset\s*=\s*["']?([^"';,\s]+)""")
_COMMENT = re.compile(rb"<!--.*?(?:-->|\Z)", re.DOTALL)
# Run over the first _PRESCAN bytes only: on a longer text of unended "<meta" its work would grow with the square.
_META_CHARSET = re.compile(rb"""(?i)<meta[^>]*?\bcharset\s*=\s*["']?\s*([A-Za-z0-9_:.+-]{1,40})""")
_PRESCAN = 4_096


def _labels(codec: str, names: str) -> dict[str, str]:
    return dict.fromkeys(names.split(), codec)


# The names a page or a site may give its character set, and the codec that reads it: as browsers do (the WHATWG
# encoding standard), which read "iso-8859-1" and "ascii" as windows-1252.
_CHARSETS: dict[str, str] = {
    **_labels("utf-8", "utf-8 utf8 unicode-1-1-utf-8"),
    **_labels("cp1252", "windows-1252 cp1252 x-cp1252 iso-8859-1 iso8859-1 iso_8859-1 latin1 l1 ascii us-ascii"),
    **{f"iso-8859-{n}": f"iso8859-{n}" for n in (2, 3, 4, 5, 6, 7, 8, 10, 13, 14, 15, 16)},
    **{f"windows-125{n}": f"cp125{n}" for n in (0, 1, 3, 4, 5, 6, 7, 8)},
    **_labels("cp1254", "iso-8859-9 latin5"),
    **_labels("cp874", "windows-874 tis-620 iso-8859-11"),
    **_labels("koi8-r", "koi8-r koi8 koi"),
    **_labels("koi8-u", "koi8-u koi8-ru"),
    **_labels("gb18030", "gb18030 gbk x-gbk gb2312 gb_2312-80 chinese"),
    **_labels("big5hkscs", "big5 big5-hkscs cn-big5 x-x-big5"),
    **_labels("cp932", "shift_jis shift-jis sjis x-sjis ms932 ms_kanji windows-31j"),
    **_labels("euc_jp", "euc-jp x-euc-jp"),
    **_labels("iso2022_jp", "iso-2022-jp"),
    **_labels("cp949", "euc-kr windows-949 ks_c_5601-1987"),
    **_labels("utf-16-le", "utf-16 utf-16le"),
    **_labels("utf-16-be", "utf-16be"),
    **_labels("mac-roman", "macintosh x-mac-roman"),
}


class DirectReader:
    def __init__(self, http: PublicHttp, robots: Robots, *, max_bytes: int, timeout_seconds: float) -> None:
        self._http = http
        self._robots = robots
        self.max_bytes = max_bytes
        self.timeout_seconds = timeout_seconds

    def check_url(self, url: str) -> str:
        return self._http.normalize_url(url)

    def fetch(
        self,
        url: str,
        *,
        accept: str,
        deadline: float,
        host: str | None = None,
        count: BeforeRequest | None = None,
    ) -> Page:
        """A successful answer for ``url``, within the site's rules, by ``deadline`` (``time.monotonic``).

        Where ``host`` is given, a redirect to another one is not followed. ``count`` is called before every request
        that is made, those for ``robots.txt`` included, and stops it by raising.
        """

        def before(address: str, seconds: float) -> None:
            if host is not None and urlsplit(address).hostname != host:
                raise InvalidRequestError("The address redirects to another host.")
            self._robots.require_allowed(address, deadline_seconds=seconds, before_request=count)
            if count is not None:
                count(address, seconds)

        page = self._http.get(
            url,
            accept=accept,
            max_bytes=self.max_bytes,
            deadline_seconds=deadline - time.monotonic(),
            before_request=before,
        )
        require_success(page.status)
        return page

    def rules(self, site: str, *, deadline: float, count: BeforeRequest | None = None) -> Rules:
        """The ``robots.txt`` rules of ``site`` (scheme and host)."""
        return self._robots.rules(site, deadline_seconds=deadline - time.monotonic(), before_request=count)

    def read(self, url: str) -> PageContent:
        deadline = time.monotonic() + self.timeout_seconds  # over the fetch and the reading of what came
        page = self.fetch(url, accept=ACCEPT, deadline=deadline)
        document = _document(page, url, deadline)
        return PageContent(
            final_url=page.url,
            title=document.title,
            description=document.description,
            language=document.language,
            markdown=document.markdown,
            links=document.links,
            truncated=document.truncated or page.truncated,
            # A body cut at the byte limit was not all seen: it is not known to hold no text.
            needs_javascript=document.needs_javascript and not page.truncated,
            status=page.status,
            received=len(page.body),
        )

    def close(self) -> None:
        """Nothing is held open between reads."""


def require_success(status: int) -> None:
    """Raise unless a site's status is a success."""
    if 200 <= status < 300:
        return
    if status in (404, 410):
        raise NoPageError("The site has no page at this address.", status)
    if status in (401, 403):
        raise NoPageError("The site refuses to give this page.", status)
    if 400 <= status < 500 and status not in (408, 425, 429):
        raise NoPageError("The site did not accept the request for this page.", status)
    raise SiteFailedError("The site could not give the page just now. Try again later.", status)


def media_type(content_type: str) -> str:
    """The type a ``Content-Type`` names, without its parameters; of a header that was sent twice, the first."""
    return content_type.split(";", 1)[0].split(",", 1)[0].strip().lower()


def is_text_type(content_type: str) -> bool:
    """Whether a ``Content-Type`` is of HTML or text; an empty one is left to what the body holds."""
    named = media_type(content_type)
    return not named or named in _HTML_TYPES or named.startswith("text/")


def is_page(content_type: str, text: str) -> bool:
    """Whether a text is read as a page: HTML, or of no type said and begun as HTML is. Any other is shown as one block
    of code, so that nothing in it is markup (SCR-07)."""
    named = media_type(content_type)
    return named in _HTML_TYPES or (not named and text.lstrip().startswith("<"))


def _document(page: Page, asked: str, deadline: float) -> Document:
    content_type = page.headers.get("content-type", "")
    if not is_text_type(content_type):
        raise NoPageError(_NOT_TEXT, page.status)
    marked = page.body.startswith((b"\xff\xfe", b"\xfe\xff"))  # UTF-16 is full of zero bytes and still text
    if page.body.startswith(_SIGNATURES) or (not marked and b"\x00" in page.body[:_PRESCAN]):
        raise NoPageError(_NOT_TEXT, page.status)
    text = _decode(page)
    if is_page(content_type, text):
        return read_html(text, page.url, asked=asked, deadline=deadline)
    markdown, truncated = fenced_text(text)
    return Document("", "", "", markdown, (), truncated, needs_javascript=False)


def _decode(page: Page) -> str:
    """The body as text: by its byte order mark, else what the header says, else what the page says, else UTF-8."""
    body = page.body
    for mark, marked in _BYTE_ORDER_MARKS:
        if body.startswith(mark):
            return body[len(mark) :].decode(marked, errors="replace")
    declared = _HEADER_CHARSET.search(page.headers.get("content-type", ""))
    codec = _CHARSETS.get(declared[1].lower()) if declared else None
    if codec is None and (found := _META_CHARSET.search(_COMMENT.sub(b"", body[:_PRESCAN]))):
        codec = _CHARSETS.get(found[1].decode("ascii").lower())
        if codec and codec.startswith("utf-16"):
            codec = "utf-8"  # a page whose words can be read this far is not UTF-16
    return body.decode(codec or "utf-8", errors="replace")

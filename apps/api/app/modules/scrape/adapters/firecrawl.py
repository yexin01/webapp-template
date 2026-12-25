"""The ``firecrawl`` provider: Firecrawl loads the page in a browser of its own and gives its HTML, so a page that
draws itself with scripts is read too. The Markdown is written here, by the pack's own converter, as for a page the API
fetched itself: Firecrawl's Markdown is not asked for, so what a page holds cannot become markup by way of it. A text
file is one block of code here too, chosen by the content type the answer names.

From Firecrawl's documentation and public source (read 2026-12-22; never exercised against an account here): ``POST
https://api.firecrawl.dev/v2/scrape`` with ``Authorization: Bearer fc-...``; ``formats`` asks for the page's cleaned
HTML (scripts, styles and ``head`` removed, addresses made absolute) and its links. A scrape is one credit, HTML
included: its page on credits says "Scrape 1 credit / page ... markdown, HTML", with more only for options this adapter
does not ask for. ``maxAge: 0`` asks for a fresh page instead of a copy up to two days old, and ``storeInCache: false``
keeps it out of Firecrawl's cache, not out of its activity logs. ``parsers`` asks for at most one page of a PDF, which
is then refused by its content type: an empty list would answer the whole file and bill it by the page. The answer is
``{"success": true, "data": {"html", "links", "metadata": {"title", "description", "language", "statusCode",
"contentType", "url"}}}``. A failure carries a ``code``, also under status 200; ``401`` is a bad key, ``402`` an account
without credit, ``429`` and ``503`` have a ``Retry-After`` where Firecrawl can give one.

Whose failure it was is told by the class of the error: ``ProviderUnavailableError`` where Firecrawl cannot answer just
now, and another error where the page is the matter. Our time running out while Firecrawl works on a page counts as the
page's: a page can take longer than one read has every time, and whoever stops their work when the provider is down
would stop at that page each time they came to it. A Firecrawl that hangs is then told as pages that are too slow.

The address is checked as ``PublicHttp`` checks it, and against the site's ``robots.txt``, before it is handed over
(SCR-01, SCR-03). Firecrawl follows redirects on its own network, so the address the page ended up at is checked the
same way before anything of it is answered. A scrape is billed, so only a request Firecrawl provably did not accept is
repeated, at most twice; all of it shares one deadline. No log line holds the key or the address.
"""

from __future__ import annotations

import json
import logging
import math
import random
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.kernel.infrastructure.public_http import PublicHttp
from app.kernel.text import one_line
from app.kernel.web_address import web_address
from app.modules.scrape.adapters.direct import is_page, is_text_type, require_success
from app.modules.scrape.adapters.markdown import fenced_text, language_tag, read_html
from app.modules.scrape.adapters.robots import Robots
from app.modules.scrape.domain import (
    MAX_LINKS,
    Link,
    NoPageError,
    PageContent,
    ProviderUnavailableError,
    SiteFailedError,
)

logger = logging.getLogger(__name__)

FIRECRAWL_API = "https://api.firecrawl.dev"
MAX_ANSWER_BYTES = 8_000_000  # the HTML, the links and the metadata of one page, as JSON
_MAX_RETRIES = 2
_MAX_BACKOFF_SECONDS = 5.0
_LINKS_LOOKED_AT = 20 * MAX_LINKS  # the page decides what its links are
_UNAVAILABLE = "Firecrawl is not available just now. Try again later."
_NOT_TEXT = "This address holds no web page: only HTML and text are read."
_TOO_LARGE = "This page is too large to read."
_NOT_READ = "Firecrawl does not read this address."
# Firecrawl answers addresses of these sites with data brokers' records, at 5 to 40 credits, instead of reading the page
# (its page on credits, read 2026-12-22), and no field of a request turns that off: they are never handed over.
_ANSWERED_BY_DATA_BROKERS = ("linkedin.com", "instagram.com", "tiktok.com", "x.com", "twitter.com")
# The codes of an answer that say the site's page failed, not Firecrawl.
_SITE_FAILURES = frozenset(
    {"SCRAPE_SITE_ERROR", "SCRAPE_SSL_ERROR", "SCRAPE_ALL_ENGINES_FAILED", "SCRAPE_DNS_RESOLUTION_ERROR"}
)
# Not a secret: the system's source needs no seed, and a retry's spread has no use for a reproducible one.
_RANDOM = random.SystemRandom()


def _equal_jitter(delay: float) -> float:
    return _RANDOM.uniform(delay / 2, delay)


class FirecrawlReader:
    def __init__(
        self,
        *,
        api_key: str,
        http: PublicHttp,
        robots: Robots,
        timeout_seconds: float,
        base_url: str = FIRECRAWL_API,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = _equal_jitter,
    ) -> None:
        self._http = http
        self._robots = robots
        self._timeout = timeout_seconds
        self._sleep = sleep
        self._jitter = jitter
        self._client = httpx.Client(
            base_url=base_url,
            # Uncompressed, so that the bound on what is read holds for what is held in memory.
            headers={"Authorization": f"Bearer {api_key}", "Accept-Encoding": "identity"},
            follow_redirects=False,
        )

    def check_url(self, url: str) -> str:
        """The address as it will be requested. One Firecrawl would answer from data brokers is refused here, before the
        read counts against anyone's limits."""
        address = self._http.normalize_url(url)
        host = urlsplit(address).hostname or ""
        if any(host == site or host.endswith(f".{site}") for site in _ANSWERED_BY_DATA_BROKERS):
            raise InvalidRequestError(_NOT_READ)
        return address

    def close(self) -> None:
        self._client.close()

    def remaining_credits(self) -> int | None:
        """The account's credits, or ``None`` if Firecrawl does not say (``GET /v2/team/credit-usage``)."""
        try:
            status, _retry_after, body = self._call("GET", "/v2/team/credit-usage", time.monotonic() + self._timeout)
        except (_TooLargeError, DependencyUnavailableError):
            raise ProviderUnavailableError(_UNAVAILABLE) from None
        except httpx.HTTPError as error:
            logger.warning("firecrawl_request_failed", extra={"error_type": type(error).__name__})
            raise ProviderUnavailableError(_UNAVAILABLE) from None
        if status != 200:
            logger.warning("firecrawl_request_failed", extra={"http_status": status})
            raise _refusal(status, body)
        data = _json(body).get("data")
        remaining = data.get("remainingCredits") if isinstance(data, dict) else None
        # Its schema says a number, and a fraction of a credit is nothing to report.
        return int(remaining) if isinstance(remaining, int | float) and math.isfinite(remaining) else None

    def read(self, url: str) -> PageContent:
        deadline = time.monotonic() + self._timeout
        self._require_readable(url, deadline)
        data, received = self._scrape(url, deadline)
        metadata = data.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        status = metadata.get("statusCode")
        status = status if isinstance(status, int) else 200
        require_success(status)
        content_type = _first(metadata.get("contentType"))
        if not is_text_type(content_type):
            raise NoPageError(_NOT_TEXT, status)
        final_url = url
        ended_at = _first(metadata.get("url"))
        if ended_at and ended_at != url:
            final_url = self._require_readable(ended_at, deadline)
        html = data.get("html")
        if not isinstance(html, str):
            raise ProviderUnavailableError(_UNAVAILABLE)
        if is_page(content_type, html):
            written = read_html(html, final_url, asked=url, deadline=deadline)
            markdown, cut = written.markdown, written.truncated
            links = _links(data.get("links"), final_url)
        else:
            # A text file, shown as what it says. What ``html`` holds for one is unobserved: it is taken for the file's
            # text. Should Firecrawl wrap that in tags, the block of code shows them too, and draws none of them.
            (markdown, cut), links = fenced_text(html), ()
        return PageContent(
            final_url=final_url,
            title=one_line(_first(metadata.get("title")), 300),
            description=one_line(_first(metadata.get("description")), 1_000),
            language=language_tag(_first(metadata.get("language"))),
            markdown=markdown,
            links=links,
            truncated=cut or metadata.get("partial") is True,
            needs_javascript=False,
            status=status,
            received=received,
        )

    def _require_readable(self, url: str, deadline: float) -> str:
        """The address as it is requested, after the checks of ``PublicHttp`` and the site's rules."""
        address = self._http.verify_public(self.check_url(url), deadline_seconds=deadline - time.monotonic())
        self._robots.require_allowed(address, deadline_seconds=deadline - time.monotonic())
        return address

    def _scrape(self, url: str, deadline: float) -> tuple[dict[str, Any], int]:
        for attempt in range(_MAX_RETRIES + 1):
            try:
                answer, delay = self._attempt(url, deadline, attempt)
            except DependencyUnavailableError as error:
                # A plain one says that our time for the page ran out. After an attempt that was refused or did not
                # connect, that is what took the time, not the page.
                if attempt and type(error) is DependencyUnavailableError:
                    raise ProviderUnavailableError(_UNAVAILABLE) from None
                raise
            if answer is not None:
                return answer
            if attempt == _MAX_RETRIES or time.monotonic() + delay >= deadline:
                break
            self._sleep(delay)
        raise ProviderUnavailableError(_UNAVAILABLE)

    def _attempt(self, url: str, deadline: float, attempt: int) -> tuple[tuple[dict[str, Any], int] | None, float]:
        """One request for the page: its data and size, or else how long to wait before another."""
        try:
            status, retry_after, body = self._post(url, deadline)
        except _TooLargeError:
            raise NoPageError(_TOO_LARGE, None) from None  # trying again would cost a credit and change nothing
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            logger.warning("firecrawl_request_failed", extra={"error_type": type(error).__name__})
            return None, self._backoff(attempt)  # nothing was sent
        except httpx.HTTPError as error:
            logger.warning("firecrawl_request_failed", extra={"error_type": type(error).__name__})
            # It may have been accepted, so it is not sent again. A read that timed out is our time running out
            # while Firecrawl worked on the page.
            kind = DependencyUnavailableError if isinstance(error, httpx.ReadTimeout) else ProviderUnavailableError
            raise kind(_UNAVAILABLE) from None
        if status == 200:
            return (_data(body), len(body)), 0.0
        logger.warning("firecrawl_request_failed", extra={"http_status": status})
        delay = self._guidance(retry_after, attempt) if status in (429, 503) else None
        if delay is None:
            raise _refusal(status, body)
        return None, delay

    def _post(self, url: str, deadline: float) -> tuple[int, str, bytes]:
        request = {
            "url": url,
            "formats": ["html", "links"],
            "onlyMainContent": True,
            "maxAge": 0,
            "storeInCache": False,
            "parsers": [{"type": "pdf", "maxPages": 1}],
            "timeout": max(1_000, int((deadline - time.monotonic()) * 1000)),
        }
        return self._call("POST", "/v2/scrape", deadline, json=request)

    def _call(self, method: str, path: str, deadline: float, **request: Any) -> tuple[int, str, bytes]:
        """One call: the status, ``Retry-After`` and the body, read as it arrives and no further than a bound.

        An encoded body is refused: none was asked for, and a small one can unpack without end (SCR-02).
        """
        left = deadline - time.monotonic()
        if left <= 0:  # the checks of the page's address took all of our time
            raise DependencyUnavailableError(_UNAVAILABLE)
        with self._client.stream(method, path, timeout=left, **request) as response:
            if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                raise ProviderUnavailableError(_UNAVAILABLE)
            body = bytearray()
            for piece in response.iter_raw():
                body += piece
                if len(body) > MAX_ANSWER_BYTES:
                    raise _TooLargeError
                if time.monotonic() > deadline:
                    raise DependencyUnavailableError(_UNAVAILABLE)
            return response.status_code, response.headers.get("retry-after", ""), bytes(body)

    def _backoff(self, attempt: int) -> float:
        return self._jitter(min(0.5 * 2.0**attempt, _MAX_BACKOFF_SECONDS))

    def _guidance(self, retry_after: str, attempt: int) -> float | None:
        """Firecrawl's own wait if it gave one that is short enough, else an exponential one; ``None`` if too long."""
        if not (retry_after.isascii() and retry_after.isdigit()):
            return self._backoff(attempt)
        return float(retry_after) if float(retry_after) <= _MAX_BACKOFF_SECONDS else None


class _TooLargeError(Exception):
    """An answer of Firecrawl above ``MAX_ANSWER_BYTES``."""


def _json(body: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _data(body: bytes) -> dict[str, Any]:
    answer = _json(body)
    data = answer.get("data")
    if answer.get("success") is not True or not isinstance(data, dict):
        raise _page_failure(200, _string(answer.get("code"))) or ProviderUnavailableError(_UNAVAILABLE)
    return data


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _page_failure(status: int, code: str) -> Exception | None:
    """The error for a page that could not be read, by the ``code`` of the answer; None when it is not about the page.

    The site's own status is not known from it, so none is noted.
    """
    if code == "SCRAPE_UNSUPPORTED_FILE_ERROR":
        return NoPageError(_TOO_LARGE if status == 422 else _NOT_TEXT, None)
    if code == "THIRD_PARTY_DATA_NOT_FOUND":
        return NoPageError("The site has no page at this address.", None)
    if code in _SITE_FAILURES:
        return SiteFailedError("The site could not give the page just now. Try again later.", None)
    if code == "SCRAPE_TIMEOUT":  # our time for the page, which the request gave Firecrawl, ran out
        return DependencyUnavailableError(_UNAVAILABLE)
    return None


def _refusal(status: int, body: bytes) -> Exception:
    """The kernel error for an answer that is no page. Firecrawl's own words are never passed on."""
    answer = _json(body)
    code = _string(answer.get("code"))
    if failure := _page_failure(status, code):
        return failure
    if status == 401:
        return ProviderRejectedError("Firecrawl refused the key: check SCRAPE_API_KEY.")
    if status == 402:
        return BudgetExceededError(3_600, "The Firecrawl account has no credit left for this.")
    if status == 403:
        if code == "THIRD_PARTY_DATA_TERMS_REQUIRED":
            return ProviderRejectedError("Firecrawl asks this account to accept further terms in its dashboard.")
        if code == "UNSUPPORTED_SITE" or "do not support" in _string(answer.get("error")):
            return InvalidRequestError(_NOT_READ)
        return ProviderRejectedError("Firecrawl refused the key for this: check SCRAPE_API_KEY and what it may do.")
    if status == 400:
        return InvalidRequestError("Firecrawl did not accept this address.")
    return ProviderUnavailableError(_UNAVAILABLE)


def _first(value: object) -> str:
    """A metadata value: Firecrawl gives a list where a page says a thing twice."""
    if isinstance(value, list):
        value = next((item for item in value if isinstance(item, str)), "")
    return value.strip() if isinstance(value, str) else ""


def _links(value: object, base: str) -> tuple[Link, ...]:
    """The web addresses among Firecrawl's links, once each; it gives no text for them."""
    found: dict[str, None] = {}
    for item in value[:_LINKS_LOOKED_AT] if isinstance(value, list) else []:
        if len(found) >= MAX_LINKS:
            break
        if isinstance(item, str) and (url := web_address(item, base)):
            found[url.partition("#")[0]] = None
    return tuple(Link(url, "") for url in found)

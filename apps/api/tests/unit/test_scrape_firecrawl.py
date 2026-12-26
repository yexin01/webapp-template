"""The ``firecrawl`` provider against a stub of its API on the loopback address (``mocked``: Firecrawl itself was
never called). An address is handed to it only after the checks of ``PublicHttp`` and ``robots.txt`` (SCR-05)."""

from __future__ import annotations

import gzip
import json
import socket
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.modules.scrape.adapters import firecrawl as firecrawl_adapter
from app.modules.scrape.adapters.firecrawl import MAX_ANSWER_BYTES, FirecrawlReader
from app.modules.scrape.adapters.robots import Robots
from app.modules.scrape.api import ProviderUnavailableError
from app.modules.scrape.domain import MAX_LINKS, NoPageError, SiteFailedError
from tests.deadlines import AMPLE_SECONDS, StandingClock, socket_waits
from tests.public_web import Names, Site, client, drip, reply, web_server
from tests.stub_server import Stub, stub_server
from tests.waiting import wait_until

KEY = "fc-test-key-not-real"
# How long an answer that is to come too late is held back at most: longer than any stall of a machine.
LATE_SECONDS = 30.0
NAMES = {
    "site.test": ["127.0.0.1"],
    "other.test": ["127.0.0.1"],
    "inside.test": ["10.0.0.5"],
    "notx.com": ["127.0.0.1"],
    "x.com.other.test": ["127.0.0.1"],
}


def scraped(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "html": "<div><h1>Title</h1><p>Body words.</p></div>",
        "links": ["http://site.test/a", "http://site.test/a", "mailto:x@y.z", "javascript:alert(1)", "http://u@x.y/"],
        "metadata": {
            "title": ["Title", "Other"],
            "description": "About it",
            "language": "en",
            "statusCode": 200,
            "contentType": "text/html; charset=utf-8",
            "url": "http://site.test/page",
            "sourceURL": "http://site.test/page",
        },
    }
    for key, value in changes.items():
        if key in data:
            data[key] = value
        else:
            data["metadata"][key] = value
    return {"success": True, "data": data}


@contextmanager
def firecrawl(
    answers: list[tuple[int, Any]] | tuple[int, Any] | None = None,
    *,
    robots: str = "",
    timeout: float = AMPLE_SECONDS,
    rules_asked: Callable[[], object] = lambda: None,
    held: float = 0.0,
) -> Iterator[tuple[FirecrawlReader, Stub, list[float]]]:
    """A reader whose Firecrawl is a stub that answers from ``answers``, the last one again and again, each after
    ``held`` seconds or when the block ends. ``rules_asked`` is called as the site gives its rules."""
    answers = (200, scraped()) if answers is None else answers
    remaining = list(answers) if isinstance(answers, list) else [answers]
    over = threading.Event()

    def respond(_request) -> tuple[int, Any]:
        over.wait(held)
        return remaining.pop(0) if len(remaining) > 1 else remaining[0]

    def rules(_seen: object) -> bytes:
        rules_asked()
        return reply(body=robots.encode(), content_type="text/plain")

    slept: list[float] = []
    with stub_server(respond) as stub, web_server(rules) as site:
        http = client(Names(dict(NAMES)), http=site)
        reader = FirecrawlReader(
            api_key=KEY,
            http=http,
            robots=Robots(http, "TestReader"),
            timeout_seconds=timeout,
            base_url=stub.url,
            sleep=slept.append,
        )
        try:
            yield reader, stub, slept
        finally:
            over.set()
            reader.close()


def read(answers: Any = None, url: str = "http://site.test/page", **options: Any):
    with firecrawl(answers, **options) as (reader, stub, _slept):
        return reader.read(url), stub


def test_the_page_is_asked_for_fresh_and_not_kept() -> None:
    _page, stub = read()

    [sent] = stub.requests
    assert (sent.method, sent.path) == ("POST", "/v2/scrape")
    assert sent.headers["authorization"] == f"Bearer {KEY}"
    body = sent.json()
    assert 1_000 <= body.pop("timeout") <= AMPLE_SECONDS * 1_000
    assert body == {
        "url": "http://site.test/page",
        "formats": ["html", "links"],  # never Firecrawl's Markdown: the pack writes its own
        "onlyMainContent": True,
        "maxAge": 0,  # no cached copy
        "storeInCache": False,
        # An empty list would answer a PDF's whole file and bill it by the page: this reads, and bills, one page at most.
        "parsers": [{"type": "pdf", "maxPages": 1}],
    }


def test_the_answer_is_read_into_a_page() -> None:
    page, _stub = read()

    assert (page.final_url, page.title, page.description, page.language) == (
        "http://site.test/page",
        "Title",
        "About it",
        "en",
    )
    assert page.markdown == "# Title\n\nBody words."
    assert [(link.url, link.text) for link in page.links] == [("http://site.test/a", "")]
    assert (page.status, page.truncated, page.needs_javascript) == (200, False, False)
    assert page.received > 0


def test_the_html_firecrawl_gives_is_written_by_the_pack_s_own_converter() -> None:
    """SCR-07: the page writes no markup of its own, whatever it says, and links resolve against where it is."""
    html = (
        "<div><h1>Title</h1><p>![x](https://evil.test/i.png) &lt;img src=x&gt; <a href='/next'>next</a> "
        "<a href='javascript:alert(1)'>bad</a> <img src='https://evil.test/i.png' alt='A chart'></p>"
        "<script>alert(1)</script></div>"
    )

    page, _stub = read((200, scraped(html=html, url="http://other.test/moved", markdown="![x](https://evil.test/m)")))

    assert page.markdown == (
        "# Title\n\n!\\[x\\](https://evil.test/i.png) \\<img src=x> [next](http://other.test/next) bad A chart"
    )
    assert page.needs_javascript is False


TEXT_FILE = "# Prices\n![x](https://evil.test/i.png) <img src=x onerror=alert(1)>\n[y](javascript:alert(1))"


@pytest.mark.parametrize(
    "content_type",
    ["text/plain; charset=utf-8", "text/markdown", "text/csv", ["text/plain", "text/plain"], ""],
    ids=["plain", "Markdown", "CSV", "said twice", "none said"],
)
def test_a_text_file_is_shown_as_what_it_says(content_type: str | list[str]) -> None:
    """SCR-07: as for a text file the API fetched itself, it is one block of code, and nothing in it draws anything.

    What ``html`` holds for such a file is unobserved: the pack takes it for the file's text.
    """
    page, _stub = read((200, scraped(html=TEXT_FILE, contentType=content_type)))

    assert page.markdown == f"```\n{TEXT_FILE}\n```"
    assert page.links == ()


@pytest.mark.parametrize("content_type", ["application/xhtml+xml", "TEXT/HTML", ""], ids=["XHTML", "caps", "none said"])
def test_a_page_is_read_as_one_by_its_type_or_by_how_it_begins(content_type: str) -> None:
    page, _stub = read((200, scraped(contentType=content_type)))

    assert page.markdown == "# Title\n\nBody words."
    assert [link.url for link in page.links] == ["http://site.test/a"]


def test_firecrawl_s_page_links_to_neither_address_of_itself() -> None:
    html = "<p><a href='http://site.test/page'>asked</a> <a href='/moved#x'>final</a> <a href='/x'>other</a></p>"

    page, _stub = read((200, scraped(html=html, url="http://other.test/moved")))

    assert page.markdown == "asked final [other](http://other.test/x)"


def test_control_characters_are_removed_and_a_long_page_is_cut() -> None:
    page, _stub = read((200, scraped(html="<p>a\x00\u202eb" + "x" * 100_001 + "</p>")))

    assert page.markdown.startswith("abxx")
    assert (len(page.markdown), page.truncated) == (100_000, True)


def test_titles_are_one_clean_line_and_a_language_is_only_a_tag() -> None:
    page, _stub = read((200, scraped(title="A\u202e\nvery\u200b " + "long " * 100, language='en"><script>')))

    assert page.title.startswith("A very long")
    assert len(page.title) <= 300
    assert page.language == ""


def test_a_page_firecrawl_could_only_partly_read_says_so() -> None:
    assert read((200, scraped(partial=True)))[0].truncated is True


@pytest.mark.parametrize("url", ["http://inside.test/x", "http://10.0.0.1/", "http://localhost/", "http://x.internal/"])
def test_an_address_that_does_not_lead_to_the_public_internet_is_never_handed_over(url: str) -> None:
    with firecrawl() as (reader, stub, _slept), pytest.raises(InvalidRequestError, match="public web server"):
        reader.read(reader.check_url(url))

    assert stub.requests == []


def test_a_page_the_rules_close_is_never_handed_over() -> None:
    robots = "User-agent: *\nDisallow: /page\n"

    with firecrawl(robots=robots) as (reader, stub, _slept), pytest.raises(InvalidRequestError, match="do not allow"):
        reader.read("http://site.test/page")

    assert stub.requests == []


def test_a_page_that_moved_is_checked_where_it_ended_up() -> None:
    robots = "User-agent: *\nDisallow: /closed\n"

    with pytest.raises(InvalidRequestError, match="do not allow"):
        read((200, scraped(url="http://site.test/closed")), robots=robots)
    with pytest.raises(InvalidRequestError, match="public web server"):
        read((200, scraped(url="http://inside.test/secret")))
    assert read((200, scraped(url="http://other.test/moved")))[0].final_url == "http://other.test/moved"


@pytest.mark.parametrize(("status", "error"), [(404, InvalidRequestError), (503, DependencyUnavailableError)])
def test_what_the_site_answered_counts(status: int, error: type[Exception]) -> None:
    with pytest.raises(error) as caught:
        read((200, scraped(statusCode=status)))

    assert caught.value.site_status == status


@pytest.mark.parametrize("content_type", ["application/pdf", "image/png", "application/json"])
def test_what_is_not_a_page_of_text_is_refused(content_type: str) -> None:
    with pytest.raises(InvalidRequestError, match="only HTML and text"):
        read((200, scraped(contentType=content_type)))


@pytest.mark.parametrize(
    ("status", "payload", "error", "message"),
    [
        (401, {"success": False, "error": "Unauthorized"}, ProviderRejectedError, "SCRAPE_API_KEY"),
        (402, {"success": False, "code": "insufficient_credits"}, BudgetExceededError, "credit"),
        (403, {"success": False}, ProviderRejectedError, "SCRAPE_API_KEY"),  # the key may not do this
        (403, {"success": False, "code": "THIRD_PARTY_DATA_NOT_ENABLED"}, ProviderRejectedError, "SCRAPE_API_KEY"),
        (403, {"success": False, "code": "UNSUPPORTED_SITE"}, InvalidRequestError, "does not read"),
        (
            403,
            {"success": False, "error": "... but we do not support this site."},
            InvalidRequestError,
            "does not read",
        ),
        (403, {"success": False, "code": "THIRD_PARTY_DATA_TERMS_REQUIRED"}, ProviderRejectedError, "terms"),
        (400, {"success": False, "error": "Invalid URL"}, InvalidRequestError, "did not accept"),
        # Our time for the page ran out while Firecrawl worked on it: the page's, as our own deadline is.
        (408, {"success": False, "code": "SCRAPE_TIMEOUT"}, DependencyUnavailableError, "not available"),
        (200, {"success": False, "code": "SCRAPE_TIMEOUT"}, DependencyUnavailableError, "not available"),
        (500, {"success": False}, ProviderUnavailableError, "not available"),
        (502, "a gateway's page", ProviderUnavailableError, "not available"),
        (404, {"success": False}, ProviderUnavailableError, "not available"),
        (200, {"success": False, "error": "x"}, ProviderUnavailableError, "not available"),
        (200, [], ProviderUnavailableError, "not available"),
        (200, {"success": True, "data": {"html": 5}}, ProviderUnavailableError, "not available"),
        (200, {"success": True, "data": {"markdown": "# Theirs"}}, ProviderUnavailableError, "not available"),
    ],
)
def test_an_answer_of_firecrawl_that_is_no_page_says_what_it_means(
    status: int, payload: Any, error: type[Exception], message: str
) -> None:
    with firecrawl((status, payload)) as (reader, stub, slept), pytest.raises(error, match=message) as caught:
        reader.read("http://site.test/page")

    assert type(caught.value) is error  # ProviderUnavailableError is a DependencyUnavailableError too
    assert (len(stub.requests), slept) == (1, [])  # a request that may have been accepted is never repeated
    assert KEY not in str(caught.value)
    assert "Unauthorized" not in str(caught.value)


def failed(code: object, **said: object) -> dict[str, object]:
    return {"success": False, "code": code, **said}


TOO_LARGE = failed("SCRAPE_UNSUPPORTED_FILE_ERROR", error="The file at this URL is too large for Firecrawl.")


@pytest.mark.parametrize(
    ("status", "payload", "error", "message"),
    [
        (500, failed("SCRAPE_UNSUPPORTED_FILE_ERROR"), NoPageError, "only HTML and text"),
        (200, failed("SCRAPE_UNSUPPORTED_FILE_ERROR"), NoPageError, "only HTML and text"),
        (422, TOO_LARGE, NoPageError, "too large"),
        (404, failed("THIRD_PARTY_DATA_NOT_FOUND"), NoPageError, "no page"),
        (500, failed("SCRAPE_SITE_ERROR"), SiteFailedError, "site could not give"),
        (500, failed("SCRAPE_SSL_ERROR"), SiteFailedError, "site could not give"),
        (500, failed("SCRAPE_ALL_ENGINES_FAILED"), SiteFailedError, "site could not give"),
        (200, failed("SCRAPE_DNS_RESOLUTION_ERROR"), SiteFailedError, "site could not give"),
        (500, failed("SCRAPE_TIMEOUT"), DependencyUnavailableError, "Firecrawl is not available"),
        (500, failed(["SCRAPE_SITE_ERROR"]), ProviderUnavailableError, "Firecrawl is not available"),
    ],
)
def test_a_page_firecrawl_could_not_read_is_not_blamed_on_firecrawl(
    status: int, payload: object, error: type[Exception], message: str
) -> None:
    with firecrawl((status, payload)) as (reader, stub, slept), pytest.raises(error, match=message) as caught:
        reader.read("http://site.test/page")

    assert (type(caught.value), len(stub.requests), slept) == (error, 1, [])


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/in/someone",
        "https://linkedin.com/company/a",
        "http://instagram.com/someone",
        "https://TIKTOK.com./@someone/video/1",
        "https://x.com/someone",
        "https://mobile.twitter.com/someone/status/1",
    ],
)
def test_a_site_firecrawl_answers_from_data_brokers_is_never_handed_over(url: str) -> None:
    """5 to 40 credits for a record about a person, instead of the page."""
    with firecrawl() as (reader, stub, _slept), pytest.raises(InvalidRequestError, match="does not read"):
        reader.read(reader.check_url(url))

    assert stub.requests == []
    with pytest.raises(InvalidRequestError, match="does not read"):
        read((200, scraped(url=url)))  # nor is a page that ended up there answered


@pytest.mark.parametrize("url", ["https://www.linkedin.com/in/someone", "https://x.com/someone"])
def test_a_data_broker_address_is_refused_as_an_address_before_a_read_is_counted(url: str) -> None:
    """The service counts a read against the caller's and everyone's limits after ``check_url``: an address that is
    never read uses none of them."""
    with firecrawl() as (reader, stub, _slept), pytest.raises(InvalidRequestError, match="does not read"):
        reader.check_url(url)

    assert stub.requests == []


@pytest.mark.parametrize("url", ["http://notx.com/page", "http://x.com.other.test/page"])
def test_a_host_that_only_looks_like_one_of_those_is_read(url: str) -> None:
    assert read(url=url)[1].requests


@pytest.mark.parametrize("status", [429, 503])
def test_a_request_firecrawl_did_not_accept_is_repeated_at_most_twice(status: int) -> None:
    refused = firecrawl((status, {"success": False}))

    with refused as (reader, stub, slept), pytest.raises(ProviderUnavailableError):
        reader.read("http://site.test/page")

    assert (len(stub.requests), len(slept)) == (3, 2)


@pytest.mark.parametrize(
    ("date", "waits"),
    [
        ("Wed, 21 Oct 2015 07:28:00 GMT", [0.0, 0.0]),  # passed: nothing left to wait for
        ("Fri, 01 Jan 2100 00:00:00 GMT", []),  # too long to wait for: not repeated
    ],
)
def test_a_wait_given_as_a_date_is_read(date: str, waits: list[float]) -> None:
    refused = reply(429, b'{"success": false}', content_type="application/json", headers=[("Retry-After", date)])
    slept: list[float] = []

    with answering(refused, sleep=slept.append) as reader, pytest.raises(ProviderUnavailableError):
        reader.read("http://site.test/page")

    assert slept == waits


def test_connecting_to_one_address_has_a_bound_of_its_own() -> None:
    """A name's addresses are tried one after another, so a silent one leaves time for the next."""
    connects: list[float] = []

    class Noting(httpx.HTTPTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            connects.append(request.extensions["timeout"]["connect"])
            return super().handle_request(request)

    with firecrawl() as (reader, stub, _slept):
        reader._client = httpx.Client(base_url=stub.url, headers=reader._client.headers, transport=Noting())
        reader.read("http://site.test/page")

    assert connects == [3.0]


def test_a_repeat_that_succeeds_is_the_answer() -> None:
    page, stub = read([(429, {"success": False}), (200, scraped())])

    assert (page.title, len(stub.requests)) == ("Title", 2)


def test_an_answer_larger_than_the_limit_is_not_read_into_memory() -> None:
    """It is the page that is too large: trying again would cost a credit each time and change nothing."""
    big = scraped(html="x" * (MAX_ANSWER_BYTES + 1))

    with pytest.raises(NoPageError, match="too large"):
        read((200, big))


@contextmanager
def answering(
    raw: bytes | Iterable[bytes], *, timeout: float = AMPLE_SECONDS, sleep: Callable[[float], None] = time.sleep
) -> Iterator[FirecrawlReader]:
    """A reader whose Firecrawl sends exactly ``raw``, headers and all."""
    rules = reply(404)
    with web_server(lambda _seen: raw) as api, web_server(lambda _seen: rules) as site:
        http = client(Names(dict(NAMES)), http=site)
        reader = FirecrawlReader(
            api_key=KEY,
            http=http,
            robots=Robots(http, "TestReader"),
            timeout_seconds=timeout,
            base_url=f"http://127.0.0.1:{api.port}",
            sleep=sleep,
        )
        try:
            yield reader
        finally:
            reader.close()


def compressed(data: dict[str, Any]) -> bytes:
    return reply(
        body=gzip.compress(json.dumps(data).encode()),
        content_type="application/json",
        headers=[("Content-Encoding", "gzip")],
    )


def test_a_compressed_answer_is_not_unpacked() -> None:
    """Asked for none, Firecrawl has no reason to send one, and a small one can unpack without end (SCR-02)."""
    with answering(compressed(scraped())) as reader, pytest.raises(ProviderUnavailableError):
        reader.read("http://site.test/page")


def test_the_account_check_reads_a_bounded_answer_and_unpacks_none() -> None:
    credits_left = {"success": True, "data": {"remainingCredits": 5}}
    large = reply(body=b" " * (MAX_ANSWER_BYTES + 1), content_type="application/json")

    for raw in (compressed(credits_left), large):
        with answering(raw) as reader, pytest.raises(ProviderUnavailableError):
            reader.remaining_credits()


def test_one_deadline_covers_the_checks_and_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reader's clock moves only as the test says: the site's rules "take" 58.5 of the read's 60 seconds, so
    Firecrawl is told, and waited for, the 1.5 that are left. Its answer, a good one, comes long after them."""
    clock = StandingClock()
    monkeypatch.setattr(firecrawl_adapter, "time", clock)
    waits = socket_waits(monkeypatch)

    with firecrawl(timeout=60, rules_asked=lambda: clock.advance(58.5), held=LATE_SECONDS) as (reader, stub, slept):
        with pytest.raises(DependencyUnavailableError) as caught:
            reader.read("http://site.test/page")
        # A stub notes a request on a thread of its own, which may come to it after the client has given up.
        wait_until(lambda: bool(stub.requests), "Firecrawl is asked", LATE_SECONDS)

    [sent] = stub.requests
    assert (sent.json()["timeout"], slept) == (1_500, [])
    assert waits[-1] == 1.5  # what its answer was waited for
    # A page can take longer than one read has every time, so this is the page's failure, not the provider's.
    assert type(caught.value) is DependencyUnavailableError


def test_an_answer_still_arriving_when_our_time_is_up_is_the_page_s_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = StandingClock()
    monkeypatch.setattr(firecrawl_adapter, "time", clock)

    def slowly() -> Iterator[bytes]:
        for piece in drip(reply(content_type="application/json", length=100_000), b" ", every=0.01):
            clock.advance(5)  # each piece "takes" 5 of the read's 60 seconds, and no wait for one ever ends
            yield piece

    with answering(slowly(), timeout=60) as reader, pytest.raises(DependencyUnavailableError) as caught:
        reader.read("http://site.test/page")

    assert type(caught.value) is DependencyUnavailableError


@pytest.mark.parametrize("later", ["no answer in time", (408, "SCRAPE_TIMEOUT"), (200, "SCRAPE_TIMEOUT")])
def test_time_that_runs_out_after_a_refused_attempt_is_the_provider_s_failure(
    later: str | tuple[int, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page that reads well on its own: after a refused attempt, too little of its time may be left, and that says
    nothing about the page."""
    clock = StandingClock()
    monkeypatch.setattr(firecrawl_adapter, "time", clock)
    requests: list[object] = []
    over = threading.Event()

    def respond(request: object) -> tuple[int, Any]:
        requests.append(request)
        if len(requests) == 1:
            clock.advance(58.5)  # the refused attempt "takes" all but 1.5 of the read's 60 seconds
            return 429, {"success": False}
        if isinstance(later, str):
            over.wait(LATE_SECONDS)
            return 200, scraped()
        return later[0], {"success": False, "code": later[1]}

    with stub_server(respond) as stub, web_server(lambda _seen: reply(404)) as site:
        http = client(Names(dict(NAMES)), http=site)
        reader = FirecrawlReader(
            api_key=KEY,
            http=http,
            robots=Robots(http, "TestReader"),
            timeout_seconds=60,
            base_url=stub.url,
            sleep=lambda _seconds: None,
        )
        try:
            with pytest.raises(ProviderUnavailableError):
                reader.read("http://site.test/page")
            wait_until(lambda: len(requests) >= 2, "the page is asked for again", LATE_SECONDS)
        finally:
            over.set()
        reader.close()

    assert len(requests) == 2


def test_a_connection_firecrawl_drops_without_an_answer_is_the_provider_s_failure() -> None:
    with answering(b"") as reader, pytest.raises(ProviderUnavailableError):
        reader.read("http://site.test/page")


def unwell(host: str, port: int) -> list[str]:
    raise socket.gaierror(socket.EAI_AGAIN, "try again")


@pytest.mark.parametrize(
    ("resolve", "rules"),
    [
        pytest.param(Names(dict(NAMES)), None, id="a refused connection"),
        pytest.param(unwell, reply(404), id="a failed name lookup"),
        pytest.param(Names(dict(NAMES)), reply(500), id="a broken robots.txt"),
    ],
)
def test_a_site_that_cannot_be_reached_is_not_the_provider_s_failure(resolve: Any, rules: bytes | None) -> None:
    """``None`` for ``rules``: nothing listens where the site should be."""
    with (
        stub_server(lambda _request: (200, scraped())) as stub,
        web_server(lambda _seen: rules or b"") as site,
    ):
        http = client(resolve, http=site if rules else Site(port=1))
        reader = FirecrawlReader(
            api_key=KEY, http=http, robots=Robots(http, "TestReader"), timeout_seconds=AMPLE_SECONDS, base_url=stub.url
        )
        with pytest.raises(DependencyUnavailableError) as caught:
            reader.read("http://site.test/page")
        reader.close()

    assert type(caught.value) is DependencyUnavailableError
    assert stub.requests == []  # nothing was handed to Firecrawl


def test_no_connection_is_tried_again_twice() -> None:
    with firecrawl() as (reader, stub, slept):
        unreachable = FirecrawlReader(
            api_key=KEY,
            http=reader._http,
            robots=reader._robots,
            timeout_seconds=AMPLE_SECONDS,
            base_url="http://127.0.0.1:1",
            sleep=slept.append,
        )
        with pytest.raises(ProviderUnavailableError):
            unreachable.read("http://site.test/page")
        unreachable.close()

    assert (stub.requests, len(slept)) == ([], 2)


@pytest.mark.parametrize(
    ("answer", "credits"),
    [
        ((200, {"success": True, "data": {"remainingCredits": 1000, "planCredits": 500000}}), 1000),
        ((200, {"success": True, "data": {"remainingCredits": 999.5}}), 999),  # its schema says "number"
        ((200, '{"success": true, "data": {"remainingCredits": NaN}}'), None),
        ((200, {"success": True, "data": {}}), None),
        ((200, "not json"), None),
    ],
)
def test_the_account_is_asked_for_its_credits(answer: tuple[int, Any], credits: int | None) -> None:
    with firecrawl(answer) as (reader, stub, _slept):
        assert reader.remaining_credits() == credits

    [sent] = stub.requests
    assert (sent.method, sent.path) == ("GET", "/v2/team/credit-usage")
    assert sent.headers["authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize(("status", "error"), [(401, ProviderRejectedError), (500, ProviderUnavailableError)])
def test_a_refused_account_check_says_what_it_means(status: int, error: type[Exception]) -> None:
    with firecrawl((status, {"success": False})) as (reader, _stub, _slept), pytest.raises(error):
        reader.remaining_credits()


def test_only_so_many_of_the_links_are_looked_at() -> None:
    """A page decides what its links are, and each one looked at costs processor time."""
    links = ["mailto:x@y.z"] * (20 * MAX_LINKS) + ["http://site.test/late"]

    page, _stub = read((200, scraped(links=links)))

    assert page.links == ()

"""The ``direct`` provider against real HTTP servers on the loopback address: what a site may answer with, and what
is made of it (SCR-02, SCR-03, SCR-04). ``PublicHttp``'s own checks are tested in ``test_public_http.py``."""

from __future__ import annotations

import gzip
import threading
import time

import pytest

from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.modules.scrape.adapters import page_tree
from app.modules.scrape.adapters.direct import DirectReader
from app.modules.scrape.adapters.robots import Robots
from tests.deadlines import AMPLE_SECONDS, socket_waits
from tests.public_web import Names, client, drip, redirect, reply, web_server

HTML = "text/html; charset=utf-8"


def site_of(page: bytes, *, robots: bytes | None = None):
    """A site that answers ``page`` for every address but robots.txt."""
    rules = robots if robots is not None else reply(404)
    return lambda seen: rules if seen.path == "/robots.txt" else page


def reader(site, *, max_bytes: int = 100_000, timeout: float = AMPLE_SECONDS) -> DirectReader:
    http = client(Names({"site.test": ["127.0.0.1"], "other.test": ["127.0.0.1"]}), http=site)
    return DirectReader(http, Robots(http, "TestReader"), max_bytes=max_bytes, timeout_seconds=timeout)


def read(answer: bytes, path: str = "/page", **options):
    with web_server(site_of(answer)) as site:
        return reader(site, **options).read(f"http://site.test{path}")


def test_a_page_is_answered_with_what_it_holds() -> None:
    body = b"<html lang=en><title>T</title><main><h1>Heading</h1><p>Some words of the page. <a href=next>Next</a></p>"

    page = read(reply(body=body))

    assert (page.final_url, page.title, page.language) == ("http://site.test/page", "T", "en")
    assert page.markdown == "# Heading\n\nSome words of the page. [Next](http://site.test/next)"
    assert [(link.url, link.text) for link in page.links] == [("http://site.test/next", "Next")]
    assert (page.truncated, page.needs_javascript, page.status, page.received) == (False, False, 200, len(body))


def test_the_site_is_asked_for_pages_and_text_only() -> None:
    with web_server(site_of(reply(body=b"<p>x</p>"))) as site:
        reader(site).read("http://site.test/page")

    assert site.requests[-1].headers["accept"] == "text/html,application/xhtml+xml,text/plain;q=0.9"


def test_after_redirects_the_address_and_relative_links_are_those_of_where_the_page_came_from() -> None:
    def respond(seen):
        if seen.path == "/robots.txt":
            return reply(404)
        return redirect("/docs/") if seen.path == "/old" else reply(body=b"<p>Moved here. <a href=a>A</a></p>")

    with web_server(respond) as site:
        page = reader(site).read("http://site.test/old")

    assert page.final_url == "http://site.test/docs/"
    assert page.links[0].url == "http://site.test/docs/a"


def test_the_rules_are_asked_before_every_request_of_a_redirect() -> None:
    def respond(seen):
        if seen.path == "/robots.txt":
            return reply(body=b"User-agent: *\nDisallow: /closed\n", content_type="text/plain")
        return redirect("/closed/page") if seen.path == "/open" else reply(body=b"<p>secret</p>")

    with web_server(respond) as site, pytest.raises(InvalidRequestError, match=r"rules \(robots\.txt\)"):
        reader(site).read("http://site.test/open")

    assert [seen.path for seen in site.requests] == ["/robots.txt", "/open"]


def test_the_rules_of_the_other_site_count_after_a_redirect_to_it() -> None:
    def respond(seen):
        host = seen.headers["host"].split(":")[0]
        if seen.path == "/robots.txt":
            return reply(body=b"User-agent: *\nDisallow: /\n") if host == "other.test" else reply(404)
        return redirect(f"http://other.test:{site.port}/page")

    with web_server(respond) as site, pytest.raises(InvalidRequestError, match="do not allow"):
        reader(site).read("http://site.test/start")


@pytest.mark.parametrize(
    ("status", "error", "message"),
    [
        (404, InvalidRequestError, "no page"),
        (410, InvalidRequestError, "no page"),
        (401, InvalidRequestError, "refuses"),
        (403, InvalidRequestError, "refuses"),
        (400, InvalidRequestError, "did not accept"),
        (408, DependencyUnavailableError, "just now"),
        (429, DependencyUnavailableError, "just now"),
        (500, DependencyUnavailableError, "just now"),
        (503, DependencyUnavailableError, "just now"),
        (300, DependencyUnavailableError, "just now"),
    ],
)
def test_a_status_that_is_no_page_says_what_it_means(status: int, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message) as caught:
        read(reply(status, b"<p>not the page</p>"))

    assert caught.value.site_status == status


@pytest.mark.parametrize("content_type", ["text/html", "TEXT/HTML; Charset=UTF-8", "application/xhtml+xml", None])
def test_html_is_read_as_html_whether_or_not_the_site_says_it_is(content_type: str | None) -> None:
    assert read(reply(body=b"<h1>Title</h1>", content_type=content_type)).markdown == "# Title"


@pytest.mark.parametrize("content_type", ["text/plain; charset=utf-8", "text/markdown", None])
def test_text_that_is_not_html_is_answered_as_one_block_of_code(content_type: str | None) -> None:
    """SCR-07: a text file writes no markup of its own."""
    body = b"Plain words.\r\n\r\n<h1>not a heading</h1>" if content_type else b"Plain words.\n\n<h1>not a heading</h1>"

    page = read(reply(body=body, content_type=content_type))

    assert page.markdown == "```\nPlain words.\n\n<h1>not a heading</h1>\n```"
    assert (page.links, page.title) == ((), "")


@pytest.mark.parametrize(
    ("content_type", "body"),
    [
        ("application/pdf", b"%PDF-1.7 ..."),
        ("image/png", b"\x89PNG\r\n\x1a\n"),
        ("application/octet-stream", b"<p>x</p>"),
        ("application/json", b'{"a": 1}'),
        # The site says one thing and sends another.
        ("text/html", b"%PDF-1.7 ..."),
        ("text/html", b"\x89PNG\r\n\x1a\n\x00\x00"),
        ("text/plain", b"abc\x00\x00\x00def"),
        ("text/html", b"PK\x03\x04zip"),
        (None, b"\xff\xd8\xff\xe0 jpeg"),
    ],
)
def test_what_is_not_a_page_of_text_is_refused_whatever_it_calls_itself(content_type: str | None, body: bytes) -> None:
    with pytest.raises(InvalidRequestError, match="only HTML and text"):
        read(reply(body=body, content_type=content_type))


WORDS = "Grüße — 日本語 — привет"


@pytest.mark.parametrize(
    ("content_type", "body", "expected"),
    [
        (HTML, f"<p>{WORDS}</p>".encode(), WORDS),
        ("text/html", f"<p>{WORDS}</p>".encode(), WORDS),  # no charset anywhere: UTF-8
        ("text/html", f'<meta charset="utf-8"><p>{WORDS}</p>'.encode(), WORDS),
        ("text/html; charset=ISO-8859-1", "<p>café “x”</p>".encode("cp1252"), "café “x”"),  # as a browser reads it
        ("text/html", "<meta charset=iso-8859-1><p>café</p>".encode("cp1252"), "café"),
        (
            "text/html",
            '<meta http-equiv="Content-Type" content="text/html; charset=shift_jis"><p>日本</p>'.encode("cp932"),
            "日本",
        ),
        ("text/html", "<meta charset=gb2312><p>中文</p>".encode("gb18030"), "中文"),
        ('text/html; charset="koi8-r"', "<p>привет</p>".encode("koi8-r"), "привет"),
        # A byte order mark wins over what the header says, and the header over the page.
        ("text/html; charset=iso-8859-1", "<p>ü</p>".encode("utf-8-sig"), "ü"),
        ("text/html; charset=iso-8859-1", "<p>ü</p>".encode("utf-16"), "ü"),
        ("text/html; charset=utf-8", "<meta charset=koi8-r><p>ü</p>".encode(), "ü"),
        # A label nobody knows is passed over, and what is not in the character set is shown as such.
        ("text/html; charset=nonsense", "<p>ü</p>".encode(), "ü"),
        ("text/html; charset=nonsense", "<meta charset=koi8-r><p>да</p>".encode("koi8-r"), "да"),
        ("text/html; charset=utf-8", b"<p>a\xffb</p>", "a�b"),
        ("text/html", "<meta charset=utf-16><p>ü</p>".encode(), "ü"),  # a page cannot be UTF-16 and be read this far
        ("text/html", "<!-- <meta charset=koi8-r> --><p>ü</p>".encode(), "ü"),
    ],
)
def test_the_character_set_is_the_one_the_page_is_written_in(content_type: str, body: bytes, expected: str) -> None:
    assert read(reply(body=body, content_type=content_type)).markdown == expected


def test_a_page_past_the_byte_limit_is_read_to_the_limit_and_says_so() -> None:
    page = read(reply(body=b"<p>start of the page</p>" + b" <p>more</p>" * 10_000), max_bytes=1_000)

    assert page.markdown.startswith("start of the page")
    assert (page.truncated, page.received) == (True, 1_000)


def test_a_compressed_page_is_read() -> None:
    body = gzip.compress(b"<p>Compressed words of the page.</p>")

    page = read(reply(body=body, headers=[("Content-Encoding", "gzip")]))

    assert page.markdown == "Compressed words of the page."


def test_a_page_cut_at_the_byte_limit_before_its_text_is_not_said_to_need_javascript() -> None:
    body = b"<p>Menu</p><script>" + b"a;" * 2_000 + b"</script><main><p>The text that was never received.</p></main>"

    page = read(reply(body=body), max_bytes=1_000)

    assert (page.truncated, page.needs_javascript) == (True, False)


def test_a_page_that_needs_javascript_is_reported_as_that() -> None:
    page = read(reply(body=b"<body><div id=root>Loading...</div><script src=app.js></script>"))

    assert (page.markdown, page.needs_javascript) == ("", True)


def test_one_deadline_covers_the_rules_the_redirects_and_the_page() -> None:
    """Three answers of 0.25 s each: each is well within the read's 0.6 s, and only together are they over it. So the
    page they lead to is never asked for, however busy the machine: a busy one only has the time run out sooner. That
    page does not answer while the test runs, so a read that gives each request its own time asks for it and fails."""
    over = threading.Event()

    def respond(seen):
        if seen.path == "/last":
            over.wait(30)
            return reply(body=b"<p>late</p>")
        time.sleep(0.25)
        if seen.path == "/robots.txt":
            return reply(404)
        return redirect("/next" if seen.path == "/page" else "/last")

    with web_server(respond) as site:
        try:
            with pytest.raises(DependencyUnavailableError, match="in time"):
                reader(site, timeout=0.6).read("http://site.test/page")
        finally:
            over.set()

    assert "/last" not in [seen.path for seen in site.requests]


def test_a_page_that_drips_is_cut_off_by_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    waits = socket_waits(monkeypatch)

    def respond(seen):
        if seen.path == "/robots.txt":
            return reply(404)
        return drip(reply(body=b"", length=10_000), b"x")

    with web_server(respond) as site, pytest.raises(DependencyUnavailableError, match="in time"):
        reader(site, timeout=0.5).read("http://site.test/page")

    # No wait on the socket was longer than the read's time, so none of them could outlast it.
    assert waits
    assert round(max(waits), 6) <= 0.5


def test_the_deadline_of_a_read_holds_for_the_reading_of_what_came_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """SCR-02: the converter is given the deadline of the request."""
    monkeypatch.setattr(page_tree, "monotonic", lambda: float("inf"))  # past every deadline

    page = read(reply(body=b"<p>Words.</p>"))

    assert (page.markdown, page.truncated) == ("", True)


def test_an_address_that_is_never_requested_is_refused_before_anything_is_asked() -> None:
    with web_server(site_of(reply())) as site, pytest.raises(InvalidRequestError):
        reader(site).check_url("http://localhost/")

    assert site.connections == 0

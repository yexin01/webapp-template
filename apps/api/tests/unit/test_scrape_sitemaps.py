"""The pages a site names (SCR-06): its sitemaps, else what its start page links to; the same host only, at most
200, and each request under the same rules as a page read."""

from __future__ import annotations

import gzip
from collections.abc import Callable
from types import SimpleNamespace

import pytest

from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.kernel.infrastructure.public_http import Page
from app.modules.scrape.adapters import markdown as converter
from app.modules.scrape.adapters import sitemaps
from app.modules.scrape.adapters.direct import DirectReader
from app.modules.scrape.adapters.robots import Robots, Rules
from app.modules.scrape.adapters.sitemaps import MAX_SITEMAPS, SiteReader, _locations
from app.modules.scrape.domain import MAX_SITE_PAGES, PageSource
from tests.public_web import Names, client, redirect, reply, web_server

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
XML = {"content_type": "application/xml"}
TEXT = {"content_type": "text/plain"}


def urlset(*addresses: str, namespace: str | None = NS) -> bytes:
    opening = f'<urlset xmlns="{namespace}">' if namespace else "<urlset>"
    entries = "".join(f"<url><loc>{address}</loc><lastmod>2026-01-01</lastmod></url>" for address in addresses)
    return f'<?xml version="1.0" encoding="UTF-8"?>{opening}{entries}</urlset>'.encode()


def index(*addresses: str) -> bytes:
    entries = "".join(f"<sitemap><loc>{address}</loc></sitemap>" for address in addresses)
    return f'<sitemapindex xmlns="{NS}">{entries}</sitemapindex>'.encode()


def site_with(files: dict[str, bytes], *, robots: str = ""):
    """A site that answers each path from ``files``; robots.txt holds ``robots``."""

    def respond(seen):
        if seen.path == "/robots.txt":
            return reply(body=robots.encode(), **TEXT)
        if seen.path not in files:
            return reply(404)
        answer = files[seen.path]
        return answer if answer.startswith(b"HTTP/") else reply(body=answer, **XML)

    return respond


HOME = reply(
    body=b"<p>Home <a href='/a'>A</a> <a href=b>B</a> <a href='/a#top'>again</a> "
    b"<a href='http://other.test/x'>away</a> <a href='mailto:x@y.z'>mail</a></p>"
)


def lister(site, **options) -> SiteReader:
    http = client(
        Names({"site.test": ["127.0.0.1"], "other.test": ["127.0.0.1"], "www.site.test": ["127.0.0.1"]}), http=site
    )
    return SiteReader(DirectReader(http, Robots(http, "TestReader"), max_bytes=1_000_000, timeout_seconds=5, **options))


def listed(files: dict[str, bytes], *, robots: str = "", url: str = "http://site.test/"):
    files = {"/": HOME, **files}
    with web_server(site_with(files, robots=robots)) as site:
        return lister(site).list_pages(url)


def test_the_pages_of_the_sitemap_at_the_usual_place_are_listed() -> None:
    found = listed({"/sitemap.xml": urlset("http://site.test/one", "http://site.test/two?x=1&amp;y=2")})

    assert (found.url, found.source, found.truncated) == ("http://site.test/", PageSource.SITEMAP, False)
    assert found.pages == ("http://site.test/one", "http://site.test/two?x=1&y=2")


def test_the_sitemaps_robots_txt_names_are_read_instead() -> None:
    files = {"/maps/a.xml": urlset("http://site.test/a"), "/sitemap.xml": urlset("http://site.test/not-named")}
    robots = "Sitemap: http://site.test/maps/a.xml\nSitemap: http://other.test/elsewhere.xml\n"

    found = listed(files, robots=robots)

    assert found.pages == ("http://site.test/a",)


def test_a_sitemap_index_is_followed_to_the_sitemaps_of_the_same_host() -> None:
    files = {
        "/sitemap.xml": index(
            "http://site.test/pages.xml", "http://other.test/theirs.xml", "http://site.test/more.xml"
        ),
        "/pages.xml": urlset("http://site.test/1"),
        "/more.xml": urlset("http://site.test/2", "http://site.test/1"),
        "/theirs.xml": urlset("http://site.test/3"),
    }

    with web_server(site_with({"/": HOME, **files})) as site:
        found = lister(site).list_pages("http://site.test/")

    assert found.pages == ("http://site.test/1", "http://site.test/2")
    assert "/theirs.xml" not in [seen.path for seen in site.requests]


def test_a_compressed_sitemap_is_read() -> None:
    packed = gzip.compress(urlset("http://site.test/packed"))
    files = {"/s.xml.gz": reply(body=packed, content_type="application/gzip")}

    found = listed(files, robots="Sitemap: http://site.test/s.xml.gz\n")

    assert found.pages == ("http://site.test/packed",)


def test_a_compressed_sitemap_is_unpacked_no_further_than_the_byte_limit() -> None:
    bomb = gzip.compress(urlset("http://site.test/first") + b" " * 50_000_000)

    found = listed({"/sitemap.xml": reply(body=bomb, content_type="application/gzip")})

    assert found.pages == ("http://site.test/first",)


def test_addresses_of_other_hosts_and_of_no_web_page_are_left_out() -> None:
    files = {
        "/sitemap.xml": urlset(
            "http://site.test/ok",
            "https://site.test/also-ok",
            "http://other.test/no",
            "http://www.site.test/no",
            "ftp://site.test/no",
            "http://user:pw@site.test/no",
            "http://127.0.0.1/no",
            "/relative/no",
            "not an address",
            "http://site.test/ok",
        )
    }

    assert listed(files).pages == ("http://site.test/ok", "https://site.test/also-ok")


def test_the_host_is_the_one_the_start_page_ends_up_at() -> None:
    def respond(seen):
        host = seen.headers["host"].split(":")[0]
        if seen.path == "/robots.txt":
            return reply(404)
        if host == "site.test":
            return redirect(f"http://www.site.test:{site.port}/")
        return reply(body=urlset("http://www.site.test/a"), **XML) if seen.path == "/sitemap.xml" else HOME

    with web_server(respond) as site:
        found = lister(site).list_pages("http://site.test/")

    assert found.pages == ("http://www.site.test/a",)


def test_no_more_than_the_first_200_pages_are_listed() -> None:
    files = {"/sitemap.xml": urlset(*(f"http://site.test/{number}" for number in range(MAX_SITE_PAGES + 1)))}

    found = listed(files)

    assert (len(found.pages), found.truncated) == (MAX_SITE_PAGES, True)
    assert found.pages[-1] == f"http://site.test/{MAX_SITE_PAGES - 1}"


def test_no_more_than_a_few_sitemaps_are_read() -> None:
    files = {
        "/sitemap.xml": index(*(f"http://site.test/{number}.xml" for number in range(50))),
        **{f"/{number}.xml": urlset(f"http://site.test/{number}") for number in range(50)},
    }

    with web_server(site_with({"/": HOME, **files})) as site:
        found = lister(site).list_pages("http://site.test/")

    assert len([seen for seen in site.requests if seen.path.endswith(".xml")]) == MAX_SITEMAPS
    assert found.truncated is True


def test_a_sitemap_that_names_itself_is_read_once() -> None:
    files = {"/sitemap.xml": index("http://site.test/sitemap.xml")}

    with web_server(site_with({"/": HOME, **files})) as site:
        lister(site).list_pages("http://site.test/")

    assert [seen.path for seen in site.requests].count("/sitemap.xml") == 1


@pytest.mark.parametrize(
    "answer",
    [
        reply(404),
        reply(500),
        redirect("http://10.0.0.1/sitemap.xml"),
        reply(body=b"this is no XML", **XML),
        reply(body=b"<html><body>an error page</body></html>"),
        reply(body=urlset(), **XML),
    ],
    ids=["missing", "failing", "private redirect", "not xml", "a web page", "empty"],
)
def test_without_pages_in_a_sitemap_the_links_of_the_start_page_are_listed(answer: bytes) -> None:
    found = listed({"/sitemap.xml": answer})

    assert (found.source, found.truncated) == (PageSource.LINKS, False)
    assert found.pages == ("http://site.test/a", "http://site.test/b")


def test_a_sitemap_the_rules_close_is_not_read() -> None:
    with web_server(
        site_with(
            {"/": HOME, "/sitemap.xml": urlset("http://site.test/x")}, robots="User-agent: *\nDisallow: /sitemap.xml\n"
        )
    ) as site:
        found = lister(site).list_pages("http://site.test/")

    assert found.source is PageSource.LINKS
    assert "/sitemap.xml" not in [seen.path for seen in site.requests]


def test_a_start_page_that_cannot_be_read_is_the_answer() -> None:
    with pytest.raises(InvalidRequestError, match="no page"):
        listed({}, url="http://site.test/gone")
    with pytest.raises(DependencyUnavailableError):
        listed({"/down": reply(503)}, url="http://site.test/down")


def test_one_deadline_covers_the_whole_listing() -> None:
    import time

    def respond(seen):
        if seen.path == "/robots.txt":
            return reply(404)
        if seen.path == "/":
            return HOME
        time.sleep(0.3)
        return reply(body=index("http://site.test/a.xml", "http://site.test/b.xml", "http://site.test/c.xml"), **XML)

    with web_server(respond) as site:
        http = client(Names({"site.test": ["127.0.0.1"]}), http=site)
        direct = DirectReader(http, Robots(http, "TestReader"), max_bytes=100_000, timeout_seconds=0.5)
        started = time.perf_counter()
        found = SiteReader(direct).list_pages("http://site.test/")

    assert time.perf_counter() - started < 1.5
    assert found.source is PageSource.LINKS  # what was already read is still answered


def test_the_deadline_holds_for_the_reading_of_the_start_page_and_the_list_says_it_is_not_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(converter, "monotonic", lambda: float("inf"))  # past every deadline

    found = listed({})

    assert (found.source, found.pages, found.truncated) == (PageSource.LINKS, (), True)


# ---------------------------------------------------------------------------------------------------------- the XML


def test_a_sitemap_with_a_document_type_is_not_read_so_no_entity_can_grow() -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE urlset [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        b"<urlset><url><loc>http://site.test/&b;</loc></url></urlset>"
    )

    assert _locations(bomb) == ([], [])


def test_addresses_are_read_from_the_sitemap_namespace_or_none() -> None:
    image = (
        f'<urlset xmlns="{NS}" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'
        "<url><loc> http://site.test/p </loc><image:image><image:loc>http://site.test/i.png</image:loc></image:image>"
        "</url></urlset>"
    ).encode()

    assert _locations(image) == (["http://site.test/p"], [])
    assert _locations(urlset("http://site.test/q", namespace=None)) == (["http://site.test/q"], [])
    assert _locations(urlset("http://site.test/r", namespace="urn:other")) == ([], [])


def test_what_was_read_before_a_sitemap_broke_off_counts() -> None:
    whole = urlset("http://site.test/1", "http://site.test/2")

    assert _locations(whole[: whole.index(b"http://site.test/2")]) == (["http://site.test/1"], [])


@pytest.mark.parametrize("encoding", ["Shift_JIS", "utf-32", "no-such-encoding"])
def test_a_sitemap_in_an_encoding_the_parser_cannot_use_is_no_sitemap(encoding: str) -> None:
    """SCR-06: a site decides what its sitemap declares, and none of it may turn a listing into a server error."""
    address = "<url><loc>http://site.test/x</loc></url>"
    document = f'<?xml version="1.0" encoding="{encoding}"?><urlset xmlns="{NS}">{address}</urlset>'.encode()

    found = listed({"/sitemap.xml": document})

    assert (found.source, found.pages) == (PageSource.LINKS, ("http://site.test/a", "http://site.test/b"))


def test_very_deep_and_very_long_content_is_bounded() -> None:
    deep = b"<urlset>" + b"<x>" * 200_000
    long = b"<urlset><url><loc>http://site.test/" + b"a" * 100_000 + b"</loc></url></urlset>"

    assert _locations(deep) == ([], [])
    assert _locations(long) == ([], [])


class FromMemory:
    """A reader that answers from memory, and counts the addresses it is asked to check."""

    max_bytes = 1_000_000
    timeout_seconds = 5.0

    def __init__(self, sitemap: bytes, checked: Callable[[str], None]) -> None:
        self._sitemap = sitemap
        self._checked = checked

    def check_url(self, url: str) -> str:
        self._checked(url)
        return url

    def fetch(self, url: str, *, accept: str, deadline: float) -> Page:
        return Page(url, 200, {}, self._sitemap if url.endswith(".xml") else b"", False)

    def rules(self, site: str, *, deadline: float) -> Rules:
        return Rules()


def test_the_deadline_holds_while_a_sitemap_s_addresses_are_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    monkeypatch.setattr(sitemaps, "time", SimpleNamespace(monotonic=lambda: now[0]))
    checked: list[str] = []

    def check(url: str) -> None:
        checked.append(url)
        if len(checked) > 1_000:
            now[0] = 60.0  # past the deadline

    elsewhere = urlset(*(f"http://other.test/{number}" for number in range(10_000)))

    found = SiteReader(FromMemory(elsewhere, check)).list_pages("http://site.test/")  # type: ignore[arg-type]

    assert len(checked) < 2_000
    assert (found.pages, found.truncated) == ((), True)

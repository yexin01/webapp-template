"""The mock reader's pages (ENV-02): enough of a small web to try what is built on reading a page. What a list of made-up
results points at can be opened, any other address is a page of its own too, and the pages that show one state each
stay where they are."""

from __future__ import annotations

from urllib.parse import unquote

import pytest

from app.kernel.infrastructure.public_http import PublicHttp
from app.modules.scrape.adapters.mock import MockReader
from app.modules.scrape.domain import NoPageError, PageContent

# Three more addresses of the reserved example domains, which the mock keeps a page of each for.
FOUND = [
    "https://example.com/overview",
    "https://example.org/questions",
    "https://example.net/closer-look",
]
OTHERS = [
    "https://example.org/",
    "https://example.org/about",
    "https://example.org/contact",
    "https://example.net/questions",
    "https://example.org/questions/1",
    "https://shop.test/",
    "https://shop.test/?page=1",
    "https://shop.test/?page=2",
    "http://shop.test/",
    "https://xn--bcher-kva.test/%C3%BC",
    "https://shop.test/" + "a" * 2_000,
]


def read(url: str) -> PageContent:
    reader = MockReader(PublicHttp("TestReader"))
    return reader.read(reader.check_url(url))


def assert_a_page_to_keep(page: PageContent) -> None:
    """One that shows its text, all of it, and says whose it is."""
    assert page.title
    assert "mock" in page.markdown.casefold()
    assert (page.needs_javascript, page.truncated, page.status) == (False, False, 200)


def test_each_of_the_three_addresses_is_a_page_of_its_own() -> None:
    pages = [read(url) for url in FOUND]

    for page in pages:
        assert_a_page_to_keep(page)
    assert len({page.title for page in pages}) == len({page.markdown for page in pages}) == len(FOUND)
    for page, kind in zip(pages, ["overview", "questions", "closer"], strict=True):
        assert kind in page.title.casefold()


def test_any_other_address_is_a_sample_page_of_its_own() -> None:
    """A knowledge base finds a document again by its text: two addresses that read as one page would be one document."""
    pages = [read(url) for url in [*FOUND, *OTHERS]]

    for page in pages:
        assert_a_page_to_keep(page)
    assert len({page.markdown for page in pages}) == len(pages)
    assert [read(url) for url in OTHERS] == pages[len(FOUND) :]  # the same address reads the same every time


@pytest.mark.parametrize(
    "url",
    [
        "https://echomarker7q4.test/echomarker7q4",
        "https://example.org/echomarker7q4",
        "https://example.org/questions?about=echomarker7q4",
        "https://example.net/closer-look?about=echomarker7q4",
        "https://example.com/overview?about=echomarker7q4",
    ],
)
def test_no_page_quotes_the_address_it_was_asked_for(url: str) -> None:
    """A model may open the addresses its results hold: a page that gave one back would approve what it composed."""
    page = read(url)

    said = f"{page.title} {page.description} {page.markdown} {' '.join(link.url for link in page.links)}"
    assert "echomarker7q4" not in unquote(said).casefold()


def test_the_pages_that_show_one_state_stay_where_they_are() -> None:
    assert read("https://example.com/").title == read("https://www.example.com/article").title == "How to read a page"
    assert (read("https://example.com/empty").markdown, read("https://example.com/empty").needs_javascript) == (
        "",
        False,
    )
    assert read("https://example.com/javascript").needs_javascript is True
    for url in ["https://example.com/gone", "https://example.com/article/", "https://www.example.com/questions"]:
        with pytest.raises(NoPageError):
            read(url)

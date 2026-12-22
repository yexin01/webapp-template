"""What reading a page costs in processor time (SCR-02, T-30): it grows with the size of the text, whatever the text is
made of.

Text from a site reaches these functions as it is, and no deadline is looked at inside one regular expression or one
string method. So a step that reads the rest of the text once for every piece of it keeps a worker busy for minutes,
past every deadline.

Each case is about 1 MB of one piece repeated. At that size such a step takes minutes; the bound, in processor time of
this thread alone, leaves a slow or busy machine several times what the work takes.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import partial
from typing import Any

import pytest

from app.kernel.infrastructure.public_http import Page, PublicHttp
from app.modules.scrape.adapters.markdown import fenced_text, read_html
from app.modules.scrape.adapters.robots import parse_robots
from app.modules.scrape.adapters.sitemaps import SiteReader
from app.modules.scrape.domain import MAX_MARKDOWN, count_words, cut_markdown

SIZE = 1_000_000
BOUND = 20.0

URL = "http://site.test/a"
SITEMAP = b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'

# One character repeated, and pairs that open something and never end it.
PIECES = [" ", "\\", "`", "|", "<", "[", "*", "\u0301", "\\``", "[a](", "<a ", "<!--", "`` `"]
# Where on a page the piece stands: each is written by a part of the converter of its own.
PLACES = {
    "page": "{}",
    "cell": "<table><tr><td>a</td><td>{}</td></tr></table>",
    "code": "<pre>{}</pre>",
    "link": "<p><a href='/x'>{}</a></p>",
}


def repeated(piece: str, size: int = SIZE) -> str:
    return (piece * (size // len(piece) + 1))[:size]


def seconds(run: Callable[[], Any]) -> float:
    started = time.thread_time()
    run()
    return time.thread_time() - started


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("piece", PIECES, ids=ascii)
def test_reading_a_page_of_one_piece_repeated(piece: str, place: str) -> None:
    html = PLACES[place].format(repeated(piece))

    assert seconds(lambda: read_html(html, URL)) < BOUND


@pytest.mark.parametrize("piece", ["<!--", "<!", "<a ", "</", "<a b='"], ids=ascii)
def test_reading_what_is_still_open_when_the_page_ends(piece: str) -> None:
    """Shorter than what the converter gives up on, so that the parser itself has to close it."""
    assert seconds(lambda: read_html(repeated(piece, 499_000), URL)) < BOUND


@pytest.mark.parametrize("piece", PIECES, ids=ascii)
def test_a_text_file_its_cut_and_its_words(piece: str) -> None:
    text = repeated(piece)

    assert seconds(lambda: fenced_text(text)) < BOUND
    # Cut wherever the whole is one line, and count what is left.
    assert seconds(lambda: count_words(cut_markdown(text, MAX_MARKDOWN))) < BOUND
    assert seconds(lambda: cut_markdown(text, SIZE - 1)) < BOUND


def read_rules(rules: str, path: str) -> None:
    parse_robots(rules.encode(), "reader").allows(path)


@pytest.mark.parametrize("piece", PIECES, ids=ascii)
def test_a_site_s_rules_of_one_piece_repeated(piece: str) -> None:
    repeats = repeated(piece)
    path = "/" + repeats[:2_000]

    for rules in (repeats, f"User-agent: *\nDisallow: /{repeats}\nAllow: /{repeats}$\n"):
        assert seconds(partial(read_rules, rules, path)) < BOUND


@pytest.mark.parametrize(
    "rules",
    [
        # Many names, then many rules: each rule is for whoever the group names, however many that is.
        repeated("User-agent: x\n", SIZE // 2) + repeated("Allow: /\n", SIZE // 2),
        repeated("User-agent: x\nAllow: /\n"),
        "User-agent: *\n" + repeated("Disallow: /*a*a*a*a*a*a*a*a$\n"),
        "User-agent: *\nDisallow: /" + repeated("*") + "\n",
        repeated("Sitemap: http://site.test/a.xml\n"),
    ],
    ids=["names-then-rules", "groups", "rules-of-stars", "one-rule-of-stars", "sitemaps"],
)
def test_a_site_s_rules_of_many_lines(rules: str) -> None:
    assert seconds(partial(read_rules, rules, "/" + "a" * 2_000)) < BOUND


class OneSite:
    """A reader that answers from memory: a sitemap, and no rules."""

    max_bytes = 2_000_000
    timeout_seconds = 3_600.0  # the cost is measured with no deadline to hide it

    def __init__(self, sitemap: bytes) -> None:
        self._sitemap = sitemap
        self.check_url = PublicHttp("TestReader").normalize_url

    def fetch(self, url: str, *, accept: str, deadline: float, **_limits: object) -> Page:
        return Page(url, 200, {}, self._sitemap if url.endswith(".xml") else b"", False)

    def rules(self, site: str, *, deadline: float, **_limits: object):
        return parse_robots(b"", "reader")


@pytest.mark.parametrize(
    "sitemap",
    [
        *(SITEMAP + b"<url><loc>" + repeated(piece).encode() + b"</loc></url></urlset>" for piece in PIECES),
        *(repeated(piece).encode() for piece in PIECES),
        SITEMAP + repeated("<url><loc>x</loc></url>").encode(),
        SITEMAP + repeated("<url><loc>http://other.test/</loc></url>").encode(),
        SITEMAP + repeated("<a/>").encode(),
    ],
    ids=[
        *(f"in-loc-{piece!a}" for piece in PIECES),
        *(f"raw-{piece!a}" for piece in PIECES),
        "no-addresses",
        "another-host",
        "empty-elements",
    ],
)
def test_the_pages_a_sitemap_names(sitemap: bytes) -> None:
    lister = SiteReader(OneSite(sitemap))  # type: ignore[arg-type]

    assert seconds(lambda: lister.list_pages("http://site.test/")) < BOUND

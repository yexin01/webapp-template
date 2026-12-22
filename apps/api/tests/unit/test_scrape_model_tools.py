"""The tool ``read_web_page`` that the module offers to the assistant (SCR-07): what it declares, that it reads as its
caller through ``ScrapeService``, and that no error of it repeats the address the model gave."""

from __future__ import annotations

import json
from urllib.parse import unquote

import pytest

from app.kernel.errors import BudgetExceededError, DomainError
from app.kernel.infrastructure.public_http import PublicHttp
from app.kernel.model_tools import ModelTool, model_tool_problems
from app.modules.scrape.adapters.direct import DirectReader
from app.modules.scrape.adapters.mock import MockReader
from app.modules.scrape.adapters.robots import Robots
from app.modules.scrape.domain import MAX_ADDRESS, SCRAPE_RUN, PageContent
from app.modules.scrape.tools import MAX_RESULT_CHARACTERS, ReadWebPage, WebPageText, build_model_tools
from tests.model_tool_rules import MARKER, assert_never_repeats_arguments, assert_result_is_kept_whole
from tests.public_web import Names, client, redirect, reply, web_server
from tests.unit.test_scrape_service import ADA, PAGE, _Reader, _Transactions, service

ADDRESS = "http://site.test/secret-path?token=secret-token"


def read_tool(reader, **limits: int) -> ModelTool:
    [tool] = build_model_tools(service(reader, _Transactions(), **limits))
    return tool


def run(tool: ModelTool, url: str) -> WebPageText:
    result = tool.run(ADA, ReadWebPage(url=url))
    assert isinstance(result, WebPageText)
    return result


def content(**changes: object) -> PageContent:
    return PageContent(**{**{name: getattr(PAGE, name) for name in PageContent.__slots__}, **changes})


def test_the_tool_reads_and_its_result_is_text_from_outside() -> None:
    """SCR-07, T-28, T-29: untrusted, and the address it opens is one the user or an earlier result gave."""
    tool = read_tool(_Reader())

    assert model_tool_problems([tool]) == []
    assert (tool.name, tool.label) == ("read_web_page", "Read a web page")
    assert (tool.untrusted, tool.opens, tool.requirement) == (True, "url", SCRAPE_RUN)
    assert ReadWebPage.model_json_schema()["properties"]["url"]["maxLength"] == MAX_ADDRESS


def test_the_result_is_the_title_the_text_and_where_a_redirect_led() -> None:
    reader = _Reader(content(truncated=False, needs_javascript=False))

    result = run(read_tool(reader), ADDRESS)

    assert result.model_dump() == {
        "title": PAGE.title,
        "redirected_to": PAGE.final_url,
        "markdown": PAGE.markdown,
        "truncated": False,
        "needs_javascript": False,
    }
    assert reader.reads == [ADDRESS]


@pytest.mark.parametrize(
    "asked",
    ["http://site.test/page", "HTTP://SITE.test:80/page", "http://site.test/a/../page#part", " http://site.test/page "],
)
def test_the_address_asked_for_is_not_given_back(asked: str) -> None:
    """A model may open the addresses that results contain: none may come from what it asked for itself."""
    result = run(read_tool(_Reader(content(final_url="http://site.test/page", markdown="Words."))), asked)

    assert result.redirected_to is None
    assert "site.test" not in result.model_dump_json()


def test_a_redirect_to_another_spelling_of_the_address_is_not_told() -> None:
    """Written as a link writes it, the other spelling is the address the model asked for."""
    reader = _Reader(content(final_url="http://site.test/p(x)", markdown="Words."))

    result = run(read_tool(reader), "http://site.test/p%28x%29")

    assert result.redirected_to is None


def test_a_page_that_links_to_itself_gives_back_no_address_the_model_asked_for() -> None:
    """The result holds a link to neither the address asked for nor the one it led to (SCR-07, T-28), and the page's
    code is left as it is."""
    body = (
        b"<main><h1>Moved</h1><p><a href='/old?k=v'>old</a> <a href='/new'>http://site.test/new</a> "
        b"<a href='#top'>top</a> <code>[x](new)</code> <a href='/x'>other</a></p></main>"
    )

    def respond(seen):
        if seen.path == "/robots.txt":
            return reply(404)
        return redirect("/new") if seen.path == "/old" else reply(body=body)

    with web_server(respond) as site:
        http = client(Names({"site.test": ["127.0.0.1"]}), http=site)
        direct = DirectReader(http, Robots(http, "TestReader"), max_bytes=10_000, timeout_seconds=5)
        result = run(read_tool(direct), "http://site.test/old?k=v")

    assert (result.redirected_to, result.markdown) == (
        "http://site.test/new",
        "# Moved\n\nold top `[x](new)` [other](http://site.test/x)",
    )


@pytest.mark.parametrize(
    "address",
    [
        "https://echomarker7q4.example/echomarker7q4",
        "https://example.com/article?echomarker7q4=1",
        "https://example.com/?echomarker7q4",
        "http://echomarker7q4.test/#echomarker7q4",
    ],
)
def test_no_result_of_the_mocks_pages_holds_what_the_model_asked_for(address: str) -> None:
    result = run(read_tool(MockReader(PublicHttp("TestReader"))), address)

    assert "echomarker7q4" not in unquote(result.model_dump_json()).casefold()


def test_the_tool_keeps_the_rule_of_every_tool_for_the_assistant() -> None:
    """AST-05: the check every such tool passes, here with the mock's page for an address of the caller's own."""
    tool = read_tool(MockReader(PublicHttp("TestReader")))

    assert_never_repeats_arguments(tool, ADA, {"url": f"https://{MARKER}.example/{MARKER}"})


def test_the_model_is_given_what_fits_one_result_and_never_half_a_piece_of_code() -> None:
    """SCR-02, SCR-07: a cut inside code would make markup of what it held."""
    empty = run(read_tool(_Reader(content(markdown="", truncated=False))), ADDRESS)
    room = MAX_RESULT_CHARACTERS - len(empty.model_dump_json())
    text = "w" * (room - 5) + " `![x](https://evil.test/i.png)`"

    result = run(read_tool(_Reader(content(markdown=text, truncated=False))), ADDRESS)

    assert MAX_RESULT_CHARACTERS == 18_000
    assert (result.markdown, result.truncated) == ("w" * (room - 5) + " ", True)


@pytest.mark.parametrize(
    "markdown",
    ['"' * 100_000, "\\\n" * 50_000, "a line of text\n" * 7_000],
    ids=["quotes", "backslashes and line ends", "lines"],
)
def test_what_the_tool_returns_is_never_more_than_the_assistant_keeps(markdown: str) -> None:
    """AST-04, SCR-07: a page as long as the module keeps one, under the longest title and after a redirect to the
    longest address. The page is said to be cut, ahead of what was cut."""
    page = content(title='"' * 300, final_url="http://site.test/" + "p" * 2_030, markdown=markdown, truncated=False)

    written = assert_result_is_kept_whole(read_tool(_Reader(page)), ADA, {"url": ADDRESS})

    result = json.loads(written)
    assert result["truncated"] is True
    assert markdown.startswith(result["markdown"])
    assert 17_900 < len(written) <= MAX_RESULT_CHARACTERS
    assert written.index('"truncated"') < written.index('"markdown"')


def test_a_page_that_needs_javascript_is_said_to_be_one() -> None:
    result = run(read_tool(_Reader(content(markdown="", needs_javascript=True))), ADDRESS)

    assert (result.markdown, result.needs_javascript) == ("", True)


def test_reading_counts_against_the_callers_limit() -> None:
    tool = read_tool(_Reader(), per_user=1)
    run(tool, ADDRESS)

    with pytest.raises(DomainError) as refusal:
        run(tool, ADDRESS)

    assert refusal.value.code == "RATE_LIMITED"


_PAGES = {
    "/missing": reply(404),
    "/forbidden": reply(403),
    "/broken": reply(500),
    "/to-private": redirect("http://10.0.0.1/secret-path"),
    "/image": reply(body=b"\x89PNG\r\n", content_type="image/png"),
    "/loop": redirect("/loop"),
    "/closed": reply(body=b"<p>x</p>"),
}


@pytest.mark.parametrize(
    "address",
    [
        *(f"http://site.test{path}?token=secret-token" for path in _PAGES),
        "http://user:secret-token@site.test/secret-path",
        "http://10.0.0.1/secret-path",
        "http://secret-host.internal/secret-path",
        "http://unknown-secret-host.test/secret-path",
        "ftp://site.test/secret-path",
        "http://site.test:8080/secret-path",
        "secret-token",
    ],
)
def test_no_error_repeats_what_the_model_asked_for(address: str) -> None:
    """An address may hold what an injected instruction put into it: a refusal gives none of it back."""

    def respond(seen):
        if seen.path == "/robots.txt":
            return reply(body=b"User-agent: *\nDisallow: /closed\n", content_type="text/plain")
        return _PAGES.get(seen.path.partition("?")[0], reply(404))

    with web_server(respond) as site:
        http = client(Names({"site.test": ["127.0.0.1"]}), http=site)
        direct = DirectReader(http, Robots(http, "TestReader"), max_bytes=10_000, timeout_seconds=5)
        with pytest.raises(DomainError) as refusal:
            run(read_tool(direct), address)

    said = refusal.value.public_message.lower()
    assert not [word for word in ("secret", "site.test", "10.0.0.1", "8080") if word in said], said


def test_the_tool_reads_within_the_persons_day() -> None:
    """SCR-05: a model that keeps reading spends its person's pages, and then nothing."""
    reader = _Reader()
    tool = read_tool(reader, per_user_day=1)
    run(tool, ADDRESS)

    with pytest.raises(BudgetExceededError):
        run(tool, ADDRESS)

    assert reader.reads == [ADDRESS]

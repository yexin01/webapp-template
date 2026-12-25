"""The assistant's ``search_papers`` tool: one search as the caller, under the same limits as the route, with a result
the assistant is told not to trust (SCH-06, AST-04, design R6)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError

from app.kernel.errors import BudgetExceededError, NotConfiguredError, RateLimitedError
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.scholar.domain import SCHOLAR_RUN, Author, Byline, Work, WorkSearch
from app.modules.scholar.tools import MAX_ABSTRACT_CHARACTERS, FoundPapers, SearchPapers
from tests.conftest import Harness
from tests.model_tool_rules import MARKER, assert_never_repeats_arguments, assert_result_is_kept_whole

pytestmark = pytest.mark.db

ACME = "org_acme"


class Index:
    """A fake index: it records what it was asked, and answers with ``works``."""

    name = "fake"
    max_concurrent = None

    def __init__(self, *works: Work) -> None:
        self.works = works
        self.searched: list[WorkSearch] = []

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        self.searched.append(search)
        return self.works

    def lookup(self, doi: str) -> Work | None:
        raise AssertionError("the tool looks nothing up")


def people(count: int, *, of: int | None = None) -> Byline:
    """A work's authors: ``count`` of them by name, of ``of`` that the work has."""
    return Byline.of(
        [f"Author Number{number}" for number in range(count)],
        lambda name: Author.from_index(name=name),
        total=of,
        complete=False,
    )


def work(name: str, **parts: Any) -> Work:
    made = Work.from_index(id=name, title=f"Work {name}", **parts)
    assert made is not None
    return made


def the_tool(harness: Harness) -> ModelTool:
    [tool] = [tool for tool in harness.container.model_tools() if tool.name == "search_papers"]
    return tool


def run(harness: Harness, user: str = "user_alice", **arguments: Any) -> FoundPapers:
    found = the_tool(harness).run(harness.context(user), SearchPapers(**{"query": "sleep", **arguments}))
    assert isinstance(found, FoundPapers)
    return found


def test_the_tool_only_reads_needs_the_scholar_permission_and_is_untrusted(harness: Harness) -> None:
    """SCH-06, AST-04: what a work says is data from strangers, and the tool declares so."""
    tool = the_tool(harness)
    assert (tool.label, tool.requirement, tool.untrusted, tool.opens, tool.documents) == (
        "Search scholarly works",
        SCHOLAR_RUN,
        True,
        None,
        None,
    )
    assert tool.input is SearchPapers


def test_the_tool_searches_as_the_caller_and_returns_what_a_model_needs_of_each_work(harness: Harness) -> None:
    """SCH-06: five works unless the model asks for another number, up to ten; of each the title, the authors, the
    year, the venue, the address and the abstract."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    for org in (None, ACME):
        found = the_tool(harness).run(harness.context("user_alice", org), SearchPapers(query="  sleep\nand memory "))
        assert isinstance(found, FoundPapers)
        assert found.left_out == 0
        first, second, third = (paper.model_dump() for paper in found.results)
        assert first == {
            "title": "your search: an overview",
            "authors": ["Ada Quillfeather", "Bram van der Tindle", "Cleo Marrowby"],
            "more_authors": 0,
            "year": 2024,
            "venue": "Journal of Imaginary Results",
            "url": "https://doi.org/10.5555/mock.overview",
            "abstract": "What is known about your search, in short. The mock index made this up.",
            "retracted": False,
        }
        assert (second["authors"], second["abstract"], second["retracted"]) == (
            ["Society for Imaginary Research"],
            "",
            False,
        )
        assert (third["retracted"], third["year"]) == (True, 2019)
    one = run(harness, count=1)
    assert (len(one.results), one.left_out) == (1, 0)


def test_the_tool_asks_for_five_works_of_any_year_unless_told_otherwise(make_harness: Callable[..., Harness]) -> None:
    """SCH-06: the model's arguments are the search's, and the search is no page's (nothing of it is echoed)."""
    index = Index()
    h = make_harness(scholar_index=index)
    assert run(h).results == []
    run(h, query="  Two\n\twords ", count=10, year_from=2020)
    assert index.searched == [
        WorkSearch(query="sleep", count=5),
        WorkSearch(query="Two words", count=10, year_from=2020),
    ]
    assert [search.echo_query for search in index.searched] == [False, False]


@pytest.mark.parametrize(
    "arguments",
    [
        {"query": " "},
        {"query": "\u200b\u2060"},
        {"query": "x" * 401},
        {"query": "ok", "count": 0},
        {"query": "ok", "count": 11},
        {"query": "ok", "year_from": 999},
        {"query": "ok", "year_from": 2101},
        {"query": "ok", "year_to": 2020},
        {"query": "ok", "open_access": True},
        {"query": "ok", "sort": "newest"},
        {},
    ],
    ids=str,
)
def test_the_tool_refuses_arguments_outside_its_bounds(arguments: dict[str, object]) -> None:
    """SCH-02: the model's arguments are bounded like a caller's, and it has no filter it was not offered."""
    with pytest.raises(ValidationError):
        SearchPapers.model_validate(arguments)


def test_three_authors_are_named_and_the_rest_are_counted(make_harness: Callable[..., Harness]) -> None:
    """SCH-04, SCH-06: a model reads three names and a number, however many people wrote the work."""
    index = Index(
        work("w1", byline=people(1)),
        work("w2", byline=people(3)),
        work("w3", byline=people(5)),
        work("w4", byline=people(60, of=3_000)),  # fifty are kept of it, and 2,950 are known of only by their number
        work("w5"),
    )
    h = make_harness(scholar_index=index)
    found = run(h).results
    assert [(len(paper.authors), paper.more_authors) for paper in found] == [(1, 0), (3, 0), (3, 2), (3, 2_997), (0, 0)]
    assert found[2].authors == ["Author Number0", "Author Number1", "Author Number2"]


def test_the_start_of_an_abstract_is_returned_and_says_that_it_was_cut(make_harness: Callable[..., Harness]) -> None:
    """SCH-06: at most 600 characters of an abstract reach the model."""
    long, short = "word " * 500, "A short abstract."
    h = make_harness(scholar_index=Index(work("w1", abstract=long), work("w2", abstract=short)))
    first, second = run(h).results
    assert len(first.abstract) <= MAX_ABSTRACT_CHARACTERS == 600
    assert first.abstract.startswith("word word word")
    assert first.abstract.endswith("\u2026")
    assert second.abstract == short


def test_a_work_is_named_by_the_address_of_its_doi_or_by_the_one_the_index_gives(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-04, SCH-06: the address is the source the assistant names, and only an http(s) one is ever kept."""
    index = Index(
        work("w1", doi="10.5555/ABC.123", url="https://example.org/landing"),
        work("w2", url="https://example.org/w2"),
        work("w3", url="javascript:alert(1)"),
        work("w4"),
    )
    h = make_harness(scholar_index=index)
    assert [paper.url for paper in run(h).results] == [
        "https://doi.org/10.5555/abc.123",
        "https://example.org/w2",
        None,
        None,
    ]


def test_a_search_of_the_assistant_counts_against_the_same_limits_as_one_of_the_route(
    make_harness: Callable[..., Harness],
) -> None:
    """SCH-03, SCH-06: the assistant is no way around the caller's own limit."""
    h = make_harness({"scholar_searches_per_user_per_minute": 1})
    run(h)
    alice = h.login("user_alice")
    assert h.client.post("/api/v1/scholar/search", json={"query": "sleep"}, headers=alice).status_code == 429
    assert h.client.post("/api/v1/scholar/lookup", json={"doi": "10.5555/abc"}, headers=alice).status_code == 429
    with pytest.raises(RateLimitedError):
        run(h)


def test_a_search_of_the_assistant_counts_against_the_persons_day(make_harness: Callable[..., Harness]) -> None:
    """SCH-03: nor around their day."""
    h = make_harness({"scholar_searches_per_user_per_day": 1})
    run(h)

    with pytest.raises(BudgetExceededError):
        run(h)


def test_a_pack_that_is_switched_off_offers_the_assistant_no_tool(make_harness: Callable[..., Harness]) -> None:
    """SCH-06, ENV-02: a model is not offered what can only answer "not configured"."""
    h = make_harness({"scholar_mode": "disabled"}, scholar_index=None)
    assert [tool.name for tool in h.container.model_tools() if tool.name == "search_papers"] == []
    with pytest.raises(NotConfiguredError):
        h.container.scholar.service.search(h.context("user_alice"), WorkSearch(query="x"))


@pytest.mark.parametrize("retracted", [True, False, None])
def test_whether_a_work_was_retracted_is_said_as_the_index_says_it(
    make_harness: Callable[..., Harness], retracted: bool | None
) -> None:
    """SCH-04, SCH-06: an index that says nothing of a work is not one that says no (Semantic Scholar says it of none),
    and the model is told what null means."""
    h = make_harness({}, scholar_index=Index(work("w1", retracted=retracted)))
    [paper] = run(h).results
    assert paper.retracted is retracted
    assert "null: the index does not say" in the_tool(h).description


@pytest.mark.parametrize(
    "query",
    [MARKER, f"https://{MARKER}.example/{MARKER}?d={MARKER}", f"what is {MARKER}", f"nothing {MARKER}"],
    ids=["a word", "an address", "a sentence", "no result"],
)
def test_the_tool_gives_back_nothing_of_the_query(harness: Harness, query: str) -> None:
    """SCH-06, AST-05: what a result contains the assistant may let the model open, so a query that came back would
    teach it an address the model composed. The mock can make its works out of the query, and the tool does not ask
    it to."""
    assert_never_repeats_arguments(the_tool(harness), harness.context("user_alice"), {"query": query})


def test_an_error_of_the_tool_does_not_hold_the_query(make_harness: Callable[..., Harness]) -> None:
    """SCH-06, AST-05: an error reaches the model too."""
    h = make_harness({"scholar_searches_per_user_per_minute": 1})
    tool, ctx = the_tool(h), h.context("user_alice")
    tool.run(ctx, SearchPapers(query=MARKER))
    with pytest.raises(RateLimitedError):
        tool.run(ctx, SearchPapers(query=MARKER))
    assert_never_repeats_arguments(tool, ctx)  # the same refusal, read as the model reads it


class LongestWorks:
    """An index whose every work is as long as the module keeps one, in characters that take two places in JSON."""

    name = "longest"
    max_concurrent = None

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        authors = Byline.of(["\\" * 200] * 50, lambda name: Author.from_index(name=name), total=3_000, complete=False)
        found = (
            Work.from_index(
                id=str(number),
                title='"' * 500,
                byline=authors,
                published="2026-01-01",
                venue='"' * 300,
                abstract="\\" * 3_000,
                url=f"https://example.com/{number}/" + "p" * 2_000,
            )
            for number in range(search.count)
        )
        return tuple(made for made in found if made is not None)

    def lookup(self, doi: str) -> Work | None:
        return None


def test_what_the_tool_returns_is_never_more_than_the_assistant_keeps(make_harness: Callable[..., Harness]) -> None:
    """AST-04, SCH-06: ten works as long as they come are fewer works, the first ones, not a cut one, and the model
    is told how many were left out."""
    h = make_harness({}, scholar_index=LongestWorks())

    written = assert_result_is_kept_whole(the_tool(h), h.context("user_alice"), {"query": "x", "count": 10})

    result = json.loads(written)
    addresses = [paper["url"].split("/")[3] for paper in result["results"]]
    assert addresses == [str(number) for number in range(len(addresses))]
    assert 1 <= len(addresses) < 10
    assert result["left_out"] == 10 - len(addresses)
    assert written.index('"left_out"') < written.index('"results"')
    longest = result["results"][0]
    assert (len(longest["title"]), len(longest["venue"]), len(longest["abstract"])) == (500, 300, 600)
    assert ([len(name) for name in longest["authors"]], longest["more_authors"]) == ([200] * 3, 2_997)

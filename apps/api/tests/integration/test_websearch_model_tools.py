"""The assistant's ``web_search`` tool: one search as the caller, under the same limits as the route, with a result the
assistant is told not to trust (WEB-06, AST-04, design R6)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import unquote

import pytest
from pydantic import ValidationError

from app.kernel.errors import BudgetExceededError, DomainError, NotConfiguredError, RateLimitedError
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.websearch.domain import WEB_SEARCH_RUN, SearchResult, WebSearch
from app.modules.websearch.tools import FoundPages, SearchTheWeb
from tests.conftest import Harness
from tests.model_tool_rules import assert_result_is_kept_whole

pytestmark = pytest.mark.db

ACME = "org_acme"
# No result holds it by chance, and it survives any change of case and percent-encoding.
MARKER = "echomarker7q4"


def the_tool(harness: Harness) -> ModelTool:
    [tool] = [tool for tool in harness.container.model_tools() if tool.name == "web_search"]
    return tool


def test_the_tool_only_reads_needs_the_search_permission_and_is_untrusted(harness: Harness) -> None:
    """WEB-06, AST-04: what the web says is data from strangers, and the tool declares so."""
    tool = the_tool(harness)
    assert (tool.label, tool.requirement, tool.untrusted, tool.opens) == (
        "Search the web",
        WEB_SEARCH_RUN,
        True,
        None,
    )
    assert tool.input is SearchTheWeb


def test_the_tool_searches_as_the_caller_and_returns_title_address_passage_and_date(harness: Harness) -> None:
    """WEB-06: five results unless the model asks for another number, up to ten."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    for org in (None, ACME):
        found = the_tool(harness).run(harness.context("user_alice", org), SearchTheWeb(query="  postgres\nindexes "))
        assert isinstance(found, FoundPages)
        assert [page.url.split("/")[2] for page in found.results] == ["example.com", "example.org", "example.net"]
        assert set(found.results[0].model_dump()) == {"title", "url", "snippet", "published_at"}
        assert found.results[0].title == "your search: an overview"
    one = the_tool(harness).run(harness.context("user_alice"), SearchTheWeb(query="postgres", count=1))
    assert isinstance(one, FoundPages)
    assert len(one.results) == 1
    assert one.left_out == 0


@pytest.mark.parametrize(
    "arguments",
    [
        {"query": " "},
        {"query": "x" * 401},
        {"query": "ok", "count": 0},
        {"query": "ok", "count": 11},
        {"query": "ok", "include_domains": ["example.com"]},
    ],
    ids=str,
)
def test_the_tool_refuses_arguments_outside_its_bounds(arguments: dict[str, object]) -> None:
    """WEB-02: the model's arguments are bounded like a caller's, and it has no filter it was not offered."""
    with pytest.raises(ValidationError):
        SearchTheWeb.model_validate(arguments)


def test_a_search_of_the_assistant_counts_against_the_same_limits_as_one_of_the_route(
    make_harness: Callable[..., Harness],
) -> None:
    """WEB-03: the assistant is no way around the caller's own limit."""
    h = make_harness({"websearch_searches_per_user_per_minute": 1})
    the_tool(h).run(h.context("user_alice"), SearchTheWeb(query="postgres"))
    refused = h.client.post("/api/v1/websearch", json={"query": "postgres"}, headers=h.login("user_alice"))
    assert refused.status_code == 429
    with pytest.raises(RateLimitedError):
        the_tool(h).run(h.context("user_alice"), SearchTheWeb(query="postgres"))


def test_a_search_of_the_assistant_counts_against_the_persons_day(make_harness: Callable[..., Harness]) -> None:
    """WEB-03: nor around their day."""
    h = make_harness({"websearch_searches_per_user_per_day": 1})
    the_tool(h).run(h.context("user_alice"), SearchTheWeb(query="postgres"))

    with pytest.raises(BudgetExceededError):
        the_tool(h).run(h.context("user_alice"), SearchTheWeb(query="postgres"))


def test_a_disabled_search_offers_the_assistant_no_tool(make_harness: Callable[..., Harness]) -> None:
    """WEB-06, ENV-02: a model is not offered what can only answer "not configured"."""
    h = make_harness({"websearch_mode": "disabled"}, search_engine=None)
    assert [tool.name for tool in h.container.model_tools() if tool.name == "web_search"] == []
    with pytest.raises(NotConfiguredError):
        h.container.websearch.service.search(h.context("user_alice"), WebSearch(query="x"))


@pytest.mark.parametrize(
    "query",
    [MARKER, f"https://{MARKER}.example/{MARKER}?d={MARKER}", f"what is {MARKER}", f"nothing {MARKER}"],
    ids=["a word", "an address", "a sentence", "no result"],
)
def test_the_tool_gives_back_nothing_of_the_query(harness: Harness, query: str) -> None:
    """WEB-06, AST-05: what a result contains the assistant may let the model open, so a query that came back would
    teach it an address the model composed. The mock makes its pages out of the query, and the tool tells it not to."""
    found = the_tool(harness).run(harness.context("user_alice"), SearchTheWeb(query=query))
    assert isinstance(found, FoundPages)
    assert MARKER not in unquote(found.model_dump_json()).casefold()


def test_an_error_of_the_tool_does_not_hold_the_query(make_harness: Callable[..., Harness]) -> None:
    """WEB-06, AST-05: an error reaches the model too."""
    h = make_harness({"websearch_searches_per_user_per_minute": 1})
    tool, ctx = the_tool(h), h.context("user_alice")
    tool.run(ctx, SearchTheWeb(query=MARKER))
    with pytest.raises(DomainError) as refused:
        tool.run(ctx, SearchTheWeb(query=MARKER))
    assert MARKER not in refused.value.public_message


class LongestResults:
    """A provider whose every result is as long as the module keeps one."""

    name = "longest"

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        return tuple(
            SearchResult(
                title='"' * 300,
                url=f"https://example.com/{number}/" + "p" * 2_000,
                snippet="\\" * 1_000,
                site="example.com",
                published_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
            for number in range(search.count)
        )


def test_what_the_tool_returns_is_never_more_than_the_assistant_keeps(make_harness: Callable[..., Harness]) -> None:
    """AST-04, WEB-06: ten results as long as they come are fewer results, the first ones, not a cut one, and the model
    is told how many were left out."""
    h = make_harness({}, search_engine=LongestResults())

    written = assert_result_is_kept_whole(the_tool(h), h.context("user_alice"), {"query": "x", "count": 10})

    result = json.loads(written)
    addresses = [page["url"].split("/")[3] for page in result["results"]]
    assert addresses == [str(number) for number in range(len(addresses))]
    assert 1 <= len(addresses) < 10
    assert result["left_out"] == 10 - len(addresses)
    assert written.index('"left_out"') < written.index('"results"')

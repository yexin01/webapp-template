"""Web search over HTTP: the permission, the bounds of a request, the order of the limits, and what a provider that
refuses, fails or is not configured answers (WEB-02, WEB-03, WEB-05, WEB-06). The provider is the mock or a fake: none is
called here (the adapters have their own tests against a stub server)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.websearch.domain import SearchResult, WebSearch
from tests.conftest import Harness

pytestmark = pytest.mark.db

SEARCH = "/api/v1/websearch"
ACME = "org_acme"
OPERATORS = {"diagnostics_operator_ids": "user_ops"}


class Engine:
    """A fake search engine: it records what it was asked, and answers with ``results`` or raises ``error``."""

    name = "fake"

    def __init__(self, *results: SearchResult, error: DomainError | None = None) -> None:
        self.results, self.error = results, error
        self.asked: list[WebSearch] = []

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        self.asked.append(search)
        if self.error is not None:
            raise self.error
        return self.results


def page(url: str, title: str = "A page") -> SearchResult:
    result = SearchResult.from_provider(url=url, title=title, snippet="Some words", published=None)
    assert result is not None
    return result


def ask(h: Harness, headers: dict[str, str], path: str = SEARCH, **body: Any) -> Any:
    return h.client.post(path, json={"query": "postgres", **body}, headers=headers)


def test_a_search_returns_results_about_the_query_and_names_the_provider(harness: Harness) -> None:
    """WEB-01, WEB-02: a signed-in person searches and gets titles, addresses, snippets, sites and dates."""
    response = ask(harness, harness.login("user_alice"))
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "mock"
    assert [r["site"] for r in body["results"]] == ["example.com", "example.org", "example.net"]
    first = body["results"][0]
    assert set(first) == {"title", "url", "snippet", "site", "published_at"}
    assert first["url"].startswith("https://example.com/")
    assert "postgres" in first["title"]
    assert first["published_at"] == "2026-01-15T09:00:00Z"


def test_an_organization_member_searches_and_a_stranger_does_not(make_harness: Callable[..., Harness]) -> None:
    """WEB-02, TEN-05: the organization route needs a membership; a stranger is answered like a missing route."""
    h = make_harness()
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    h.directory.set("user_bob", [])
    assert ask(h, h.login("user_alice"), path=f"/api/v1/orgs/{ACME}/websearch").status_code == 200
    assert ask(h, h.login("user_bob"), path=f"/api/v1/orgs/{ACME}/websearch").status_code == 404


def test_a_search_needs_a_signed_in_caller(harness: Harness) -> None:
    """WEB-02."""
    assert harness.client.post(SEARCH, json={"query": "postgres"}).status_code == 401


def test_what_the_request_leaves_out_has_the_documented_defaults(make_harness: Callable[..., Harness]) -> None:
    """WEB-02: eight results, no age limit, no domain filter; the domains arrive as host names."""
    engine = Engine()
    h = make_harness(search_engine=engine)
    a = h.login("user_a")
    assert ask(h, a).status_code == 200
    assert ask(h, a, query="  Two\n\twords ", include_domains=["WWW.Example.COM."], freshness="week").status_code == 200
    first, second = engine.asked
    assert (first.query, first.count, first.freshness, first.include_domains, first.exclude_domains) == (
        "postgres",
        8,
        None,
        (),
        (),
    )
    assert (second.query, second.freshness, second.include_domains) == ("Two words", "week", ("example.com",))


@pytest.mark.parametrize(
    "body",
    [
        {"query": ""},
        {"query": "   \t\n "},
        {"query": "\u200b\u2060"},
        {"query": "\u200d"},  # a joiner with nothing to join shows nothing
        {"query": "x" * 401},
        {"query": "x" * 4001},
        {"query": "ok", "count": 0},
        {"query": "ok", "count": 21},
        {"query": "ok", "freshness": "decade"},
        {"query": "ok", "include_domains": [f"d{n}.example.com" for n in range(11)]},
        {"query": "ok", "exclude_domains": [f"d{n}.example.com" for n in range(11)]},
        {"query": "ok", "exclude_domains": ["https://example.com/path"]},
        {"query": "ok", "include_domains": ["localhost"]},
        {"query": "ok", "unknown": 1},
        {},
    ],
    ids=str,
)
def test_a_request_outside_the_bounds_is_refused_before_anything_counts(
    make_harness: Callable[..., Harness], body: dict[str, Any]
) -> None:
    """WEB-02, WEB-03: a 422 calls no provider and uses no quota."""
    engine = Engine()
    h = make_harness({"websearch_searches_per_user_per_minute": 1}, search_engine=engine)
    a = h.login("user_a")
    refused = h.client.post(SEARCH, json=body, headers=a)
    assert refused.status_code == 422
    assert engine.asked == []
    assert ask(h, a).status_code == 200  # the one search of this minute was not used up


def test_a_query_of_exactly_400_characters_is_accepted(harness: Harness) -> None:
    """WEB-02: the bound counts the query after normalization, so padding spaces cost nothing."""
    a = harness.login("user_a")
    assert ask(harness, a, query=" " * 50 + "x" * 400 + " " * 50).status_code == 200


def test_a_refused_request_does_not_repeat_the_query(harness: Harness) -> None:
    """WEB-05: the error of a query that is too long carries none of it."""
    secretive = "my-private-diagnosis " * 30
    refused = ask(harness, harness.login("user_a"), query=secretive)
    assert refused.status_code == 422
    assert "diagnosis" not in refused.text


def test_the_callers_minute_and_then_everyones_day_bound_the_searches(make_harness: Callable[..., Harness]) -> None:
    """WEB-03: the caller's own limit is told apart from the day's budget that every account shares."""
    engine = Engine()
    h = make_harness(
        {"websearch_searches_per_user_per_minute": 2, "websearch_searches_global_per_day": 3}, search_engine=engine
    )
    a, b = h.login("user_a"), h.login("user_b")
    responses = [ask(h, a) for _ in range(3)]
    assert [r.status_code for r in responses] == [200, 200, 429]
    assert responses[2].json()["code"] == "RATE_LIMITED"
    assert 1 <= int(responses[2].headers["Retry-After"]) <= 60
    assert ask(h, b).status_code == 200  # the day's count reaches 3
    exhausted = ask(h, b)
    assert exhausted.status_code == 429
    assert exhausted.json()["code"] == "BUDGET_EXCEEDED"
    assert int(exhausted.headers["Retry-After"]) > 60
    h.clock.advance(minutes=1)
    assert ask(h, a).json()["code"] == "BUDGET_EXCEEDED"  # the day outlasts the minute
    assert len(engine.asked) == 3  # nothing past a limit reached the provider
    h.clock.advance(days=1)
    assert ask(h, a).status_code == 200


def test_a_persons_day_is_their_own_and_comes_back_with_the_next_one(make_harness: Callable[..., Harness]) -> None:
    """WEB-03: one person cannot use up everyone's searches."""
    h = make_harness({"websearch_searches_per_user_per_day": 1})
    assert ask(h, h.login("user_alice")).status_code == 200

    refused = ask(h, h.login("user_alice"))

    assert (refused.status_code, refused.json()["code"]) == (429, "BUDGET_EXCEEDED")
    assert refused.json()["detail"] == "Your web searches for today are used up. Try again later."
    assert int(refused.headers["retry-after"]) == 86_400 - int(h.clock.now().timestamp()) % 86_400  # until the day ends
    assert ask(h, h.login("user_bob")).status_code == 200  # theirs is their own
    h.clock.advance(days=1)
    assert ask(h, h.login("user_alice")).status_code == 200


def test_everyones_used_up_day_is_said_in_the_log_once_a_day(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """WEB-03: whoever runs the app hears that nobody can search any more, and not once a request."""
    h = make_harness({"websearch_searches_global_per_day": 1})

    def lines() -> list[tuple[str, str]]:
        said = [r for r in caplog.records if r.getMessage() == "websearch_budget_exhausted"]
        return [(r.levelname, getattr(r, "scope", "")) for r in said]

    with caplog.at_level(logging.WARNING):
        assert ask(h, h.login("user_alice")).status_code == 200
        assert lines() == []
        assert ask(h, h.login("user_bob")).status_code == 429
        assert ask(h, h.login("user_carol")).status_code == 429
        assert lines() == [("WARNING", "global")]

        h.clock.advance(days=1)
        assert ask(h, h.login("user_alice")).status_code == 200
        assert ask(h, h.login("user_bob")).status_code == 429
        assert lines() == [("WARNING", "global")] * 2


def test_the_limits_are_one_per_user_across_the_personal_and_organization_routes(
    make_harness: Callable[..., Harness],
) -> None:
    """WEB-03: an organization is no way around the caller's own limit."""
    h = make_harness({"websearch_searches_per_user_per_minute": 1})
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    alice = h.login("user_alice")
    assert ask(h, alice).status_code == 200
    assert ask(h, alice, path=f"/api/v1/orgs/{ACME}/websearch").status_code == 429


def test_a_search_with_no_free_place_is_refused_and_uses_no_quota(make_harness: Callable[..., Harness]) -> None:
    """WEB-03: the place among the calls in flight comes before the limits."""
    h = make_harness({"websearch_searches_per_user_per_minute": 1, "websearch_max_concurrent_searches": 1})
    headers = h.login("user_a")
    in_flight = h.container.websearch.service._in_flight
    assert in_flight.acquire(blocking=False)  # another search is in flight
    try:
        refused = ask(h, headers)
        assert refused.status_code == 429
        assert refused.json()["code"] == "RATE_LIMITED"
    finally:
        in_flight.release()
    assert ask(h, headers).status_code == 200


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (InvalidRequestError("The provider refused this query."), 400, "INVALID_REQUEST"),
        (BudgetExceededError(3600), 429, "BUDGET_EXCEEDED"),
        (DependencyUnavailableError(), 503, "DEPENDENCY_UNAVAILABLE"),
        (ProviderRejectedError(), 503, "NOT_CONFIGURED"),
    ],
    ids=["refused query", "used-up plan", "outage", "refused key"],
)
def test_what_the_provider_says_is_the_kernels_error_and_the_search_counts(
    make_harness: Callable[..., Harness], error: DomainError, status: int, code: str
) -> None:
    """WEB-03: a used-up plan is a budget error, not an outage, and a refused search counts."""
    h = make_harness({"websearch_searches_per_user_per_minute": 1}, search_engine=Engine(error=error))
    a = h.login("user_a")
    failed = ask(h, a)
    assert (failed.status_code, failed.json()["code"]) == (status, code)
    assert failed.headers["content-type"].startswith("application/problem+json")
    again = ask(h, a)
    assert again.json()["code"] == "RATE_LIMITED"  # the failed search used the minute's one


def test_a_disabled_search_answers_503_and_leaves_the_rest_of_the_api_working(
    make_harness: Callable[..., Harness],
) -> None:
    """WEB-01, WEB-06, ENV-02: ``WEBSEARCH_MODE=disabled`` calls nothing, and nothing else depends on it."""
    h = make_harness({"websearch_mode": "disabled"}, search_engine=None)
    a = h.login("user_a")
    refused = ask(h, a)
    assert (refused.status_code, refused.json()["code"]) == (503, "NOT_CONFIGURED")
    assert h.client.get("/api/v1/projects", headers=a).status_code == 200
    assert h.client.get("/api/v1/ready").status_code == 200


def test_a_provider_that_is_down_does_not_fail_readiness(make_harness: Callable[..., Harness]) -> None:
    """WEB-06."""
    h = make_harness(search_engine=Engine(error=DependencyUnavailableError()))
    assert ask(h, h.login("user_a")).status_code == 503
    assert h.client.get("/api/v1/ready").status_code == 200


def test_results_are_filtered_and_deduplicated_before_they_reach_the_caller(
    make_harness: Callable[..., Harness],
) -> None:
    """WEB-04: the filters a provider may lack hold, and duplicates are dropped."""
    engine = Engine(
        page("https://example.com/a?utm_source=x"),
        page("https://example.com/a#part"),
        page("https://docs.example.com/b"),
        page("https://other.org/c"),
    )
    h = make_harness(search_engine=engine)
    a = h.login("user_a")
    every = ask(h, a).json()["results"]
    assert [r["url"] for r in every] == [
        "https://example.com/a?utm_source=x",
        "https://docs.example.com/b",
        "https://other.org/c",
    ]
    one = ask(h, a, include_domains=["example.com"], exclude_domains=["docs.example.com"]).json()["results"]
    assert [r["site"] for r in one] == ["example.com"]


def test_the_diagnostics_check_searches_one_word_and_says_what_it_costs(
    make_harness: Callable[..., Harness],
) -> None:
    """WEB-06: the check runs only when an operator asks, in sandbox, and counts against the limits."""
    engine = Engine(page("https://example.com/a"))
    h = make_harness(
        {**OPERATORS, "websearch_mode": "sandbox", "websearch_api_key": "test-key-not-real"}, search_engine=engine
    )
    ops = h.login("user_ops")
    result = h.client.post("/api/v1/diagnostics/integrations/web_search/check", headers=ops).json()
    assert result["outcome"] == "passed"
    assert "costs one search" in result["summary"]
    assert [(s.query, s.count) for s in engine.asked] == [("example", 1)]


def test_the_diagnostics_check_of_the_mock_is_skipped_and_searches_nothing(
    make_harness: Callable[..., Harness],
) -> None:
    """WEB-06, ENV-02: the mock calls nothing."""
    engine = Engine()
    h = make_harness(OPERATORS, search_engine=engine)
    result = h.client.post("/api/v1/diagnostics/integrations/web_search/check", headers=h.login("user_ops")).json()
    assert result["outcome"] == "skipped"
    assert engine.asked == []


def test_a_refused_key_fails_the_diagnostics_check_with_its_code(make_harness: Callable[..., Harness]) -> None:
    """WEB-06."""
    h = make_harness(
        {**OPERATORS, "websearch_mode": "sandbox", "websearch_api_key": "test-key-not-real"},
        search_engine=Engine(error=ProviderRejectedError()),
    )
    result = h.client.post("/api/v1/diagnostics/integrations/web_search/check", headers=h.login("user_ops")).json()
    assert (result["outcome"], result["error_code"]) == ("failed", "not_configured")

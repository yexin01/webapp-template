"""The search providers' adapters (WEB-01, WEB-03, WEB-05): what each provider receives, what is made of its answer,
how its errors are told apart, and that neither the key nor the query is ever written down.

Every call goes to a stub on the loopback address or to a fake transport: the evidence is mocked, and what the
providers really answer is taken from their documentation (docs/limitations.md).
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.modules.websearch.adapters import BraveSearch, ExaSearch, MockSearch, TavilySearch
from app.modules.websearch.adapters import http as adapter_http
from app.modules.websearch.domain import Freshness, WebSearch, filter_results
from tests.stub_server import Recorded, stub_server

KEY = "canary-search-key-not-real-000"
QUERY = "CANARYQUERY rare diseases of a neighbour"
NOW = datetime(2026, 12, 22, 12, 30, tzinfo=UTC)

ENGINES = {"tavily": TavilySearch, "brave": BraveSearch, "exa": ExaSearch}


def engine(provider: str, url: str = "https://search.invalid", **options: Any) -> Any:
    """An adapter for ``url`` that waits for nothing between attempts."""
    options = {"sleep": lambda _s: None, "jitter": lambda delay: delay, **options}
    if provider == "exa":
        options.setdefault("now", lambda: NOW)
    return ENGINES[provider](api_key=KEY, timeout_seconds=options.pop("timeout", 10.0), base_url=url, **options)


class Streaming(httpx.MockTransport):
    """A fake transport whose answers are streams, as a server's are: the adapter reads the bytes as they arrive."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        if not response.is_stream_consumed:
            return response
        return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content))


def answering(provider: str, handler: Callable[[httpx.Request], httpx.Response], **options: Any) -> Any:
    """An adapter whose client answers through ``handler``."""
    built = engine(provider, **options)
    built._client = httpx.Client(
        base_url="https://search.invalid",
        headers=built._client.headers,
        transport=Streaming(handler),
    )
    return built


def fails(provider: str, response: Callable[[], httpx.Response]) -> tuple[DomainError, int]:
    """The error a search raises when every answer is ``response``, and how many calls were made."""
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return response()

    with pytest.raises(DomainError) as raised:
        answering(provider, handler).search(WebSearch(query=QUERY))
    return raised.value, calls


TAVILY_ANSWER = {
    "query": QUERY,
    "results": [
        {
            "title": "<b>First</b> page",
            "url": "https://www.example.com/a",
            "content": "About &amp; more",
            "score": 0.9,
            "published_date": "Tue, 11 Mar 2025 17:00:00 GMT",
        },
        {"title": "No address", "content": "x"},
        {"title": "Script", "url": "javascript:alert(1)", "content": "x"},
        "not an object",
        {"title": "Second", "url": "https://example.org/b", "content": "y", "published_date": None},
    ],
}
BRAVE_ANSWER = {
    "type": "search",
    "web": {
        "results": [
            {
                "title": "<strong>First</strong> page",
                "url": "https://www.example.com/a",
                "description": "About &amp; more",
                "page_age": "2025-03-11T17:00:00",
            },
            {"title": "Data", "url": "data:text/plain,x", "description": "x"},
            {"title": "Second", "url": "https://example.org/b", "description": "y"},
        ]
    },
}
EXA_ANSWER = {
    "requestId": "r",
    "results": [
        {
            "title": "First page",
            "url": "https://www.example.com/a",
            "publishedDate": "2025-03-11T17:00:00.000Z",
            "highlights": ["About", "&amp; more"],
        },
        {"title": "Credentials", "url": "https://u:p@example.com/", "highlights": ["x"]},
        {"title": "Second", "url": "https://example.org/b", "text": "y"},
    ],
}
ANSWERS = {"tavily": TAVILY_ANSWER, "brave": BRAVE_ANSWER, "exa": EXA_ANSWER}


@pytest.mark.parametrize("provider", ENGINES)
def test_an_answer_becomes_results_of_one_shape(provider: str) -> None:
    """WEB-01, WEB-04: each adapter keeps a result only with an address that may be shown, as plain text."""
    with stub_server(lambda _r: (200, ANSWERS[provider])) as stub:
        first, second = engine(provider, stub.url).search(WebSearch(query=QUERY))
    assert (first.title, first.url, first.snippet, first.site) == (
        "First page",
        "https://www.example.com/a",
        "About & more",
        "example.com",
    )
    assert first.published_at == datetime(2025, 3, 11, 17, 0, tzinfo=UTC)
    assert (second.url, second.snippet, second.published_at) == ("https://example.org/b", "y", None)


class TestTavily:
    def request_for(self, search: WebSearch) -> Recorded:
        with stub_server(lambda _r: (200, {"results": []})) as stub:
            assert engine("tavily", stub.url).search(search) == ()
        [request] = stub.requests
        return request

    def test_what_is_sent(self) -> None:
        """WEB-01: the key in a header, the query in the body."""
        request = self.request_for(WebSearch(query="red kites", count=3))
        assert (request.method, request.path) == ("POST", "/search")
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert request.headers["accept-encoding"] == "identity"
        assert request.json() == {
            "query": "red kites",
            "max_results": 3,
            "search_depth": "basic",
            "include_published_date": True,
        }

    def test_the_filters_are_the_providers_own(self) -> None:
        """WEB-02."""
        body = self.request_for(
            WebSearch(
                query="x",
                freshness=Freshness.WEEK,
                include_domains=("example.com",),
                exclude_domains=("example.org",),
            )
        ).json()
        assert body["filter_by_published_date"] is True  # else Tavily keeps pages that have no date
        assert (body["time_range"], body["include_domains"], body["exclude_domains"]) == (
            "week",
            ["example.com"],
            ["example.org"],
        )

    @pytest.mark.parametrize(
        ("status", "error", "calls"),
        [
            (400, InvalidRequestError, 1),
            (422, InvalidRequestError, 1),
            (401, ProviderRejectedError, 1),
            (403, ProviderRejectedError, 1),
            (404, ProviderRejectedError, 1),
            (432, BudgetExceededError, 1),  # the plan's limit
            (433, BudgetExceededError, 1),  # the pay-as-you-go limit
            (429, DependencyUnavailableError, 3),
            (500, DependencyUnavailableError, 3),
            (503, DependencyUnavailableError, 3),
            (418, DependencyUnavailableError, 1),
        ],
    )
    def test_what_each_status_means(self, status: int, error: type[DomainError], calls: int) -> None:
        """WEB-03: a used-up plan is a budget error, not an outage."""
        raised, made = fails("tavily", lambda: httpx.Response(status, json={"detail": {"error": QUERY}}))
        assert (type(raised), made) == (error, calls)


class TestBrave:
    def request_for(self, search: WebSearch) -> Recorded:
        with stub_server(lambda _r: (200, {"type": "search"})) as stub:
            assert engine("brave", stub.url).search(search) == ()  # a search without "web": nothing found
        [request] = stub.requests
        return request

    def test_what_is_sent(self) -> None:
        """WEB-01, WEB-05: the key in a header, the query in a body, so that it is in no address."""
        request = self.request_for(WebSearch(query="red kites & more", count=3))
        assert (request.method, request.path) == ("POST", "/res/v1/web/search")
        assert request.json() == {
            "q": "red kites & more",
            "count": 3,
            "result_filter": ["web"],
            "text_decorations": False,
        }
        assert request.headers["x-subscription-token"] == KEY
        assert request.headers["accept"] == "application/json"

    def test_it_sends_the_first_75_words(self) -> None:
        """WEB-02: Brave takes no more, and the bounds of a query allow more."""
        words = [f"w{n}" for n in range(80)]
        request = self.request_for(WebSearch(query=" ".join(words)))
        assert request.json()["q"].split(" ") == words[:75]

    @pytest.mark.parametrize(
        ("freshness", "sent"),
        [(Freshness.DAY, "pd"), (Freshness.WEEK, "pw"), (Freshness.MONTH, "pm"), (Freshness.YEAR, "py")],
    )
    def test_freshness_in_braves_words(self, freshness: Freshness, sent: str) -> None:
        """WEB-02."""
        request = self.request_for(WebSearch(query="x", freshness=freshness))
        assert request.json()["freshness"] == sent

    @pytest.mark.parametrize("field", ["include_domains", "exclude_domains"])
    def test_it_asks_for_the_most_results_when_the_domains_are_filtered_here(self, field: str) -> None:
        """WEB-02: a filter the provider lacks is applied to what it returned, so ask for more."""
        request = self.request_for(WebSearch(query="x", count=2, **{field: ("example.com",)}))
        body = request.json()
        assert body["count"] == 20
        assert not {"include_domains", "exclude_domains", field} & set(body)

    def test_the_domains_are_asked_for_in_braves_operators_too(self) -> None:
        """WEB-02: filtering a general search's twenty results often leaves nothing of the domains wanted."""
        search = WebSearch(query="red kites", include_domains=("a.com", "www.b.org"), exclude_domains=("c.net", "d.io"))
        assert self.request_for(search).json()["q"] == (
            "red kites site:a.com OR site:b.org NOT site:c.net NOT site:d.io"
        )

    def test_the_words_come_first_and_the_domains_as_far_as_q_has_room(self) -> None:
        """WEB-02: Brave takes 75 words and 600 characters. Part of the domains wanted would leave out the others, so
        they all go or none does; of those unwanted, as many as fit."""
        words = [f"w{n}" for n in range(70)]
        wanted = tuple(f"wanted{n}.com" for n in range(4))  # 7 words: they do not fit in the 5 left
        search = WebSearch(query=" ".join(words), include_domains=wanted, exclude_domains=("x.com", "y.com", "z.com"))

        assert self.request_for(search).json()["q"].split(" ") == [*words, "NOT", "site:x.com", "NOT", "site:y.com"]

        long = "q" * 400
        domains = tuple(f"{'d' * 60}{n}.example.com" for n in range(10))
        sent = self.request_for(WebSearch(query=long, include_domains=domains[:1], exclude_domains=domains)).json()["q"]
        assert sent.startswith(f"{long} site:{domains[0]} NOT site:{domains[0]}")
        assert len(sent) <= 600
        assert sent.count("NOT site:") == 1

    @pytest.mark.parametrize(
        ("typed", "sent"),
        [
            ("to be or NOT", "to be or site:a.com"),
            ("TO BE OR NOT", "TO BE site:a.com"),
            ("red kites OR", "red kites site:a.com"),
            ('say "red kites', "say red kites site:a.com"),
            ('"red" kites" NOT', '"red" kites site:a.com'),
            ('red "NOT', "red site:a.com"),
            ('the "red kite" OR "buzzard"', 'the "red kite" OR "buzzard" site:a.com'),
            ("NOT", "site:a.com"),
        ],
    )
    def test_the_users_words_do_not_take_the_operators_as_theirs(self, typed: str, sent: str) -> None:
        """WEB-02: a ``NOT`` or ``OR`` at the end, and a quotation mark that is never closed, would turn the domain
        wanted into the one left out, or into words of a phrase."""
        assert self.request_for(WebSearch(query=typed, include_domains=("a.com",))).json()["q"] == sent

    def test_the_users_words_go_as_typed_where_no_operator_follows_them(self) -> None:
        """WEB-02."""
        typed = 'say "red kites OR NOT'
        assert self.request_for(WebSearch(query=typed)).json()["q"] == typed
        full = " ".join([*(f"w{n}" for n in range(74)), "NOT"])  # no room for the three words of the operators
        assert self.request_for(WebSearch(query=full, include_domains=("a.com", "b.org"))).json()["q"] == full

    def test_no_word_of_the_user_widens_what_the_caller_restricted(self) -> None:
        """WEB-02: what the user types goes into the same ``q`` as the operators, and may hold one of its own. What
        comes back is filtered here whatever was asked."""
        pages = [{"url": f"https://{host}/a", "title": host} for host in ("evil.org", "docs.example.com")]
        search = WebSearch(query="x OR site:evil.org", include_domains=("example.com",))
        with stub_server(lambda _r: (200, {"type": "search", "web": {"results": pages}})) as stub:
            found = filter_results(engine("brave", stub.url).search(search), search)

        assert [result.url for result in found] == ["https://docs.example.com/a"]

    @pytest.mark.parametrize(
        ("status", "code", "error", "calls"),
        [
            (429, "RATE_LIMITED", DependencyUnavailableError, 3),
            (429, "QUOTA_LIMITED", BudgetExceededError, 1),
            (402, "CREDIT_EXHAUSTED", BudgetExceededError, 1),
            (402, "USAGE_LIMIT_EXCEEDED", BudgetExceededError, 1),
            (422, "SUBSCRIPTION_TOKEN_INVALID", ProviderRejectedError, 1),
            (422, "VALIDATION", InvalidRequestError, 1),
            (401, "SUBSCRIPTION_TOKEN_INVALID", ProviderRejectedError, 1),
            (403, "API_KEY_PLAN_INACTIVE", ProviderRejectedError, 1),
            (400, "OPTION_NOT_IN_PLAN", ProviderRejectedError, 1),  # an operator's to fix, not a query's
            (500, "INTERNAL", DependencyUnavailableError, 3),
        ],
    )
    def test_what_each_answer_means(self, status: int, code: str, error: type[DomainError], calls: int) -> None:
        """WEB-03: a used-up plan is a budget error, not an outage."""
        body = {"type": "ErrorResponse", "error": {"code": code, "status": status, "detail": QUERY}}
        raised, made = fails("brave", lambda: httpx.Response(status, json=body))
        assert (type(raised), made) == (error, calls)

    @pytest.mark.parametrize(
        ("reset", "wait"),
        [("1, 86400", 86_400), ("1", 3_600), ("soon, later", 3_600), ("1, " + "9" * 400, 3_600), ("1, 0", 3_600)],
    )
    def test_a_used_up_month_says_when_it_ends(self, reset: str, wait: int) -> None:
        """WEB-03: the answer carries what the provider said about when to try again."""
        body = {"error": {"code": "QUOTA_LIMITED"}}
        raised, _ = fails("brave", lambda: httpx.Response(429, json=body, headers={"x-ratelimit-reset": reset}))
        assert isinstance(raised, BudgetExceededError)
        assert raised.retry_after_seconds == wait

    def test_a_rate_limit_is_waited_for_as_braves_header_says(self) -> None:
        """WEB-03."""
        slept: list[float] = []
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(429, json={"error": {"code": "RATE_LIMITED"}}, headers={"x-ratelimit-reset": "2"})
            return httpx.Response(200, json={"type": "search"})

        assert answering("brave", handler, sleep=slept.append).search(WebSearch(query="x")) == ()
        assert slept == [2.0]

    @pytest.mark.parametrize(
        "body",
        [{"type": "search"}, {"type": "search", "web": None}, {"type": "search", "web": {"results": []}}],
        ids=["no web", "web null", "no results"],
    )
    def test_a_search_that_found_nothing_is_empty(self, body: dict[str, Any]) -> None:
        """WEB-01: the reference makes ``web`` nullable."""
        assert answering("brave", lambda _r: httpx.Response(200, json=body)).search(WebSearch(query="x")) == ()

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"type": "ErrorResponse", "error": {"code": "RATE_LIMITED", "status": 429}},
            {"error": {"code": "RATE_LIMITED"}},
            {"message": "maintenance"},
            {"web": None},
            {"web": []},
            {"web": "none"},
            {"web": {"results": None}},
            {"type": "search", "web": []},
        ],
        ids=[
            "empty",
            "an error answer",
            "an error",
            "a message",
            "web null of no search",
            "web a list",
            "web text",
            "no list of results",
            "a search with a list for web",
        ],
    )
    def test_an_answer_that_is_not_a_search_is_an_outage(self, body: dict[str, Any]) -> None:
        """WEB-03, WEB-06: an error is never read as "nothing found"."""
        raised, made = fails("brave", lambda: httpx.Response(200, json=body))
        assert (type(raised), made) == (DependencyUnavailableError, 1)


class TestExa:
    def request_for(self, search: WebSearch) -> Recorded:
        with stub_server(lambda _r: (200, {"results": []})) as stub:
            assert engine("exa", stub.url).search(search) == ()
        [request] = stub.requests
        return request

    def test_what_is_sent(self) -> None:
        """WEB-01: the key in a header, the query in the body, and highlights as the snippet."""
        request = self.request_for(WebSearch(query="red kites", count=3))
        assert (request.method, request.path) == ("POST", "/search")
        assert request.headers["x-api-key"] == KEY
        assert request.json() == {
            "query": "red kites",
            "numResults": 3,
            "type": "auto",
            "contents": {"highlights": {"maxCharacters": 1000}},
        }

    @pytest.mark.parametrize(
        ("freshness", "start"),
        [
            (Freshness.DAY, "2026-12-21T12:30:00.000Z"),
            (Freshness.WEEK, "2026-12-15T12:30:00.000Z"),
            (Freshness.MONTH, "2026-11-21T12:30:00.000Z"),
            (Freshness.YEAR, "2025-12-22T12:30:00.000Z"),
        ],
    )
    def test_freshness_is_a_date_to_publish_after(self, freshness: Freshness, start: str) -> None:
        """WEB-02."""
        assert self.request_for(WebSearch(query="x", freshness=freshness)).json()["startPublishedDate"] == start

    def test_the_domains_are_the_providers_own_filters(self) -> None:
        """WEB-02."""
        body = self.request_for(
            WebSearch(query="x", include_domains=("example.com",), exclude_domains=("example.org",))
        ).json()
        assert (body["includeDomains"], body["excludeDomains"]) == (["example.com"], ["example.org"])

    def test_a_highlight_that_is_not_text_is_left_out(self) -> None:
        """WEB-04."""
        answer = {"results": [{"url": "https://example.com/a", "highlights": ["a", None, 5, "b"]}]}
        with stub_server(lambda _r: (200, answer)) as stub:
            [found] = engine("exa", stub.url).search(WebSearch(query="x"))
        assert found.snippet == "a b"

    @pytest.mark.parametrize(
        ("status", "tag", "error", "calls"),
        [
            (400, "INVALID_REQUEST_BODY", InvalidRequestError, 1),
            (400, "NUM_RESULTS_EXCEEDED", ProviderRejectedError, 1),  # the plan allows fewer results
            (400, "FEATURE_UNAVAILABLE_IN_REGION", ProviderRejectedError, 1),
            (401, "INVALID_API_KEY", ProviderRejectedError, 1),
            (402, "NO_MORE_CREDITS", BudgetExceededError, 1),
            (402, "API_KEY_BUDGET_EXCEEDED", BudgetExceededError, 1),
            (402, "TEAM_BUDGET_EXCEEDED", BudgetExceededError, 1),
            (402, "X402_PAYMENT_REQUIRED", ProviderRejectedError, 1),  # no key was accepted at all
            (403, "PROHIBITED_CONTENT", InvalidRequestError, 1),
            (403, "CONTENT_FILTER_ERROR", InvalidRequestError, 1),
            (403, "TEAM_BLOCKED", ProviderRejectedError, 1),
            (429, "RATE_LIMIT_EXCEEDED", DependencyUnavailableError, 3),
            (503, "SERVICE_OVERLOADED", DependencyUnavailableError, 3),
        ],
    )
    def test_what_each_answer_means(self, status: int, tag: str, error: type[DomainError], calls: int) -> None:
        """WEB-03."""
        raised, made = fails("exa", lambda: httpx.Response(status, json={"error": QUERY, "tag": tag}))
        assert (type(raised), made) == (error, calls)


class TestCalls:
    """What every adapter's calls share: retries within one timeout, no redirects, bounded answers."""

    @pytest.mark.parametrize(
        ("headers", "calls"),
        [
            ({"retry-after": "1"}, 3),
            ({"retry-after": "60"}, 1),  # too long to wait for
            ({"retry-after": "soon"}, 3),  # no guidance
            ({}, 3),
        ],
    )
    def test_a_retry_waits_only_as_long_as_it_can(self, headers: dict[str, str], calls: int) -> None:
        """WEB-03: at most two retries."""
        _, made = fails("tavily", lambda: httpx.Response(429, headers=headers))
        assert made == calls

    def test_retries_share_one_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """WEB-03: WEBSEARCH_TIMEOUT_SECONDS bounds a search, not each of its attempts."""
        now = [1_000.0]
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _s: None))
        timeouts: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"]["read"])
            if len(timeouts) == 1:
                now[0] += 7.0  # the first attempt used 7 s of the 10 s
                return httpx.Response(503, headers={"retry-after": "1"})
            return httpx.Response(200, json={"results": []})

        def sleep(seconds: float) -> None:
            now[0] += seconds

        answering("tavily", handler, sleep=sleep).search(WebSearch(query="x"))
        assert timeouts == [pytest.approx(10.0), pytest.approx(2.0)]

    def test_a_retry_that_cannot_fit_is_not_made(self) -> None:
        """WEB-03."""
        _, made = fails("tavily", lambda: httpx.Response(429, headers={"retry-after": "5"}))
        assert made == 3  # 5 s fits in 10 s: tried again
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(429, headers={"retry-after": "5"})

        with pytest.raises(DependencyUnavailableError):
            answering("tavily", handler, timeout=3.0).search(WebSearch(query="x"))
        assert calls == 1

    @pytest.mark.parametrize(
        ("date", "calls", "waits"),
        [
            ("Wed, 21 Oct 2015 07:28:00 GMT", 3, [0.0, 0.0]),  # passed: nothing left to wait for
            ("Fri, 01 Jan 2100 00:00:00 GMT", 1, []),  # too long to wait for
        ],
    )
    def test_a_wait_given_as_a_date_is_read(self, date: str, calls: int, waits: list[float]) -> None:
        """WEB-03: ``Retry-After`` may be a date."""
        asked: list[float] = []
        made = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal made
            made += 1
            return httpx.Response(429, headers={"retry-after": date})

        with pytest.raises(DependencyUnavailableError):
            answering("tavily", handler, sleep=asked.append).search(WebSearch(query="x"))
        assert (made, asked) == (calls, waits)

    def test_connecting_to_one_address_has_a_bound_of_its_own(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """WEB-03: a name's addresses are tried one after another, so a silent one leaves time for the next."""
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: 1_000.0, sleep=lambda _s: None))
        timeouts: list[dict[str, float]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"])
            return httpx.Response(200, json={"results": []})

        answering("tavily", handler).search(WebSearch(query="x"))
        assert timeouts == [{"connect": 3.0, "read": 10.0, "write": 10.0, "pool": 10.0}]

    @pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError])
    def test_a_network_failure_is_tried_again_and_then_an_outage(self, error: type[httpx.TransportError]) -> None:
        """WEB-06: a provider that is down affects only what searches."""
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise error(f"failed for {request.url}", request=request)

        with pytest.raises(DependencyUnavailableError):
            answering("brave", handler).search(WebSearch(query=QUERY))
        assert calls == 3

    def test_a_redirect_is_not_followed(self) -> None:
        """A redirect would send the query, and for some providers the key, somewhere else."""
        with stub_server(lambda _r: (200, {})) as elsewhere:
            raised, calls = fails("brave", lambda: httpx.Response(302, headers={"location": f"{elsewhere.url}/stolen"}))
        assert (type(raised), calls, elsewhere.requests) == (ProviderRejectedError, 1, [])

    @pytest.mark.parametrize("status", [200, 429])
    @pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "gzip, identity"])
    def test_a_compressed_answer_is_refused_without_being_read(self, status: int, encoding: str) -> None:
        """A few kilobytes can unpack to gigabytes before a count of bytes sees them: nothing is unpacked."""

        class MustNotBeRead(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                raise AssertionError("the compressed answer was read")

        raised, calls = fails(
            "tavily",
            lambda: httpx.Response(status, headers={"content-encoding": encoding}, stream=MustNotBeRead()),
        )
        assert (type(raised), calls) == (DependencyUnavailableError, 1)

    def test_an_answer_that_says_identity_is_read(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            headers = {"content-encoding": "identity"}
            return httpx.Response(200, headers=headers, stream=httpx.ByteStream(b'{"results": []}'))

        assert answering("tavily", handler).search(WebSearch(query="x")) == ()

    def test_an_answer_too_large_is_not_read_whole(self) -> None:
        """A search's answer is small; a provider that sends more is not believed."""
        read = 0

        class Endless(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                nonlocal read
                for _ in range(10_000):
                    read += 65_536
                    yield b"x" * 65_536

        raised, calls = fails("tavily", lambda: httpx.Response(200, stream=Endless()))
        assert (type(raised), calls) == (DependencyUnavailableError, 1)
        assert read <= adapter_http.MAX_RESPONSE_BYTES + 65_536

    @pytest.mark.parametrize(
        "content",
        [b"<html>not json</html>", b"", b"[" * 100_000, b'{"results": "none"}', b"[1, 2]", b'"text"'],
    )
    def test_an_answer_of_another_shape_is_an_outage(self, content: bytes) -> None:
        """WEB-06."""
        raised, _ = fails("tavily", lambda: httpx.Response(200, content=content))
        assert type(raised) is DependencyUnavailableError

    @pytest.mark.parametrize(
        "results",
        [["https://example.com/a"], [{"link": "https://example.com/a", "title": "A"}], [{"url": None}, 5]],
        ids=["strings", "the address under another name", "no address"],
    )
    def test_a_list_whose_items_have_no_address_is_an_outage(self, results: list[Any]) -> None:
        """WEB-06: a provider that changes the shape of its items is noticed, not read as "nothing found"."""
        raised, made = fails("tavily", lambda: httpx.Response(200, json={"results": results}))
        assert (type(raised), made) == (DependencyUnavailableError, 1)

    def test_an_item_with_an_address_that_cannot_be_shown_is_dropped_without_a_fuss(self) -> None:
        """WEB-04: such an address is the page's, and the answer is a search's."""
        answer = {"results": [{"url": "ftp://example.com/a"}, {"title": "no address"}]}
        with stub_server(lambda _r: (200, answer)) as stub:
            assert engine("tavily", stub.url).search(WebSearch(query="x")) == ()

    def test_the_client_is_closed_with_the_adapter(self) -> None:
        built = engine("tavily")
        built.close()
        assert built._client.is_closed


class TestMock:
    def test_its_results_are_about_the_query_and_the_same_every_time(self) -> None:
        """WEB-01: the mock needs no key, calls nothing and answers deterministically."""
        kites = WebSearch(query="red kites", echo_query=True)
        found = MockSearch().search(kites)
        assert found == MockSearch().search(kites)
        assert [r.site for r in found] == ["example.com", "example.org", "example.net"]
        assert all("red kites" in r.title or "red kites" in r.snippet for r in found)
        assert sum(r.published_at is not None for r in found) == 1
        assert found != MockSearch().search(WebSearch(query="otters", echo_query=True))

    def test_it_repeats_the_query_only_for_a_caller_that_asks(self) -> None:
        """AST-05: a caller whose results a model reads gets back nothing the model wrote, without knowing to ask."""
        found = MockSearch().search(WebSearch(query="red.example/kites"))
        assert len(found) == 3
        assert not any("kites" in f"{r.title} {r.url} {r.snippet}" for r in found)

    @pytest.mark.parametrize("query", ["nothing", "Nothing to see", "there is nothing here"])
    def test_a_query_with_nothing_in_it_finds_nothing(self, query: str) -> None:
        """So that the empty state can be seen."""
        assert MockSearch().search(WebSearch(query=query)) == ()

    def test_a_long_query_is_cut_in_its_results(self) -> None:
        """WEB-04: the mock's text is bounded like a provider's."""
        found = MockSearch().search(WebSearch(query="x" * 400, echo_query=True))
        assert all(len(r.title) <= 300 and len(r.snippet) <= 1_000 for r in found)


# -- Privacy (WEB-05) ----------------------------------------------------------------------------------------------


@pytest.fixture
def log_output(caplog: pytest.LogCaptureFixture) -> Callable[[], str]:
    """Everything that is logged at DEBUG, as an operator chasing a problem would have it, but for httpx and httpcore:
    their lines name the host of each request, so an app sets both to WARNING, as this one does when it configures its
    logging (tests/unit/test_redaction.py)."""
    for library in ("httpx", "httpcore"):
        caplog.set_level(logging.WARNING, logger=library)
    caplog.set_level(logging.DEBUG)  # last: the level of the capture itself is the one that was set last
    formatter = logging.Formatter()
    # The message with its traceback, and every field a log call added.
    return lambda: "".join(f"{formatter.format(record)} {vars(record)}\n" for record in caplog.records)


@pytest.mark.parametrize("provider", ENGINES)
@pytest.mark.parametrize("outcome", ["success", "refused", "outage", "used up", "network"])
def test_neither_the_key_nor_the_query_reaches_a_log_or_an_error(
    provider: str, outcome: str, log_output: Callable[[], str]
) -> None:
    """WEB-05, T-29: no log line, error or trace holds the query, the key or a search's address."""
    used_up = {"tavily": 432, "brave": 402, "exa": 402}[provider]

    def handler(request: httpx.Request) -> httpx.Response:
        if outcome == "network":
            raise httpx.ConnectError(f"cannot connect to {request.url} with {KEY}", request=request)
        status = {"success": 200, "refused": 400, "outage": 500, "used up": used_up}[outcome]
        body = {"type": "search", "results": [], "error": {"code": QUERY, "detail": QUERY}, "tag": QUERY}
        return httpx.Response(status, json=body)

    built = answering(provider, handler)
    shown = ""
    try:
        built.search(WebSearch(query=QUERY))
    except DomainError as exc:
        shown = "".join(traceback.format_exception(exc)) + str(exc) + repr(exc)
    written = log_output() + shown + repr(WebSearch(query=QUERY))
    if outcome != "success":
        assert shown
        assert "websearch_request_failed" in written
    for secret in ("CANARY", "rare", "neighbour", KEY, "search.invalid"):  # the host alone: each path differs
        assert secret not in written, f"{secret} was written for {provider}, {outcome}"


@pytest.mark.parametrize("provider", ENGINES)
def test_a_refusal_that_is_one_string_is_not_read_as_a_code(provider: str, log_output: Callable[[], str]) -> None:
    """WEB-05: a code is read only where the provider names one. A body that is one bare string, which could quote the
    query in the shape of a code, is never logged."""
    with pytest.raises(DomainError):
        answering(provider, lambda _request: httpx.Response(400, json="CANARY_QUERY_ECHOED")).search(
            WebSearch(query=QUERY)
        )
    written = log_output()
    assert "websearch_request_failed" in written
    assert "CANARY" not in written

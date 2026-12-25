"""Reranking over HTTP: the permission, the bounds of a call, the order of the limits, and what a provider that
refuses, fails, lies or is not configured answers (RRK-01 to RRK-05). The provider is the mock or a fake: none is
called here (the adapters have their own tests against a stub server)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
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
from app.modules.rerank.domain import Ranked
from app.modules.rerank.probe import PROBE_DOCUMENTS, PROBE_QUERY
from tests.conftest import Harness

pytestmark = pytest.mark.db

RERANK = "/api/v1/rerank"
ACME = "org_acme"
ORG_RERANK = f"/api/v1/orgs/{ACME}/rerank"
OPERATORS = {"diagnostics_operator_ids": "user_ops"}
SANDBOX = {**OPERATORS, "rerank_mode": "sandbox", "rerank_api_key": "test-key-not-real"}
QUERY = "CANARYQUERY when is a refund paid"
DOCUMENTS = [
    "Parcels leave within a day.",
    "CANARYDOCUMENT A refund is paid within ten days.",
    "The shop opens at nine.",
]


class Reranker:
    """A fake reranker: it records what it was sent, and ranks last first, answers ``ranking`` or raises ``error``."""

    name = "fake"
    model = "fake-model"

    def __init__(self, error: Exception | None = None, ranking: tuple[Ranked, ...] | None = None) -> None:
        self.error, self.ranking = error, ranking
        self.sent: list[tuple[str, tuple[str, ...]]] = []

    def rerank(
        self, query: str, documents: Sequence[str], *, timeout_seconds: float | None = None
    ) -> tuple[Ranked, ...]:
        self.sent.append((query, tuple(documents)))
        if self.error is not None:
            raise self.error
        if self.ranking is not None:
            return self.ranking
        count = len(documents)
        return tuple(Ranked(index, (index + 1) / count) for index in reversed(range(count)))


def ask(h: Harness, headers: dict[str, str], path: str = RERANK, **body: Any) -> Any:
    return h.client.post(path, json={"query": "refund", "documents": ["one", "two"], **body}, headers=headers)


def member(h: Harness, user: str = "user_alice") -> dict[str, str]:
    h.directory.set(user, [ExternalMembership(ACME, Role.MEMBER)])
    return h.login(user)


def test_a_call_orders_the_documents_and_names_the_provider_and_the_model(harness: Harness) -> None:
    """RRK-01, RRK-02: a signed-in person gets every document once, best first; the mock's order means something."""
    response = ask(harness, harness.login("user_alice"), query=QUERY, documents=DOCUMENTS)
    assert response.status_code == 200
    body = response.json()
    assert (body["provider"], body["model"]) == ("mock", "shared-words")
    assert [result["index"] for result in body["results"]] == [1, 0, 2]
    assert set(body["results"][0]) == {"index", "score"}
    scores = [result["score"] for result in body["results"]]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] > scores[2]


def test_an_organization_member_reranks_and_a_stranger_does_not(make_harness: Callable[..., Harness]) -> None:
    """RRK-02, TEN-05: the organization route needs a membership; a stranger is answered like a missing route."""
    h = make_harness()
    alice = member(h)
    h.directory.set("user_bob", [])
    assert ask(h, alice, path=ORG_RERANK).status_code == 200
    assert ask(h, h.login("user_bob"), path=ORG_RERANK).status_code == 404


@pytest.mark.parametrize("path", [RERANK, ORG_RERANK])
def test_a_call_needs_a_signed_in_caller(harness: Harness, path: str) -> None:
    """RRK-02."""
    assert harness.client.post(path, json={"query": "refund", "documents": ["one"]}).status_code == 401


def test_the_provider_is_sent_each_distinct_text_once_cleaned_and_cut_and_no_empty_one(
    make_harness: Callable[..., Harness],
) -> None:
    """RRK-02: what is sent is not the caller's list, and the answer still names every one of the caller's documents
    exactly once: equal texts side by side, the empty ones last in their own order."""
    reranker = Reranker()
    h = make_harness({"rerank_max_document_characters": 100}, reranker=reranker)
    documents = ["first", "   ", "second\u200b", "first", "", "x" * 150, " second "]
    response = ask(h, h.login("user_a"), query="  When\n\tis  it\u200b paid ", documents=documents)
    assert response.status_code == 200
    assert reranker.sent == [("When is it paid", ("first", "second", "x" * 100))]
    results = response.json()["results"]
    # The fake ranks what it was sent last first: the long one, then "second" (twice), then "first" (twice).
    assert [result["index"] for result in results] == [5, 2, 6, 0, 3, 1, 4]
    assert [result["score"] for result in results[-2:]] == [0.0, 0.0]
    assert results[1]["score"] == results[2]["score"]


@pytest.mark.parametrize(("top_n", "indexes"), [(1, [2]), (2, [2, 1]), (3, [2, 1, 0]), (100, [2, 1, 0])])
def test_top_n_cuts_the_order_and_one_larger_than_the_list_returns_all_of_it(
    make_harness: Callable[..., Harness], top_n: int, indexes: list[int]
) -> None:
    """RRK-02: the provider still ranks every document, so the cut is of the whole order."""
    reranker = Reranker()
    h = make_harness(reranker=reranker)
    response = ask(h, h.login("user_a"), documents=["a", "b", "c"], top_n=top_n)
    assert [result["index"] for result in response.json()["results"]] == indexes
    assert reranker.sent == [("refund", ("a", "b", "c"))]


def test_one_document_has_one_order(harness: Harness) -> None:
    """Design §5: a single document is ranked, not refused."""
    response = ask(harness, harness.login("user_a"), documents=["only one"])
    assert [result["index"] for result in response.json()["results"]] == [0]


def test_only_empty_documents_are_no_call_and_use_no_quota(make_harness: Callable[..., Harness]) -> None:
    """RRK-02, design §5: nothing is sent, so nothing is paid for or counted, and they come back in their own order."""
    reranker = Reranker()
    h = make_harness({"rerank_calls_per_user_per_minute": 1}, reranker=reranker)
    a = h.login("user_a")
    response = ask(h, a, documents=["", "  ", "\u200b"])
    assert response.status_code == 200
    assert [(result["index"], result["score"]) for result in response.json()["results"]] == [
        (0, 0.0),
        (1, 0.0),
        (2, 0.0),
    ]
    assert reranker.sent == []
    assert ask(h, a).status_code == 200  # the one call of this minute was not used up


@pytest.mark.parametrize(
    "body",
    [
        {"query": "", "documents": ["a"]},
        {"query": "   \t\n ", "documents": ["a"]},
        {"query": "\u200b\u2060", "documents": ["a"]},
        {"query": "x" * 1001, "documents": ["a"]},
        {"query": "x" * 4001, "documents": ["a"]},
        {"query": "ok", "documents": []},
        {"query": "ok", "documents": ["a"] * 101},
        {"query": "ok", "documents": "a"},
        {"query": "ok", "documents": [1]},
        {"query": "ok", "documents": [None]},
        {"query": "ok", "documents": [["a"]]},
        {"query": "ok"},
        {"documents": ["a"]},
        {"query": "ok", "documents": ["a"], "top_n": 0},
        {"query": "ok", "documents": ["a"], "top_n": 101},
        {"query": "ok", "documents": ["a"], "unknown": 1},
        {},
    ],
    ids=lambda body: str(body)[:60],
)
@pytest.mark.parametrize("path", [RERANK, ORG_RERANK])
def test_a_request_outside_the_bounds_is_refused_before_anything_counts(
    make_harness: Callable[..., Harness], path: str, body: dict[str, Any]
) -> None:
    """RRK-02, RRK-03: a 422 calls no provider and uses no quota."""
    reranker = Reranker()
    h = make_harness({"rerank_calls_per_user_per_minute": 1}, reranker=reranker)
    a = member(h, "user_a")
    refused = h.client.post(path, json=body, headers=a)
    assert refused.status_code == 422
    assert reranker.sent == []
    assert ask(h, a, path=path).status_code == 200  # the one call of this minute was not used up


def test_the_largest_call_is_accepted(make_harness: Callable[..., Harness]) -> None:
    """RRK-02: a query of exactly 1,000 characters once it is cleaned, and 100 documents."""
    reranker = Reranker()
    h = make_harness(reranker=reranker)
    documents = [f"document {number}" for number in range(100)]
    response = ask(h, h.login("user_a"), query=" " * 50 + "x" * 1000 + " " * 50, documents=documents)
    assert response.status_code == 200
    assert sorted(result["index"] for result in response.json()["results"]) == list(range(100))
    [(query, sent)] = reranker.sent
    assert (len(query), len(sent)) == (1000, 100)


def test_a_refused_request_repeats_neither_the_query_nor_a_document(harness: Harness) -> None:
    """RRK-05: the error of a call that is out of bounds carries none of what was sent."""
    a = harness.login("user_a")
    too_long = ask(harness, a, query="my-private-diagnosis " * 60, documents=["a private letter"])
    too_many = ask(harness, a, query="ok", documents=["a private letter"] * 101)
    wrong_type = ask(harness, a, query="ok", documents=["a private letter", 7])
    for refused in (too_long, too_many, wrong_type):
        assert refused.status_code == 422
        assert "diagnosis" not in refused.text
        assert "private letter" not in refused.text


def test_the_callers_minute_and_then_everyones_day_bound_the_calls(make_harness: Callable[..., Harness]) -> None:
    """RRK-03: the caller's own limit is told apart from the day's budget that every account shares."""
    reranker = Reranker()
    h = make_harness({"rerank_calls_per_user_per_minute": 2, "rerank_calls_global_per_day": 3}, reranker=reranker)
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
    assert len(reranker.sent) == 3  # nothing past a limit reached the provider
    h.clock.advance(days=1)
    assert ask(h, a).status_code == 200


def test_a_persons_day_is_their_own_and_comes_back_with_the_next_one(make_harness: Callable[..., Harness]) -> None:
    """RRK-03: one person cannot use up everyone's calls."""
    h = make_harness({"rerank_calls_per_user_per_day": 1})
    assert ask(h, h.login("user_alice")).status_code == 200

    refused = ask(h, h.login("user_alice"))

    assert (refused.status_code, refused.json()["code"]) == (429, "BUDGET_EXCEEDED")
    assert refused.json()["detail"] == "Your reranking calls for today are used up. Try again later."
    assert int(refused.headers["retry-after"]) == 86_400 - int(h.clock.now().timestamp()) % 86_400  # until the day ends
    assert ask(h, h.login("user_bob")).status_code == 200  # theirs is their own
    h.clock.advance(days=1)
    assert ask(h, h.login("user_alice")).status_code == 200


def test_everyones_used_up_day_is_said_in_the_log_once_a_day(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """RRK-03: whoever runs the app hears that nobody can rerank any more, and not once a request."""
    h = make_harness({"rerank_calls_global_per_day": 1})

    def lines() -> list[tuple[str, str]]:
        said = [r for r in caplog.records if r.getMessage() == "rerank_budget_exhausted"]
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
    """RRK-03: an organization is no way around the caller's own limit."""
    h = make_harness({"rerank_calls_per_user_per_minute": 1})
    alice = member(h)
    assert ask(h, alice).status_code == 200
    refused = ask(h, alice, path=ORG_RERANK)
    assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED")


def test_a_call_with_no_free_place_is_refused_and_uses_no_quota(make_harness: Callable[..., Harness]) -> None:
    """RRK-03: the place among the calls in flight comes before the limits."""
    h = make_harness({"rerank_calls_per_user_per_minute": 1, "rerank_max_concurrent_calls": 1})
    headers = h.login("user_a")
    in_flight = h.container.rerank.service._in_flight
    assert in_flight.acquire(blocking=False)  # another call is in flight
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
        (InvalidRequestError(f"The provider refused {QUERY}."), 400, "INVALID_REQUEST"),
        (BudgetExceededError(3600), 429, "BUDGET_EXCEEDED"),
        (DependencyUnavailableError(), 503, "DEPENDENCY_UNAVAILABLE"),
        (ProviderRejectedError(), 503, "NOT_CONFIGURED"),
    ],
    ids=["refused request", "used-up plan", "outage", "refused key"],
)
@pytest.mark.parametrize("path", [RERANK, ORG_RERANK])
def test_what_the_provider_says_is_the_kernels_error_and_the_call_counts(
    make_harness: Callable[..., Harness], path: str, error: DomainError, status: int, code: str
) -> None:
    """RRK-03: a used-up plan is a budget error, not an outage, and a refused call counts."""
    h = make_harness({"rerank_calls_per_user_per_minute": 1}, reranker=Reranker(error=error))
    a = member(h, "user_a")
    failed = ask(h, a, path=path)
    assert (failed.status_code, failed.json()["code"]) == (status, code)
    assert failed.headers["content-type"].startswith("application/problem+json")
    again = ask(h, a, path=path)
    assert again.json()["code"] == "RATE_LIMITED"  # the failed call used the minute's one


@pytest.mark.parametrize(
    "ranking",
    [
        (Ranked(0, 0.9), Ranked(0, 0.8)),  # one named twice, one missing
        (Ranked(0, 0.9),),  # one missing
        (Ranked(0, 0.9), Ranked(2, 0.8)),  # out of range
        (Ranked(0, 0.9), Ranked(1, float("nan"))),  # a score that is no number
        (Ranked(0, 0.9), Ranked(1, float("inf"))),
    ],
    ids=["twice", "missing", "out of range", "nan", "inf"],
)
def test_an_adapter_whose_ranking_is_no_order_is_an_outage_never_a_wrong_order(
    make_harness: Callable[..., Harness], ranking: tuple[Ranked, ...]
) -> None:
    """RRK-04: the service checks the ranking again, so an adapter that forgot to cannot make an answer that names a
    document twice or leaves one out."""
    h = make_harness(reranker=Reranker(ranking=ranking))
    failed = ask(h, h.login("user_a"))
    assert (failed.status_code, failed.json()["code"]) == (503, "DEPENDENCY_UNAVAILABLE")


def test_nothing_of_a_call_is_logged_or_answered_back(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """RRK-05: the query and the documents are in no log line and in no error, whether the call succeeds or fails."""
    with caplog.at_level(logging.DEBUG):
        fine = make_harness()
        assert ask(fine, fine.login("user_a"), query=QUERY, documents=DOCUMENTS).status_code == 200
        for error in (DependencyUnavailableError(), InvalidRequestError("The reranker refused the request."), None):
            ranking = None if error else (Ranked(5, 0.5),)
            h = make_harness(reranker=Reranker(error=error, ranking=ranking))
            failed = ask(h, h.login("user_a"), query=QUERY, documents=DOCUMENTS)
            assert failed.status_code in (400, 503)
            assert "CANARY" not in failed.text
    formatter = logging.Formatter()
    written = "".join(f"{formatter.format(record)} {vars(record)}\n" for record in caplog.records)
    assert "rerank" in written  # the calls were logged as requests
    for word in ("CANARY", "refund is paid", "Parcels"):
        assert word not in written


def test_a_disabled_reranker_answers_503_and_leaves_the_rest_of_the_api_working(
    make_harness: Callable[..., Harness],
) -> None:
    """RRK-01, ENV-02: ``RERANK_MODE=disabled`` calls nothing, and nothing else depends on it."""
    h = make_harness({"rerank_mode": "disabled", "rerank_calls_per_user_per_minute": 1}, reranker=None)
    a = h.login("user_a")
    for _ in range(2):  # and it uses no quota: there is nothing to pay for
        refused = ask(h, a)
        assert (refused.status_code, refused.json()["code"]) == (503, "NOT_CONFIGURED")
    assert h.client.get("/api/v1/projects", headers=a).status_code == 200
    assert h.client.get("/api/v1/ready").status_code == 200


def test_a_provider_that_is_down_does_not_fail_readiness(make_harness: Callable[..., Harness]) -> None:
    """RRK-01: readiness does not depend on the reranker."""
    h = make_harness(reranker=Reranker(error=DependencyUnavailableError()))
    assert ask(h, h.login("user_a")).status_code == 503
    assert h.client.get("/api/v1/ready").status_code == 200


def test_the_diagnostics_check_orders_two_sentences_and_says_what_it_costs(
    make_harness: Callable[..., Harness],
) -> None:
    """RRK-01: the check runs only when an operator asks, in sandbox, and counts against the limits."""
    reranker = Reranker(ranking=(Ranked(0, 0.9), Ranked(1, 0.1)))
    h = make_harness({**SANDBOX, "rerank_calls_per_user_per_minute": 1}, reranker=reranker)
    ops = h.login("user_ops")
    result = h.client.post("/api/v1/diagnostics/integrations/rerank/check", headers=ops).json()
    assert result["outcome"] == "passed"
    assert "the sentence that answers it first" in result["summary"]
    assert "counts against the limits" in result["summary"]
    assert reranker.sent == [(PROBE_QUERY, PROBE_DOCUMENTS)]
    assert ask(h, ops).status_code == 429  # the check was the minute's one call


def test_the_diagnostics_check_says_when_the_other_sentence_came_first(make_harness: Callable[..., Harness]) -> None:
    """RRK-01: an order is an order, but one that puts the bicycle first says something of the model."""
    h = make_harness(SANDBOX, reranker=Reranker())  # the fake ranks last first
    result = h.client.post("/api/v1/diagnostics/integrations/rerank/check", headers=h.login("user_ops")).json()
    assert result["outcome"] == "passed"
    assert "the other sentence first" in result["summary"]
    assert "RERANK_MODEL" in result["summary"]


def test_the_diagnostics_check_of_the_mock_is_skipped_and_calls_nothing(make_harness: Callable[..., Harness]) -> None:
    """RRK-01, ENV-02: the mock calls nothing."""
    reranker = Reranker()
    h = make_harness(OPERATORS, reranker=reranker)
    result = h.client.post("/api/v1/diagnostics/integrations/rerank/check", headers=h.login("user_ops")).json()
    assert result["outcome"] == "skipped"
    assert reranker.sent == []


def test_a_refused_key_fails_the_diagnostics_check_with_its_code(make_harness: Callable[..., Harness]) -> None:
    """RRK-01."""
    h = make_harness(SANDBOX, reranker=Reranker(error=ProviderRejectedError()))
    result = h.client.post("/api/v1/diagnostics/integrations/rerank/check", headers=h.login("user_ops")).json()
    assert (result["outcome"], result["error_code"]) == ("failed", "not_configured")


def test_the_integrations_page_names_the_provider_and_no_secret(make_harness: Callable[..., Harness]) -> None:
    """RRK-05: what an operator reads holds neither the key nor the address."""
    h = make_harness({**SANDBOX, "rerank_base_url": "https://gateway.internal.example/v1"}, reranker=Reranker())
    listed = h.client.get("/api/v1/diagnostics/integrations", headers=h.login("user_ops"))
    assert listed.status_code == 200
    [rerank] = [entry for entry in listed.json()["integrations"] if entry["key"] == "rerank"]
    assert (rerank["name"], rerank["mode"]) == ("Reranking", "sandbox")
    assert rerank["details"][:2] == ["Provider: cohere", "Model: rerank-v5.0-pro"]
    assert "test-key-not-real" not in listed.text
    assert "gateway.internal.example" not in listed.text

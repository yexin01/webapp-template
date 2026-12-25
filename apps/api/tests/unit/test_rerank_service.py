"""The order before cost, for every caller (RRK-02, RRK-03): permission, the bounds of a call, a place, the user's
limits, the day's budget, then the provider. The route and other modules all go through this service. And the order it
gives another module's search (RRK-05), which never fails the search.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence

import pytest

from app.kernel.authorization import Permission
from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    InvalidRequestError,
    NotConfiguredError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.rerank import service as rerank_service
from app.modules.rerank.adapters import MockReranker
from app.modules.rerank.domain import MAX_DOCUMENTS, RERANK_RUN, SEARCH_CANDIDATES, Ranked
from app.modules.rerank.service import RerankService

USER = uuid.uuid4()
QUERY = "CANARYQUERY what a neighbour is ill with"
LETTER = "CANARYDOCUMENT a private letter"


def context() -> TenantContext:
    return TenantContext(user_id=USER, external_user_id="user_a", kind=ContextKind.PERSONAL)


class Limiter:
    """Counts hits, and refuses a bucket whose limit is used up."""

    def __init__(self, used_up: str = "") -> None:
        self.hits: list[tuple[str, int, int]] = []
        self.used_up = used_up

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.hits.append((bucket, limit, window_seconds))
        if self.used_up and bucket.startswith(self.used_up):
            raise RateLimitedError(retry_after_seconds=42)


class Reranker:
    """Ranks the documents it is sent last first, so that its order is never the order given."""

    name = "fake"
    model = "fake-model"

    def __init__(self, failure: Exception | None = None, during: Callable[[], None] = lambda: None) -> None:
        self.calls: list[tuple[str, tuple[str, ...], float | None]] = []
        self.failure = failure
        self.during = during

    def rerank(
        self, query: str, documents: Sequence[str], *, timeout_seconds: float | None = None
    ) -> tuple[Ranked, ...]:
        self.calls.append((query, tuple(documents), timeout_seconds))
        self.during()
        if self.failure:
            raise self.failure
        count = len(documents)
        return tuple(Ranked(index, (index + 1) / count) for index in reversed(range(count)))


def service(
    reranker: object | None, limiter: Limiter | None = None, *, places: int = 2, cut: int = 20
) -> RerankService:
    return RerankService(
        reranker,  # type: ignore[arg-type]
        limiter or Limiter(),  # type: ignore[arg-type]
        max_document_characters=cut,
        calls_per_user_per_minute=3,
        calls_per_user_per_day=4,
        calls_global_per_day=5,
        max_concurrent_calls=places,
    )


# -- One call (RRK-02, RRK-03) --------------------------------------------------------------------------------------


def test_the_users_limits_and_the_days_budget_come_before_the_provider() -> None:
    """RRK-03."""
    limiter, reranker = Limiter(), Reranker()
    ranking = service(reranker, limiter).rerank(context(), "a question", ["one", "two", "three"])
    assert ranking == (Ranked(2, 1.0), Ranked(1, 2 / 3), Ranked(0, 1 / 3))
    assert limiter.hits == [
        (f"rerank:user:{USER}", 3, 60),
        (f"rerank:user-day:{USER}", 4, 86_400),
        ("rerank:global", 5, 86_400),
    ]
    assert len(reranker.calls) == 1


def test_the_provider_is_sent_what_is_left_of_a_call_once_it_is_bounded() -> None:
    """RRK-02: the query cleaned, each document cut, an empty one not sent, the same text sent once."""
    reranker = Reranker()
    documents = ["  alpha  ", "", "b" * 50, "alpha", "\u200b", "gamma"]
    ranking = service(reranker, cut=20).rerank(context(), "  a\u200b   question\n", documents)
    assert reranker.calls == [("a question", ("alpha", "b" * 20, "gamma"), None)]
    # Every document of the call exactly once: gamma, the long one, both copies of alpha, then the empty ones.
    assert [ranked.index for ranked in ranking] == [5, 2, 0, 3, 1, 4]
    assert [ranked.score for ranked in ranking] == [1.0, 2 / 3, 1 / 3, 1 / 3, 0.0, 0.0]


def test_only_empty_documents_are_no_call_and_count_against_nothing() -> None:
    """Design §5: nothing is sent, so nothing is paid for; they come back in their own order."""
    limiter, reranker = Limiter(), Reranker()
    ranking = service(reranker, limiter).rerank(context(), "a question", ["", "  ", "\u200b", "\u200d", "\u2800"])
    assert ranking == (Ranked(0, 0.0), Ranked(1, 0.0), Ranked(2, 0.0), Ranked(3, 0.0), Ranked(4, 0.0))
    assert (limiter.hits, reranker.calls) == ([], [])


def test_a_query_of_which_nothing_can_be_seen_is_no_call_and_counts_against_nothing() -> None:
    """RRK-02: it is refused before a place is taken or the minute counted."""
    limiter, reranker = Limiter(), Reranker()
    with pytest.raises(InvalidRequestError):
        service(reranker, limiter).rerank(context(), "\u200d\u200d", ["a document"])
    assert (limiter.hits, reranker.calls) == ([], [])


def test_one_document_is_still_a_call() -> None:
    """Design §5: its score is the provider's to give."""
    reranker = Reranker()
    assert service(reranker).rerank(context(), "a question", ["only"]) == (Ranked(0, 1.0),)
    assert len(reranker.calls) == 1


@pytest.mark.parametrize(("top_n", "indexes"), [(None, [3, 2, 1, 0]), (1, [3]), (2, [3, 2]), (4, [3, 2, 1, 0])])
def test_top_n_cuts_the_order(top_n: int | None, indexes: list[int]) -> None:
    """RRK-02: the provider ranks every document, and the cut is made here, so equal and empty documents count."""
    ranking = service(Reranker()).rerank(context(), "a question", ["a", "b", "c", "d"], top_n)
    assert [ranked.index for ranked in ranking] == indexes


def test_a_top_n_larger_than_the_list_gives_all_of_it() -> None:
    """Design §5."""
    ranking = service(Reranker()).rerank(context(), "a question", ["a", "", "a"], top_n=MAX_DOCUMENTS)
    assert [ranked.index for ranked in ranking] == [0, 2, 1]


@pytest.mark.parametrize(
    ("query", "documents", "top_n"),
    [
        ("", ["a"], None),
        ("\u200b ", ["a"], None),
        ("x" * 1_001, ["a"], None),
        ("a question", [], None),
        ("a question", ["a"] * (MAX_DOCUMENTS + 1), None),
        ("a question", ["a"], 0),
        ("a question", ["a"], -1),
    ],
    ids=["no query", "a query that shows nothing", "a long query", "no document", "101 documents", "top_n 0", "-1"],
)
def test_a_call_out_of_bounds_is_refused_before_anything_is_counted(
    query: str, documents: list[str], top_n: int | None
) -> None:
    """RRK-02: bounded before it costs."""
    limiter, reranker = Limiter(), Reranker()
    with pytest.raises(InvalidRequestError):
        service(reranker, limiter).rerank(context(), query, documents, top_n)
    assert (limiter.hits, reranker.calls) == ([], [])


@pytest.mark.parametrize(
    ("used_up", "error"),
    [
        ("rerank:user", RateLimitedError),
        ("rerank:user-day", BudgetExceededError),
        ("rerank:global", BudgetExceededError),
    ],
)
def test_past_a_limit_nothing_is_called(used_up: str, error: type[RateLimitedError]) -> None:
    """RRK-03: past the minute it is RATE_LIMITED; past a day, their own or everyone's, BUDGET_EXCEEDED."""
    reranker = Reranker()
    with pytest.raises(error) as raised:
        service(reranker, Limiter(used_up)).rerank(context(), "a question", ["a", "b"])
    assert type(raised.value) is error
    assert (raised.value.retry_after_seconds, reranker.calls) == (42, [])


def test_a_user_past_their_minute_spends_none_of_the_days() -> None:
    """RRK-03."""
    limiter = Limiter("rerank:user")
    with pytest.raises(RateLimitedError):
        service(Reranker(), limiter).rerank(context(), "a question", ["a", "b"])
    assert [bucket.split(":")[1] for bucket, *_ in limiter.hits] == ["user"]


def test_a_user_past_their_day_spends_none_of_everyones() -> None:
    """RRK-03."""
    limiter = Limiter("rerank:user-day")
    with pytest.raises(BudgetExceededError):
        service(Reranker(), limiter).rerank(context(), "a question", ["a", "b"])
    assert [bucket.split(":")[1] for bucket, *_ in limiter.hits] == ["user", "user-day"]


def test_a_call_in_flight_takes_a_place_and_a_taken_place_uses_no_quota() -> None:
    """RRK-03: at most RERANK_MAX_CONCURRENT_CALLS calls at once, whoever makes them."""
    limiter = Limiter()
    refused: list[RateLimitedError] = []
    reranking = service(Reranker(during=lambda: again()), limiter, places=1)

    def again() -> None:
        with pytest.raises(RateLimitedError) as raised:
            reranking.rerank(context(), "another question", ["a", "b"])
        refused.append(raised.value)

    assert reranking.rerank(context(), "a question", ["a", "b"])
    assert [error.retry_after_seconds for error in refused] == [1]
    assert len(limiter.hits) == 3  # the first call's own


@pytest.mark.parametrize(
    "failure", [DependencyUnavailableError(), InvalidRequestError(), BudgetExceededError(1), RuntimeError("boom")]
)
def test_a_call_the_provider_refused_counted_and_gives_its_place_back(failure: Exception) -> None:
    """RRK-03: a refused call still counts, and the next one finds a place."""
    limiter = Limiter()
    reranker = Reranker(failure=failure)
    reranking = service(reranker, limiter, places=1)
    for _ in range(2):
        with pytest.raises(type(failure)):
            reranking.rerank(context(), "a question", ["a", "b"])
    assert (len(reranker.calls), len(limiter.hits)) == (2, 6)


def test_the_permission_comes_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """RRK-02: a call needs rerank:run, checked before the call is read, counted or made."""

    def refuse(_ctx: TenantContext, permission: Permission) -> None:
        assert permission is RERANK_RUN
        raise ForbiddenError()

    monkeypatch.setattr(rerank_service, "authorize", refuse)
    limiter, reranker = Limiter(), Reranker()
    with pytest.raises(ForbiddenError):
        service(reranker, limiter).rerank(context(), "", [])
    assert (limiter.hits, reranker.calls) == ([], [])


def test_everyone_signed_in_may_rerank() -> None:
    """RRK-02: in the personal context and in every organization role."""
    assert (RERANK_RUN.name, RERANK_RUN.personal, RERANK_RUN.org_roles) == ("rerank:run", True, frozenset(Role))


def test_a_disabled_reranker_calls_nothing_and_counts_nothing() -> None:
    """RRK-01: RERANK_MODE=disabled answers 503 and uses no quota, also for a call with nothing to send."""
    limiter = Limiter()
    disabled = service(None, limiter)
    for documents in (["a", "b"], [""]):
        with pytest.raises(NotConfiguredError):
            disabled.rerank(context(), "a question", documents)
    assert (limiter.hits, disabled.provider, disabled.model) == ([], "", "")


def test_the_provider_and_its_model_are_named() -> None:
    assert (service(Reranker()).provider, service(Reranker()).model) == ("fake", "fake-model")


def test_the_callers_time_is_handed_to_the_provider() -> None:
    reranker = Reranker()
    service(reranker).rerank(context(), "a question", ["a", "b"], timeout_seconds=2.5)
    assert reranker.calls[0][2] == 2.5


class Lying:
    """An adapter of one's own that does not hold the port's contract."""

    name = "lying"
    model = ""

    def __init__(self, ranking: tuple[Ranked, ...]) -> None:
        self.ranking = ranking

    def rerank(
        self, query: str, documents: Sequence[str], *, timeout_seconds: float | None = None
    ) -> tuple[Ranked, ...]:
        return self.ranking


@pytest.mark.parametrize(
    "ranking",
    [
        (Ranked(0, 0.9),),
        (Ranked(0, 0.9), Ranked(0, 0.8)),
        (Ranked(0, 0.9), Ranked(2, 0.8)),
        (Ranked(0, 0.9), Ranked(1, float("nan"))),
        (Ranked(0, 0.9), Ranked(1, 0.8), Ranked(1, 0.7)),
    ],
    ids=["one missing", "one twice", "one out of range", "a score that is no number", "one too many"],
)
def test_a_ranking_that_is_no_order_is_the_providers_failure_whatever_the_adapter(
    ranking: tuple[Ranked, ...], caplog: pytest.LogCaptureFixture
) -> None:
    """RRK-04: the answer names every document exactly once, or there is no answer."""
    caplog.set_level(logging.WARNING)
    with pytest.raises(DependencyUnavailableError):
        service(Lying(ranking)).rerank(context(), "a question", ["a", "b"])
    [record] = [record for record in caplog.records if record.message == "rerank_request_failed"]
    assert (record.provider, record.reason) == ("lying", "unexpected_answer")


def test_a_ranking_out_of_order_is_put_in_order() -> None:
    """Best first, whatever order an adapter returns its results in."""
    ranking = service(Lying((Ranked(0, 0.1), Ranked(1, 0.9)))).rerank(context(), "a question", ["a", "b"])
    assert ranking == (Ranked(1, 0.9), Ranked(0, 0.1))


# -- The order of another module's search (RRK-05) ----------------------------------------------------------------


def skipped(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.message == "rerank_search_skipped"]


class TestTheOrderOfASearch:
    def test_is_the_rerankers_for_the_first_candidates_and_the_rest_stay_as_they_were(self) -> None:
        """RRK-05, ADR-0010 G5 item 3: one call for the first 40 candidates, whatever the search found."""
        assert SEARCH_CANDIDATES == 40
        reranker = Reranker()
        texts = [f"passage {number}" for number in range(45)]
        order = service(reranker, cut=4_000).order_for_search(context(), "a question", texts, 30.0)
        assert order == (*reversed(range(40)), 40, 41, 42, 43, 44)
        [(query, sent, timeout)] = reranker.calls
        assert (query, sent, timeout) == ("a question", tuple(texts[:40]), 30.0)

    def test_counts_against_the_callers_limits_like_any_call(self) -> None:
        """RRK-05: one caller's passages, under that caller's limits."""
        limiter = Limiter()
        assert service(Reranker(), limiter).order_for_search(context(), "a question", ["a", "b"], 30.0) == (1, 0)
        assert [bucket for bucket, *_ in limiter.hits] == [
            f"rerank:user:{USER}",
            f"rerank:user-day:{USER}",
            "rerank:global",
        ]

    def test_names_every_candidate_once_also_when_some_are_equal_or_empty(self) -> None:
        order = service(Reranker()).order_for_search(context(), "a question", ["a", "", "a", "b"], 30.0)
        assert order == (3, 0, 2, 1)

    @pytest.mark.parametrize("texts", [[], ["only one"]])
    def test_is_not_asked_for_with_nothing_to_order(self, texts: list[str], caplog: pytest.LogCaptureFixture) -> None:
        """RRK-05: one candidate has one order, so no call is paid for and nothing is said."""
        caplog.set_level(logging.DEBUG)
        limiter, reranker = Limiter(), Reranker()
        assert service(reranker, limiter).order_for_search(context(), "a question", texts, 30.0) is None
        assert (limiter.hits, reranker.calls, skipped(caplog)) == ([], [], [])

    @pytest.mark.parametrize("left", [0.0, -3.0])
    def test_is_not_asked_for_with_no_time_left(self, left: float, caplog: pytest.LogCaptureFixture) -> None:
        """RRK-05: the search's deadline still holds."""
        caplog.set_level(logging.DEBUG)
        limiter, reranker = Limiter(), Reranker()
        assert service(reranker, limiter).order_for_search(context(), "a question", ["a", "b"], left) is None
        assert (limiter.hits, reranker.calls) == ([], [])
        [record] = skipped(caplog)
        assert (record.levelno, record.reason) == (logging.WARNING, "no_time")

    @pytest.mark.parametrize(
        ("failure", "level", "reason"),
        [
            (DependencyUnavailableError(f"down for {QUERY}"), logging.WARNING, "dependency_unavailable"),
            (InvalidRequestError(f"refused {LETTER}"), logging.WARNING, "invalid_request"),
            (ProviderRejectedError(), logging.ERROR, "provider_rejected"),
            (BudgetExceededError(9, f"used up by {QUERY}"), logging.INFO, "budget_exceeded"),
            (RateLimitedError(9), logging.INFO, "rate_limited"),
        ],
    )
    def test_a_failing_reranker_leaves_the_fused_order_and_one_log_line(
        self, failure: DomainError, level: int, reason: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """RRK-05: a worse order is better than no answer. The line names the reason, never the query or a text; what
        failed is a warning, a key the provider refuses an error (an operator has to act), and what a limit decided
        neither."""
        caplog.set_level(logging.DEBUG)
        reranker = Reranker(failure=failure)
        assert service(reranker).order_for_search(context(), QUERY, [LETTER, f"{LETTER} 2"], 30.0) is None
        [record] = skipped(caplog)
        assert (record.levelno, record.reason) == (level, reason)
        self.holds_nothing_of_the_call(caplog)

    @pytest.mark.parametrize(
        ("used_up", "reason"),
        [("rerank:user", "rate_limited"), ("rerank:user-day", "budget_exceeded"), ("rerank:global", "budget_exceeded")],
    )
    def test_a_caller_past_a_limit_gets_the_fused_order(
        self, used_up: str, reason: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """RRK-05: over a limit, the search answers all the same."""
        caplog.set_level(logging.DEBUG)
        reranker = Reranker()
        searching = service(reranker, Limiter(used_up))
        assert searching.order_for_search(context(), QUERY, [LETTER, f"{LETTER} 2"], 30.0) is None
        assert reranker.calls == []
        assert [(record.levelno, record.reason) for record in skipped(caplog)] == [(logging.INFO, reason)]

    def test_no_free_place_leaves_the_fused_order(self, caplog: pytest.LogCaptureFixture) -> None:
        """RRK-05: a search does not wait for a place."""
        caplog.set_level(logging.DEBUG)
        orders: list[tuple[int, ...] | None] = []
        searching = service(Reranker(during=lambda: again()), places=1)

        def again() -> None:
            orders.append(searching.order_for_search(context(), "another question", ["a", "b"], 30.0))

        assert searching.order_for_search(context(), "a question", ["a", "b"], 30.0) == (1, 0)
        assert orders == [None]
        assert [(record.levelno, record.reason) for record in skipped(caplog)] == [(logging.INFO, "rate_limited")]

    def test_a_caller_without_the_permission_gets_the_fused_order(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """RRK-05: an application that narrows rerank:run does not break the search that asks."""
        caplog.set_level(logging.DEBUG)

        def refuse(_ctx: TenantContext, _permission: Permission) -> None:
            raise ForbiddenError()

        monkeypatch.setattr(rerank_service, "authorize", refuse)
        limiter, reranker = Limiter(), Reranker()
        assert service(reranker, limiter).order_for_search(context(), "a question", ["a", "b"], 30.0) is None
        assert (limiter.hits, reranker.calls) == ([], [])
        assert [(record.levelno, record.reason) for record in skipped(caplog)] == [(logging.INFO, "forbidden")]

    def test_a_disabled_reranker_leaves_the_fused_order_and_says_so_quietly(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """RRK-05: off is a setting, not a fault: one line at INFO."""
        caplog.set_level(logging.DEBUG)
        assert service(None).order_for_search(context(), "a question", ["a", "b"], 30.0) is None
        [record] = skipped(caplog)
        assert (record.levelno, record.reason) == (logging.INFO, "disabled")

    def test_a_lying_reranker_leaves_the_fused_order(self, caplog: pytest.LogCaptureFixture) -> None:
        """RRK-04, RRK-05: a ranking that is no order is never used as one."""
        caplog.set_level(logging.DEBUG)
        lying = Lying((Ranked(0, 0.9), Ranked(0, 0.8)))
        assert service(lying).order_for_search(context(), "a question", ["a", "b"], 30.0) is None
        assert [(record.levelno, record.reason) for record in skipped(caplog)] == [
            (logging.WARNING, "dependency_unavailable")
        ]

    def test_a_fault_of_any_kind_leaves_the_fused_order(self, caplog: pytest.LogCaptureFixture) -> None:
        """RRK-05: also one that is no error of the domain. The line names its type and not its words, which can
        quote the text."""
        caplog.set_level(logging.DEBUG)
        reranker = Reranker(failure=RuntimeError(f"could not encode {LETTER} for {QUERY}"))
        assert service(reranker).order_for_search(context(), QUERY, [LETTER, f"{LETTER} 2"], 30.0) is None
        [record] = skipped(caplog)
        assert (record.levelno, record.reason, record.error_type) == (logging.ERROR, "fault", "RuntimeError")
        self.holds_nothing_of_the_call(caplog)

    @staticmethod
    def holds_nothing_of_the_call(caplog: pytest.LogCaptureFixture) -> None:
        formatter = logging.Formatter()
        written = "".join(f"{formatter.format(record)} {vars(record)}\n" for record in caplog.records)
        for secret in ("CANARY", "neighbour", "private letter"):
            assert secret not in written


def test_the_mock_gives_a_search_an_order_that_means_something() -> None:
    """RRK-01, RRK-05: with the mock, the passage that holds the question's words comes first."""
    texts = ["Shipping (Delivery)\n\nParcels leave within a day.", "Refunds\n\nA refund is paid within ten days."]
    order = service(MockReranker(), cut=4_000).order_for_search(context(), "when is a refund paid", texts, 30.0)
    assert order == (1, 0)

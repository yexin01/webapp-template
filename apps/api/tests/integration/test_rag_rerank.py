"""The knowledge base's search in a reranker's order (RRK-05): where a reranker is set up, the first candidates of a
search come in the order it gives, a passage stays whole, and whatever keeps it from answering leaves the search its own
order and an answer; where none is set up, the search is as it was. The reranker is a fake behind the real service: no
provider is called here."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from typing import Any

import httpx
import pytest

from app.kernel.authorization import Permission
from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.rerank import service as rerank_service
from app.modules.rerank.adapters import CompatibleReranker
from app.modules.rerank.domain import SEARCH_CANDIDATES, Ranked
from tests.conftest import Harness, superuser_query
from tests.llm_fakes import ScriptedChatModel, says
from tests.rag_helpers import Embedder, add_text, added, ask, search

pytestmark = pytest.mark.db

ACME = "org_acme"
# A reranker is set up: only then is the knowledge base given one. The fake stands in for the provider, so this key is
# sent nowhere.
SET_UP = {"rerank_mode": "sandbox", "rerank_api_key": "test-key-not-real"}
QUERY = "CANARYQUERY when are refunds paid"
LEAVE = "## Leave\n\nSixteen weeks of leave are paid."
DOCUMENTS = (
    ("Money", "CANARYTEXT Refunds are paid within fourteen days of the request."),
    ("Time off", "Holidays are booked in the shared calendar."),
    ("Shipping", "Parcels leave the warehouse within a day."),
    ("Handbook", LEAVE),
)


class Reranker:
    """A fake reranker. It keeps what it was sent and ranks last first, unless a test gives it an error to raise, an
    order to answer with, something to do while it is asked, or an adapter to ask in its place."""

    name = "fake"
    model = "fake-model"

    def __init__(self) -> None:
        self.error: Exception | None = None
        self.ranking: Callable[[int], tuple[Ranked, ...]] | None = None
        self.during: Callable[[], None] | None = None
        self.instead: Any = None
        self.sent: list[tuple[str, tuple[str, ...], float | None]] = []

    def rerank(
        self, query: str, documents: Sequence[str], *, timeout_seconds: float | None = None
    ) -> tuple[Ranked, ...]:
        self.sent.append((query, tuple(documents), timeout_seconds))
        if self.during is not None:
            self.during()
        if self.error is not None:
            raise self.error
        if self.instead is not None:
            ranked: tuple[Ranked, ...] = self.instead.rerank(query, documents, timeout_seconds=timeout_seconds)
            return ranked
        count = len(documents)
        if self.ranking is not None:
            return self.ranking(count)
        return tuple(Ranked(index, (index + 1) / count) for index in reversed(range(count)))


def knowledge(
    make_harness: Callable[..., Harness], reranker: Any, settings: dict[str, Any] | None = None, **more: Any
) -> Harness:
    """An application with a reranker set up, ``reranker`` in its place, and Alice's four documents."""
    h = make_harness({**SET_UP, **(settings or {})}, reranker=reranker, **more)
    for title, text in DOCUMENTS:
        added(add_text(h, "user_alice", title, text))
    return h


def searched(h: Harness, query: str = QUERY, *, user: str = "user_alice", **more: Any) -> dict[str, Any]:
    r = search(h, user, query, **more)
    assert r.status_code == 200, r.text
    return r.json()


def texts(answer: dict[str, Any]) -> list[str]:
    return [passage["text"] for passage in answer["passages"]]


def own_order(h: Harness, reranker: Reranker, query: str = QUERY, **more: Any) -> dict[str, Any]:
    """What the search answers in its own order: with a reranker that is down. It writes a log line of its own, which
    a test that reads the log clears."""
    reranker.error = DependencyUnavailableError("down")
    try:
        return searched(h, query, **more)
    finally:
        reranker.error = None
        reranker.sent.clear()


def counted(h: Harness) -> list[str]:
    """What a reranking call has been counted against (RRK-03): the buckets written."""
    rows = superuser_query(
        h.database_url, "SELECT bucket_key FROM app.rate_limit_counters WHERE bucket_key LIKE 'rerank:%%'"
    )
    return sorted(str(bucket) for (bucket,) in rows)


def skipped(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    """The level and the reason of each line that says a search was not reranked."""
    return [(r.levelname, r.reason) for r in caplog.records if r.getMessage() == "rerank_search_skipped"]


def written(caplog: pytest.LogCaptureFixture) -> str:
    """Everything the log lines hold: their words and their fields."""
    formatter = logging.Formatter()
    return "".join(f"{formatter.format(record)} {vars(record)}\n" for record in caplog.records)


# -- The order ------------------------------------------------------------------------------------------------------


def test_a_search_comes_in_the_order_the_reranker_gives(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    own = own_order(h, reranker)

    given = searched(h)

    assert len(own["passages"]) == len(DOCUMENTS)
    assert texts(given) == texts(own)[::-1]  # the fake ranks last first
    assert (own["reranked"], given["reranked"]) == (False, True)
    assert {bucket.split(":")[1] for bucket in counted(h)} == {"global", "user", "user-day"}


def test_a_passage_keeps_its_document_its_title_its_label_and_its_score(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    h = make_harness(SET_UP, reranker=reranker)
    ids = {title: added(add_text(h, "user_alice", title, text)) for title, text in DOCUMENTS}
    own = own_order(h, reranker)

    given = searched(h)

    def by_text(answer: dict[str, Any]) -> list[dict[str, Any]]:
        return sorted(answer["passages"], key=lambda passage: passage["text"])

    assert by_text(given) == by_text(own)  # the same passages, whole: only their places changed
    assert {(p["document_id"], p["title"], p["text"]) for p in given["passages"]} == {
        (ids[title], title, text) for title, text in DOCUMENTS
    }
    [handbook] = [p for p in given["passages"] if p["title"] == "Handbook"]
    assert (handbook["label"], handbook["text"]) == ("Leave", LEAVE)
    # A score is still the fusion's: it says nothing of the new order, and `reranked` says so.
    assert [p["score"] for p in given["passages"]] == [p["score"] for p in own["passages"]][::-1]


def test_the_reranker_gets_the_question_and_each_passage_under_its_title(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    own = own_order(h, reranker)

    searched(h, f"  {QUERY}\u200b  ")

    [(query, documents, timeout)] = reranker.sent
    assert query == QUERY  # as the search cleaned it
    # As the embedding model was given them (RAG-04): a passage seldom says which document it is from.
    assert list(documents) == [
        f"{p['title']} ({p['label']})\n\n{p['text']}" if p["label"] else f"{p['title']}\n\n{p['text']}"
        for p in own["passages"]
    ]
    assert f"Handbook (Leave)\n\n{LEAVE}" in documents
    assert timeout == 80.0  # what the search has left; the adapter takes RERANK_TIMEOUT_SECONDS where that is less


def test_the_number_of_passages_asked_for_is_taken_from_the_new_order(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    own = own_order(h, reranker)

    assert texts(searched(h, limit=1)) == texts(own)[-1:]  # the reranker's first, not the search's own first
    assert len(reranker.sent[-1][1]) == len(DOCUMENTS)  # every candidate was ranked, whatever the number asked for


def test_only_the_first_forty_candidates_are_sent(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    h = make_harness({**SET_UP, "writes_per_user_per_minute": 600}, reranker=reranker)
    for n in range(45):
        added(add_text(h, "user_alice", f"Note {n:02d}", f"Note {n:02d} is about the pump."))
    own = own_order(h, reranker, "pump", limit=20)

    given = searched(h, "pump", limit=20)

    [(_, documents, _)] = reranker.sent
    assert len(documents) == SEARCH_CANDIDATES == 40
    sent = [document.split("\n\n")[1] for document in documents]
    assert sent[:20] == texts(own)  # the search's first candidates, in its own order
    assert texts(given) == sent[::-1][:20]
    assert given["reranked"] is True


def test_passages_next_to_each_other_still_come_as_one(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    text = " ".join(f"Sentence {n} is about the warranty of the pump." for n in range(1, 60))
    document_id = added(add_text(h, "user_alice", "Warranty", text))

    given = searched(h, "warranty of the pump")

    assert given["reranked"] is True
    assert len(reranker.sent[-1][1]) > len(DOCUMENTS) + 1  # the document's passages were ranked one by one
    [warranty] = [p for p in given["passages"] if p["title"] == "Warranty"]
    assert warranty["text"].count("Sentence 40 is about") == 1  # joined in the order of the text, overlap removed
    assert warranty["document_id"] == document_id


def test_an_answer_is_written_from_the_passages_in_the_new_order(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    model = ScriptedChatModel(says("Fourteen days [1]."), says("Fourteen days [1]."))
    h = make_harness(SET_UP, reranker=reranker, chat_model=model)
    first, second = "Refunds are paid within fourteen days.", "Refunds are paid by bank transfer."
    added(add_text(h, "user_alice", "Money", first))
    added(add_text(h, "user_alice", "Bank", second))

    def places() -> list[int]:
        asked = model.requests[-1].messages[0].text
        return [asked.index(first), asked.index(second)]

    reranker.error = DependencyUnavailableError("down")
    assert ask(h, "user_alice", "refunds paid").status_code == 200
    own = places()
    reranker.error = None
    assert ask(h, "user_alice", "refunds paid").status_code == 200

    assert (own[0] < own[1]) != (places()[0] < places()[1])  # the model reads them the other way round


# -- Where no reranker is set up ------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["mock", "disabled"])
def test_where_no_reranker_is_set_up_a_search_asks_nothing_counts_nothing_and_logs_nothing(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture, mode: str
) -> None:
    """RRK-05, ADR-0010 G5: the mock shows reranking on its own page and route, and a disabled reranker is off. Neither
    changes what the knowledge base answers, as without the pack. The module holds a reranker here (the fake), and the
    knowledge base is not given it."""
    reranker = Reranker()
    h = make_harness({"rerank_mode": mode}, reranker=reranker)
    for title, text in DOCUMENTS:
        added(add_text(h, "user_alice", title, text))

    with caplog.at_level(logging.DEBUG):
        given = searched(h)
        assert ask(h, "user_alice", "refunds paid").status_code == 200

    assert (len(given["passages"]), given["reranked"]) == (len(DOCUMENTS), False)
    assert (reranker.sent, counted(h)) == ([], [])
    assert [r.getMessage() for r in caplog.records if r.getMessage().startswith("rerank")] == []


# -- Whatever keeps the reranker from answering ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (DependencyUnavailableError("CANARYERROR down"), ("WARNING", "dependency_unavailable")),
        (BudgetExceededError(3600), ("INFO", "budget_exceeded")),
        (ProviderRejectedError(), ("ERROR", "provider_rejected")),
        (InvalidRequestError("CANARYERROR too long"), ("WARNING", "invalid_request")),
        (RuntimeError("CANARYERROR a fault"), ("ERROR", "fault")),
    ],
    ids=["down", "a used-up plan", "a refused key", "a refused request", "a fault"],
)
def test_a_reranker_that_fails_leaves_the_search_its_own_order_and_an_answer(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture, error: Exception, said: tuple[str, str]
) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    own = own_order(h, reranker)
    reranker.error = error
    caplog.clear()

    with caplog.at_level(logging.DEBUG):
        given = searched(h)

    assert given == own
    assert given["reranked"] is False
    assert skipped(caplog) == [said]  # one line, with a reason code
    assert "CANARY" not in written(caplog)  # and neither the question, nor a passage, nor an error's words


@pytest.mark.parametrize(
    "ranking",
    [
        lambda count: tuple(Ranked(index + 1, 0.5) for index in range(count)),
        lambda count: tuple(Ranked(0, 0.5) for _ in range(count)),
        lambda count: tuple(Ranked(index, 0.5) for index in range(count - 1)),
        lambda count: tuple(Ranked(index, math.nan) for index in range(count)),
        lambda count: (),
    ],
    ids=["an index out of range", "an index twice", "one missing", "a score that is no number", "nothing"],
)
def test_a_reranker_that_lies_leaves_the_search_its_own_order_and_an_answer(
    make_harness: Callable[..., Harness],
    caplog: pytest.LogCaptureFixture,
    ranking: Callable[[int], tuple[Ranked, ...]],
) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    own = own_order(h, reranker)
    reranker.ranking = ranking
    caplog.clear()

    with caplog.at_level(logging.DEBUG):
        given = searched(h)

    assert given == own
    assert skipped(caplog) == [("WARNING", "dependency_unavailable")]
    assert "CANARY" not in written(caplog)


def test_a_provider_that_does_not_answer_in_time_is_asked_once_and_the_search_keeps_its_own_order(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """RRK-03, RRK-05: through an adapter itself. Its deadline ends the wait, a call that was sent is not sent again,
    and the search answers in its own order."""
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    own = own_order(h, reranker)
    asked: list[httpx.Request] = []

    def too_slow(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        raise httpx.ReadTimeout("CANARYERROR no answer in time", request=request)

    adapter = CompatibleReranker(base_url="https://rerank.invalid", api_key=None, model="", timeout_seconds=10.0)
    adapter._client = httpx.Client(base_url="https://rerank.invalid", transport=httpx.MockTransport(too_slow))
    reranker.instead = adapter
    caplog.clear()

    with caplog.at_level(logging.DEBUG):
        given = searched(h)

    assert given == own
    assert len(asked) == 1  # sent, and perhaps run and billed: never sent again
    assert skipped(caplog) == [("WARNING", "dependency_unavailable")]
    assert "CANARY" not in written(caplog)


@pytest.mark.parametrize(
    ("settings", "reason"),
    [
        ({"rerank_calls_per_user_per_minute": 1}, "rate_limited"),
        ({"rerank_calls_per_user_per_day": 1}, "budget_exceeded"),
        ({"rerank_calls_global_per_day": 1}, "budget_exceeded"),
    ],
    ids=["the minute", "the person's day", "everyone's day"],
)
def test_past_a_limit_or_a_budget_a_search_keeps_its_own_order(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture, settings: dict[str, int], reason: str
) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker, settings)
    first = searched(h)

    with caplog.at_level(logging.DEBUG):
        second = searched(h)

    assert (first["reranked"], second["reranked"]) == (True, False)
    assert texts(second) == texts(first)[::-1]  # its own order: the fake had turned it round
    assert len(reranker.sent) == 1  # the call past the limit was not made
    assert skipped(caplog) == [("INFO", reason)]  # what a limit decided is said, and is no warning


def test_a_search_is_a_call_like_any_other_against_the_callers_limits(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker, {"rerank_calls_per_user_per_minute": 2})
    body = {"query": "refunds", "documents": ["one", "two"]}

    assert searched(h)["reranked"] is True
    assert h.client.post("/api/v1/rerank", json=body, headers=h.login("user_alice")).status_code == 200
    assert searched(h)["reranked"] is False  # the third call of the minute, whichever way it came
    assert h.client.post("/api/v1/rerank", json=body, headers=h.login("user_alice")).status_code == 429
    assert h.client.post("/api/v1/rerank", json=body, headers=h.login("user_bob")).status_code == 200


def test_with_no_free_place_among_the_calls_a_search_keeps_its_own_order(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker, {"rerank_max_concurrent_calls": 1})
    in_flight = h.container.rerank.service._in_flight
    assert in_flight.acquire(blocking=False)  # another call holds the one place
    try:
        with caplog.at_level(logging.DEBUG):
            given = searched(h)
    finally:
        in_flight.release()

    assert (given["reranked"], reranker.sent) == (False, [])
    assert skipped(caplog) == [("INFO", "rate_limited")]
    assert searched(h)["reranked"] is True  # the place is free again


def test_a_caller_who_may_not_rerank_gets_the_search_in_its_own_order(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    own = own_order(h, reranker)
    # An application that grants the permission to fewer callers: here, to nobody in a personal context.
    monkeypatch.setattr(rerank_service, "RERANK_RUN", Permission("rerank:run", personal=False))
    caplog.clear()

    with caplog.at_level(logging.DEBUG):
        given = searched(h)

    assert given == own
    assert reranker.sent == []
    assert skipped(caplog) == [("INFO", "forbidden")]


def test_the_switch_turns_only_the_knowledge_bases_question_off(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """RERANK_KNOWLEDGE=false: no call, no line, and the route still reranks."""
    reranker = Reranker()
    h = knowledge(make_harness, reranker, {"rerank_knowledge": False})

    with caplog.at_level(logging.DEBUG):
        given = searched(h)

    assert (len(given["passages"]), given["reranked"]) == (len(DOCUMENTS), False)
    assert (reranker.sent, skipped(caplog), counted(h)) == ([], [], [])
    body = {"query": "refunds", "documents": ["one", "two"]}
    assert h.client.post("/api/v1/rerank", json=body, headers=h.login("user_alice")).status_code == 200
    assert len(reranker.sent) == 1


@pytest.mark.parametrize("documents", [0, 1], ids=["an empty knowledge base", "one passage"])
def test_with_fewer_than_two_candidates_nothing_is_asked_and_nothing_is_said(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture, documents: int
) -> None:
    reranker = Reranker()
    h = make_harness(SET_UP, reranker=reranker)
    for title, text in DOCUMENTS[:documents]:
        added(add_text(h, "user_alice", title, text))

    with caplog.at_level(logging.DEBUG):
        given = searched(h)

    assert (len(given["passages"]), given["reranked"]) == (documents, False)
    assert (reranker.sent, skipped(caplog)) == ([], [])


# -- The time a search has ------------------------------------------------------------------------------------------


def test_the_reranker_is_given_what_is_left_of_the_searchs_time(make_harness: Callable[..., Harness]) -> None:
    reranker, embedder = Reranker(), Embedder()
    h = knowledge(make_harness, reranker, embedding_model=embedder)
    embedder.during_query = lambda: h.clock.advance(seconds=75)

    assert searched(h)["reranked"] is True

    assert reranker.sent[-1][2] == 5.0  # of the 80 seconds a search and its answer have


def test_with_no_time_left_the_reranker_is_not_asked_and_the_search_answers(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    reranker, embedder = Reranker(), Embedder()
    h = knowledge(make_harness, reranker, embedding_model=embedder)
    embedder.during_query = lambda: h.clock.advance(seconds=80)

    with caplog.at_level(logging.DEBUG):
        given = searched(h)

    assert (len(given["passages"]), given["reranked"]) == (len(DOCUMENTS), False)
    assert reranker.sent == []
    assert skipped(caplog) == [("WARNING", "no_time")]


def test_what_the_reranker_took_comes_off_the_time_the_model_has(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    model = ScriptedChatModel(says("Fourteen days [1]."))
    h = knowledge(make_harness, reranker, chat_model=model)
    reranker.during = lambda: h.clock.advance(seconds=10)

    assert ask(h, "user_alice", "refunds paid").status_code == 200

    [request] = model.requests
    assert request.timeout_seconds == 70.0  # of the 80 the whole answer has


def test_no_transaction_is_open_while_the_reranker_is_waited_for(make_harness: Callable[..., Harness]) -> None:
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    held: list[int] = []

    def open_transactions() -> None:
        [(count,)] = superuser_query(
            h.database_url,
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND state LIKE 'idle in transaction%%'",
        )
        held.append(count)

    reranker.during = open_transactions

    assert searched(h)["reranked"] is True

    assert held == [0]


# -- Whose passages a call holds ------------------------------------------------------------------------------------


def test_a_call_holds_the_passages_of_the_callers_own_knowledge_base_only(make_harness: Callable[..., Harness]) -> None:
    """T-32: the reranker's provider is sent what the caller could read, and nothing of anyone else."""
    reranker = Reranker()
    h = knowledge(make_harness, reranker)
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    for n in (1, 2):
        added(add_text(h, "user_bob", f"Bob {n}", f"CANARYBOB refunds are paid when Bob says so, rule {n}."))
        added(add_text(h, "user_alice", f"Ours {n}", f"CANARYORG refunds are paid by the team, rule {n}.", org=ACME))

    searched(h, "refunds paid")
    searched(h, "refunds paid", org=ACME)
    searched(h, "refunds paid", user="user_bob")

    personal, organization, bobs = (" ".join(documents) for _, documents, _ in reranker.sent)
    assert "CANARYTEXT" in personal
    assert "CANARYBOB" not in personal + organization
    assert "CANARYORG" not in personal + bobs
    assert "CANARYTEXT" not in organization + bobs
    assert (organization.count("CANARYORG"), bobs.count("CANARYBOB")) == (2, 2)

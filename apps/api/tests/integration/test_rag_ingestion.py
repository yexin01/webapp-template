"""Ingestion (RAG-03, RAG-06): passages stored once, vectors written in steps that are never paid twice, an event that
runs again changing nothing, a delete ending the chain, and what a document says when a step does not succeed."""

from __future__ import annotations

import logging
import threading
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    NotConfiguredError,
    ProviderRejectedError,
)
from app.kernel.http import request_scope
from app.kernel.tenancy import Role
from app.modules.files.adapters.extractor import ChildProcessExtractor
from app.modules.files.api import FileCode, FileFailed
from app.modules.files.domain import Extraction, FileStatus
from app.modules.files.service import FileService
from app.modules.identity.domain import ExternalMembership
from app.modules.llm.domain import (
    BusyError,
    Caller,
    ContextTooLongError,
    EmbeddingPurpose,
    Embeddings,
    Usage,
)
from app.modules.rag.adapters.repository import PgKnowledgeRepository
from app.modules.rag.domain import Document, DocumentAdded, DocumentCode, PassagesStored
from app.modules.rag.service import ingestion
from tests.conftest import Harness, superuser_query
from tests.llm_fakes import ScriptedChatModel, says
from tests.lock_waits import wait_for_lock_wait
from tests.rag_helpers import (
    DOCUMENTS,
    Embedder,
    add_file,
    add_text,
    added,
    ask,
    base,
    document,
    drain,
    found,
    passages,
    search,
    upload,
)

pytestmark = pytest.mark.db

CRON_SECRET = "cron-secret-test_only-0123456789abcdef0123"  # test-only value
ACME = "org_acme"
# Ten paragraphs, each a passage of its own: too long to share one.
TEXT = "\n\n".join(f"Paragraph {n}. " + f"item{n} " * 250 for n in range(1, 11))


@pytest.fixture(autouse=True)
def small_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two passages a call and two calls an event, so that ten passages take several events."""
    monkeypatch.setattr(ingestion, "EMBED_BATCH", 2)
    monkeypatch.setattr(ingestion, "BATCHES_PER_STEP", 2)


def events(harness: Harness, event_type: str) -> list[tuple[str, int]]:
    return superuser_query(
        harness.database_url,
        "SELECT status, attempts FROM app.outbox WHERE event_type = %s ORDER BY occurred_at, id",
        (event_type,),
    )


def vectors(harness: Harness, document_id: str) -> tuple[int, int]:
    stored = passages(harness, document_id)
    return sum(1 for _, _, has_vector in stored if has_vector), len(stored)


def each_once(embedder: Embedder, count: int) -> None:
    texts = embedder.embedded_passages()
    assert len(texts) == len(set(texts)) == count, "a passage was embedded twice, or one not at all"


def test_passages_are_embedded_in_steps_of_their_own(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder)

    document_id = added(add_text(h, "user_alice", "Long", TEXT))

    ready = document(h, "user_alice", document_id)
    total = ready["passage_count"]
    assert (ready["status"], ready["embedded_count"]) == ("ready", total)
    assert total >= 9
    assert [len(texts) for purpose, texts in embedder.batches] == [2] * (total // 2) + ([1] if total % 2 else [])
    each_once(embedder, total)
    steps = events(h, "rag.passages_stored")
    assert len(steps) == -(-total // 4)  # four passages an event
    assert {status for status, _ in steps} == {"processed"}
    assert superuser_query(h.database_url, "SELECT source_text FROM app.rag_documents") == [(None,)]


def test_what_was_paid_for_is_kept_when_a_later_request_fails(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingestion, "EMBED_BATCH", 64)  # one call for the whole document, which the model splits
    embedder = Embedder(max_batch_texts=2)
    embedder.failures = {3: DependencyUnavailableError("down")}
    h = make_harness(embedding_model=embedder)

    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    total = document(h, "user_alice", document_id)["passage_count"]
    assert vectors(h, document_id) == (4, total)  # what the first two requests gave

    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"
    texts = embedder.embedded_passages()
    assert len(set(texts)) == total
    assert len(texts) == total + 2  # only the request that failed was made again


def test_a_run_asks_for_nothing_more_after_forty_seconds(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingestion, "EMBED_BATCH", 4)  # one request a passage, four passages a batch
    monkeypatch.setattr(ingestion, "BATCHES_PER_STEP", 10)  # far more than the time allows
    embedder = Embedder(max_batch_texts=1)
    h = make_harness(embedding_model=embedder)
    steps: list[int] = []  # of the event that each request was made for

    def slow(_call: int) -> None:
        steps.extend(row[0] for row in superuser_query(h.database_url, "SELECT step FROM app.rag_documents"))
        h.clock.advance(seconds=15)

    embedder.during = slow
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    drain(h)

    ready = document(h, "user_alice", document_id)
    total = ready["passage_count"]
    assert ready["status"] == "ready"
    each_once(embedder, total)
    # The third request ends 45 seconds after the run began: its vectors are kept, and the rest is the next event's.
    assert sorted(Counter(steps).values(), reverse=True)[:-1] == [3] * (-(-total // 3) - 1)
    assert len(events(h, "rag.passages_stored")) == -(-total // 3)


@contextmanager
def every_place_taken(h: Harness, embedder: Embedder) -> Iterator[None]:
    """A search holds the only place among the calls of the models (LLM-17) until the block ends."""
    entered, release = threading.Event(), threading.Event()

    def hold() -> None:
        embedder.during_query = None
        entered.set()
        assert release.wait(timeout=60)

    embedder.during_query = hold
    answers: list[int] = []
    thread = threading.Thread(target=lambda: answers.append(search(h, "user_alice", "anything").status_code))
    thread.start()
    try:
        assert entered.wait(timeout=30)
        yield
    finally:
        release.set()
        thread.join(timeout=60)
    assert answers == [200]


def test_waiting_for_a_place_costs_a_document_no_attempt(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(
        embedding_model=embedder, settings_overrides={"llm_max_concurrent_calls": 1, "outbox_max_attempts": 2}
    )
    with every_place_taken(h, embedder):
        document_id = added(add_text(h, "user_alice", "Long", TEXT))
        for _ in range(20):  # far more rounds than the two attempts an event has
            drain(h)
        waiting = document(h, "user_alice", document_id)
        assert (waiting["status"], waiting["code"]) == ("processing", None)
        assert events(h, "rag.passages_stored") == [("pending", 0)]
        assert embedder.embedded_passages() == []

    embedder.failures = {1: DependencyUnavailableError("down")}
    drain(h)  # the first round that asks the provider is the first attempt
    assert events(h, "rag.passages_stored") == [("pending", 1)]
    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"


def due_in(harness: Harness, event_type: str) -> timedelta:
    """How long until the one pending event of ``event_type`` falls due."""
    [(due,)] = superuser_query(
        harness.database_url,
        "SELECT available_at FROM app.outbox WHERE event_type = %s AND status = 'pending'",
        (event_type,),
    )
    return due - harness.clock.now()


def test_a_step_that_finds_no_place_is_not_asked_again_for_ten_seconds(make_harness: Callable[..., Harness]) -> None:
    """A person at a chat is told to ask again in a second. Hundreds of waiting documents that came round that often
    would leave no other slow event its turn."""
    embedder = Embedder()
    h = make_harness(embedding_model=embedder, settings_overrides={"llm_max_concurrent_calls": 1})
    with every_place_taken(h, embedder):
        added(add_text(h, "user_alice", "Long", TEXT))
        assert due_in(h, "rag.passages_stored") == timedelta(seconds=10)


def test_a_used_up_budget_says_itself_when_it_is_asked_again(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    embedder.failures = {1: BudgetExceededError(3)}
    h = make_harness(embedding_model=embedder)
    added(add_text(h, "user_alice", "Long", TEXT))
    assert due_in(h, "rag.passages_stored") == timedelta(seconds=3)


def test_an_event_delivered_again_changes_nothing(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder)
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    total = document(h, "user_alice", document_id)["passage_count"]
    before = passages(h, document_id)

    with h.container.kernel.store.as_system() as t:
        for step in (0, 1, 2):
            t.record(DocumentAdded(document_id=UUID(document_id), step=step))
            t.record(PassagesStored(document_id=UUID(document_id), step=step))
    h.container.kernel.outbox.drain()

    assert passages(h, document_id) == before
    each_once(embedder, total)
    assert document(h, "user_alice", document_id)["status"] == "ready"


def test_a_cut_delivered_again_while_the_vectors_are_missing_starts_no_second_chain(
    make_harness: Callable[..., Harness],
) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = make_harness(embedding_model=embedder)
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    total = document(h, "user_alice", document_id)["passage_count"]

    with h.container.kernel.store.as_system() as t:
        t.record(DocumentAdded(document_id=UUID(document_id), step=0))  # the first event again
    h.container.kernel.outbox.drain()
    waiting = [status for status, _ in events(h, "rag.passages_stored")]
    assert waiting == ["pending"]  # the one chain, waiting for its retry

    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert len(embedder.embedded_passages()) == total + 2  # the failed batch was asked again, nothing else
    assert len(set(embedder.embedded_passages())) == total


@pytest.mark.parametrize(
    ("error", "logged", "noted"),
    [
        (DependencyUnavailableError("the provider is down"), logging.WARNING, "embedding_failed"),
        (RuntimeError("a bug"), logging.ERROR, None),
    ],
    ids=["down", "bug"],
)
def test_a_step_that_fails_goes_on_where_it_stopped(
    make_harness: Callable[..., Harness],
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    logged: int,
    noted: str | None,
) -> None:
    embedder = Embedder()
    embedder.failures = {3: error}  # after the first event's two batches
    h = make_harness(embedding_model=embedder)

    with caplog.at_level(logging.INFO):
        document_id = added(add_text(h, "user_alice", "Long", TEXT))

    stopped = document(h, "user_alice", document_id)
    total = stopped["passage_count"]
    assert (stopped["status"], stopped["code"], stopped["embedded_count"]) == ("processing", noted, 4)
    assert vectors(h, document_id) == (4, total)
    assert found(h, "user_alice", "item1") == []  # searched only once complete
    name = "outbox_handler_retry" if logged == logging.WARNING else "outbox_handler_failed"
    [line] = [r for r in caplog.records if r.getMessage() == name]
    assert line.levelno == logged

    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert vectors(h, document_id) == (total, total)
    assert len(embedder.embedded_passages()) == total + 2  # only the batch that failed was asked for again
    assert len(set(embedder.embedded_passages())) == total


def test_a_used_up_budget_is_shown_and_waited_for(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    # A token is all a day allows: the first request is made, and no other until the next day (LLM-15).
    h = make_harness(
        embedding_model=embedder,
        settings_overrides={"llm_tokens_per_user_per_day": 1, "outbox_max_attempts": 1},
    )

    document_id = added(add_text(h, "user_alice", "Long", TEXT))

    waiting = document(h, "user_alice", document_id)
    assert (waiting["status"], waiting["code"]) == ("processing", "budget_exceeded")
    total = waiting["passage_count"]
    assert vectors(h, document_id) == (2, total)  # what was paid for stays
    drain(h)  # the same day: nothing more is asked
    assert len(embedder.batches) == 1
    h.clock.advance(days=1)
    drain(h)
    assert vectors(h, document_id) == (4, total)
    assert events(h, "rag.passages_stored") == [("pending", 0)]  # no round cost an attempt


def test_a_budget_used_up_today_is_waited_out_without_anybodys_help(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder, settings_overrides={"llm_tokens_per_user_per_day": 100_000})
    spend(h, "user_alice", 100_000)  # by another feature, today

    document_id = added(add_text(h, "user_alice", "Long", TEXT))

    h.clock.advance(hours=11)  # 23:00
    h.container.kernel.outbox.drain()
    waiting = document(h, "user_alice", document_id)
    assert (waiting["status"], waiting["code"]) == ("processing", "budget_exceeded")
    assert embedder.batches == []

    drain(h)  # past midnight: the day's budget starts again

    ready = document(h, "user_alice", document_id)
    assert (ready["status"], ready["code"]) == ("ready", None)


def test_a_providers_used_up_quota_is_waited_out_too(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    embedder.failures = {1: BudgetExceededError(3600)}  # as an adapter says that the account's quota is used up
    h = make_harness(embedding_model=embedder, settings_overrides={"outbox_max_attempts": 1})

    document_id = added(add_text(h, "user_alice", "Long", TEXT))

    waiting = document(h, "user_alice", document_id)
    assert (waiting["status"], waiting["code"]) == ("processing", "budget_exceeded")
    assert events(h, "rag.passages_stored") == [("pending", 0)]
    drain(h)
    assert document(h, "user_alice", document_id)["status"] == "ready"


@pytest.mark.parametrize(
    ("first", "noted"),
    [
        (BudgetExceededError(3600), "budget_exceeded"),
        (DependencyUnavailableError("down"), "embedding_failed"),
        (BusyError(), "embedding_failed"),
    ],
    ids=["budget", "down", "busy"],
)
def test_a_document_that_moves_again_no_longer_says_it_waits(
    make_harness: Callable[..., Harness], first: Exception, noted: str
) -> None:
    embedder = Embedder()
    embedder.failures = {1: first, 3: RuntimeError("a bug stops it halfway")}
    h = make_harness(embedding_model=embedder)
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    assert document(h, "user_alice", document_id)["code"] == noted

    drain(h)  # one request is answered, the next fails

    waiting = document(h, "user_alice", document_id)
    assert (waiting["status"], waiting["code"]) == ("processing", None)
    assert vectors(h, document_id)[0] == 2  # it moved: that is what took the line away


def test_a_busy_provider_costs_a_document_no_attempt(make_harness: Callable[..., Harness]) -> None:
    """A 429 after the adapter's own retries did nothing: the step is put off, as for a place, even at what would be
    the last attempt, and the document says whom it waits for."""
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down"), **{n: BusyError() for n in range(2, 12)}}
    h = make_harness(embedding_model=embedder, settings_overrides={"outbox_max_attempts": 2})
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    for _ in range(10):
        drain(h)

    waiting = document(h, "user_alice", document_id)
    assert (waiting["status"], waiting["code"]) == ("processing", "embedding_failed")
    assert events(h, "rag.passages_stored") == [("pending", 1)]  # the one the provider did not answer
    assert len(embedder.batches) == 11

    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"


@pytest.mark.parametrize(
    ("asked", "waited"),
    [(None, 60), (5.0, 60), (90.5, 91), (600.0, 600), (float("inf"), 86_400)],
    ids=["did not say", "less than a minute", "not a whole second", "ten minutes", "for ever"],
)
def test_a_busy_provider_is_left_alone_for_a_minute_or_as_long_as_it_asked(
    make_harness: Callable[..., Harness], asked: float | None, waited: int
) -> None:
    embedder = Embedder()
    embedder.failures = {1: BusyError(retry_after_seconds=asked)}
    h = make_harness(embedding_model=embedder)
    added(add_text(h, "user_alice", "Long", TEXT))
    assert due_in(h, "rag.passages_stored") == timedelta(seconds=waited)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (DependencyUnavailableError("down"), "embedding_failed"),
        (RuntimeError("a bug"), "embedding_failed"),
    ],
    ids=["down", "bug"],
)
def test_after_the_last_attempt_the_document_says_why_and_can_be_tried_again(
    make_harness: Callable[..., Harness], error: Exception, code: str
) -> None:
    embedder = Embedder()
    embedder.failures = {3: error, 4: error}  # the second event, twice
    h = make_harness(settings_overrides={"outbox_max_attempts": 2}, embedding_model=embedder)
    document_id = added(add_text(h, "user_alice", "Long", TEXT))

    drain(h)

    failed = document(h, "user_alice", document_id)
    total = failed["passage_count"]
    assert (failed["status"], failed["code"], failed["embedded_count"]) == ("failed", code, 4)
    assert found(h, "user_alice", "item1") == []
    drain(h)
    assert document(h, "user_alice", document_id)["status"] == "failed"  # nothing goes on by itself

    r = h.client.post(f"{DOCUMENTS}/{document_id}/retry", headers=h.login("user_alice"))

    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["code"]) == ("processing", None)
    ready = document(h, "user_alice", document_id)
    assert (ready["status"], ready["embedded_count"]) == ("ready", total)
    assert len(embedder.embedded_passages()) == total + 4  # the two failed batches; nothing already paid for
    again = h.client.post(f"{DOCUMENTS}/{document_id}/retry", headers=h.login("user_alice"))
    assert again.status_code == 409  # only a failed one


@pytest.mark.parametrize(
    "error", [NotConfiguredError("no model"), ProviderRejectedError("key refused")], ids=["missing", "refused"]
)
def test_a_missing_model_or_a_refused_key_ends_at_once(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    embedder = Embedder()
    embedder.failures = {1: error}
    h = make_harness(embedding_model=embedder)

    with caplog.at_level(logging.INFO):
        document_id = added(add_text(h, "user_alice", "Long", TEXT))

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "not_configured")
    assert [r.levelno for r in caplog.records if r.getMessage() == "rag_ingestion_not_configured"] == [logging.ERROR]
    assert [status for status, _ in events(h, "rag.passages_stored")] == ["processed"]  # not retried


@pytest.mark.parametrize("refused_by", ["our limit", "the provider"])
def test_a_text_the_model_will_not_take_fails_the_document_at_once(
    make_harness: Callable[..., Harness], refused_by: str, caplog: pytest.LogCaptureFixture
) -> None:
    embedder = Embedder()
    settings: dict[str, Any] = {}
    if refused_by == "our limit":
        settings = {"llm_max_input_characters": 100}  # shorter than a passage: the service asks no provider
    else:
        embedder.failures = {1: ContextTooLongError()}
    h = make_harness(embedding_model=embedder, settings_overrides=settings)

    document_id = added(add_text(h, "user_alice", "Long", TEXT))

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "embedding_failed")
    assert len(embedder.batches) == (0 if refused_by == "our limit" else 1)
    assert events(h, "rag.passages_stored") == [("processed", 1)]  # sending it again would refuse it again
    said = [record for record in caplog.records if record.message == "rag_text_refused"]
    assert [(record.levelno, getattr(record, "error_type", None)) for record in said] == [
        (logging.WARNING, "ContextTooLongError")
    ]


def spend(h: Harness, user: str, tokens: int) -> None:
    """The user's tokens of today, used by another feature and counted as any call is (LLM-15)."""
    h.container.llm.usage.record(Caller.of(h.context(user), "chat"), "mock", "mock-model", Usage(tokens, 0))


def day_total(harness: Harness) -> int:
    """The tokens everyone used, whoever they are counted to."""
    [(total,)] = superuser_query(harness.database_url, "SELECT coalesce(sum(tokens), 0)::int FROM app.llm_usage_days")
    return total


def usage(harness: Harness) -> list[tuple[str, str | None, str, int]]:
    """Who the calls of the models are counted to: (user, organization, feature, requests)."""
    return superuser_query(
        harness.database_url,
        "SELECT u.clerk_user_id, o.clerk_org_id, l.feature, sum(l.requests)::int FROM app.llm_usage l "
        "JOIN app.users u ON u.id = l.user_id LEFT JOIN app.organizations o ON o.id = l.org_id "
        "GROUP BY 1, 2, 3 ORDER BY 1, 2 NULLS FIRST, 3",
    )


def two_of_acme(h: Harness) -> None:
    """Alice administers Acme, and Bob is a member of it."""
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])


def test_every_call_is_counted_to_who_asked_for_it(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder, chat_model=ScriptedChatModel(says("Fourteen days [1].")))
    two_of_acme(h)
    added(add_text(h, "user_bob", "Ours", "Refunds are paid within fourteen days.", org=ACME))
    assert found(h, "user_alice", "refunds", org=ACME)
    assert ask(h, "user_alice", "when are refunds paid?", org=ACME).status_code == 200
    added(add_text(h, "user_alice", "Mine", "The office opens at nine."))

    assert usage(h) == [
        ("user_alice", None, "rag", 1),
        ("user_alice", ACME, "rag", 3),  # the search's question, and the answer's question and writing
        ("user_bob", ACME, "rag", 1),
    ]


def test_a_document_tried_again_is_counted_to_who_tried_it(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = make_harness(embedding_model=embedder, settings_overrides={"outbox_max_attempts": 1})
    two_of_acme(h)
    document_id = added(add_text(h, "user_bob", "Ours", "Refunds are paid within fourteen days.", org=ACME))
    assert document(h, "user_bob", document_id, org=ACME)["status"] == "failed"

    r = h.client.post(f"{base(ACME)}/documents/{document_id}/retry", headers=h.login("user_alice"))

    assert r.status_code in (200, 202), r.text
    assert document(h, "user_alice", document_id, org=ACME)["status"] == "ready"
    assert usage(h) == [("user_alice", ACME, "rag", 1)]  # the call that failed was never counted


def test_a_request_holds_no_more_passages_than_a_call_asks_for(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingestion, "EMBED_BATCH", 64)  # as the application has it
    monkeypatch.setattr(ingestion, "BATCHES_PER_STEP", 4)
    embedder = Embedder()  # takes 256 texts a request, the most the service ever sends
    h = make_harness(embedding_model=embedder)
    long = "\n\n".join(f"Paragraph {n}. " + f"item{n} " * 250 for n in range(1, 71))

    document_id = added(add_text(h, "user_alice", "Very long", long))

    total = document(h, "user_alice", document_id)["passage_count"]
    assert total > 64
    assert [len(texts) for _, texts in embedder.batches] == [64, total - 64]


def test_a_document_deleted_while_it_is_embedded_ends_the_chain_quietly(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder)
    alice = h.login("user_alice")

    def delete_it(_call: int) -> None:
        [(document_id,)] = superuser_query(h.database_url, "SELECT id FROM app.rag_documents")
        assert h.client.delete(f"{DOCUMENTS}/{document_id}", headers=alice).status_code == 204
        embedder.during = None

    embedder.during = delete_it
    with caplog.at_level(logging.INFO):
        added(add_text(h, "user_alice", "Long", TEXT))

    assert superuser_query(h.database_url, "SELECT count(*) FROM app.rag_documents") == [(0,)]
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.rag_chunks") == [(0,)]
    assert len(embedder.batches) == 1  # the call that was under way, and no other
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert {status for status, _ in events(h, "rag.passages_stored")} == {"processed"}


def test_no_log_line_holds_the_words_of_a_document_or_a_query(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    # A provider's message may repeat what it was sent: neither the retry nor giving up writes it.
    embedder = Embedder()
    embedder.failures = {n: DependencyUnavailableError("rejected: the zeppelin flies at dawn") for n in (1, 2, 3)}
    h = make_harness(settings_overrides={"outbox_max_attempts": 2}, embedding_model=embedder)
    with caplog.at_level(logging.DEBUG):
        document_id = added(add_text(h, "user_alice", "Zeppelin plans", "The zeppelin flies at dawn. item1"))
        drain(h)
        h.client.post(f"{DOCUMENTS}/{document_id}/retry", headers=h.login("user_alice"))
        drain(h)
        search(h, "user_alice", "zeppelin dawn")

    assert document(h, "user_alice", document_id)["status"] == "ready"
    said = caplog.text.lower()
    assert "outbox_handler_retry" in said
    assert "zeppelin" not in said
    assert "flies at dawn" not in said


# -- Another embedding model, and documents nothing moves -----------------------------------------------------------


def run_job(harness: Harness) -> dict[str, Any]:
    r = harness.client.get("/api/v1/jobs/reindex-knowledge", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert r.status_code == 200, r.text
    return r.json()["summary"]


def test_another_model_searches_its_own_documents_and_the_job_makes_the_others_anew(
    make_harness: Callable[..., Harness],
) -> None:
    old = Embedder()
    h = make_harness(settings_overrides={"cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0}, embedding_model=old)
    document_id = added(add_text(h, "user_alice", "Handbook", "Refunds are paid within fourteen days."))

    new = Embedder("mock-embedding-2")
    h = make_harness(settings_overrides={"cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0}, embedding_model=new)

    r = search(h, "user_alice", "refunds")
    assert (r.json()["passages"], r.json()["waiting_for_reindex"]) == ([], 1)
    assert run_job(h) == {"reindexed": 1, "failed": 0}
    r = search(h, "user_alice", "refunds")
    assert (len(r.json()["passages"]), r.json()["waiting_for_reindex"]) == (1, 0)
    assert superuser_query(h.database_url, "SELECT embedding_model FROM app.rag_documents") == [
        ("mock/mock-embedding-2",)
    ]
    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert run_job(h) == {"reindexed": 0, "failed": 0}
    assert len(new.embedded_passages()) == 1


def test_a_document_nothing_has_moved_for_days_is_failed_so_that_it_can_be_tried_again(
    make_harness: Callable[..., Harness],
) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = make_harness(
        settings_overrides={"cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0}, embedding_model=embedder
    )
    document_id = added(add_text(h, "user_alice", "Handbook", "Refunds are paid."))
    assert run_job(h) == {"reindexed": 0, "failed": 0}  # it has not waited long

    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    assert run_job(h) == {"reindexed": 0, "failed": 1}

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "embedding_failed")  # what it last waited for
    drain(h)  # the event still on its way is left alone
    assert document(h, "user_alice", document_id)["status"] == "failed"


JOBS = {"cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0}


def test_a_document_that_waits_for_a_budget_for_three_days_is_given_up_and_says_why(
    make_harness: Callable[..., Harness],
) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder, settings_overrides={**JOBS, "llm_tokens_per_user_per_day": 100_000})
    spend(h, "user_alice", 100_000)
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    h.clock.advance(days=1)
    spend(h, "user_alice", 100_000)  # the new day's too
    drain(h)  # put off again, which is no progress
    assert run_job(h) == {"reindexed": 0, "failed": 1}

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "budget_exceeded")
    h.clock.advance(days=1)
    drain(h)  # the event still on its way finds its step gone
    assert embedder.batches == []
    assert events(h, "rag.passages_stored") == [("processed", 1)]  # of all those rounds, one counted


def test_a_document_put_off_for_a_place_all_the_time_is_still_given_up_after_three_days(
    make_harness: Callable[..., Harness],
) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder, settings_overrides={**JOBS, "llm_max_concurrent_calls": 1})
    with every_place_taken(h, embedder):
        document_id = added(add_text(h, "user_alice", "Long", TEXT))
        superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
        drain(h)  # put off once more
        assert run_job(h) == {"reindexed": 0, "failed": 1}

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "processing_failed")
    drain(h)
    assert embedder.embedded_passages() == []


def test_a_document_that_only_waits_for_a_busy_provider_is_still_given_up_after_three_days(
    make_harness: Callable[..., Harness],
) -> None:
    embedder = Embedder()
    embedder.failures = {n: BusyError() for n in (1, 2)}
    h = make_harness(embedding_model=embedder, settings_overrides=JOBS)
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    drain(h)  # put off once more, which is no progress
    assert run_job(h) == {"reindexed": 0, "failed": 1}

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "embedding_failed")
    drain(h)  # the event still on its way finds its step gone
    assert len(embedder.batches) == 2
    assert events(h, "rag.passages_stored") == [("processed", 1)]  # of all those rounds, one counted


def test_a_new_model_reaches_a_document_whose_adder_has_no_account_any_more(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness(settings_overrides=JOBS, embedding_model=Embedder())
    two_of_acme(h)
    document_id = added(add_text(h, "user_bob", "Ours", "Refunds are paid within fourteen days.", org=ACME))
    superuser_query(h.database_url, "DELETE FROM app.users WHERE clerk_user_id = 'user_bob'")

    new = Embedder("mock-embedding-2")
    h = make_harness(settings_overrides=JOBS, embedding_model=new)
    two_of_acme(h)

    assert run_job(h) == {"reindexed": 1, "failed": 0}
    drain(h)
    assert document(h, "user_alice", document_id, org=ACME)["status"] == "ready"
    assert len(new.embedded_passages()) == 1
    assert usage(h) == []  # Bob's counts went with Bob, and the job's work is nobody's own


def test_the_job_counts_its_work_to_everyones_day_and_to_nobodys_own(make_harness: Callable[..., Harness]) -> None:
    """Whoever added a document may have left the organization since: its new vectors are not their spending."""
    budget = {**JOBS, "llm_tokens_per_user_per_day": 1_000}
    h = make_harness(settings_overrides=budget, embedding_model=Embedder())
    two_of_acme(h)
    document_id = added(add_text(h, "user_bob", "Ours", "Refunds are paid within fourteen days.", org=ACME))
    superuser_query(
        h.database_url,
        "DELETE FROM app.organization_memberships m USING app.users u WHERE u.id = m.user_id AND u.clerk_user_id = %s",
        ("user_bob",),
    )
    spend(h, "user_bob", 1_000)  # nothing is left of Bob's own day
    counted, everyones = usage(h), day_total(h)

    new = Embedder("mock-embedding-2")
    h = make_harness(settings_overrides=budget, embedding_model=new)
    two_of_acme(h)
    assert run_job(h) == {"reindexed": 1, "failed": 0}
    drain(h)

    assert document(h, "user_alice", document_id, org=ACME)["status"] == "ready"
    assert usage(h) == counted
    assert day_total(h) > everyones


def a_day_passes(h: Harness) -> None:
    """For the application's clock, which the budgets and the queue go by, and for the dates of the documents, which
    the database stamps."""
    h.clock.advance(days=1)
    superuser_query(
        h.database_url,
        "UPDATE app.rag_documents SET updated_at = updated_at - interval '1 day', ready_at = ready_at - interval '1 day'",
    )


def another_model_and_a_budget_of_one_call_a_day(
    make_harness: Callable[..., Harness], count: int
) -> tuple[Harness, Embedder]:
    """``count`` documents of one passage each, then another model with room for one request a day."""
    h = make_harness(settings_overrides=JOBS, embedding_model=Embedder())
    for n in range(count):
        added(add_text(h, "user_alice", f"Rule {n}", f"Refunds of kind {n} are paid."))
    new = Embedder("mock-embedding-2")
    return make_harness(settings_overrides={**JOBS, "llm_tokens_global_per_day": 1}, embedding_model=new), new


def statuses(h: Harness) -> list[tuple[str, int]]:
    return superuser_query(h.database_url, "SELECT status, count(*)::int FROM app.rag_documents GROUP BY 1 ORDER BY 1")


def test_the_job_fails_no_document_it_keeps_waiting_for_its_turn(make_harness: Callable[..., Harness]) -> None:
    """With more to embed than a day's budget allows, most documents wait for more than three days while others go on
    before them. None of them is stuck: they are embedded in their turn (RAG-03, RAG-06)."""
    h, new = another_model_and_a_budget_of_one_call_a_day(make_harness, 7)

    failed = 0
    for _ in range(10):
        a_day_passes(h)
        failed += run_job(h)["failed"]
        drain(h)

    assert (failed, statuses(h)) == (0, [("ready", 7)])
    assert len(new.embedded_passages()) == 7


def test_the_job_gives_up_what_waits_for_a_budget_when_nothing_has_gone_through_for_three_days(
    make_harness: Callable[..., Harness],
) -> None:
    h, new = another_model_and_a_budget_of_one_call_a_day(make_harness, 3)
    a_day_passes(h)
    spend(h, "user_alice", 1)  # the day's budget goes elsewhere, this day and each one after it
    assert run_job(h) == {"reindexed": 3, "failed": 0}
    failed = []
    for _ in range(4):
        a_day_passes(h)
        spend(h, "user_alice", 1)
        failed.append(run_job(h)["failed"])

    assert (failed, new.embedded_passages()) == ([0, 0, 3, 0], [])
    assert superuser_query(h.database_url, "SELECT DISTINCT status, code FROM app.rag_documents") == [
        ("failed", "budget_exceeded")
    ]


class OneRequestEach(Embedder):
    """A new model whose quota is gone after one request for each of the documents "First" and "Second". Which request
    is whose is read from its texts: the two documents' events may be handled side by side, in either order."""

    def __init__(self) -> None:
        super().__init__("mock-embedding-2")
        self._served: set[str] = set()
        self._lock = threading.Lock()

    def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings:
        if purpose is not EmbeddingPurpose.QUERY:
            title = "First" if "First" in texts[0] else "Second"
            with self._lock:
                if title in self._served:
                    raise BudgetExceededError(3600)
                self._served.add(title)
        return super().embed(texts, purpose)


def test_keeping_a_document_waiting_is_not_taken_for_a_vector_made(make_harness: Callable[..., Harness]) -> None:
    """Two documents get a part of their vectors, a day apart, and then nothing more is ever embedded: neither may
    keep the other waiting by the job having kept it (RAG-03, RAG-06)."""
    h = make_harness(settings_overrides=JOBS, embedding_model=Embedder())
    for title in ("First", "Second"):
        added(add_text(h, "user_alice", title, TEXT.replace("Paragraph", title)))
    h = make_harness(settings_overrides=JOBS, embedding_model=OneRequestEach())
    assert run_job(h) == {"reindexed": 2, "failed": 0}
    drain(h)
    half = "SELECT count(*)::int FROM app.rag_chunks WHERE embedding IS NOT NULL GROUP BY document_id"
    assert superuser_query(h.database_url, half) == [(2,), (2,)]
    superuser_query(
        h.database_url,
        "UPDATE app.rag_documents SET updated_at = updated_at - interval '1 day' WHERE title = 'First'",
    )

    failed = 0
    for _ in range(10):
        a_day_passes(h)
        failed += run_job(h)["failed"]
        drain(h)

    assert (failed, superuser_query(h.database_url, "SELECT DISTINCT status, code FROM app.rag_documents")) == (
        2,
        [("failed", "budget_exceeded")],
    )


def test_documents_kept_waiting_hide_no_stuck_one_from_the_job(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the job keeps waiting has not moved, and comes up run after run: what is stuck behind more of those than a
    run fails still ends."""
    h = make_harness(settings_overrides=JOBS, embedding_model=Embedder())
    for n in range(3):
        added(add_text(h, "user_alice", f"Rule {n}", f"Refunds of kind {n} are paid."))
    new = Embedder("mock-embedding-2")
    new.failures = {n: BudgetExceededError(3600) for n in range(1, 100) if n != 5}  # all but the call for "Fresh"
    h = make_harness(settings_overrides=JOBS, embedding_model=new)
    assert run_job(h)["reindexed"] == 3
    h.container.kernel.outbox.drain()
    added(add_text(h, "user_alice", "Stuck", "Vouchers are never paid."))
    added(add_text(h, "user_alice", "Fresh", "Invoices are paid at once."))  # through: vectors are being made
    superuser_query(
        h.database_url,
        """UPDATE app.rag_documents SET
             updated_at = now() - CASE WHEN title = 'Stuck' THEN interval '4 days' ELSE interval '5 days' END,
             ready_at = ready_at - interval '5 days'
           WHERE title <> 'Fresh'""",
    )
    monkeypatch.setattr(ingestion, "_PER_RUN", 2)
    asked: list[int] = []
    embedded_within = PgKnowledgeRepository.embedded_within

    def counted(repository: PgKnowledgeRepository, hours: int) -> bool:
        asked.append(hours)
        return embedded_within(repository, hours)

    monkeypatch.setattr(PgKnowledgeRepository, "embedded_within", counted)

    assert run_job(h) == {"reindexed": 0, "failed": 1}

    assert asked == [72]  # one question a run, however many documents it keeps
    assert superuser_query(h.database_url, "SELECT title, status FROM app.rag_documents ORDER BY title") == [
        ("Fresh", "ready"),
        ("Rule 0", "processing"),
        ("Rule 1", "processing"),
        ("Rule 2", "processing"),
        ("Stuck", "failed"),
    ]


def test_the_job_takes_on_no_more_than_it_has_not_finished(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the job has not reached keeps its vectors: they are what a search finds if the model is changed back."""
    monkeypatch.setattr(ingestion, "_PER_RUN", 3)
    # One event at a time: a budget is looked at before a call and counted after it, so events handled side by side
    # could each get the day's one call, and then nothing would be left unfinished.
    monkeypatch.setattr(request_scope, "SLOW_PLACES", 1)
    h, _ = another_model_and_a_budget_of_one_call_a_day(make_harness, 7)

    a_day_passes(h)
    assert run_job(h)["reindexed"] == 3
    drain(h)  # one of the three is through
    a_day_passes(h)
    assert run_job(h)["reindexed"] == 1  # as many as make three again

    assert (
        superuser_query(
            h.database_url, "SELECT count(DISTINCT document_id)::int FROM app.rag_chunks WHERE embedding IS NOT NULL"
        )[0][0]
        >= 7 - 3
    )


def test_a_document_embedded_again_for_another_model_is_sent_as_it_was(
    make_harness: Callable[..., Harness],
) -> None:
    old = Embedder()
    h = make_harness(settings_overrides=JOBS, embedding_model=old)
    added(add_text(h, "user_alice", "Handbook", f"## Leave\n\n{TEXT}"))

    new = Embedder("mock-embedding-2")
    h = make_harness(settings_overrides=JOBS, embedding_model=new)
    assert run_job(h) == {"reindexed": 1, "failed": 0}
    drain(h)

    assert len(new.embedded_passages()) >= 10
    assert new.embedded_passages() == old.embedded_passages()
    assert all(text.startswith("Handbook (Leave)\n\n") for text in new.embedded_passages())


# -- A person or an organization that is marked deleted -------------------------------------------------------------

DIARY = "The surgery is on Monday."
PLAN = "Acme opens a second office."


def mark_person(h: Harness, user: str) -> None:
    """The mark Clerk's ``user.deleted`` leaves (identity)."""
    superuser_query(h.database_url, "UPDATE app.users SET deleted_at = now() WHERE clerk_user_id = %s", (user,))


def mark_organization(h: Harness, org: str) -> None:
    """The mark Clerk's ``organization.deleted`` leaves (identity)."""
    superuser_query(h.database_url, "UPDATE app.organizations SET deleted_at = now() WHERE clerk_org_id = %s", (org,))


def test_a_new_model_is_sent_nothing_of_a_deleted_person_or_organization(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness(settings_overrides=JOBS, embedding_model=Embedder())
    two_of_acme(h)
    added(add_text(h, "user_carol", "Diary", DIARY))
    added(add_text(h, "user_bob", "Plan", PLAN, org=ACME))
    added(add_text(h, "user_bob", "Handbook", "Refunds are paid."))
    mark_person(h, "user_carol")
    mark_organization(h, ACME)

    new = Embedder("mock-embedding-2")
    h = make_harness(settings_overrides=JOBS, embedding_model=new)
    assert run_job(h) == {"reindexed": 1, "failed": 0}
    drain(h)

    assert new.embedded_passages() == ["Handbook\n\nRefunds are paid."]
    assert superuser_query(
        h.database_url, "SELECT title, status, embedding_model FROM app.rag_documents ORDER BY title"
    ) == [
        ("Diary", "ready", "mock/mock-embedding"),
        ("Handbook", "ready", "mock/mock-embedding-2"),
        ("Plan", "ready", "mock/mock-embedding"),
    ]


def test_an_owner_deleted_as_the_job_lists_their_documents_keeps_the_vectors(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_harness(settings_overrides=JOBS, embedding_model=Embedder())
    document_id = added(add_text(h, "user_carol", "Diary", DIARY))
    new = Embedder("mock-embedding-2")
    h = make_harness(settings_overrides=JOBS, embedding_model=new)
    listing = PgKnowledgeRepository.of_other_models

    def listed_then_marked(repository: PgKnowledgeRepository, model: str, limit: int) -> list[UUID]:
        found_now = listing(repository, model, limit)
        mark_person(h, "user_carol")
        return found_now

    monkeypatch.setattr(PgKnowledgeRepository, "of_other_models", listed_then_marked)

    assert run_job(h) == {"reindexed": 0, "failed": 0}
    assert vectors(h, document_id) == (1, 1)


def test_what_an_outage_left_is_not_sent_once_its_owner_is_deleted(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down"), 2: DependencyUnavailableError("down")}
    h = make_harness(settings_overrides=JOBS, embedding_model=embedder)
    two_of_acme(h)
    added(add_text(h, "user_carol", "Diary", DIARY))
    added(add_text(h, "user_bob", "Plan", PLAN, org=ACME))
    mark_person(h, "user_carol")
    mark_organization(h, ACME)

    drain(h)
    drain(h)

    assert len(embedder.batches) == 2  # the two attempts from before the marks, and none since
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    assert run_job(h) == {"reindexed": 0, "failed": 2}  # the job still ends what is left, after its days


def test_a_file_read_after_its_owner_was_deleted_is_not_sent(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder, file_extractor=Extractor(failures=1))
    two_of_acme(h)
    file_id = upload(h, "user_bob", "plan.txt", PLAN.encode(), org=ACME)  # not read yet: tried again later
    added(add_file(h, "user_bob", file_id, org=ACME))
    mark_organization(h, ACME)

    drain(h)
    drain(h)

    assert superuser_query(h.database_url, "SELECT status FROM app.files") == [("ready",)]
    assert superuser_query(h.database_url, "SELECT status, chunk_count FROM app.rag_documents") == [("waiting", None)]
    assert embedder.batches == []


def test_no_further_batch_is_sent_once_the_owner_is_deleted(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder)
    embedder.during = lambda _: mark_person(h, "user_carol")

    added(add_text(h, "user_carol", "Long", TEXT))
    drain(h)

    assert len(embedder.batches) == 1  # the request that was under way


def stalled_waiting_file(h: Harness) -> str:
    """A document that waited for days for a file that has since been read: the event that should have cut it went
    missing."""
    document_id = added(add_file(h, "user_alice", upload(h, "user_alice", "a.txt", b"Alpha words here.")))
    superuser_query(h.database_url, "DELETE FROM app.rag_chunks")
    superuser_query(
        h.database_url,
        "UPDATE app.rag_documents SET status = 'waiting', chunk_count = NULL, embedded_count = 0, "
        "content_hash = NULL, ready_at = NULL, updated_at = now() - interval '73 hours'",
    )
    return document_id


def test_a_waiting_document_whose_file_was_read_is_not_said_to_be_unreadable(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness(settings_overrides=JOBS)
    document_id = stalled_waiting_file(h)

    assert run_job(h) == {"reindexed": 0, "failed": 1}

    assert document(h, "user_alice", document_id)["code"] == "processing_failed"


def test_the_job_leaves_a_document_that_moved_while_it_looked(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_harness(settings_overrides=JOBS)
    document_id = stalled_waiting_file(h)

    def moved(_self: FileService, _file_id: UUID) -> bool:
        superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now()")
        return False

    monkeypatch.setattr(FileService, "will_never_be_read", moved)

    assert run_job(h) == {"reindexed": 0, "failed": 0}
    assert document(h, "user_alice", document_id)["status"] == "waiting"


def test_a_document_given_up_says_what_was_noted_while_the_job_looked(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = make_harness(settings_overrides=JOBS, embedding_model=embedder)
    document_id = added(add_text(h, "user_alice", "Handbook", "Refunds are paid."))
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    listing = PgKnowledgeRepository.unchanged_for

    def noted_after(
        repository: PgKnowledgeRepository, hours: int, limit: int, after: Document | None = None
    ) -> list[Document]:
        found = listing(repository, hours, limit, after)
        # A step of its chain finds the budget used up, after the job has listed the document: a note moves no date.
        superuser_query(h.database_url, "UPDATE app.rag_documents SET code = 'budget_exceeded'")
        return found

    monkeypatch.setattr(PgKnowledgeRepository, "unchanged_for", noted_after)

    assert run_job(h) == {"reindexed": 0, "failed": 1}

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "budget_exceeded")


def test_failing_touches_only_a_document_still_being_processed(harness: Harness) -> None:
    document_id = added(add_text(harness, "user_alice", "Handbook", "Refunds are paid."))
    tx = harness.container.kernel.transactions(PgKnowledgeRepository)

    with tx.as_system() as t:
        t.repo.fail(UUID(document_id), DocumentCode.PROCESSING_FAILED)

    assert document(harness, "user_alice", document_id)["status"] == "ready"


# -- A file whose text is still being read --------------------------------------------------------------------------


class Extractor:
    """The files module's extractor, which fails as often as a test asks."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self._extractor = ChildProcessExtractor(timeout_seconds=30)

    def extract(self, data: bytes, media_type: str) -> Extraction:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("the reader is busy")
        return self._extractor.extract(data, media_type)


class TwoSheets:
    """Reads every file as two long parts with labels of their own."""

    def extract(self, data: bytes, media_type: str) -> Extraction:
        parts = (("Sheet 1", "alpha " * 150 + "omega"), ("Sheet 2", "beta " * 150 + "gamma"))
        return Extraction(FileStatus.READY, None, "text/plain", parts)


def test_a_passage_across_two_parts_keeps_their_words_apart(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(file_extractor=TwoSheets())
    added(add_file(h, "user_alice", upload(h, "user_alice", "book.txt", b"two sheets")))
    drain(h)

    [passage] = found(h, "user_alice", "omega beta")

    assert "omega\n\nbeta" in passage


def test_a_document_waits_for_a_file_that_is_being_read(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(file_extractor=Extractor(failures=1))
    file_id = upload(h, "user_alice", "handbook.txt", b"Refunds are paid within fourteen days.")

    document_id = added(add_file(h, "user_alice", file_id))

    assert document(h, "user_alice", document_id)["status"] == "waiting"
    assert found(h, "user_alice", "refunds") == []
    drain(h)  # the file is read, and says so
    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert found(h, "user_alice", "refunds") == ["Refunds are paid within fourteen days."]


def test_a_document_whose_file_could_not_be_read_says_so(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(
        settings_overrides={"outbox_max_attempts": 2, "cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0},
        file_extractor=Extractor(failures=2),
    )
    file_id = upload(h, "user_alice", "handbook.txt", b"Refunds are paid within fourteen days.")
    document_id = added(add_file(h, "user_alice", file_id))

    drain(h)  # the files module gives up on the file, and the document ends with it

    stored = superuser_query(h.database_url, "SELECT status, code FROM app.rag_documents")
    assert stored == [("failed", "file_unreadable")]
    shown = document(h, "user_alice", document_id)
    assert (shown["status"], shown["code"]) == ("failed", "file_unreadable")
    listed = h.client.get(DOCUMENTS, headers=h.login("user_alice")).json()["items"]
    assert [(d["status"], d["code"]) for d in listed] == [("failed", "file_unreadable")]
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    assert run_job(h) == {"reindexed": 0, "failed": 0}  # nothing is left for the job
    r = h.client.post(f"{DOCUMENTS}/{document_id}/retry", headers=h.login("user_alice"))
    assert r.status_code == 409, r.text


def test_until_the_files_event_ends_it_a_document_of_a_failed_file_says_so(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness(file_extractor=Extractor(failures=1))
    document_id = added(add_file(h, "user_alice", upload(h, "user_alice", "a.txt", b"Alpha words here.")))
    superuser_query(h.database_url, "UPDATE app.files SET status = 'failed', code = 'processing_failed'")

    shown = document(h, "user_alice", document_id)

    assert (shown["status"], shown["code"]) == ("failed", "file_unreadable")
    assert superuser_query(h.database_url, "SELECT status FROM app.rag_documents") == [("waiting",)]


def test_a_document_another_handler_is_ending_is_not_ended_a_second_time(
    make_harness: Callable[..., Harness],
) -> None:
    """A cut that finds its file unreadable and the file's own event can run at once: the second waits for the row the
    first holds, and then finds nothing that waits."""
    h = make_harness(file_extractor=Extractor(failures=100))  # the file stays in processing
    file_id = upload(h, "user_alice", "a.txt", b"Alpha words here.")
    added(add_file(h, "user_alice", file_id))
    failure = FileFailed(file_id=UUID(file_id), user_id=None, org_id=None, code=FileCode.PROCESSING_FAILED)
    with h.container.kernel.transactions(PgKnowledgeRepository).as_system() as t:
        t.record(failure)

    with psycopg.connect(h.database_url) as ending:  # what the other handler has done, and not yet committed
        ending.execute("UPDATE app.rag_documents SET status = 'failed', code = 'file_unreadable'")
        handling = threading.Thread(target=drain, args=(h,))
        handling.start()
        wait_for_lock_wait(h.database_url)
        ending.commit()
    handling.join(timeout=30)

    assert not handling.is_alive()
    assert events(h, "rag.document_failed") == []


@pytest.mark.parametrize(
    ("ended", "code"),
    [(False, "processing_failed"), (True, "file_unreadable")],
    ids=["still unread", "read by no one"],
)
def test_a_document_whose_file_is_never_read_is_given_up_by_the_job(
    make_harness: Callable[..., Harness], ended: bool, code: str
) -> None:
    """No event ends a file that stays in processing, such as one uploaded while files are off: the rule of three
    days is for this. It may still be read, so the document can be tried again; a file that has ended cannot."""
    h = make_harness(settings_overrides=JOBS, file_extractor=Extractor(failures=100))
    added(add_file(h, "user_alice", upload(h, "user_alice", "a.txt", b"Alpha words here.")))
    if ended:  # and its event never reached the knowledge base
        superuser_query(h.database_url, "UPDATE app.files SET status = 'failed', code = 'processing_failed'")
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")

    assert run_job(h) == {"reindexed": 0, "failed": 1}

    stored = superuser_query(h.database_url, "SELECT status, code FROM app.rag_documents")
    assert stored == [("failed", code)]


def test_a_file_that_is_read_brings_back_only_its_own_documents(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(file_extractor=Extractor(failures=1))
    waiting = upload(h, "user_alice", "a.txt", b"Alpha words here.")
    added(add_file(h, "user_alice", waiting))
    other = upload(h, "user_alice", "b.txt", b"Beta words there.")  # read at once, with a FileReady of its own

    assert superuser_query(h.database_url, "SELECT status FROM app.rag_documents") == [("waiting",)]
    assert other != waiting

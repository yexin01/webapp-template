"""Ingestion (RAG-03, RAG-06): passages stored once, vectors written in steps that are never paid twice, an event that
runs again changing nothing, a delete ending the chain, and what a document says when a step does not succeed."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    NotConfiguredError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.kernel.tenancy import Role
from app.modules.files.adapters.extractor import ChildProcessExtractor
from app.modules.files.domain import Extraction, FileStatus
from app.modules.files.service import FileService
from app.modules.identity.domain import ExternalMembership
from app.modules.llm.domain import ContextTooLongError
from app.modules.rag.adapters.repository import PgKnowledgeRepository
from app.modules.rag.domain import DocumentAdded, DocumentCode, PassagesStored
from app.modules.rag.service import ingestion
from tests.conftest import Harness, superuser_query
from tests.llm_fakes import ScriptedChatModel, says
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


def one_place_held_by_a_search(h: Harness, embedder: Embedder) -> None:
    """Drain the outbox while a search holds the only place among the calls of the models (LLM-17)."""

    def drain_meanwhile() -> None:
        embedder.during_query = None
        drain(h)

    embedder.during_query = drain_meanwhile
    assert search(h, "user_alice", "anything").status_code == 200


def test_no_free_place_only_makes_the_document_wait(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = make_harness(
        embedding_model=embedder, settings_overrides={"llm_max_concurrent_calls": 1, "outbox_max_attempts": 2}
    )
    document_id = added(add_text(h, "user_alice", "Long", TEXT))  # the first attempt fails: it is tried later

    one_place_held_by_a_search(h, embedder)  # the last attempt of the first event finds no place

    waiting = document(h, "user_alice", document_id)
    assert (waiting["status"], waiting["code"]) == ("processing", None)
    assert len(embedder.embedded_passages()) == 2  # those of the request that failed: without a place none is made
    # The first event is used up and done with; the step goes on in an event with attempts of its own.
    assert events(h, "rag.passages_stored") == [("processed", 2), ("pending", 1)]

    drain(h)
    assert document(h, "user_alice", document_id)["status"] == "ready"


def test_a_document_kept_waiting_for_a_place_is_still_given_up_after_three_days(
    make_harness: Callable[..., Harness],
) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = make_harness(
        embedding_model=embedder, settings_overrides={**JOBS, "llm_max_concurrent_calls": 1, "outbox_max_attempts": 2}
    )
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")

    one_place_held_by_a_search(h, embedder)  # a new event carries the step on, which is no change of the document

    assert len(events(h, "rag.passages_stored")) == 2
    assert run_job(h) == {"reindexed": 0, "retried": 0, "failed": 1}
    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "processing_failed")
    drain(h)  # the event that was left finds its step gone
    assert len(embedder.embedded_passages()) == 2
    assert {status for status, _ in events(h, "rag.passages_stored")} == {"processed"}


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
    ("error", "logged"),
    [
        (DependencyUnavailableError("the provider is down"), logging.WARNING),
        (RateLimitedError(30), logging.WARNING),
        (RuntimeError("a bug"), logging.ERROR),
    ],
    ids=["down", "rate-limited", "bug"],
)
def test_a_step_that_fails_goes_on_where_it_stopped(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture, error: Exception, logged: int
) -> None:
    embedder = Embedder()
    embedder.failures = {3: error}  # after the first event's two batches
    h = make_harness(embedding_model=embedder)

    with caplog.at_level(logging.INFO):
        document_id = added(add_text(h, "user_alice", "Long", TEXT))

    stopped = document(h, "user_alice", document_id)
    total = stopped["passage_count"]
    assert (stopped["status"], stopped["code"], stopped["embedded_count"]) == ("processing", None, 4)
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
    h = make_harness(embedding_model=embedder, settings_overrides={"llm_tokens_per_user_per_day": 1})

    document_id = added(add_text(h, "user_alice", "Long", TEXT))

    waiting = document(h, "user_alice", document_id)
    assert (waiting["status"], waiting["code"]) == ("processing", "budget_exceeded")
    total = waiting["passage_count"]
    assert vectors(h, document_id) == (2, total)  # what was paid for stays
    assert len(embedder.batches) == 1
    drain(h)  # the same day: nothing more is asked
    assert len(embedder.batches) == 1
    h.clock.advance(days=1)
    drain(h)
    assert vectors(h, document_id) == (4, total)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (BudgetExceededError(3600), "budget_exceeded"),
        (DependencyUnavailableError("down"), "embedding_failed"),
        (RuntimeError("a bug"), "embedding_failed"),
    ],
    ids=["budget", "down", "bug"],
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
    assert run_job(h) == {"reindexed": 1, "retried": 0, "failed": 0}
    r = search(h, "user_alice", "refunds")
    assert (len(r.json()["passages"]), r.json()["waiting_for_reindex"]) == (1, 0)
    assert superuser_query(h.database_url, "SELECT embedding_model FROM app.rag_documents") == [
        ("mock/mock-embedding-2",)
    ]
    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert run_job(h) == {"reindexed": 0, "retried": 0, "failed": 0}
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
    assert run_job(h) == {"reindexed": 0, "retried": 0, "failed": 0}  # it has not waited long

    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    assert run_job(h) == {"reindexed": 0, "retried": 0, "failed": 1}

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "processing_failed")
    drain(h)  # the event still on its way is left alone
    assert document(h, "user_alice", document_id)["status"] == "failed"


JOBS = {"cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0}


def test_the_job_tries_again_what_a_used_up_budget_stopped_oldest_first(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingestion, "_PER_RUN", 1)
    embedder = Embedder()
    embedder.failures = {1: BudgetExceededError(3600), 2: BudgetExceededError(3600)}
    h = make_harness(settings_overrides={**JOBS, "outbox_max_attempts": 1}, embedding_model=embedder)
    older = added(add_text(h, "user_alice", "Older", "Alpha is the first letter."))
    newer = added(add_text(h, "user_alice", "Newer", "Omega is the last one."))
    superuser_query(
        h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '1 day' WHERE id = %s", (older,)
    )

    assert run_job(h) == {"reindexed": 0, "retried": 1, "failed": 0}
    states = [document(h, "user_alice", document_id)["status"] for document_id in (older, newer)]
    assert states == ["ready", "failed"]
    assert run_job(h) == {"reindexed": 0, "retried": 1, "failed": 0}
    assert document(h, "user_alice", newer)["status"] == "ready"


def test_the_job_leaves_what_nobody_can_be_charged_for(make_harness: Callable[..., Harness]) -> None:
    old = Embedder()
    h = make_harness(settings_overrides=JOBS, embedding_model=old)
    document_id = added(add_text(h, "user_alice", "Handbook", "Refunds are paid within fourteen days."))
    superuser_query(h.database_url, "UPDATE app.rag_documents SET created_by = NULL, requested_by = NULL")

    new = Embedder("mock-embedding-2")
    h = make_harness(settings_overrides=JOBS, embedding_model=new)

    assert run_job(h) == {"reindexed": 0, "retried": 0, "failed": 0}
    assert vectors(h, document_id) == (1, 1)  # the old vectors stay: whoever asks again can pay for new ones
    assert new.embedded_passages() == []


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

    assert run_job(h) == {"reindexed": 0, "retried": 0, "failed": 1}

    assert document(h, "user_alice", document_id)["code"] == "processing_failed"


def test_the_job_leaves_a_document_that_moved_while_it_looked(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_harness(settings_overrides=JOBS)
    document_id = stalled_waiting_file(h)

    def moved(_self: FileService, _file_id: UUID) -> None:
        superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now()")

    monkeypatch.setattr(FileService, "read_text", moved)

    assert run_job(h) == {"reindexed": 0, "retried": 0, "failed": 0}
    assert document(h, "user_alice", document_id)["status"] == "waiting"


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

    drain(h)  # the files module gives up on the file, and records no event

    shown = document(h, "user_alice", document_id)
    assert (shown["status"], shown["code"]) == ("failed", "file_unreadable")
    listed = h.client.get(DOCUMENTS, headers=h.login("user_alice")).json()["items"]
    assert [(d["status"], d["code"]) for d in listed] == [("failed", "file_unreadable")]
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    assert run_job(h) == {"reindexed": 0, "retried": 0, "failed": 1}
    r = h.client.post(f"{DOCUMENTS}/{document_id}/retry", headers=h.login("user_alice"))
    assert r.status_code == 409, r.text


def test_a_file_that_is_read_brings_back_only_its_own_documents(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(file_extractor=Extractor(failures=1))
    waiting = upload(h, "user_alice", "a.txt", b"Alpha words here.")
    added(add_file(h, "user_alice", waiting))
    other = upload(h, "user_alice", "b.txt", b"Beta words there.")  # read at once, with a FileReady of its own

    assert superuser_query(h.database_url, "SELECT status FROM app.rag_documents") == [("waiting",)]
    assert other != waiting

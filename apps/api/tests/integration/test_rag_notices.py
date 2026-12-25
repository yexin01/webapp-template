"""A document that ends, ready or failed, tells the person who asked for it (NTF-02, RAG-03): who is told, in which
words, and that a round that ends nothing, the job's own work and a document that is gone tell no one. The port is stood
in for, so this holds in an app without the notifications pack too; what is stored for a user is
``test_rag_notifications.py``'s."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.kernel.events import DomainEvent
from app.kernel.infrastructure.db import PgTx
from app.kernel.notices import Notice
from app.kernel.tenancy import Role, TenantContext
from app.modules.files.api import FileCode, FileFailed
from app.modules.identity.domain import ExternalMembership
from app.modules.rag.adapters.repository import PgKnowledgeRepository
from app.modules.rag.domain import Document, DocumentCode, DocumentFailed, DocumentReady
from app.modules.rag.ports import NewDocument
from app.modules.rag.service import ingestion
from tests.conftest import Harness, superuser_query
from tests.integration.test_rag_ingestion import Extractor
from tests.rag_helpers import (
    DOCUMENTS,
    Embedder,
    add_file,
    add_text,
    added,
    base,
    document,
    drain,
    upload,
)

pytestmark = pytest.mark.db

CRON_SECRET = "cron-secret-test_only-0123456789abcdef0123"  # test-only value
JOBS = {"cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0}
ACME = "org_acme"
# Ten paragraphs, each a passage of its own, so that two passages a call and two calls an event take several events.
TEXT = "\n\n".join(f"Paragraph {n}. " + f"item{n} " * 250 for n in range(1, 11))
REFUNDS = "Refunds are paid within fourteen days."


@pytest.fixture(autouse=True)
def small_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingestion, "EMBED_BATCH", 2)
    monkeypatch.setattr(ingestion, "BATCHES_PER_STEP", 2)


class Told:
    """The notifier's port: what the module said, in the order it said it."""

    def __init__(self) -> None:
        self.notices: list[Notice] = []

    def notify(self, notice: Notice) -> None:
        self.notices.append(notice)

    def kinds(self) -> list[str]:
        return [notice.kind for notice in self.notices]


@pytest.fixture(name="told")
def told_fixture() -> Told:
    return Told()


@pytest.fixture(name="new_harness")
def new_harness_fixture(make_harness: Callable[..., Harness], told: Told) -> Callable[..., Harness]:
    def factory(model: Embedder | None = None, **settings_overrides: Any) -> Harness:
        return make_harness(
            settings_overrides={**JOBS, **settings_overrides},
            notifier=told,
            embedding_model=model or Embedder(),
        )

    return factory


def user_of(h: Harness, external_user_id: str) -> UUID:
    return h.context(external_user_id).user_id


def members_of_acme(h: Harness) -> None:
    """Alice administers Acme, and Bob is a member of it."""
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])


def run_job(h: Harness) -> dict[str, Any]:
    r = h.client.get("/api/v1/jobs/reindex-knowledge", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert r.status_code == 200, r.text
    return r.json()["summary"]


def record(h: Harness, event: DomainEvent) -> None:
    """An event of its own, outside a request: it waits for the next pass."""
    with h.container.kernel.transactions(PgKnowledgeRepository).as_system() as t:
        t.record(event)


def recorded(h: Harness, event_type: str) -> list[tuple[str, int]]:
    rows = superuser_query(
        h.database_url,
        "SELECT status, attempts FROM app.outbox WHERE event_type = %s ORDER BY occurred_at, id",
        (event_type,),
    )
    return [(row[0], row[1]) for row in rows]


def age(h: Harness) -> None:
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")


# -- Who is told, and what --------------------------------------------------------------------------------------------


def test_whoever_added_a_document_is_told_once_that_it_can_be_searched(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    h = new_harness()

    document_id = added(add_text(h, "user_alice", "Handbook", TEXT))  # several events of embedding
    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"
    [notice] = told.notices
    assert (notice.kind, notice.title, notice.body, notice.link) == (
        "rag.document_ready",
        "A document can be searched",
        "Handbook",
        "/knowledge",
    )
    assert (notice.user_id, notice.org_id) == (user_of(h, "user_alice"), None)
    [event] = superuser_query(h.database_url, "SELECT id FROM app.outbox WHERE event_type = 'rag.document_ready'")
    assert notice.key == f"rag.document_ready:{event[0]}"


def test_an_organizations_document_is_told_to_the_member_who_added_it(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    h = new_harness()
    members_of_acme(h)

    added(add_text(h, "user_bob", "Ours", REFUNDS, org=ACME))
    drain(h)

    [notice] = told.notices
    assert (notice.user_id, notice.org_id) == (user_of(h, "user_bob"), h.context("user_bob", ACME).org_id)


def test_a_document_made_of_a_file_is_told_by_its_title_and_the_file_tells_nothing(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    h = new_harness()

    added(add_file(h, "user_alice", upload(h, "user_alice", "handbook.txt", REFUNDS.encode())))
    drain(h)

    assert [(n.kind, n.body) for n in told.notices] == [("rag.document_ready", "handbook.txt")]


@pytest.mark.parametrize(
    ("error", "code", "reason"),
    [
        pytest.param(
            DependencyUnavailableError("down"),
            "embedding_failed",
            "The embedding provider kept failing. Try again later.",
            id="the provider keeps failing",
        ),
        pytest.param(
            ProviderRejectedError("refused"),
            "not_configured",
            "No embedding model is set up, or its provider refused the server's key. Ask whoever runs this app, then "
            "try again.",
            id="a refused key",
        ),
    ],
)
def test_a_document_that_fails_is_told_with_the_reason(
    new_harness: Callable[..., Harness], told: Told, error: Exception, code: str, reason: str
) -> None:
    embedder = Embedder()
    embedder.failures = {1: error}
    h = new_harness(embedder, outbox_max_attempts=1)

    document_id = added(add_text(h, "user_alice", "Handbook", REFUNDS))
    drain(h)

    assert (document(h, "user_alice", document_id)["code"]) == code
    [notice] = told.notices
    assert (notice.kind, notice.title, notice.body, notice.link) == (
        "rag.document_failed",
        "A document could not be added",
        f"Handbook: {reason}",
        "/knowledge",
    )
    assert notice.user_id == user_of(h, "user_alice")


def test_a_document_that_would_make_too_many_passages_says_so(
    new_harness: Callable[..., Harness], told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingestion, "MAX_CHUNKS", 1)
    h = new_harness()

    added(add_text(h, "user_alice", "Long", TEXT))
    drain(h)

    assert [n.body for n in told.notices] == [
        "Long: It is too long: it would make more than 2,000 passages. Split it and add the parts."
    ]


def test_a_second_file_with_the_same_words_says_it_is_a_duplicate(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    h = new_harness()
    added(add_file(h, "user_alice", upload(h, "user_alice", "one.txt", REFUNDS.encode())))
    added(add_file(h, "user_alice", upload(h, "user_alice", "two.txt", REFUNDS.encode())))
    drain(h)

    assert [(n.kind, n.body) for n in told.notices] == [
        ("rag.document_ready", "one.txt"),
        ("rag.document_failed", "two.txt: Another document already holds the same content. Delete this one."),
    ]


# -- Again ------------------------------------------------------------------------------------------------------------


def test_a_document_that_fails_is_tried_again_and_fails_again_is_told_twice(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down"), 2: DependencyUnavailableError("down")}
    h = new_harness(embedder, outbox_max_attempts=1)
    document_id = added(add_text(h, "user_alice", "Handbook", REFUNDS))
    drain(h)

    r = h.client.post(f"{DOCUMENTS}/{document_id}/retry", headers=h.login("user_alice"))
    assert r.status_code in (200, 202), r.text
    drain(h)

    assert told.kinds() == ["rag.document_failed", "rag.document_failed"]
    assert len({n.key for n in told.notices}) == 2


def test_whoever_tried_it_again_is_told_how_it_went(new_harness: Callable[..., Harness], told: Told) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = new_harness(embedder, outbox_max_attempts=1)
    members_of_acme(h)
    document_id = added(add_text(h, "user_bob", "Ours", REFUNDS, org=ACME))
    drain(h)

    r = h.client.post(f"{base(ACME)}/documents/{document_id}/retry", headers=h.login("user_alice"))
    assert r.status_code in (200, 202), r.text
    drain(h)

    assert [(n.kind, n.user_id) for n in told.notices] == [
        ("rag.document_failed", user_of(h, "user_bob")),
        ("rag.document_ready", user_of(h, "user_alice")),
    ]


# -- Rounds that end nothing ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [BudgetExceededError(3600), RateLimitedError(60)],
    ids=["a used-up budget", "no place at the provider"],
)
def test_a_round_that_is_put_off_tells_nothing_and_the_end_is_told_once(
    new_harness: Callable[..., Harness], told: Told, error: Exception
) -> None:
    embedder = Embedder()
    embedder.failures = {1: error, 2: error}
    h = new_harness(embedder, outbox_max_attempts=1)

    document_id = added(add_text(h, "user_alice", "Handbook", REFUNDS))

    assert document(h, "user_alice", document_id)["status"] == "processing"
    assert told.notices == []
    drain(h)  # put off again
    assert told.notices == []
    drain(h)
    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert told.kinds() == ["rag.document_ready"]


def test_a_document_the_job_gives_up_is_told(new_harness: Callable[..., Harness], told: Told) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = new_harness(embedder)
    added(add_text(h, "user_alice", "Handbook", REFUNDS))
    assert told.notices == []

    age(h)
    assert run_job(h) == {"reindexed": 0, "failed": 1}
    drain(h)

    assert [(n.kind, n.body) for n in told.notices] == [
        ("rag.document_failed", "Handbook: The embedding provider kept failing. Try again later.")
    ]


def reading_fails(make_harness: Callable[..., Harness], told: Told) -> Harness:
    """An application whose reader gives up on a file at its second attempt, the next drain."""
    return make_harness(
        settings_overrides={**JOBS, "outbox_max_attempts": 2},
        notifier=told,
        embedding_model=Embedder(),
        file_extractor=Extractor(failures=2),
    )


def test_a_document_whose_file_cannot_be_read_is_told_at_once(make_harness: Callable[..., Harness], told: Told) -> None:
    """The file tells of itself, and the document made of it ends with it: nothing waits for the job."""
    h = reading_fails(make_harness, told)
    added(add_file(h, "user_alice", upload(h, "user_alice", "handbook.txt", REFUNDS.encode())))
    assert told.notices == []

    drain(h)  # the files module gives up on the file

    assert told.kinds() == ["files.file_failed", "rag.document_failed"]
    assert told.notices[1].body == (
        "handbook.txt: No text could be read from its file. Delete it, and add a file that holds text."
    )
    age(h)
    assert run_job(h) == {"reindexed": 0, "failed": 0}


def test_a_document_added_as_its_file_fails_ends_when_it_is_cut(
    make_harness: Callable[..., Harness], told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file's event was handled before the document existed, so no event will bring the document anything."""
    h = make_harness(
        settings_overrides=JOBS, notifier=told, embedding_model=Embedder(), file_extractor=Extractor(failures=1)
    )
    file_id = upload(h, "user_alice", "handbook.txt", REFUNDS.encode())  # not read yet: tried again later
    inserting = PgKnowledgeRepository.insert

    def failed_just_before(repository: PgKnowledgeRepository, ctx: TenantContext, new: NewDocument) -> Document | None:
        superuser_query(h.database_url, "UPDATE app.files SET status = 'failed', code = 'processing_failed'")
        return inserting(repository, ctx, new)

    monkeypatch.setattr(PgKnowledgeRepository, "insert", failed_just_before)
    added(add_file(h, "user_alice", file_id))
    drain(h)

    stored = superuser_query(h.database_url, "SELECT status, code FROM app.rag_documents")
    assert stored == [("failed", "file_unreadable")]
    assert told.kinds() == ["rag.document_failed"]


def test_the_files_failure_handled_twice_ends_the_document_once(
    make_harness: Callable[..., Harness], told: Told
) -> None:
    h = reading_fails(make_harness, told)
    file_id = upload(h, "user_alice", "handbook.txt", REFUNDS.encode())
    added(add_file(h, "user_alice", file_id))
    drain(h)
    told.notices.clear()

    again = FileFailed(
        file_id=UUID(file_id), user_id=user_of(h, "user_alice"), org_id=None, code=FileCode.PROCESSING_FAILED
    )
    record(h, again)
    drain(h)

    assert recorded(h, "rag.document_failed") == [("processed", 1)]
    assert told.kinds() == ["files.file_failed"]  # the files module's own handler, and nothing about the document


def test_a_document_deleted_before_its_file_fails_is_told_of_nothing(
    make_harness: Callable[..., Harness], told: Told
) -> None:
    h = reading_fails(make_harness, told)
    document_id = added(add_file(h, "user_alice", upload(h, "user_alice", "handbook.txt", REFUNDS.encode())))
    r = h.client.delete(f"{DOCUMENTS}/{document_id}", headers=h.login("user_alice"))
    assert r.status_code == 204, r.text

    drain(h)

    assert recorded(h, "rag.document_failed") == []
    assert told.kinds() == ["files.file_failed"]


def test_a_document_given_up_for_a_used_up_budget_is_not_said_to_go_on(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    embedder = Embedder()
    embedder.failures = {1: BudgetExceededError(3600)}
    h = new_harness(embedder)
    added(add_text(h, "user_alice", "Handbook", REFUNDS))

    age(h)
    assert run_job(h) == {"reindexed": 0, "failed": 1}
    drain(h)

    assert [n.body for n in told.notices] == [
        "Handbook: The allowance of model tokens stayed used up for three days. Try again when there is room."
    ]


def test_the_job_tells_the_code_it_stored_not_the_one_it_listed(
    new_harness: Callable[..., Harness], told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = new_harness(embedder)
    added(add_text(h, "user_alice", "Handbook", REFUNDS))
    age(h)
    listing = PgKnowledgeRepository.unchanged_for

    def noted_after(
        repository: PgKnowledgeRepository, hours: int, limit: int, after: Document | None = None
    ) -> list[Document]:
        found = listing(repository, hours, limit, after)
        superuser_query(h.database_url, "UPDATE app.rag_documents SET code = 'budget_exceeded'")
        return found

    monkeypatch.setattr(PgKnowledgeRepository, "unchanged_for", noted_after)
    assert run_job(h) == {"reindexed": 0, "failed": 1}
    drain(h)

    assert [n.body for n in told.notices] == [
        "Handbook: The allowance of model tokens stayed used up for three days. Try again when there is room."
    ]


def test_a_first_run_that_meets_another_model_halfway_is_still_told(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    old = Embedder()
    old.failures = {3: DependencyUnavailableError("down")}  # the second event of embedding
    h = new_harness(old)
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    assert told.notices == []

    h = new_harness(Embedder("mock-embedding-2"))
    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert told.kinds() == ["rag.document_ready"]


# -- The job's own work -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [None, BudgetExceededError(3600), DependencyUnavailableError("down")],
    ids=["at once", "after a used-up budget", "after a failed call"],
)
def test_embedding_a_ready_document_again_for_another_model_tells_nobody(
    new_harness: Callable[..., Harness], told: Told, error: Exception | None
) -> None:
    h = new_harness()
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    drain(h)
    assert told.kinds() == ["rag.document_ready"]

    new = Embedder("mock-embedding-2")
    if error is not None:
        new.failures = {3: error}  # in the second event of the new run
    h = new_harness(new)
    assert run_job(h) == {"reindexed": 1, "failed": 0}
    drain(h)
    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert told.kinds() == ["rag.document_ready"]


def test_a_reindex_that_stops_after_its_run_time_still_tells_nobody(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    """A large document with a slow provider goes this way: a run takes its time, and the next event goes on."""
    h = new_harness()
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    drain(h)
    assert told.kinds() == ["rag.document_ready"]
    events_before = len(recorded(h, "rag.passages_stored"))

    new = Embedder("mock-embedding-2")
    h = new_harness(new)
    new.during = lambda _: h.clock.advance(seconds=41)  # past _RUN_TIME: each run stops after one request
    assert run_job(h) == {"reindexed": 1, "failed": 0}
    drain(h)
    drain(h)

    # Every request's run handed on: one event a request, where a run that keeps its time takes two requests.
    assert len(recorded(h, "rag.passages_stored")) - events_before == len(new.batches) > 2
    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert told.kinds() == ["rag.document_ready"]
    assert recorded(h, "rag.document_ready") == [("processed", 1)]  # the first run's: no public event either


def test_a_new_model_halfway_through_the_jobs_own_work_tells_nobody_either(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    h = new_harness()
    document_id = added(add_text(h, "user_alice", "Long", TEXT))
    drain(h)

    second = Embedder("mock-embedding-2")
    second.failures = {3: DependencyUnavailableError("down")}
    h = new_harness(second)
    assert run_job(h) == {"reindexed": 1, "failed": 0}
    h = new_harness(Embedder("mock-embedding-3"))
    drain(h)

    assert document(h, "user_alice", document_id)["status"] == "ready"
    assert told.kinds() == ["rag.document_ready"]


def test_embedding_again_that_fails_is_told(new_harness: Callable[..., Harness], told: Told) -> None:
    h = new_harness()
    added(add_text(h, "user_alice", "Handbook", REFUNDS))
    drain(h)

    new = Embedder("mock-embedding-2")
    new.failures = {1: ProviderRejectedError("refused")}
    h = new_harness(new)
    assert run_job(h) == {"reindexed": 1, "failed": 0}
    drain(h)

    assert told.kinds() == ["rag.document_ready", "rag.document_failed"]


# -- Nobody to tell ---------------------------------------------------------------------------------------------------


def ends(document_id: UUID, user_id: UUID) -> list[DomainEvent]:
    """The two ways a document ends, as the ingestion records them."""
    return [
        DocumentReady(document_id=document_id, user_id=user_id, org_id=None),
        DocumentFailed(document_id=document_id, user_id=user_id, org_id=None, code=DocumentCode.EMBEDDING_FAILED),
    ]


@pytest.mark.parametrize("end", [0, 1], ids=["ready", "failed"])
def test_a_document_deleted_before_its_notice_was_sent_tells_nobody(
    new_harness: Callable[..., Harness], told: Told, end: int
) -> None:
    h = new_harness()
    document_id = added(add_text(h, "user_alice", "Handbook", REFUNDS))
    drain(h)
    told.notices.clear()
    event = ends(UUID(document_id), user_of(h, "user_alice"))[end]
    record(h, event)

    assert h.client.delete(f"{DOCUMENTS}/{document_id}", headers=h.login("user_alice")).status_code == 204
    drain(h)

    assert told.notices == []
    assert recorded(h, event.event_type)[-1] == ("processed", 1)


@pytest.mark.parametrize("end", [0, 1], ids=["ready", "failed"])
def test_a_document_nobody_asks_for_any_more_tells_nobody(
    new_harness: Callable[..., Harness], told: Told, end: int
) -> None:
    h = new_harness()
    document_id = added(add_text(h, "user_alice", "Handbook", REFUNDS))
    drain(h)
    told.notices.clear()
    if end == 1:
        superuser_query(h.database_url, "UPDATE app.rag_documents SET status = 'failed', code = 'embedding_failed'")
    superuser_query(h.database_url, "UPDATE app.rag_documents SET created_by = NULL, requested_by = NULL")
    event = ends(UUID(document_id), user_of(h, "user_alice"))[end]

    record(h, event)
    drain(h)

    assert told.notices == []
    assert recorded(h, event.event_type)[-1] == ("processed", 1)


def test_a_notice_of_how_a_document_ended_is_not_sent_once_that_is_no_longer_so(
    new_harness: Callable[..., Harness], told: Told
) -> None:
    h = new_harness()
    document_id = UUID(added(add_text(h, "user_alice", "Handbook", REFUNDS)))
    drain(h)
    told.notices.clear()
    ready, failed = ends(document_id, user_of(h, "user_alice"))

    record(h, failed)  # it is ready, not failed: a failure that has since been tried again
    drain(h)
    superuser_query(h.database_url, "UPDATE app.rag_documents SET status = 'failed', code = 'embedding_failed'")
    record(h, ready)  # it has failed since it was ready: the failure has a notice of its own
    drain(h)

    assert told.notices == []


@pytest.mark.parametrize("event_type", ["rag.document_ready", "rag.document_failed"])
def test_the_notice_handler_run_twice_uses_one_key(
    new_harness: Callable[..., Harness], told: Told, event_type: str
) -> None:
    embedder = Embedder()
    if event_type == "rag.document_failed":
        embedder.failures = {1: DependencyUnavailableError("down")}
    h = new_harness(embedder, outbox_max_attempts=1)
    added(add_text(h, "user_alice", "Handbook", REFUNDS))
    drain(h)
    superuser_query(
        h.database_url,
        "UPDATE app.outbox SET status = 'pending', attempts = 0, available_at = now() - interval '10 years', "
        "processed_at = NULL WHERE event_type = %s",
        (event_type,),
    )

    drain(h)

    assert len(told.notices) == 2
    assert len({n.key for n in told.notices}) == 1  # the port stores the same key once (NTF-02)


# -- One transaction --------------------------------------------------------------------------------------------------


def refuse(monkeypatch: pytest.MonkeyPatch, ending: type[DomainEvent]) -> None:
    """No event of ``ending`` can be recorded, as when the database stops between the two writes."""
    recording = PgTx.record

    def refused(tx: PgTx[Any], event: DomainEvent) -> None:
        if isinstance(event, ending):
            raise RuntimeError("no event can be recorded")
        recording(tx, event)

    monkeypatch.setattr(PgTx, "record", refused)


def test_a_document_is_not_marked_ready_without_its_event(
    new_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse(monkeypatch, DocumentReady)
    h = new_harness()

    added(add_text(h, "user_alice", "Handbook", REFUNDS))

    assert superuser_query(h.database_url, "SELECT status, ready_at FROM app.rag_documents") == [("processing", None)]
    assert recorded(h, "rag.document_ready") == []


def test_a_document_fails_and_records_its_event_in_one_transaction(
    new_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash between the two would lose the telling, or tell of what did not happen."""
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = new_harness(embedder)
    added(add_text(h, "user_alice", "Handbook", REFUNDS))
    age(h)
    job = h.container.kernel.jobs.get("reindex-knowledge")
    with monkeypatch.context() as refusing:
        refuse(refusing, DocumentFailed)
        with pytest.raises(RuntimeError, match="no event can be recorded"):
            job.run()
    unmoved = [("processing", "embedding_failed")]  # as the job found it, waiting for the provider
    assert superuser_query(h.database_url, "SELECT status, code FROM app.rag_documents") == unmoved

    job.run()

    # The row and its event carry one transaction's number: neither was committed on its own.
    assert superuser_query(
        h.database_url,
        "SELECT d.xmin = o.xmin FROM app.rag_documents d, app.outbox o WHERE o.event_type = 'rag.document_failed'",
    ) == [(True,)]


# -- Titles -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stored_title", "shown"),
    [
        pytest.param("t" * 200, "t" * 200, id="as long as a title may be"),
        pytest.param("invoice\u202efdp.exe", "invoicefdp.exe", id="with a character that reorders text"),
        pytest.param("two\nlines", "two lines", id="on two lines"),
    ],
)
def test_a_title_is_told_on_one_line_and_in_reading_order(
    new_harness: Callable[..., Harness], told: Told, stored_title: str, shown: str
) -> None:
    h = new_harness()
    document_id = UUID(added(add_text(h, "user_alice", "Handbook", REFUNDS)))
    drain(h)
    told.notices.clear()
    superuser_query(h.database_url, "UPDATE app.rag_documents SET title = %s", (stored_title,))
    ready, failed = ends(document_id, user_of(h, "user_alice"))
    record(h, ready)
    drain(h)
    superuser_query(h.database_url, "UPDATE app.rag_documents SET status = 'failed', code = 'embedding_failed'")
    record(h, failed)
    drain(h)

    assert [n.body for n in told.notices] == [
        shown,
        f"{shown}: The embedding provider kept failing. Try again later.",
    ]

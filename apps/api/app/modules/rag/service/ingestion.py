"""Ingestion (RAG-03, RAG-06): a document is cut into passages, the passages are stored without vectors, and then
embedded a few batches at a time, each step an event of its own. What was paid for is never paid again: a step that
fails, is delivered again or runs out of budget leaves the vectors already written, and the next attempt goes on from
there. A document is searched only once the last vector is written.

Every handler may run twice and late. A document's ``step`` says which event of its chain is current: what an older
one finds is left alone, and so is a document that has been deleted.

A document that ends, ready or failed, records an event of its own in that transaction (NTF-02), which its notice is
sent from. A round that is put off ends nothing, and records none. A document waiting for a file that cannot be read
ends as soon as that is known.

A person or an organization that is marked deleted can read their documents no more, and no step is given one of them:
nothing of it is sent to a provider. The job ends what waited, after its days."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta
from uuid import UUID

from app.kernel.errors import BudgetExceededError, DependencyUnavailableError, NotConfiguredError, RateLimitedError
from app.kernel.events import PUT_OFF_LONGEST, Delivered, PutOffError, RetryLaterError
from app.kernel.ports import Clock, Transactions, Tx
from app.modules.files.api import FileFailed, FileReady, FileService, names_no_place
from app.modules.llm.api import BusyError, Caller, ContextTooLongError, EmbeddingService
from app.modules.rag.domain import (
    MAX_CHUNKS,
    Document,
    DocumentAdded,
    DocumentCode,
    DocumentFailed,
    DocumentReady,
    DocumentSource,
    DocumentStatus,
    PassagesStored,
    content_hash,
    embedded_text,
    split_into_passages,
)
from app.modules.rag.ports import KnowledgeRepository, Stored

logger = logging.getLogger(__name__)

FEATURE = "rag"  # what the calls of the models are counted under (LLM-15)
EMBED_BATCH = 64  # passages per call of the embedding model
BATCHES_PER_STEP = 4  # per event, so that no handler runs for long
# Without a place, not before this: hundreds of waiting documents then come round less often than one lap through them
# takes, so other slow events get their turn.
_PLACE_WAIT_SECONDS = 10
_BUSY_WAIT_SECONDS = 60  # a provider that says it is busy is not asked again sooner, and later if it named a time
# No request is made after this long. The pass after a response may start the handler 60 s after it, and a request is
# waited for up to LLM_ANSWER_TIMEOUT_SECONDS (120 s by default): together within the 300 s a function has (ARCH-15).
_RUN_TIME = timedelta(seconds=40)
_GIVE_UP_AFTER_HOURS = 72  # a document nothing has moved for so long fails, so that it can be tried again
# What a run of the job fails at most, and the most documents it has under way for a new model at a time: a queue that
# a day's budget cannot drain would only grow, and a document it has not taken keeps its old vectors.
_PER_RUN = 100
_CUTTABLE = frozenset({DocumentStatus.WAITING, DocumentStatus.PROCESSING})
_EMBEDDABLE = frozenset({DocumentStatus.PROCESSING})


def _whole(parts: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """The parts of a file, those that follow each other and name no place as one text again: a long text is stored in
    parts, cut at a line's end where there is one, and the cut is no seam of it. Its passages, and what makes it the
    same content as a typed text (RAG-02), are then those of the text."""
    whole: list[tuple[str, list[str]]] = []
    for label, text in parts:
        if whole and not label and not whole[-1][0]:
            whole[-1][1].append(text)
        else:
            whole.append((label, [text]))
    return [(label, "\n".join(texts)) for label, texts in whole]


class Ingestion:
    def __init__(
        self,
        tx: Transactions[KnowledgeRepository],
        files: FileService,
        embeddings: EmbeddingService,
        *,
        clock: Clock,
        outbox_max_attempts: int,
    ) -> None:
        self._tx = tx
        self._files = files
        self._embeddings = embeddings
        self._clock = clock
        self._max_attempts = outbox_max_attempts

    # -- Cutting -------------------------------------------------------------------------------------------------

    def cut(self, delivered: Delivered[DocumentAdded]) -> None:
        """Outbox handler: cut the document into passages and store them; embedding them is the next event's. One whose
        passages are stored already (tried again) goes straight on to the vectors it lacks."""
        event = delivered.event
        with self._tx.as_system() as t:
            found = self._stored(t, event.document_id, event.step, _CUTTABLE)
            if found is None:
                return
            document, source_text, _ = found
            if document.chunk_count is not None:
                t.record(PassagesStored(document_id=document.id, step=t.repo.advance(document.id)))
                return
        self._attempt(
            delivered,
            document.id,
            document.step,
            lambda: self._cut(document, source_text),
            broken=DocumentCode.PROCESSING_FAILED,
        )

    def _cut(self, document: Document, source_text: str | None) -> None:
        if document.source is DocumentSource.FILE and document.file_id is not None:
            text = self._files.read_text(document.file_id)
            if text is None:
                # Still being read: FileReady brings this back or FileFailed ends it, and the job gives up after days. A
                # file that failed before this document existed has had its event: nothing else would end the document.
                if self._files.will_never_be_read(document.file_id):
                    self._fail(document.id, document.step, DocumentCode.FILE_UNREADABLE)
                return
            if (text.org_id, text.owner_user_id) != (document.org_id, document.owner_user_id):
                logger.error("rag_file_of_another_owner", extra={"document_id": str(document.id)})
                self._fail(document.id, document.step, DocumentCode.PROCESSING_FAILED)
                return
            # A label that names no place counts as none: a passage then has the heading it stands under.
            parts = _whole(("" if names_no_place(part.label) else part.label, part.text) for part in text.parts)
        else:
            parts = [("", source_text or "")]
        model = self._embeddings.model
        if model is None:
            raise NotConfiguredError("No embedding model is configured.")
        chunks = split_into_passages(parts)
        if not chunks or len(chunks) > MAX_CHUNKS:
            code = DocumentCode.TOO_LARGE if chunks else DocumentCode.NO_TEXT
            self._fail(document.id, document.step, code)
            return
        with self._tx.as_system() as t:
            current = self._current(t, document.id, document.step, _CUTTABLE)
            if current is None or current.chunk_count is not None:
                return
            if not t.repo.store_passages(document.id, chunks, content_hash=content_hash(parts), model=model):
                self._failed(t, current, DocumentCode.DUPLICATE)
                return
            # A step further, so that this event delivered again starts no second chain.
            t.record(PassagesStored(document_id=document.id, step=t.repo.advance(document.id)))

    # -- Embedding -----------------------------------------------------------------------------------------------

    def embed(self, delivered: Delivered[PassagesStored]) -> None:
        """Outbox handler: embed some of the passages that have no vector, and record an event for the rest."""
        event = delivered.event
        self._attempt(
            delivered,
            event.document_id,
            event.step,
            lambda: self._embed(event.document_id, event.step, event.reindex),
            broken=DocumentCode.EMBEDDING_FAILED,
        )

    def _embed(self, document_id: UUID, step: int, reindex: bool) -> None:
        started = self._clock.now()
        model = self._embeddings.model
        if model is None:
            raise NotConfiguredError("No embedding model is configured.")
        with self._tx.as_system() as t:
            document = self._current(t, document_id, step, _EMBEDDABLE)
            if document is None:
                return
            if document.embedding_model != model:
                # The model changed halfway: vectors of two models cannot stand in one document. Start over.
                restarted = t.repo.restart_vectors(document_id, model)
                t.record(PassagesStored(document_id=document_id, step=restarted, reindex=reindex))
                return
            batch = t.repo.pending(document_id, EMBED_BATCH)
        # The job's work is the application's own, counted to nobody: whoever added the document may have left its
        # organization since, or may have no account any more.
        user_id = None if reindex else document.requested_by or document.created_by
        if batch and user_id is None and not reindex:
            self._fail(document_id, step, DocumentCode.PROCESSING_FAILED)  # nobody to count it to: try it again
            return
        for part in self._vectors(Caller(user_id, document.org_id, FEATURE), document, batch):
            with self._tx.as_system() as t:
                if (current := self._current(t, document_id, step, _EMBEDDABLE)) is None:
                    return  # deleted, failed or tried again while the provider was called: ask it for nothing more
                t.repo.write_vectors(document_id, part)
                if not t.repo.pending(document_id, 1):
                    self._finished(t, current, reindex)
                    return
                if self._clock.now() - started >= _RUN_TIME:  # the rest is the next event's
                    self._go_on(t, document_id, reindex)
                    return
        with self._tx.as_system() as t:
            if (current := self._current(t, document_id, step, _EMBEDDABLE)) is None:
                return
            if t.repo.pending(document_id, 1):
                self._go_on(t, document_id, reindex)
            else:
                self._finished(t, current, reindex)

    def _go_on(self, t: Tx[KnowledgeRepository], document_id: UUID, reindex: bool) -> None:
        t.record(PassagesStored(document_id=document_id, step=t.repo.advance(document_id), reindex=reindex))

    def _vectors(
        self, caller: Caller, document: Document, batch: list[tuple[int, str, str]]
    ) -> Iterator[list[tuple[int, tuple[float, ...]]]]:
        """The vectors of passages that have none, with their positions, one request to the provider at a time: for
        ``batch`` and as many batches after it as a run takes. Each passage is sent under the line of what it is about.
        The provider is called outside any transaction, and only when the next part is asked for."""
        for number in range(1, BATCHES_PER_STEP + 1):
            done = 0
            texts = [embedded_text(document.title, label, text) for _, label, text in batch]
            for vectors in self._embeddings.embed_in_batches(caller, texts):
                here = batch[done : done + len(vectors)]
                done += len(vectors)
                yield [(position, vector) for (position, _, _), vector in zip(here, vectors, strict=True)]
            if number < BATCHES_PER_STEP:
                with self._tx.as_system() as t:
                    batch = t.repo.pending(document.id, EMBED_BATCH)
                if not batch:
                    return

    # -- Files ---------------------------------------------------------------------------------------------------

    def file_ready(self, delivered: Delivered[FileReady]) -> None:
        """Outbox handler: a file's text is stored, so the documents made of it can be cut."""
        with self._tx.as_system() as t:
            for document in t.repo.waiting_for_file(delivered.event.file_id):
                t.record(DocumentAdded(document_id=document.id, step=document.step))

    def file_failed(self, delivered: Delivered[FileFailed]) -> None:
        """Outbox handler: nothing will read a file, so the document waiting for its text ends (RAG-03)."""
        with self._tx.as_system() as t:
            for document in t.repo.waiting_for_file(delivered.event.file_id):
                self._failed(t, document, DocumentCode.FILE_UNREADABLE)

    # -- The job -------------------------------------------------------------------------------------------------

    def reindex(self) -> dict[str, int]:
        """Embed again the documents whose vectors another model made, and fail those that have waited or been
        processed for days without progress, so that they can be tried again. The new vectors count to everyone's day
        alone; the documents of a deleted person or organization keep the old ones. One of them that only waits its
        turn for a day's budget, while others get theirs, is not failed."""
        counts = {"reindexed": 0, "failed": 0}
        if (model := self._embeddings.model) is not None:
            with self._tx.as_system() as t:
                stale = t.repo.of_other_models(model, max(_PER_RUN - t.repo.embedding_again(), 0))
            for document_id in stale:
                with self._tx.as_system() as t:  # one document a transaction: it can hold thousands of passages
                    found = t.repo.load(document_id)
                    if (
                        found is None
                        or found.owner_deleted
                        or found.document.status is not DocumentStatus.READY
                        or found.document.embedding_model == model
                    ):
                        continue
                    restarted = t.repo.restart_vectors(document_id, model)
                    t.record(PassagesStored(document_id=document_id, step=restarted, reindex=True))
                    counts["reindexed"] += 1
        counts["failed"] = self._give_up()
        return counts

    def _give_up(self) -> int:
        """Fail what has not moved for days, at most ``_PER_RUN`` a run. All of it is looked at, a page at a time: what
        is kept waiting stays as it is, and would else hide what stands behind it."""
        failed, last = 0, None
        vectors_made: bool | None = None  # asked once a run, and only when a document needs it
        while failed < _PER_RUN:
            with self._tx.as_system() as t:
                stalled = t.repo.unchanged_for(_GIVE_UP_AFTER_HOURS, _PER_RUN, last)
            if not stalled:
                break
            for document in stalled:
                last = document
                unreadable = (  # a file that is only unread, as while files are off, may still be read
                    document.status is DocumentStatus.WAITING
                    and document.file_id is not None
                    and self._files.will_never_be_read(document.file_id)  # outside our transaction
                )
                with self._tx.as_system() as t:
                    found = t.repo.load(document.id)  # locked
                    if found is None or found[0].updated_at != document.updated_at:
                        continue  # it moved, or went, while this looked
                    if self._only_waits_its_turn(found):
                        if vectors_made is None:
                            vectors_made = t.repo.embedded_within(_GIVE_UP_AFTER_HOURS)
                        if vectors_made:
                            # A new event: the old one, put off day after day, would in the end count as failed
                            # attempts. It moves no date, or keeping a document would pass for a vector made.
                            step = t.repo.renew(document.id)
                            t.record(PassagesStored(document_id=document.id, step=step, reindex=True))
                            continue
                    # The locked row's code: a note of a used-up budget moves no date, so the listing may not have it.
                    noted = found[0].code or DocumentCode.PROCESSING_FAILED
                    self._failed(t, found[0], DocumentCode.FILE_UNREADABLE if unreadable else noted)
                    failed += 1
                if failed == _PER_RUN:
                    break
        return failed

    def _only_waits_its_turn(self, found: Stored) -> bool:
        """Whether a document that has not moved for days is one that was searchable, is being embedded again, and has
        no reason to wait but a day's budget."""
        document = found.document
        return (
            document.status is DocumentStatus.PROCESSING
            and document.ready_at is not None
            and not found.owner_deleted
            and document.code in (None, DocumentCode.BUDGET_EXCEEDED)
        )

    # -- When a step does not succeed ----------------------------------------------------------------------------

    def _attempt(
        self,
        delivered: Delivered[DocumentAdded] | Delivered[PassagesStored],
        document_id: UUID,
        step: int,
        work: Callable[[], None],
        *,
        broken: DocumentCode,
    ) -> None:
        """Run one step of the chain. No place free among the calls of the models, or a budget used up, means that
        nothing was asked: the event is put off until the error says, for a place at least ``_PLACE_WAIT_SECONDS``, and
        costs no attempt. So does a provider that says it is busy (a ``429``), which did nothing: at least
        ``_BUSY_WAIT_SECONDS``, or as long as it asked. What another system did not do otherwise (the provider is down)
        is retried with the outbox's backoff and reported as a warning; a missing model or a refused key ends the chain
        at once, as does a text the model will not take, since it would be refused again; any other failure is an error
        that the outbox retries. The last attempt ends the chain, and the document says why and can be tried again.
        Until then it says whom it waits for, a budget or the provider."""
        last = delivered.attempts >= self._max_attempts
        try:
            work()
        except RateLimitedError as error:
            seconds = error.retry_after_seconds
            if isinstance(error, BudgetExceededError):  # a day's, or the provider's quota: the document says so
                self._note(document_id, step, DocumentCode.BUDGET_EXCEEDED)
            else:  # no place: a person is told a second, a step in the background waits longer
                seconds = max(seconds, _PLACE_WAIT_SECONDS)
            raise PutOffError("no place or budget", until=self._after(seconds)) from error
        except BusyError as error:
            self._note(document_id, step, DocumentCode.EMBEDDING_FAILED)
            asked = max(error.retry_after_seconds or 0.0, _BUSY_WAIT_SECONDS)
            seconds = math.ceil(min(asked, PUT_OFF_LONGEST.total_seconds()))  # a provider may name any number
            raise PutOffError("the embedding provider is busy", until=self._after(seconds)) from error
        except DependencyUnavailableError as error:
            if last:
                self._fail(document_id, step, DocumentCode.EMBEDDING_FAILED)
                return
            self._note(document_id, step, DocumentCode.EMBEDDING_FAILED)
            raise RetryLaterError("the embedding provider did not answer") from error
        except ContextTooLongError as error:  # over LLM_MAX_INPUT_CHARACTERS, or the provider's own limit
            logger.warning(
                "rag_text_refused", extra={"document_id": str(document_id), "error_type": type(error).__name__}
            )
            self._fail(document_id, step, broken)
        except NotConfiguredError as error:  # a refused key too (ProviderRejectedError)
            logger.error(
                "rag_ingestion_not_configured",
                extra={"document_id": str(document_id), "error_type": type(error).__name__},
            )
            self._fail(document_id, step, DocumentCode.NOT_CONFIGURED)
        except Exception as error:
            if not last:
                raise
            logger.error(
                "rag_ingestion_gave_up", extra={"document_id": str(document_id), "error_type": type(error).__name__}
            )
            self._fail(document_id, step, broken)

    def _after(self, seconds: int) -> datetime:
        return self._clock.now() + timedelta(seconds=seconds)

    def _current(
        self, t: Tx[KnowledgeRepository], document_id: UUID, step: int, statuses: frozenset[DocumentStatus]
    ) -> Document | None:
        """The document of ``_stored``, when there is one."""
        found = self._stored(t, document_id, step, statuses)
        return None if found is None else found.document

    def _stored(
        self, t: Tx[KnowledgeRepository], document_id: UUID, step: int, statuses: frozenset[DocumentStatus]
    ) -> Stored | None:
        """The document, locked, when the event that brought the handler here is still its current one and its owner
        is not marked deleted."""
        found = t.repo.load(document_id)
        if found is None or found.owner_deleted:
            return None
        if found.document.step != step or found.document.status not in statuses:
            return None
        return found

    def _fail(self, document_id: UUID, step: int, code: DocumentCode) -> None:
        with self._tx.as_system() as t:
            if (current := self._current(t, document_id, step, _CUTTABLE)) is not None:
                self._failed(t, current, code)

    # -- How a document ends -------------------------------------------------------------------------------------

    def _finished(self, t: Tx[KnowledgeRepository], document: Document, reindex: bool) -> None:
        t.repo.finish(document.id)
        if not reindex:  # nobody asked for the job's work, so its success is told to nobody
            t.record(DocumentReady(document_id=document.id, user_id=document.requested_by, org_id=document.org_id))

    def _failed(self, t: Tx[KnowledgeRepository], document: Document, code: DocumentCode) -> None:
        t.repo.fail(document.id, code)
        t.record(
            DocumentFailed(document_id=document.id, user_id=document.requested_by, org_id=document.org_id, code=code)
        )

    def _note(self, document_id: UUID, step: int, code: DocumentCode) -> None:
        with self._tx.as_system() as t:
            if self._current(t, document_id, step, _EMBEDDABLE) is not None:
                t.repo.note(document_id, code)

"""What a signed-in user does with a knowledge base (RAG-01, RAG-02, RAG-05, RAG-07, RAG-08), and what other modules
do through ``app.modules.rag.api``: add documents, find passages, and get answers that cite them.

Every read and write runs in the caller's tenant. The models are called outside any transaction, and a call is counted
against the caller (LLM-15): the query is embedded before the search's transaction begins, and the search's ends
before the language model is asked."""

from __future__ import annotations

import secrets
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.application.tenant_writes import require_member
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import (
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidRequestError,
    NotConfiguredError,
    NotFoundError,
)
from app.kernel.first_steps import FirstStep  # pack:first-steps
from app.kernel.pagination import PageCursor, bounded_limit
from app.kernel.ports import AuditEntry, Clock, Transactions, Tx
from app.kernel.search_sources import Found, SearchSource  # pack:app-search
from app.kernel.tenancy import ContextKind, TenantContext
from app.kernel.text import one_line, shows_something, visible
from app.modules.files.api import FileService, FileStatus
from app.modules.llm.api import (
    Caller,
    ChatRequest,
    ChatResult,
    ContextTooLongError,
    EmbeddingService,
    LanguageModelService,
    Message,
    StopReason,
)
from app.modules.rag.domain import (
    ANSWER_SECONDS,
    CANDIDATES,
    DECLINED,
    DEFAULT_PASSAGES,
    KNOWLEDGE_ADD,
    KNOWLEDGE_DELETE,
    KNOWLEDGE_READ,
    MAX_PASSAGE_CHARACTERS,
    MAX_PASSAGES,
    MAX_TEXT_CHARACTERS,
    MAX_TITLE_LENGTH,
    MAX_URL_LENGTH,  # pack:scrape
    NO_ROOM_ANSWER,
    NOTHING_FOUND,
    Answer,
    Capabilities,
    Citation,
    Document,
    DocumentAdded,
    DocumentCode,
    DocumentSource,
    DocumentStatus,
    Passage,
    SearchResults,
    answer_instructions,
    asked,
    clean_query,
    content_hash,
    embedded_text,  # pack:rerank
    fused,
    joined,  # pack:mcp
    keep_citations,
    may_delete,
    may_delete_any,
    passages_of,
    within,
)
from app.modules.rag.ports import KnowledgeRepository, NewDocument
from app.modules.rag.service.ingestion import FEATURE
from app.modules.rerank.api import RerankService  # pack:rerank
from app.modules.scrape.api import ScrapeService  # pack:scrape

_NO_EMBEDDINGS = (
    "The knowledge base has no embedding model, so it cannot add or search. Configure one: LLM_MODE=mock gives a "
    "local one, and .env.example names the settings of a real one."
)
_NO_MODEL = "No language model is configured, so no answer can be written. Search still works."
_UNREADABLE = "No text could be read from this file, so there is nothing to add."
_NOTHING_READ = (  # of a page that was cut before its text was reached: whether it has any is not known
    "None of this page's text could be read, so it cannot be added. It is too large, or reading it took too long."
)
_EMPTY_ANSWER = "The model gave no answer. Try again."
# pack:mcp:start
# The most passages of a document that its agent resource reads (AGT-09): more than a result holds.
_PASSAGES_READ = 100
# pack:mcp:end
_NO_TIME = "The search took so long that no time was left to write an answer. Try again."
_TOO_SLOW = "The answer took too long to write. A narrower question may fit."


@dataclass(frozen=True, slots=True)
class KnowledgeLimits:
    searches_per_user_per_minute: int
    max_documents_per_owner: int
    answer_min_similarity: float


class KnowledgeService:
    """Each call takes the caller's ``TenantContext``: it checks the permission and reads that tenant only."""

    def __init__(
        self,
        tx: Transactions[KnowledgeRepository],
        files: FileService,
        embeddings: EmbeddingService,
        model: LanguageModelService,
        rate_limiter: RateLimiter,
        limits: KnowledgeLimits,
        clock: Clock,
        scrape: ScrapeService | None = None,  # pack:scrape
        rerank: RerankService | None = None,  # pack:rerank
    ) -> None:
        self._tx = tx
        self._files = files
        self._embeddings = embeddings
        self._model = model
        self._rate_limiter = rate_limiter
        self._limits = limits
        self._clock = clock
        self._scrape = scrape  # pack:scrape
        self._rerank = rerank  # pack:rerank

    @property
    def available(self) -> bool:
        """Whether an embedding model is configured: without one nothing can be added or searched."""
        return self._embeddings.available

    @property
    def answers(self) -> bool:
        """Whether a chat model is configured: without one a search finds passages and no answer is written."""
        return self._model.available

    # -- Documents -----------------------------------------------------------------------------------------------

    def capabilities(self, ctx: TenantContext) -> Capabilities:
        """The UI shows actions from this and from each document's own flag, never from a role."""
        return Capabilities(add=is_allowed(ctx, KNOWLEDGE_ADD), delete=may_delete_any(ctx))

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[Document]:
        """The knowledge base's documents, newest first, one page at a time."""
        authorize(ctx, KNOWLEDGE_READ)
        with self._tx.as_tenant(ctx) as t:
            documents = t.repo.list(ctx, bounded_limit(limit), after)
        return [self._presented(ctx, document) for document in documents]

    # pack:app-search:start
    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        """The documents the list shows whose title holds every word of ``query``, the best first (FIND-02,
        FIND-04)."""
        authorize(ctx, KNOWLEDGE_READ)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.search_titles(ctx, query, bounded_limit(limit))

    def search_source(self) -> SearchSource:
        """How the search finds documents by their title (FIND-01). No page opens one document by its address: a
        hit opens the knowledge base, which lists them."""
        return SearchSource("documents", "Knowledge base", KNOWLEDGE_READ, self.search_titles, "/knowledge")

    # pack:app-search:end
    # pack:first-steps:start
    def first_step(self) -> FirstStep:
        """A first document (STEP-01): done while ``list`` reads one in the caller's context (STEP-02)."""
        return FirstStep(
            key="rag.add_document",
            title="Add to the knowledge base",
            description="Add a first document, so that it can be searched.",
            path="/knowledge",
            permission=KNOWLEDGE_ADD,
            done=lambda ctx: bool(self.list(ctx, 1, None)),
        )

    # pack:first-steps:end
    def get(self, ctx: TenantContext, document_id: UUID) -> Document:
        """``NotFoundError`` for a document of another user or organization."""
        authorize(ctx, KNOWLEDGE_READ)
        with self._tx.as_tenant(ctx) as t:
            document = self._found(t, ctx, document_id)
        return self._presented(ctx, document)

    # pack:mcp:start
    def text(self, ctx: TenantContext, document_id: UUID) -> tuple[Document, str, bool]:
        """A document as ``get`` returns it, the text of its first passages as it was cut, and whether more follow
        (AGT-09). Only a ready document has a text: the search reads no other."""
        document = self.get(ctx, document_id)
        if document.status is not DocumentStatus.READY:
            return document, "", False
        with self._tx.as_tenant(ctx) as t:
            passages = t.repo.first_passages(ctx, document_id, _PASSAGES_READ + 1)
        return document, joined(passages[:_PASSAGES_READ]), len(passages) > _PASSAGES_READ

    # pack:mcp:end
    def add_text(self, ctx: TenantContext, title: str, text: str) -> tuple[Document, bool]:
        """Add a typed text. Returns the document, and whether the knowledge base held it already (RAG-02)."""
        authorize(ctx, KNOWLEDGE_ADD)
        self._require_embeddings()
        title = one_line(title, MAX_TITLE_LENGTH)
        if not title:
            raise InvalidRequestError("A document needs a title.")
        kept = visible(text).strip()
        if not shows_something(kept):
            raise InvalidRequestError("There is no text to add.")
        if len(kept) > MAX_TEXT_CHARACTERS:
            raise InvalidRequestError(f"A text is at most {MAX_TEXT_CHARACTERS} characters.")
        new = NewDocument(
            DocumentSource.TEXT,
            title,
            DocumentStatus.PROCESSING,
            source_text=kept,
            content_hash=content_hash([("", kept)]),
        )
        return self._add(ctx, new)

    def add_file(self, ctx: TenantContext, file_id: UUID) -> tuple[Document, bool]:
        """Add one of the caller's tenant's files. One still being read makes the document wait for its text."""
        authorize(ctx, KNOWLEDGE_ADD)
        self._require_embeddings()
        file = self._files.get(ctx, file_id)  # NotFoundError for a file of another tenant
        if file.status is FileStatus.PENDING:
            raise ConflictError("This file's upload has not been completed.")
        if file.status in (FileStatus.UNSUPPORTED, FileStatus.FAILED):
            raise InvalidRequestError(_UNREADABLE)
        status = DocumentStatus.PROCESSING if file.status is FileStatus.READY else DocumentStatus.WAITING
        title = one_line(file.name, MAX_TITLE_LENGTH) or "File"
        return self._add(ctx, NewDocument(DocumentSource.FILE, title, status, file_id=file_id))

    # pack:scrape:start
    def add_page(self, ctx: TenantContext, url: str) -> tuple[Document, bool, bool]:
        """Add the page at ``url``, read now, under the limits of page reading (SCR-07). The last value says that the
        page is longer than is read at once, so that only its first part is added."""
        authorize(ctx, KNOWLEDGE_ADD)
        self._require_embeddings()
        if self._scrape is None:
            raise NotConfiguredError("Reading web pages is not available in this application.")
        with self._tx.as_tenant(ctx) as t:  # reading is paid for: a full knowledge base reads nothing
            self._require_room(t, ctx)
        page = self._scrape.read(ctx, url)  # no transaction of ours is open while it waits
        text = visible(page.markdown).strip()
        readable = shows_something(text)
        if page.truncated and not readable:
            raise InvalidRequestError(_NOTHING_READ)
        if page.needs_javascript:
            raise InvalidRequestError("This page shows almost nothing without running its scripts: it cannot be added.")
        if not readable:
            raise InvalidRequestError("This page holds no text.")
        title = one_line(page.title, MAX_TITLE_LENGTH) or one_line(page.final_url, MAX_TITLE_LENGTH)
        new = NewDocument(
            DocumentSource.URL,
            title,
            DocumentStatus.PROCESSING,
            # An address too long to keep would be another page's if it were cut: the one asked for is kept then.
            url=page.final_url if len(page.final_url) <= MAX_URL_LENGTH else url,
            source_text=text,
            content_hash=content_hash([("", text)]),
        )
        document, already_added = self._add(ctx, new)
        return document, already_added, page.truncated

    # pack:scrape:end

    def retry(self, ctx: TenantContext, document_id: UUID) -> Document:
        """Process a failed document again: it goes on from what was stored (RAG-03)."""
        authorize(ctx, KNOWLEDGE_ADD)
        self._require_embeddings()
        with self._tx.as_tenant(ctx) as t:
            document = self._found(t, ctx, document_id)
        status = DocumentStatus.PROCESSING
        if document.file_id is not None and document.chunk_count is None:
            file = self._files.get(ctx, document.file_id)
            if file.status in (FileStatus.UNSUPPORTED, FileStatus.FAILED):
                raise ConflictError("The file could not be read: delete this document.")
            if file.status is not FileStatus.READY:
                status = DocumentStatus.WAITING
        with self._tx.as_tenant(ctx) as t:
            require_member(t, ctx, KNOWLEDGE_ADD)
            retried = t.repo.retry(ctx, document_id, status)
            if retried is None:
                self._found(t, ctx, document_id)  # 404 when it was deleted meanwhile
                raise ConflictError("Only a document that failed can be tried again.")
            t.record(DocumentAdded(document_id=retried.id, step=retried.step))
        return retried

    def delete(self, ctx: TenantContext, document_id: UUID, request_id: str | None) -> None:
        """An admin, or the member who added the document. Its passages go with it, and so does the work on it."""
        authorize(ctx, KNOWLEDGE_DELETE)
        with self._tx.as_tenant(ctx) as t:
            current = ctx
            if ctx.kind is ContextKind.ORGANIZATION and ctx.org_id is not None:
                # Under a lock, so that a removal or a downgrade cannot commit between this and the delete (TEN-07).
                role = t.lock_my_role(ctx.org_id)
                if role is None:
                    raise NotFoundError()
                current = replace(ctx, role=role)
            document = self._found(t, ctx, document_id)
            allowed = may_delete(current, created_by=document.created_by)
            if allowed and not t.repo.delete(ctx, document_id):
                raise NotFoundError()  # another delete came first
            if ctx.kind is ContextKind.ORGANIZATION:
                outcome = "succeeded" if allowed else "denied"
                t.audit(
                    AuditEntry(
                        ctx.user_id,
                        ctx.org_id,
                        KNOWLEDGE_DELETE.name,
                        "document",
                        str(document_id),
                        outcome,
                        request_id,
                    )
                )
        if not allowed:  # after the block, so that the audit entry commits
            raise ForbiddenError("Only an administrator can delete a document that someone else added.")

    # -- Searching and answering ---------------------------------------------------------------------------------

    def search(self, ctx: TenantContext, query: str, limit: int = DEFAULT_PASSAGES) -> SearchResults:
        """The passages nearest ``query`` by meaning and by words, best first, from the tenant's ready documents of the
        model in use (RAG-05, RAG-06). It counts against the user's searches per minute."""
        started = self._clock.now()  # pack:rerank
        authorize(ctx, KNOWLEDGE_READ)
        query = clean_query(query)
        self._require_embeddings()
        self._rate_limiter.hit(f"rag:search:{ctx.user_id}", self._limits.searches_per_user_per_minute, 60)
        model = self._embeddings.model or ""
        vector = self._embeddings.embed_query(Caller.of(ctx, FEATURE), query)  # outside any transaction
        with self._tx.as_tenant(ctx) as t:
            by_meaning = t.repo.by_meaning(ctx, vector, model, CANDIDATES)
            by_words = t.repo.by_words(ctx, query, vector, model, CANDIDATES)
            waiting = t.repo.waiting_for_reindex(ctx, model)
        # pack:rerank:start
        # The first candidates in a reranker's order (RRK-05). It is asked here, once the read has ended, so its call
        # holds no connection; it gets each passage as the embedding model did, under its document's title; and it
        # never fails a search: when it gives no order, the fused one below stands and `reranked` stays False.
        if self._rerank is not None:
            candidates = fused(by_meaning, by_words)
            texts = [embedded_text(one.title, one.label, one.text) for one, _ in candidates]
            order = self._rerank.order_for_search(ctx, query, texts, self._seconds_left(started))
            if order is not None:
                reordered = passages_of([candidates[index] for index in order], max(1, min(limit, MAX_PASSAGES)))
                return SearchResults(tuple(reordered), waiting, reranked=True)
        # pack:rerank:end
        passages = passages_of(fused(by_meaning, by_words), max(1, min(limit, MAX_PASSAGES)))
        return SearchResults(tuple(passages), waiting)

    def answer(self, ctx: TenantContext, question: str) -> Answer:
        """An answer from the passages found, citing them (RAG-07). With none near enough, no model is asked."""
        started = self._clock.now()
        authorize(ctx, KNOWLEDGE_READ)
        question = clean_query(question)
        if not self._model.available:  # before the search spends anything
            raise NotConfiguredError(_NO_MODEL)
        found = self.search(ctx, question)
        near = [
            passage
            for passage in found.passages
            if passage.lexical or passage.similarity >= self._limits.answer_min_similarity
        ]
        if not near:
            return Answer(NOTHING_FOUND, (), cut=False, found=False, waiting_for_reindex=found.waiting_for_reindex)
        given = within(near)
        try:
            result = self._ask_model(ctx, question, given, started)
        except ContextTooLongError:
            # A model that reads less at once than the passages make (a small one, or a low LLM_MAX_INPUT_CHARACTERS):
            # the question is short, so there is nothing for its asker to shorten. Once more, where fewer can be sent.
            fewer = within(near, MAX_PASSAGE_CHARACTERS // 4)
            if len(fewer) == len(given):
                raise
            given = fewer
            result = self._ask_model(ctx, question, given, started)
        if result.stop_reason is StopReason.REFUSAL:
            return Answer(DECLINED, (), cut=False, found=True, waiting_for_reindex=found.waiting_for_reindex)
        text, cited = keep_citations(visible(result.text), len(given))
        cut = result.stop_reason is StopReason.MAX_TOKENS
        return Answer(
            text or (NO_ROOM_ANSWER if cut else _EMPTY_ANSWER),
            tuple(Citation(number, given[number - 1]) for number in cited),
            cut=cut,
            found=True,
            waiting_for_reindex=found.waiting_for_reindex,
        )

    def _ask_model(
        self, ctx: TenantContext, question: str, passages: Sequence[Passage], started: datetime
    ) -> ChatResult:
        """The model's answer from ``passages``, in the time left of the request that began at ``started``."""
        boundary = secrets.token_hex(8)  # the passages cannot know it, so they cannot close their marks
        left = self._seconds_left(started)
        if left <= 0:
            raise DependencyUnavailableError(_NO_TIME)
        # No limit of its own on the answer's tokens: a model that thinks counts its thinking against it, so the
        # configured one applies (LLM_MAX_OUTPUT_TOKENS), and the instructions ask for a brief answer.
        request = ChatRequest(
            system=answer_instructions(boundary),
            messages=(Message.user(asked(question, passages, boundary)),),
            timeout_seconds=left,
        )
        try:
            return self._model.generate(Caller.of(ctx, FEATURE), request)  # no transaction is open
        except DependencyUnavailableError as error:
            if self._seconds_left(started) >= 1:  # it failed with time to spare, so its own words are true
                raise
            raise DependencyUnavailableError(_TOO_SLOW) from error

    def _seconds_left(self, started: datetime) -> float:
        """Of the time one answer has, the search included."""
        return ANSWER_SECONDS - (self._clock.now() - started).total_seconds()

    # -- Shared --------------------------------------------------------------------------------------------------

    def _add(self, ctx: TenantContext, new: NewDocument) -> tuple[Document, bool]:
        with self._tx.as_tenant(ctx) as t:
            require_member(t, ctx, KNOWLEDGE_ADD)
            t.repo.lock_documents(ctx)  # requests to one knowledge base take turns, so the count holds
            if existing := self._held(t, ctx, new):
                return existing, True
            self._require_room(t, ctx)
            document = t.repo.insert(ctx, new)
            if document is None:  # ingestion gave its content to another document meanwhile
                if existing := self._held(t, ctx, new):
                    return existing, True
                if new.file_id is not None:
                    raise NotFoundError()  # the file was deleted while it was being added
                raise ConflictError("The document could not be added. Try again.")
            t.record(DocumentAdded(document_id=document.id, step=document.step))
        return document, False

    def _require_room(self, t: Tx[KnowledgeRepository], ctx: TenantContext) -> None:
        most = self._limits.max_documents_per_owner
        if t.repo.count(ctx) >= most:
            raise ConflictError(f"This knowledge base holds {most} documents, the most it may. Delete one first.")

    def _held(self, t: Tx[KnowledgeRepository], ctx: TenantContext, new: NewDocument) -> Document | None:
        if new.content_hash is not None:
            return t.repo.by_content(ctx, new.content_hash)
        if new.file_id is not None:
            return t.repo.by_file(ctx, new.file_id)
        return None

    def _found(self, t: Tx[KnowledgeRepository], ctx: TenantContext, document_id: UUID) -> Document:
        document = t.repo.get(ctx, document_id)
        if document is None:
            raise NotFoundError()
        return document

    def _presented(self, ctx: TenantContext, document: Document) -> Document:
        """A document waiting for a file that nothing can be read from says so, also before the file's event has ended
        it."""
        if document.status is not DocumentStatus.WAITING or document.file_id is None:
            return document
        try:
            file = self._files.get(ctx, document.file_id)
        except NotFoundError:
            return document  # just deleted, and the document with it
        if file.status in (FileStatus.UNSUPPORTED, FileStatus.FAILED):
            return replace(document, status=DocumentStatus.FAILED, code=DocumentCode.FILE_UNREADABLE)
        return document

    def _require_embeddings(self) -> None:
        if not self._embeddings.available:
            raise NotConfiguredError(_NO_EMBEDDINGS)

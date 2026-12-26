"""Knowledge base endpoints, in personal and organization contexts (RAG-01 to RAG-08).

Managing documents touches the database only, so each of those requests is one request-scoped transaction and their
ingestion runs afterwards, in the outbox. A search and an answer call a model, and adding a page reads it from someone
else's server: those run on threads of their own, without a request-scoped transaction (ARCH-14)."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field, model_validator

from app.kernel.http import agent_resources  # pack:mcp
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.idempotency import IdempotentCreate, IdempotentCreates, idempotency_responses
from app.kernel.http.own_threads import OwnThreads
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    PageCursor,  # pack:mcp
    decode_cursor,
    encode_cursor,
)
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import TenantContext
from app.modules.rag.domain import (
    DEFAULT_PASSAGES,
    KNOWLEDGE_ADD,
    KNOWLEDGE_DELETE,
    KNOWLEDGE_READ,
    MAX_PASSAGES,
    MAX_QUERY_CHARACTERS,
    MAX_TEXT_CHARACTERS,
    MAX_TITLE_LENGTH,
    MAX_URL_LENGTH,  # pack:scrape
    Answer,
    Document,
    DocumentCode,
    DocumentSource,
    DocumentStatus,
    Passage,
    SearchResults,
    may_delete,
)
from app.modules.rag.service import KnowledgeService

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=200)]
PAGE_ERRORS = errors(400, 401, 403, 503)
GET_ERRORS = errors(401, 403, 404, 503)
# A file of another tenant (404), one still uploading or a full knowledge base (409), one nothing can be read from or
# a text with nothing in it (400), no embedding model (503).
CREATE_ERRORS = errors(400, 401, 403, 404, 409, 429, 503)
RETRY_ERRORS = errors(401, 403, 404, 409, 429, 503)
DELETE_ERRORS = errors(401, 403, 404, 429, 503)
# The user's limit, a budget of the day or every place taken (429); no model, or a provider that cannot be reached
# (503). An organization route adds 404 (TEN-05).
SEARCH_ERRORS = errors(400, 401, 403, 429, 503)
NOT_A_MEMBER = errors(404)


class DocumentOut(BaseModel):
    id: UUID
    source: DocumentSource
    title: str
    status: DocumentStatus
    code: DocumentCode | None  # why it failed, or what it waits for
    url: str | None
    file_id: UUID | None
    passage_count: int | None  # None until it has been cut
    embedded_count: int  # how many of its passages are ready to be searched
    organization_scoped: bool
    created_at: datetime
    ready_at: datetime | None
    # Whether the caller may delete this document: an admin, or the member who added it.
    can_delete: bool

    @classmethod
    def from_record(cls, ctx: TenantContext, record: Document) -> Self:
        return cls(
            id=record.id,
            source=record.source,
            title=record.title,
            status=record.status,
            code=record.code,
            url=record.url,
            file_id=record.file_id,
            passage_count=record.chunk_count,
            embedded_count=record.embedded_count,
            organization_scoped=record.org_id is not None,
            created_at=record.created_at,
            ready_at=record.ready_at,
            can_delete=may_delete(ctx, created_by=record.created_by),
        )


class KnowledgeCapabilities(BaseModel):
    add: bool
    delete: bool  # every document; one's own says so itself (`can_delete`)


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    next_cursor: str | None
    can: KnowledgeCapabilities
    available: bool  # False while no embedding model is configured: nothing can be added or searched
    answers: bool  # False while no chat model is configured: a question is searched, not answered


class NewDocumentRequest(StrictInput):
    file_id: UUID | None = Field(default=None, description="One of your files, to add its text")
    title: str | None = Field(default=None, min_length=1, max_length=MAX_TITLE_LENGTH, description="With text")
    text: str | None = Field(default=None, min_length=1, max_length=MAX_TEXT_CHARACTERS)

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        typed = self.title is not None or self.text is not None
        if (self.file_id is not None) == typed or (typed and (self.title is None or self.text is None)):
            raise ValueError("Give either file_id, or title and text.")
        return self


class CreatedDocument(BaseModel):
    document: DocumentOut
    already_added: bool  # the knowledge base held this content already: nothing was added
    truncated: bool  # a web page too long to be read at once: only its first part is the document's


class SearchRequest(StrictInput):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARACTERS)
    limit: int = Field(default=DEFAULT_PASSAGES, ge=1, le=MAX_PASSAGES, description="The most passages to return")


class AnswerRequest(StrictInput):
    question: str = Field(min_length=1, max_length=MAX_QUERY_CHARACTERS)


class PassageOut(BaseModel):
    document_id: UUID
    title: str  # the document's
    label: str  # the place in it: a page, a sheet, a heading
    text: str
    score: float  # higher is nearer; comparable only within one answer

    @classmethod
    def from_passage(cls, passage: Passage) -> Self:
        return cls(
            document_id=passage.document_id,
            title=passage.title,
            label=passage.label,
            text=passage.text,
            score=passage.score,
        )


class SearchOut(BaseModel):
    passages: list[PassageOut]
    waiting_for_reindex: int  # documents another embedding model made, searched once reindexed
    # pack:rerank:start
    # True: the passages are in a reranker's order. Each score is still the fusion's, so they no longer fall. False
    # comes from a factory, so that the contract names no default: a generated client then does not ask for the
    # field of every answer it builds.
    reranked: bool = Field(default_factory=lambda: False)
    # pack:rerank:end

    @classmethod
    def from_results(cls, results: SearchResults) -> Self:
        return cls(
            passages=[PassageOut.from_passage(passage) for passage in results.passages],
            waiting_for_reindex=results.waiting_for_reindex,
            reranked=results.reranked,  # pack:rerank
        )


class CitationOut(BaseModel):
    number: int  # as the text writes it: [1]
    passage: PassageOut


class AnswerOut(BaseModel):
    text: str
    citations: list[CitationOut]
    cut: bool  # the model ran out of room
    found: bool  # False: nothing near enough was found, and no model was asked
    waiting_for_reindex: int

    @classmethod
    def from_answer(cls, answer: Answer) -> Self:
        return cls(
            text=answer.text,
            citations=[
                CitationOut(number=c.number, passage=PassageOut.from_passage(c.passage)) for c in answer.citations
            ],
            cut=answer.cut,
            found=answer.found,
            waiting_for_reindex=answer.waiting_for_reindex,
        )


# pack:mcp:start
def build_resources(knowledge: KnowledgeService) -> list[agent_resources.AgentResource]:
    """What an agent reads by its URI (AGT-09): the text of a knowledge base document, as the search reads it."""

    def entries(ctx: TenantContext, limit: int, after: PageCursor | None) -> list[agent_resources.ResourceEntry]:
        documents = knowledge.list(ctx, limit, after)
        return [agent_resources.ResourceEntry(d.id, d.title, d.created_at) for d in documents]

    def read(ctx: TenantContext, document_id: UUID) -> agent_resources.ResourceContent:
        document, text, truncated = knowledge.text(ctx, document_id)
        if document.status is not DocumentStatus.READY:
            note = f"[This document has no text to read: its status is {document.status.value}.]"
            return agent_resources.ResourceContent(note)
        return agent_resources.ResourceContent(text, truncated=truncated)

    return [
        agent_resources.AgentResource(
            kind="knowledge",
            name="knowledge_document",
            title="Knowledge base document",
            description="The text of a document of the knowledge base, from its start.",
            mime_type="text/plain",
            requirement=KNOWLEDGE_READ,
            entries=entries,
            read=read,
        )
    ]


# pack:mcp:end
def _created(ctx: TenantContext, added: tuple[Document, bool], *, truncated: bool = False) -> CreatedDocument:
    document, already_added = added
    out = DocumentOut.from_record(ctx, document)
    return CreatedDocument(document=out, already_added=already_added, truncated=truncated)


def build_router(
    knowledge: KnowledgeService,
    auth: AuthDeps,
    request_transaction: Any,
    write_limit: Any,
    idempotent_creates: IdempotentCreates,
) -> APIRouter:
    # Database-only: each request is one request-scoped transaction.
    router = APIRouter(
        tags=["knowledge"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]
    Idempotent = Annotated[IdempotentCreate, Depends(idempotent_creates.dependency)]

    def page(ctx: TenantContext, limit: int, cursor: str | None) -> DocumentPage:
        records = knowledge.list(ctx, limit, decode_cursor(cursor))
        last = records[-1] if len(records) == limit else None
        can = knowledge.capabilities(ctx)
        return DocumentPage(
            items=[DocumentOut.from_record(ctx, record) for record in records],
            next_cursor=encode_cursor(last.created_at, last.id) if last else None,
            can=KnowledgeCapabilities(add=can.add, delete=can.delete),
            available=knowledge.available,
            answers=knowledge.answers,
        )

    def create(ctx: TenantContext, body: NewDocumentRequest, idempotent: IdempotentCreate) -> Any:
        def add() -> CreatedDocument:
            if body.file_id is not None:
                return _created(ctx, knowledge.add_file(ctx, body.file_id))
            return _created(ctx, knowledge.add_text(ctx, body.title or "", body.text or ""))

        return idempotent.run(ctx, add)

    @router.get(
        "/rag/documents", response_model=DocumentPage, responses=PAGE_ERRORS, dependencies=[requires(KNOWLEDGE_READ)]
    )
    def list_documents(ctx: Personal, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None) -> DocumentPage:
        """List the documents of the caller's personal knowledge base, newest first, one page at a time."""
        return page(ctx, limit, cursor)

    @router.post(
        "/rag/documents",
        response_model=CreatedDocument,
        status_code=201,
        responses={**CREATE_ERRORS, **idempotency_responses()},
        dependencies=[requires(KNOWLEDGE_ADD)],
    )
    def create_document(body: NewDocumentRequest, ctx: Personal, idempotent: Idempotent) -> Any:
        """Add a file or a text to the personal knowledge base; it is searched once it has been processed."""
        return create(ctx, body, idempotent)

    @router.get(
        "/rag/documents/{document_id}",
        response_model=DocumentOut,
        responses=GET_ERRORS,
        dependencies=[requires(KNOWLEDGE_READ)],
    )
    def get_document(document_id: UUID, ctx: Personal) -> DocumentOut:
        """One document of the personal knowledge base: its status says whether it is searched."""
        return DocumentOut.from_record(ctx, knowledge.get(ctx, document_id))

    @router.delete(
        "/rag/documents/{document_id}",
        status_code=204,
        responses=DELETE_ERRORS,
        dependencies=[requires(KNOWLEDGE_DELETE)],
    )
    def delete_document(document_id: UUID, ctx: Personal) -> Response:
        """Delete a document of the personal knowledge base, with its passages."""
        knowledge.delete(ctx, document_id, request_id_var.get())
        return Response(status_code=204)

    @router.post(
        "/rag/documents/{document_id}/retry",
        response_model=DocumentOut,
        responses=RETRY_ERRORS,
        dependencies=[requires(KNOWLEDGE_ADD)],
    )
    def start_document_retry(document_id: UUID, ctx: Personal) -> DocumentOut:
        """Process a document that failed again; it goes on from what was done."""
        return DocumentOut.from_record(ctx, knowledge.retry(ctx, document_id))

    @router.get(
        "/orgs/{org_id}/rag/documents",
        response_model=DocumentPage,
        responses={**PAGE_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(KNOWLEDGE_READ)],
    )
    def list_org_documents(ctx: Organization, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None) -> DocumentPage:
        """List the documents of the organization's knowledge base, newest first, one page at a time."""
        return page(ctx, limit, cursor)

    @router.post(
        "/orgs/{org_id}/rag/documents",
        response_model=CreatedDocument,
        status_code=201,
        responses={**CREATE_ERRORS, **idempotency_responses()},
        dependencies=[requires(KNOWLEDGE_ADD)],
    )
    def create_org_document(body: NewDocumentRequest, ctx: Organization, idempotent: Idempotent) -> Any:
        """Add a file or a text to the organization's knowledge base; it is searched once it has been processed."""
        return create(ctx, body, idempotent)

    @router.get(
        "/orgs/{org_id}/rag/documents/{document_id}",
        response_model=DocumentOut,
        responses=GET_ERRORS,
        dependencies=[requires(KNOWLEDGE_READ)],
    )
    def get_org_document(document_id: UUID, ctx: Organization) -> DocumentOut:
        """One document of the organization's knowledge base: its status says whether it is searched."""
        return DocumentOut.from_record(ctx, knowledge.get(ctx, document_id))

    @router.delete(
        "/orgs/{org_id}/rag/documents/{document_id}",
        status_code=204,
        responses=DELETE_ERRORS,
        dependencies=[requires(KNOWLEDGE_DELETE)],
    )
    def delete_org_document(document_id: UUID, ctx: Organization) -> Response:
        """Delete a document of the organization (an admin, or the member who added it: see `can_delete`)."""
        knowledge.delete(ctx, document_id, request_id_var.get())
        return Response(status_code=204)

    @router.post(
        "/orgs/{org_id}/rag/documents/{document_id}/retry",
        response_model=DocumentOut,
        responses=RETRY_ERRORS,
        dependencies=[requires(KNOWLEDGE_ADD)],
    )
    def start_org_document_retry(document_id: UUID, ctx: Organization) -> DocumentOut:
        """Process an organization's document that failed again; it goes on from what was done."""
        return DocumentOut.from_record(ctx, knowledge.retry(ctx, document_id))

    return router


def build_model_router(
    knowledge: KnowledgeService, auth: AuthDeps, searches: OwnThreads, answers: OwnThreads
) -> APIRouter:
    # These wait for a model, so each runs on a thread of its own and holds no request-scoped transaction. The service
    # counts the user's searches per minute and the model's budgets, so the routes are not counted as writes (SEC-09).
    router = APIRouter(tags=["knowledge"], dependencies=[Depends(auth.authenticate)])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    async def search(ctx: TenantContext, body: SearchRequest) -> SearchOut:
        return SearchOut.from_results(await searches.run(lambda: knowledge.search(ctx, body.query, body.limit)))

    async def answer(ctx: TenantContext, body: AnswerRequest) -> AnswerOut:
        return AnswerOut.from_answer(await answers.run(lambda: knowledge.answer(ctx, body.question)))

    @router.post(
        "/rag/search", response_model=SearchOut, responses=SEARCH_ERRORS, dependencies=[requires(KNOWLEDGE_READ)]
    )
    async def run_search(body: SearchRequest, ctx: Personal) -> SearchOut:
        """The passages of the personal knowledge base nearest the query, by meaning and by words."""
        return await search(ctx, body)

    @router.post(
        "/rag/answer", response_model=AnswerOut, responses=SEARCH_ERRORS, dependencies=[requires(KNOWLEDGE_READ)]
    )
    async def run_answer(body: AnswerRequest, ctx: Personal) -> AnswerOut:
        """An answer from the personal knowledge base, citing the passages it rests on."""
        return await answer(ctx, body)

    @router.post(
        "/orgs/{org_id}/rag/search",
        response_model=SearchOut,
        responses={**SEARCH_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(KNOWLEDGE_READ)],
    )
    async def run_org_search(body: SearchRequest, ctx: Organization) -> SearchOut:
        """The passages of the organization's knowledge base nearest the query, by meaning and by words."""
        return await search(ctx, body)

    @router.post(
        "/orgs/{org_id}/rag/answer",
        response_model=AnswerOut,
        responses={**SEARCH_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(KNOWLEDGE_READ)],
    )
    async def run_org_answer(body: AnswerRequest, ctx: Organization) -> AnswerOut:
        """An answer from the organization's knowledge base, citing the passages it rests on."""
        return await answer(ctx, body)

    return router


# pack:scrape:start
CREATE_PAGE_ERRORS = errors(400, 401, 403, 409, 429, 503)


class NewPageRequest(StrictInput):
    url: str = Field(min_length=1, max_length=MAX_URL_LENGTH)


def build_page_router(knowledge: KnowledgeService, auth: AuthDeps, pages: OwnThreads) -> APIRouter:
    # Reading a page waits for someone else's server: a thread of its own and no request-scoped transaction. So there
    # is no Idempotency-Key here (a repeated request reads the page again and finds the document its content is in),
    # and no write limit, which is counted in the request's transaction: the limits of page reading (a user's per
    # minute and per day, everyone's per day) bound it.
    router = APIRouter(tags=["knowledge"], dependencies=[Depends(auth.authenticate)])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    async def add(ctx: TenantContext, url: str) -> CreatedDocument:
        document, already_added, truncated = await pages.run(lambda: knowledge.add_page(ctx, url))
        return _created(ctx, (document, already_added), truncated=truncated)

    @router.post(
        "/rag/pages",
        response_model=CreatedDocument,
        status_code=201,
        responses=CREATE_PAGE_ERRORS,
        dependencies=[requires(KNOWLEDGE_ADD)],
    )
    async def create_page_document(body: NewPageRequest, ctx: Personal) -> CreatedDocument:
        """Read a web page and add its text to the personal knowledge base."""
        return await add(ctx, body.url)

    @router.post(
        "/orgs/{org_id}/rag/pages",
        response_model=CreatedDocument,
        status_code=201,
        responses={**CREATE_PAGE_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(KNOWLEDGE_ADD)],
    )
    async def create_org_page_document(body: NewPageRequest, ctx: Organization) -> CreatedDocument:
        """Read a web page and add its text to the organization's knowledge base."""
        return await add(ctx, body.url)

    return router


# pack:scrape:end

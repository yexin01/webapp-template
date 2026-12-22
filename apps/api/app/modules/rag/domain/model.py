"""What a knowledge base is made of (RAG-01 to RAG-08): who may do what with it, what a document is, what a search and
an answer return, and the events ingestion is made of. No frameworks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import ClassVar
from uuid import UUID

from app.kernel.authorization import ALL_ROLES, Permission, is_allowed
from app.kernel.errors import InvalidRequestError
from app.kernel.events import DomainEvent
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.kernel.text import visible
from app.modules.rag.domain.ranking import Passage

KNOWLEDGE_READ = Permission("knowledge:read", personal=True, org_roles=ALL_ROLES)
KNOWLEDGE_ADD = Permission("knowledge:add", personal=True, org_roles=ALL_ROLES)
# Every member holds it, and may use it on what they added: an admin on every document (``may_delete``).
KNOWLEDGE_DELETE = Permission("knowledge:delete", personal=True, org_roles=ALL_ROLES)

MAX_TITLE_LENGTH = 200
# A text typed or pasted in: the request body is bounded too (MAX_REQUEST_BODY_BYTES).
MAX_TEXT_CHARACTERS = 200_000
MAX_URL_LENGTH = 2_000  # of a page added by its address
MAX_QUERY_CHARACTERS = 1_000
DEFAULT_PASSAGES = 8
MAX_PASSAGES = 20


class DocumentSource(StrEnum):
    FILE = "file"
    TEXT = "text"
    URL = "url"


class DocumentStatus(StrEnum):
    WAITING = "waiting"  # for its file's text to be read
    PROCESSING = "processing"  # being cut and embedded
    READY = "ready"  # searched
    FAILED = "failed"  # says why in its code, and can be tried again


class DocumentCode(StrEnum):
    """Why a document failed."""

    NO_TEXT = "no_text"
    TOO_LARGE = "too_large"  # more passages than a document may have
    DUPLICATE = "duplicate"  # another document holds the same content
    BUDGET_EXCEEDED = "budget_exceeded"  # the user's or everyone's tokens of the day are used up
    NOT_CONFIGURED = "not_configured"  # no embedding model, or the provider refuses its configuration
    EMBEDDING_FAILED = "embedding_failed"  # the provider kept failing
    FILE_UNREADABLE = "file_unreadable"  # no text could be read from its file
    PROCESSING_FAILED = "processing_failed"


@dataclass(frozen=True, slots=True)
class Document:
    id: UUID
    org_id: UUID | None
    owner_user_id: UUID | None
    created_by: UUID | None  # None once the account is deleted
    requested_by: UUID | None  # who last asked for it to be processed: what that costs is counted to them
    source: DocumentSource
    file_id: UUID | None
    url: str | None
    title: str
    status: DocumentStatus
    code: DocumentCode | None
    embedding_model: str | None
    chunk_count: int | None  # None until the passages are stored
    embedded_count: int
    step: int  # which event of its ingestion is current: an older one is left alone
    ready_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What the caller may do in one context: ``delete`` says every document there may be deleted; a member may still
    delete what they added (each document says so)."""

    add: bool
    delete: bool


@dataclass(frozen=True, slots=True)
class SearchResults:
    passages: tuple[Passage, ...]
    waiting_for_reindex: int  # documents whose vectors another embedding model made: not searched until reindexed


@dataclass(frozen=True, slots=True)
class Citation:
    number: int  # as the answer's text writes it: [1]
    passage: Passage


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    citations: tuple[Citation, ...]
    cut: bool  # the model ran out of room
    found: bool  # False when nothing near enough was found, and no model was asked
    waiting_for_reindex: int


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentAdded(DomainEvent):
    """A document to cut into passages: added, tried again, or its file has been read."""

    event_type: ClassVar[str] = "rag.document_added"
    document_id: UUID
    step: int


@dataclass(frozen=True, slots=True, kw_only=True)
class PassagesStored(DomainEvent):
    """Passages of a document are waiting for their vectors."""

    event_type: ClassVar[str] = "rag.passages_stored"
    document_id: UUID
    step: int


def may_delete(ctx: TenantContext, *, created_by: UUID | None) -> bool:
    """The KNOWLEDGE_DELETE rule about one document: anything in one's personal knowledge base; in an organization an
    admin anything, a member what they added."""
    if not is_allowed(ctx, KNOWLEDGE_DELETE):
        return False
    return may_delete_any(ctx) or (created_by is not None and created_by == ctx.user_id)


def may_delete_any(ctx: TenantContext) -> bool:
    return ctx.kind is ContextKind.PERSONAL or ctx.role is Role.ADMIN


def clean_query(text: str) -> str:
    """A question or search words on one line, without hidden characters; ``InvalidRequestError`` when nothing is
    left or there is too much."""
    query = " ".join(visible(text).split())
    if not query:
        raise InvalidRequestError("Type a question or words to search for.")
    if len(query) > MAX_QUERY_CHARACTERS:
        raise InvalidRequestError(f"A question is at most {MAX_QUERY_CHARACTERS} characters.")
    return query

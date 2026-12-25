"""What a knowledge base is made of (RAG-01 to RAG-08): who may do what with it, what a document is, what a search and
an answer return, and the events ingestion is made of. No frameworks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import ClassVar
from uuid import UUID

from app.kernel.authorization import ALL_ROLES, Permission, is_allowed
from app.kernel.errors import InvalidRequestError
from app.kernel.events import DomainEvent
from app.kernel.notices import NoticeKind
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.kernel.text import one_line, shows_something, visible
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

# What the person who asked for a document is told (NTF-02): embedding takes a while, and the page need not be open.
DOCUMENT_READY_NOTICE = NoticeKind("rag.document_ready", "A document can be searched")
DOCUMENT_FAILED_NOTICE = NoticeKind("rag.document_failed", "A document could not be added")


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
    """Why a document failed, or what one still being processed waits for."""

    NO_TEXT = "no_text"
    TOO_LARGE = "too_large"  # more passages than a document may have
    DUPLICATE = "duplicate"  # another document holds the same content
    BUDGET_EXCEEDED = "budget_exceeded"  # the user's or everyone's tokens of the day are used up
    NOT_CONFIGURED = "not_configured"  # no embedding model, or the provider refuses its configuration
    EMBEDDING_FAILED = "embedding_failed"  # the provider kept failing, or has not answered yet
    FILE_UNREADABLE = "file_unreadable"  # no text could be read from its file
    PROCESSING_FAILED = "processing_failed"


# Why a document failed, in the words of the knowledge base's page (apps/web/src/features/knowledge/describe.ts holds
# them), so that a notice and the page it links to say the same.
REASONS: Mapping[DocumentCode, str] = MappingProxyType(
    {
        DocumentCode.NO_TEXT: "No text was found in it. A scanned page holds only a picture: add its text instead.",
        DocumentCode.TOO_LARGE: ("It is too long: it would make more than 2,000 passages. Split it and add the parts."),
        DocumentCode.DUPLICATE: "Another document already holds the same content. Delete this one.",
        # Failed only once it got nowhere for three days: until then it waits and goes on by itself.
        DocumentCode.BUDGET_EXCEEDED: (
            "The allowance of model tokens stayed used up for three days. Try again when there is room."
        ),
        DocumentCode.NOT_CONFIGURED: (
            "No embedding model is set up, or its provider refused the server's key. Ask whoever runs this app, then "
            "try again."
        ),
        DocumentCode.EMBEDDING_FAILED: "The embedding provider kept failing. Try again later.",
        DocumentCode.FILE_UNREADABLE: (
            "No text could be read from its file. Delete it, and add a file that holds text."
        ),
        DocumentCode.PROCESSING_FAILED: "Something went wrong while processing it. Try again.",
    }
)
_UNKNOWN_REASON = "It could not be processed."  # the page's words for a code it does not know


def why_failed(title: str, code: DocumentCode | None) -> str:
    """The body of the notice of a document that failed: its title, on one line, and the reason."""
    reason = REASONS.get(code, _UNKNOWN_REASON) if code is not None else _UNKNOWN_REASON
    return f"{one_line(title, MAX_TITLE_LENGTH)}: {reason}"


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
    reranked: bool = False  # pack:rerank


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
    """Passages of a document are waiting for their vectors. ``reindex``: the job is embedding a ready document anew;
    nobody asked for it, so its success is told to nobody."""

    event_type: ClassVar[str] = "rag.passages_stored"
    document_id: UUID
    step: int
    reindex: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentReady(DomainEvent):
    """Every passage of a document has its vector: it is searched from now on. ``user_id`` is who asked for the work
    (None once that account is deleted)."""

    event_type: ClassVar[str] = "rag.document_ready"
    document_id: UUID
    user_id: UUID | None
    org_id: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentFailed(DomainEvent):
    """A document ends as failed: ``code`` says why. ``user_id`` is as in ``DocumentReady``."""

    event_type: ClassVar[str] = "rag.document_failed"
    document_id: UUID
    user_id: UUID | None
    org_id: UUID | None
    code: DocumentCode


def may_delete(ctx: TenantContext, *, created_by: UUID | None) -> bool:
    """The KNOWLEDGE_DELETE rule about one document: anything in one's personal knowledge base; in an organization an
    admin anything, a member what they added."""
    if not is_allowed(ctx, KNOWLEDGE_DELETE):
        return False
    return may_delete_any(ctx) or (created_by is not None and created_by == ctx.user_id)


def may_delete_any(ctx: TenantContext) -> bool:
    return ctx.kind is ContextKind.PERSONAL or ctx.role is Role.ADMIN


def clean_query(text: str) -> str:
    """A question or search words on one line, without hidden characters; ``InvalidRequestError`` when nothing of
    it can be seen (an embedding and an answer would be paid for no question) or there is too much."""
    query = " ".join(visible(text).split())
    if not shows_something(query):
        raise InvalidRequestError("Type a question or words to search for.")
    if len(query) > MAX_QUERY_CHARACTERS:
        raise InvalidRequestError(f"A question is at most {MAX_QUERY_CHARACTERS} characters.")
    return query

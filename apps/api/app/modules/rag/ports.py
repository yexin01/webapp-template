"""What the knowledge base needs from its database. Its models and its files it reaches through the services of the
llm and files modules."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple, Protocol
from uuid import UUID

from app.kernel.pagination import PageCursor
from app.kernel.search_sources import Found  # pack:app-search
from app.kernel.tenancy import TenantContext
from app.modules.rag.domain import Candidate, Chunk, Document, DocumentCode, DocumentSource, DocumentStatus


@dataclass(frozen=True, slots=True)
class NewDocument:
    source: DocumentSource
    title: str
    status: DocumentStatus
    file_id: UUID | None = None
    url: str | None = None
    source_text: str | None = None
    content_hash: bytes | None = None


class Stored(NamedTuple):
    """A document as system work reads it."""

    document: Document
    source_text: str | None  # until it is cut into passages
    owner_deleted: bool  # the person, or the organization, that it belongs to is marked deleted


class KnowledgeRepository(Protocol):
    # -- A request, in the caller's tenant (app_api) ---------------------------------------------------------------

    def lock_documents(self, ctx: TenantContext) -> None:
        """Take turns with the other requests that add to this knowledge base, until the transaction ends."""
        ...

    def count(self, ctx: TenantContext) -> int: ...

    def insert(self, ctx: TenantContext, document: NewDocument) -> Document | None:
        """The new document, or None when its content or its file is one the knowledge base already holds, or its file
        has been deleted meanwhile."""
        ...

    def by_content(self, ctx: TenantContext, content_hash: bytes) -> Document | None: ...

    def by_file(self, ctx: TenantContext, file_id: UUID) -> Document | None: ...

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[Document]: ...

    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]: ...  # pack:app-search

    def get(self, ctx: TenantContext, document_id: UUID) -> Document | None: ...

    # pack:mcp:start
    def first_passages(self, ctx: TenantContext, document_id: UUID, limit: int) -> builtins.list[Chunk]:
        """The document's first ``limit`` passages, in order."""
        ...

    # pack:mcp:end
    def delete(self, ctx: TenantContext, document_id: UUID) -> bool: ...

    def retry(self, ctx: TenantContext, document_id: UUID, status: DocumentStatus) -> Document | None:
        """A failed document back to ``status``, its step raised; None when it is not one."""
        ...

    def by_meaning(
        self, ctx: TenantContext, vector: Sequence[float], model: str, limit: int
    ) -> builtins.list[Candidate]:
        """The passages of ready documents of ``model`` whose vectors are nearest, nearest first. At least ``limit``
        of them when the knowledge base holds as many: a filter does not empty the result (RAG-05)."""
        ...

    def by_words(
        self, ctx: TenantContext, words: str, vector: Sequence[float], model: str, limit: int
    ) -> builtins.list[Candidate]:
        """The passages of ready documents of ``model`` that hold the words of ``words`` (quotes for a phrase, ``or``,
        ``-`` to leave a word out), best first; none when the words leave nothing to look for."""
        ...

    def waiting_for_reindex(self, ctx: TenantContext, model: str) -> int:
        """Documents that were ready and are not searched: another model made their vectors, or new ones are being
        made."""
        ...

    # -- Ingestion and the job (app_worker) ------------------------------------------------------------------------

    def load(self, document_id: UUID) -> Stored | None:
        """The document, locked until the transaction ends, the text it still holds, and whether its owner is gone."""
        ...

    def waiting_for_file(self, file_id: UUID) -> builtins.list[Document]:
        """The documents that wait for this file, locked: what another transaction is ending is not among them."""
        ...

    def store_passages(self, document_id: UUID, chunks: Sequence[Chunk], *, content_hash: bytes, model: str) -> bool:
        """Store the passages, without vectors, and the text they came from no longer; False, changing nothing, when
        another document of the owner holds the same content."""
        ...

    def pending(self, document_id: UUID, limit: int) -> builtins.list[tuple[int, str, str]]:
        """The first passages without a vector: (position, label, text)."""
        ...

    def write_vectors(self, document_id: UUID, vectors: Sequence[tuple[int, Sequence[float]]]) -> None:
        """Vectors for passages that have none; the document has made progress."""
        ...

    def note(self, document_id: UUID, code: DocumentCode) -> None:
        """What a document that is still being processed waits for. It is no progress: when the document last changed
        stays as it was."""
        ...

    def advance(self, document_id: UUID) -> int:
        """Record how far the vectors are, raise the step and return it."""
        ...

    def renew(self, document_id: UUID) -> int:
        """Raise the step, for a new event, and return it. The document has not moved: when it last did, and what it
        waits for, stay."""
        ...

    def finish(self, document_id: UUID) -> None:
        """Ready: searched from now on."""
        ...

    def fail(self, document_id: UUID, code: DocumentCode) -> None:
        """Failed, saying why; its step is raised, so that events still on their way are left alone."""
        ...

    def restart_vectors(self, document_id: UUID, model: str) -> int:
        """Drop the vectors, for ``model`` to make new ones; processing from now on. Returns the raised step."""
        ...

    def of_other_models(self, model: str, limit: int) -> builtins.list[UUID]:
        """Ready documents whose vectors another model made, of owners that are not marked deleted, the longest waiting
        first."""
        ...

    def embedding_again(self) -> int:
        """How many documents that were ready are being embedded again, of owners that are not marked deleted."""
        ...

    def embedded_within(self, hours: int) -> bool:
        """Whether any document was completed, or given a vector, in the last ``hours``, by the database's clock."""
        ...

    def unchanged_for(self, hours: int, limit: int, after: Document | None = None) -> builtins.list[Document]:
        """Documents that have waited or been processed for ``hours`` without a change, by the database's clock, the
        longest so first; ``after`` the last one of the page before."""
        ...

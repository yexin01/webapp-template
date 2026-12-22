"""Telling the person who asked for a document how its processing ended (NTF-02). Each ending records an event of its
own, in the transaction that ends the document; these handlers send the notice, keyed by the event, so that one
delivered twice tells once."""

from __future__ import annotations

from uuid import UUID

from app.kernel.events import Delivered
from app.kernel.notices import Notice, NoticeKind, Notifier
from app.kernel.ports import Transactions
from app.kernel.text import one_line
from app.modules.rag.domain import (
    DOCUMENT_FAILED_NOTICE,
    DOCUMENT_READY_NOTICE,
    MAX_TITLE_LENGTH,
    Document,
    DocumentFailed,
    DocumentReady,
    DocumentStatus,
    why_failed,
)
from app.modules.rag.ports import KnowledgeRepository

_PAGE = "/knowledge"


class DocumentNotices:
    def __init__(self, tx: Transactions[KnowledgeRepository], notifier: Notifier) -> None:
        self._tx = tx
        self._notifier = notifier

    def tell_ready(self, delivered: Delivered[DocumentReady]) -> None:
        """Outbox handler. Nobody is told of a document that is gone, or that has failed since."""
        document = self._load(delivered.event.document_id)
        if document is None or document.status is DocumentStatus.FAILED:
            return
        body = one_line(document.title, MAX_TITLE_LENGTH)
        self._tell(document, DOCUMENT_READY_NOTICE, body, delivered.id)

    def tell_failed(self, delivered: Delivered[DocumentFailed]) -> None:
        """Outbox handler. Nobody is told of a document that is gone, or that someone is having processed again."""
        document = self._load(delivered.event.document_id)
        if document is None or document.status is not DocumentStatus.FAILED:
            return
        body = why_failed(document.title, delivered.event.code)
        self._tell(document, DOCUMENT_FAILED_NOTICE, body, delivered.id)

    def _load(self, document_id: UUID) -> Document | None:
        with self._tx.as_system() as t:
            found = t.repo.load(document_id)
        return None if found is None else found[0]

    def _tell(self, document: Document, kind: NoticeKind, body: str, event_id: UUID) -> None:
        if (user_id := document.requested_by) is None:
            return  # that account is deleted
        self._notifier.notify(
            Notice(
                user_id=user_id,
                org_id=document.org_id,
                kind=kind.name,
                title=kind.label,
                body=body,
                link=_PAGE,
                key=f"{kind.name}:{event_id}",
            )
        )

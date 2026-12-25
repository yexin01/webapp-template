"""Where conversations are kept."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.pagination import PageCursor
from app.kernel.search_sources import Found  # pack:app-search
from app.kernel.tenancy import TenantContext
from app.modules.assistant.domain import Conversation, MessageRole, MessageStatus, Part, StoredMessage, TokenUsage


class ConversationRepository(Protocol):
    """The caller's own conversations and their messages. Every method takes the tenant context, and row-level
    security enforces it again in the database (TEN-03, TEN-04)."""

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[Conversation]: ...
    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]: ...  # pack:app-search
    def get(self, ctx: TenantContext, conversation_id: UUID) -> Conversation | None: ...

    def lock(self, ctx: TenantContext, conversation_id: UUID) -> Conversation | None:
        """The conversation, locked until the transaction ends: one send at a time looks at its messages."""
        ...

    def create(self, ctx: TenantContext, now: datetime) -> Conversation: ...
    def delete(self, ctx: TenantContext, conversation_id: UUID) -> bool: ...

    def touch(self, ctx: TenantContext, conversation_id: UUID, now: datetime, title: str = "") -> None:
        """Set the time of the last change, and the title of a conversation that has none."""
        ...

    def messages(
        self, ctx: TenantContext, conversation_id: UUID, limit: int, before: UUID | None = None
    ) -> Sequence[StoredMessage]:
        """The newest ``limit`` messages, newest first; with ``before``, those older than that message."""
        ...

    def has_message(self, ctx: TenantContext, conversation_id: UUID, message_id: UUID) -> bool: ...
    def running(self, ctx: TenantContext, conversation_id: UUID) -> StoredMessage | None: ...
    def own_account_deleted(self, ctx: TenantContext) -> bool:
        """Whether the caller's own account is marked deleted."""
        ...

    def add_message(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        *,
        message_id: UUID,
        role: MessageRole,
        parts: Sequence[Part],
        status: MessageStatus,
        now: datetime,
    ) -> StoredMessage: ...

    def remove_message(self, ctx: TenantContext, conversation_id: UUID, message_id: UUID) -> None: ...

    def untitle_if_empty(self, ctx: TenantContext, conversation_id: UUID) -> None:
        """Take the title back from a conversation whose only messages were removed."""
        ...

    def finish(
        self,
        ctx: TenantContext,
        conversation_id: UUID,
        message_id: UUID,
        *,
        parts: Sequence[Part],
        status: MessageStatus,
        error_code: str | None,
        usage: TokenUsage,
        now: datetime,
    ) -> StoredMessage | None:
        """Write how a running message ended; None when it is not running any more, or is gone."""
        ...

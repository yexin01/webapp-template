"""A user's conversations and their messages (AST-01)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from app.kernel.application.tenant_writes import require_member
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import NotFoundError
from app.kernel.pagination import PageCursor, bounded_limit
from app.kernel.ports import Clock, Transactions
from app.kernel.tenancy import TenantContext
from app.modules.assistant.domain import ASSISTANT_USE, Capabilities, Conversation, StoredMessage, as_shown
from app.modules.assistant.ports import ConversationRepository


@dataclass(frozen=True)
class ConversationService:
    tx: Transactions[ConversationRepository]
    clock: Clock
    run_seconds: int

    def capabilities(self, ctx: TenantContext) -> Capabilities:
        """What the UI shows, never from a role: one flag per action a route enforces."""
        allowed = is_allowed(ctx, ASSISTANT_USE)
        return Capabilities(create=allowed, delete=allowed, send=allowed)

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[Conversation]:
        authorize(ctx, ASSISTANT_USE)
        with self.tx.as_tenant(ctx) as t:
            return t.repo.list(ctx, bounded_limit(limit), after)

    def create(self, ctx: TenantContext) -> Conversation:
        authorize(ctx, ASSISTANT_USE)
        with self.tx.as_tenant(ctx) as t:
            require_member(t, ctx, ASSISTANT_USE)  # since the context was resolved (TEN-05, TEN-07)
            return t.repo.create(ctx, self.clock.now())

    def get(self, ctx: TenantContext, conversation_id: UUID) -> Conversation:
        authorize(ctx, ASSISTANT_USE)
        with self.tx.as_tenant(ctx) as t:
            conversation = t.repo.get(ctx, conversation_id)
        if conversation is None:
            raise NotFoundError()
        return conversation

    def delete(self, ctx: TenantContext, conversation_id: UUID) -> None:
        """Its messages go with it, a run that is writing one included: what it writes later finds no row."""
        authorize(ctx, ASSISTANT_USE)
        with self.tx.as_tenant(ctx) as t:
            require_member(t, ctx, ASSISTANT_USE)
            if not t.repo.delete(ctx, conversation_id):
                raise NotFoundError()

    def messages(
        self, ctx: TenantContext, conversation_id: UUID, limit: int, before: UUID | None
    ) -> Sequence[StoredMessage]:
        authorize(ctx, ASSISTANT_USE)
        with self.tx.as_tenant(ctx) as t:
            if t.repo.get(ctx, conversation_id) is None:
                raise NotFoundError()
            found = t.repo.messages(ctx, conversation_id, bounded_limit(limit), before)
        now = self.clock.now()
        return [as_shown(message, now, self.run_seconds) for message in found]

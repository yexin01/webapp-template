"""What the service needs from the database."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.pagination import PageCursor
from app.kernel.tenancy import TenantContext
from app.modules.api_keys.domain import ApiKey, FoundKey, NewKey


class ApiKeyRepository(Protocol):
    # In the caller's tenant transaction. ``only_user`` None means every member's keys of the organization.
    def page(
        self, ctx: TenantContext, only_user: UUID | None, limit: int, after: PageCursor | None
    ) -> list[ApiKey]: ...

    def find(self, ctx: TenantContext, key_id: UUID) -> ApiKey | None:
        """The caller's own key of the context."""
        ...

    def count_for_new_key(self, ctx: TenantContext) -> int:
        """The caller's keys in the context, under a lock that holds until the transaction ends."""
        ...

    def add(self, ctx: TenantContext, key: NewKey) -> ApiKey: ...

    def delete(self, ctx: TenantContext, key_id: UUID, only_user: UUID | None) -> bool: ...

    # As system work, before any context.
    def lookup(self, digest: bytes) -> FoundKey | None:
        """The key of that digest: none for a deleted user or organization."""
        ...

    def note_use(self, key_id: UUID, now: datetime, unless_after: datetime) -> None: ...

    def forget_user(self, user_id: UUID) -> int:
        """Delete every key of the user, whatever its context; how many there were."""
        ...

    def prune(self, expired_before: datetime, limit: int) -> int: ...

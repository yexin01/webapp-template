"""What the api-keys service needs from the database."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.tenancy import TenantContext
from app.modules.api_keys.domain import ApiKey, SignInKey


class ApiKeyRepository(Protocol):
    """Methods that take a context run as the caller, under row-level security; the others run as the system, to sign a
    request in (there is no context yet) and to delete a deleted user's keys."""

    def lock_owner(self, ctx: TenantContext) -> None:
        """Hold, until the transaction ends, every other creation of a key of this user in this context, so that the
        count of live keys cannot be passed by two at once."""
        ...

    def count_live(self, ctx: TenantContext, now: datetime) -> int: ...

    def add(
        self,
        ctx: TenantContext,
        *,
        name: str,
        key_hash: bytes,
        hint: str,
        permissions: Sequence[str],
        created_at: datetime,
        expires_at: datetime,
    ) -> ApiKey: ...

    def listed(self, ctx: TenantContext, expired_after: datetime, limit: int) -> list[ApiKey]:
        """The context's keys that are not revoked and that expire after ``expired_after``, newest first."""
        ...

    def revoke(self, ctx: TenantContext, key_id: UUID, now: datetime) -> bool:
        """Revoke the caller's key of this context; False when there is none to revoke."""
        ...

    def find_by_hash(self, key_hash: bytes) -> SignInKey | None: ...

    def made(self, key_id: UUID) -> tuple[UUID, UUID | None, str] | None:
        """A key's user, organization and name, for the notice of its creation; None for no such key."""
        ...

    def note_use(self, key_id: UUID, now: datetime, unless_after: datetime) -> None:
        """Write "last used", unless it was written after ``unless_after``."""
        ...

    def delete_of_user(self, user_id: UUID) -> None: ...

    def find_user(self, user: str) -> UUID | None:
        """The ID here of the user with this ID, or with this ID at the identity provider; None for no user."""
        ...

    def revoke_all_of_user(self, user_id: UUID, now: datetime) -> list[tuple[UUID, UUID | None]]:
        """Revoke every key of the user in every context; each ended key's ID and organization."""
        ...

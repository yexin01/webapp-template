"""Identity ports: the membership mirror, token verification, the provider
directory, and webhook verification."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.errors import DependencyUnavailableError
from app.kernel.tenancy import VerifiedIdentity
from app.kernel.webhooks import EventStatus
from app.modules.identity.domain import ExternalMembership, MembershipRecord, UserRecord


@dataclass(frozen=True, slots=True)
class IdentityWebhookEvent:
    event_id: str
    event_type: str
    data: Mapping[str, object]


# pack:api-keys:start
@dataclass(frozen=True, slots=True)
class SignInState:
    """What is kept of the provider's answer to whether it bars a user (KEY-05)."""

    generation: int  # how many changes of the user the provider has reported
    barred: bool  # what the kept read said
    checked_at: datetime | None  # when the kept read started; None: nothing read since the latest report


# pack:api-keys:end
class IdentityRepository(Protocol):
    """Users, memberships, and the identity webhook ledger.

    Request transactions (``app_api``) may only read their own rows and
    provision their own user. Writes to memberships, the deletion mark and the
    ledger succeed only in system transactions (``app_worker``). A deleted
    user is never provisioned again and never given a membership (AUTH-07).
    """

    def find_user(self, external_user_id: str) -> UserRecord | None: ...
    def insert_user(self, external_user_id: str) -> None: ...
    def get_my_membership(self, external_org_id: str) -> MembershipRecord | None: ...
    def get_my_memberships_verified_at(self) -> datetime | None: ...

    def ensure_user(self, external_user_id: str) -> UUID | None: ...
    def mark_user_deleted(self, user_id: UUID, at: datetime) -> None: ...
    def insert_deleted_user(self, external_user_id: str, at: datetime) -> bool: ...
    def replace_user_memberships(
        self, user_id: UUID, memberships: Sequence[ExternalMembership], verified_at: datetime
    ) -> bool: ...
    def mark_org_deleted(self, external_org_id: str) -> None: ...
    def remove_user_memberships(self, user_id: UUID, verified_at: datetime) -> None: ...
    def list_users_with_stale_memberships(self, older_than: datetime, limit: int) -> list[tuple[UUID, str]]: ...
    def mark_memberships_checked(self, user_id: UUID, at: datetime) -> None: ...

    # pack:api-keys:start
    def get_sign_in_state(self, user_id: UUID) -> SignInState | None: ...
    def record_sign_in_state(
        self, user_id: UUID, generation: int, barred: bool, read_at: datetime, fresh_after: datetime
    ) -> None: ...
    def invalidate_sign_in_state(self, external_user_id: str) -> None: ...

    # pack:api-keys:end
    def claim_identity_event(self, event: IdentityWebhookEvent) -> EventStatus: ...
    def finish_identity_event(self, event_id: str, status: EventStatus) -> None: ...


class IdentityVerifier(Protocol):
    def verify(self, token: str) -> VerifiedIdentity: ...


class MembershipDirectory(Protocol):
    # pack:api-keys:start
    def user_may_sign_in(self, external_user_id: str) -> bool:
        """False for a user the provider has barred, ending their sessions (banned, deprovisioned), or does not know. A
        lock, which ends no session, does not count.

        Raises ``DependencyUnavailableError`` when the provider cannot be read, or its answer does not say.
        """
        ...

    def list_memberships_for_a_key(self, external_user_id: str) -> list[ExternalMembership]:
        """``list_user_memberships``, for a request with an API key of the user. Like ``user_may_sign_in``, which only
        keys ask, it never makes a read of ``list_user_memberships`` fail."""
        ...

    # pack:api-keys:end
    def list_user_memberships(self, external_user_id: str) -> list[ExternalMembership]:
        """Every membership of the user, or an error: never a partial list.

        Raises ``DependencyUnavailableError`` when the provider cannot be read,
        and ``MembershipListTooLargeError`` when the user has more memberships
        than one read may return.
        """
        ...


class MembershipListTooLargeError(DependencyUnavailableError):
    """The user's memberships exceed what one read may return, so none are applied (fails closed).

    It concerns one user, so it is not a provider outage.
    """

    default_message = "Organization memberships could not be verified."


@dataclass(frozen=True, slots=True)
class SigningKey:
    """A public key a Clerk instance signs session tokens with: its key ID when the source names one, and its RSA
    modulus."""

    kid: str | None
    modulus: int


@dataclass(frozen=True, slots=True)
class InstanceKeys:
    """The signing keys each configured value leads to, for the probe's check that they name one Clerk instance."""

    backend: tuple[SigningKey, ...]  # the instance of CLERK_SECRET_KEY, as its Backend API lists them
    frontend: tuple[SigningKey, ...]  # the instance of the publishable key, as its Frontend API publishes them
    configured: SigningKey | None  # CLERK_JWT_KEY, when it is set


class InstanceKeySource(Protocol):
    def read(self) -> InstanceKeys:
        """Read both key sets, and the configured key.

        Raises ``ProviderRejectedError`` when the Backend API refuses the secret key or has no key set at the
        configured address, and ``DependencyUnavailableError`` when a key set cannot be read.
        """
        ...


class IdentityWebhookVerifier(Protocol):
    def verify(self, payload: bytes, headers: Mapping[str, str]) -> IdentityWebhookEvent: ...

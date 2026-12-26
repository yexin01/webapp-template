"""API keys: making, listing and revoking them, and answering for one at a request (``AccessKeys``).

A key is checked in two steps. ``verify`` finds it by its digest, before any context, counts the request against it,
and says whom it stands for, in which context and with which scopes. The kernel then holds it to the route
(``admit_key``) and identity reads the user's membership as for a session (TEN-07), so this service never decides what
a member may do.
"""

from __future__ import annotations

import hmac
import logging
import secrets
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from app.kernel.access_keys import VerifiedKey
from app.kernel.application.outbox import prune_in_batches
from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import Permission, is_allowed
from app.kernel.errors import (
    AuthenticationError,
    ConflictError,
    DomainError,
    ForbiddenError,
    NotConfiguredError,
    NotFoundError,
)
from app.kernel.events import Delivered
from app.kernel.notices import Notifier
from app.kernel.pagination import PageCursor, bounded_limit
from app.kernel.ports import AuditEntry, Clock, Transactions, Tx
from app.kernel.tenancy import KeyGrant, TenantContext, VerifiedIdentity
from app.modules.api_keys.domain import (
    API_KEY_CREATE,
    API_KEY_MANAGE_ALL,
    KEPT_AFTER_EXPIRY,
    LAST_CHARS,
    MAX_KEYS_PER_CONTEXT,
    MAX_LIFETIME_DAYS,
    PREFIX,
    START_CHARS,
    USE_WRITTEN_EVERY,
    ApiKey,
    ApiKeyCreated,
    KeyAbilities,
    NewKey,
    chosen_scopes,
    clean_name,
    created_notice,
    key_digest,
    new_key,
    offered_scopes,
    well_formed,
)
from app.modules.api_keys.ports import ApiKeyRepository
from app.modules.identity.api import UserDeleted

logger = logging.getLogger(__name__)

_PRUNE_BATCH = 1_000
_TARGET = "api_key"
_OFF = "API keys are turned off in this environment."
_REVOKE = "api_key:delete"  # the action of a revocation in the audit log; anyone may revoke their own
_REVOKE_ALL = "api_key:revoke_all"  # an operator's, of every key of a user: its target is that user


class ApiKeyService:
    def __init__(
        self,
        tx: Transactions[ApiKeyRepository],
        clock: Clock,
        limiter: RateLimiter,
        notifier: Notifier,
        *,
        permissions: Callable[[], Iterable[Permission]],
        enabled: bool,
        requests_per_minute: int,
        random_bytes: Callable[[int], bytes] = secrets.token_bytes,
    ) -> None:
        self._tx = tx
        self._clock = clock
        self._limiter = limiter
        self._notifier = notifier
        self._permissions = permissions
        self._requests_per_minute = requests_per_minute
        self._random_bytes = random_bytes
        self.enabled = enabled

    # -------------------------------------------------------------------------- what a request with a key asks

    def recognizes(self, token: str) -> bool:
        return token.startswith(PREFIX)

    def verify(self, token: str) -> VerifiedKey:
        """Whom the key stands for, with this request counted against it. Every refusal is the same
        ``AuthenticationError``, so that a caller cannot tell an unknown key from an expired or revoked one; the log
        says which. One worker transaction holds the lookup, the count and, when due, ``last_used_at``, so that a key
        costs a request few round trips (ARCH-08, PERF-07)."""
        if not self.enabled:
            raise self._refused("turned_off")
        if not well_formed(token):
            raise self._refused("malformed")
        digest = key_digest(token)
        with self._tx.as_system() as t:
            found = t.repo.lookup(digest)
            # The lookup is by digest already; comparing again here, in constant time, is what holds whatever the query
            # answers. Nothing is written for a key that either check refuses.
            if found is None or not hmac.compare_digest(found.digest, digest):
                raise self._refused("unknown")
            now = self._clock.now()
            if found.expires_at <= now:
                raise self._refused("expired", found.id)
            wait = self._limiter.count(t, f"api-key:{found.id}", self._requests_per_minute, 60)
            due = now - USE_WRITTEN_EVERY
            if found.last_used_at is None or found.last_used_at <= due:
                t.repo.note_use(found.id, now, due)
        grant = KeyGrant(found.id, found.external_org_id, frozenset(found.scopes))
        return VerifiedKey(VerifiedIdentity(found.external_user_id, key=grant), wait)

    def _refused(self, cause: str, key_id: UUID | None = None) -> AuthenticationError:
        extra = {"cause": cause} if key_id is None else {"cause": cause, "key_id": str(key_id)}
        logger.warning("key_rejected", extra=extra)
        return AuthenticationError()

    # -------------------------------------------------------------------------------------- what a user does

    def abilities(self, ctx: TenantContext) -> KeyAbilities:
        made_by_someone_else = ctx.actor_external_id is not None
        return KeyAbilities(
            create=self.enabled and not made_by_someone_else and is_allowed(ctx, API_KEY_CREATE),
            manage_all=is_allowed(ctx, API_KEY_MANAGE_ALL),
        )

    def scopes_offered(self, ctx: TenantContext) -> tuple[str, ...]:
        return offered_scopes(ctx, self._permissions())

    def listing(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[ApiKey]:
        """Newest first: the caller's keys of the context, or every member's for who may manage them all."""
        only = None if is_allowed(ctx, API_KEY_MANAGE_ALL) else ctx.user_id
        with self._tx.as_tenant(ctx) as t:
            return t.repo.page(ctx, only, bounded_limit(limit), after)

    def current(self, ctx: TenantContext, key_id: UUID) -> ApiKey:
        """The key a request was made with, told about itself."""
        with self._tx.as_tenant(ctx) as t:
            key = t.repo.find(ctx, key_id)
        if key is None:
            raise NotFoundError()  # revoked between the sign-in and this read
        return key

    def create(
        self,
        ctx: TenantContext,
        name: str,
        scopes: list[str],
        expires_in_days: int,
        request_id: str | None,
    ) -> tuple[str, ApiKey]:
        """The new key, told once, and what is listed of it from then on."""
        if ctx.actor_external_id is not None:
            # A key outlives the session that made it: one someone else started must not leave access behind.
            logger.warning("key_creation_refused", extra={"cause": "actor_session", "user_id": str(ctx.user_id)})
            with self._tx.as_tenant(ctx) as t:  # KEY-09: the attempt is audited, with who made it
                t.audit(self._entry(ctx, API_KEY_CREATE.name, None, "denied", request_id))
            raise ForbiddenError("A key cannot be made in a session that someone else started.")
        if not self.enabled:
            raise NotConfiguredError(_OFF)
        if not 1 <= expires_in_days <= MAX_LIFETIME_DAYS:  # the route's schema refuses it too
            raise ValueError("a key expires in 1 to 366 days")
        cleaned = clean_name(name)
        token = new_key(self._random_bytes)
        now = self._clock.now()

        def add(t: Tx[ApiKeyRepository], held: TenantContext) -> tuple[UUID, ApiKey]:
            if t.repo.count_for_new_key(ctx) >= MAX_KEYS_PER_CONTEXT:
                raise ConflictError(f"You can have at most {MAX_KEYS_PER_CONTEXT} keys here. Revoke one first.")
            new = NewKey(
                name=cleaned,
                # What is held now, under the lock: a role lowered since the request began names less.
                scopes=chosen_scopes(scopes, offered_scopes(held, self._permissions())),
                digest=key_digest(token),
                start=token[:START_CHARS],
                last_four=token[-LAST_CHARS:],
                created_at=now,
                expires_at=now + timedelta(days=expires_in_days),
            )
            key = t.repo.add(ctx, new)
            t.record(
                ApiKeyCreated(
                    key_id=key.id, user_id=ctx.user_id, org_id=ctx.org_id, name=key.name, expires_at=key.expires_at
                )
            )
            return key.id, key

        return token, self._audited(ctx, API_KEY_CREATE.name, None, request_id, add, needs=API_KEY_CREATE)

    def revoke(self, ctx: TenantContext, key_id: UUID, request_id: str | None) -> None:
        def remove(t: Tx[ApiKeyRepository], held: TenantContext) -> tuple[UUID, None]:
            only = None if is_allowed(held, API_KEY_MANAGE_ALL) else ctx.user_id
            if not t.repo.delete(ctx, key_id, only):
                raise NotFoundError()  # another member's key answers as one that never was (TEN-05)
            return key_id, None

        self._audited(ctx, _REVOKE, key_id, request_id, remove)

    def _audited[T](
        self,
        ctx: TenantContext,
        action: str,
        key_id: UUID | None,
        request_id: str | None,
        write: Callable[[Tx[ApiKeyRepository], TenantContext], tuple[UUID, T]],
        needs: Permission | None = None,
    ) -> T:
        """Run ``write`` while the caller is still a member, with the role held now, and audit it (KEY-09): in the
        personal context too, since a key acts wherever its user can. ``needs`` is the permission the role held now
        must grant."""
        refusal: DomainError | None = None
        with self._tx.as_tenant(ctx) as t:
            held: TenantContext | None = ctx
            if ctx.org_id is not None:  # read again and locked until the transaction ends (TEN-07)
                role = t.lock_my_role(ctx.org_id)
                held = None if role is None else replace(ctx, role=role)
            if held is None:
                refusal = NotFoundError()  # removed since the context was resolved: a non-member (TEN-05)
            elif needs is not None and not is_allowed(held, needs):
                refusal = ForbiddenError()
            if held is None or refusal is not None:
                t.audit(self._entry(ctx, action, key_id, "denied", request_id))
            else:
                target, result = write(t, held)
                t.audit(self._entry(ctx, action, target, "succeeded", request_id))
        if refusal is not None:
            raise refusal  # once the block has ended, so that the denial's entry is committed
        return result

    @staticmethod
    def _entry(
        ctx: TenantContext, action: str, key_id: UUID | None, outcome: str, request_id: str | None
    ) -> AuditEntry:
        target = None if key_id is None else str(key_id)
        return AuditEntry(ctx.user_id, ctx.org_id, action, _TARGET, target, outcome, request_id)

    # ------------------------------------------------------------------------------------------- system work

    def tell_created(self, delivered: Delivered[ApiKeyCreated]) -> None:
        """Outbox handler: the user learns that a key was made in their name (KEY-10)."""
        self._notifier.notify(created_notice(delivered.event))

    def forget_user(self, delivered: Delivered[UserDeleted]) -> None:
        """Outbox handler: a deleted user's keys go."""
        with self._tx.as_system() as t:
            t.repo.forget_user(delivered.event.user_id)

    def revoke_all(self, user_id: UUID) -> int:
        """Delete every key of one user, in every context: an operator's act, for a user who must lose access at once
        (the CLI's ``api-keys revoke``). No user of the application does it, so its audit entry names no actor."""
        with self._tx.as_system() as t:
            revoked = t.repo.forget_user(user_id)
            if revoked:
                t.audit(AuditEntry(None, None, _REVOKE_ALL, "user", str(user_id), "succeeded", None))
        logger.info("api_keys_revoked_by_operator", extra={"user_id": str(user_id), "revoked": revoked})
        return revoked

    def prune(self, time_budget_seconds: float) -> int:
        """Delete keys 30 days after they expired, in batches, each its own short transaction."""
        before = self._pruned_before()

        def batch() -> int:
            with self._tx.as_system() as t:
                return t.repo.prune(before, _PRUNE_BATCH)

        return prune_in_batches(batch, _PRUNE_BATCH, time_budget_seconds)

    def _pruned_before(self) -> datetime:
        return self._clock.now() - KEPT_AFTER_EXPIRY

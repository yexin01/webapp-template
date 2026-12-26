"""The keys of the app's API: signing a request in with one, and a person's own list of them (KEY-01 to KEY-09,
KEY-12).

A request with a key is refused, one after another, for a route that takes none, a token of the wrong form (both
without the database, and before it waits for its turn to be signed in), an unknown, expired or revoked key, a key of
another context, its own limit (429), and an owner whom the provider has barred, is gone or, for an organization's key,
is no longer its member: every refusal but the limit's is the same ``AuthenticationError`` as an unknown token, and one
that the provider cannot answer for is a 503. What a key may then do is what both its permissions and the owner's role
grant at that moment.
"""

from __future__ import annotations

import builtins
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from app.kernel.api_keys import KeyIdentity
from app.kernel.application.rate_limit import RateLimiter
from app.kernel.application.tenant_writes import require_member
from app.kernel.authorization import Permission, authorize, is_allowed, unrecorded
from app.kernel.errors import (
    AuthenticationError,
    ConflictError,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    NotConfiguredError,
    NotFoundError,
    RateLimitedError,
)
from app.kernel.events import Delivered
from app.kernel.notices import Notifier
from app.kernel.ports import AuditEntry, Clock, Transactions, Tx
from app.kernel.tenancy import TenantContext, VerifiedIdentity
from app.modules.api_keys import domain
from app.modules.api_keys.domain import (
    API_KEY_CREATE,
    API_KEY_READ,
    API_KEY_REVOKE,
    ApiKey,
    Capabilities,
    KeyCreated,
    SignInKey,
)
from app.modules.api_keys.ports import ApiKeyRepository
from app.modules.identity.api import UserDeleted

logger = logging.getLogger(__name__)

# The audit log's target type, and the actions: the permissions' names, and the use of a revoked key.
_TARGET = "api_key"
_REVOKED_USE = "api_key:use_revoked"
# More than a context can list: at most 10 live keys, and those that expired in the last 30 days, each lasting a day
# at least.
_LIST_LIMIT = 400


class ApiKeyService:
    def __init__(
        self,
        tx: Transactions[ApiKeyRepository],
        clock: Clock,
        limiter: RateLimiter,
        notifier: Notifier,
        *,
        prefix: str,
        requests_per_minute: int,
        enabled: bool,
        personal: Callable[[VerifiedIdentity], TenantContext],
        organization: Callable[[VerifiedIdentity, str], TenantContext],
        may_sign_in: Callable[[UUID, str], bool],
    ) -> None:
        self._tx = tx
        self._clock = clock
        self._limiter = limiter
        self._notifier = notifier
        self._prefix = prefix
        self._requests_per_minute = requests_per_minute
        self.enabled = enabled
        # The resolution of a session's context: the same one a key's request is checked by.
        self._personal = personal
        self._organization = organization
        # Whether the provider has not barred a key's owner: their sessions it ends itself (KEY-05).
        self._may_sign_in = may_sign_in
        self._grantable: dict[str, Permission] = {}

    def offer(self, permissions: Iterable[Permission]) -> None:
        """What a key can hold: the permissions of the routes that take one, filled once every route is built."""
        self._grantable.update({permission.name: permission for permission in permissions})

    # -- signing a request in (app.kernel.api_keys.ApiKeys) --------------------------------------------------------

    def claims(self, token: str) -> bool:
        return domain.claims(token, self._prefix)

    def admit(self, token: str, accepted: Permission | None) -> Permission:
        if accepted is None:
            raise self._refused("route")
        if not domain.well_formed(token, self._prefix):
            raise self._refused("malformed")
        return accepted

    def authenticate(
        self, token: str, accepted: Permission | None, external_org_id: str | None, request_id: str | None
    ) -> KeyIdentity:
        required = self.admit(token, accepted)
        with self._tx.as_system() as t:
            key = t.repo.find_by_hash(domain.key_hash(token))
        if key is None:
            raise self._refused("unknown")
        now = self._clock.now()
        if key.expires_at <= now:
            raise self._refused("expired", key)
        if key.external_org_id != external_org_id:
            raise self._refused("context", key)
        if key.owner_deleted or key.organization_deleted:
            raise self._refused("owner_gone", key)
        if key.revoked_at is not None:
            self._note_revoked_use(key, required, request_id)
            raise self._refused("revoked", key)
        self._limiter.hit(f"api_keys:requests:{key.id}", self._requests_per_minute, 60)
        if not self._may_sign_in(key.user_id, key.external_user_id):
            raise self._refused("owner_barred", key)
        ctx = self._resolve(key)
        self._note_use(key, now)
        logger.info("api_key_request", extra={"key_id": str(key.id)})
        restricted = replace(ctx, restricted_to=frozenset(key.permissions))
        return KeyIdentity(external_user_id=key.external_user_id, context=restricted, key_id=key.id)

    def _resolve(self, key: SignInKey) -> TenantContext:
        """The owner's context as it is now, resolved as a session's is: membership and role within DEC-009's bound, a
        deleted user refused (AUTH-07)."""
        identity = VerifiedIdentity(external_user_id=key.external_user_id)
        try:
            with unrecorded():
                if key.external_org_id is None:
                    ctx = self._personal(identity)
                else:
                    ctx = self._organization(identity, key.external_org_id)
        except (AuthenticationError, NotFoundError):
            raise self._refused("membership", key) from None
        if (ctx.user_id, ctx.org_id) != (key.user_id, key.org_id):
            raise self._refused("membership", key)
        return ctx

    def _refused(self, cause: str, key: SignInKey | None = None) -> AuthenticationError:
        """The one refusal, with its cause in the log for the operator, and nothing of the token."""
        extra = {"cause": cause} if key is None else {"cause": cause, "key_id": str(key.id)}
        logger.info("api_key_refused", extra=extra)
        return AuthenticationError()

    def _note_revoked_use(self, key: SignInKey, required: Permission, request_id: str | None) -> None:
        """Audit a revoked key used where it would otherwise have been taken: at most once a minute for each key."""
        try:
            self._limiter.hit(f"api_keys:revoked:{key.id}", 1, 60)
        except RateLimitedError:
            return
        try:
            if not self._may_sign_in(key.user_id, key.external_user_id):
                return
            ctx = self._resolve(key)
        except (AuthenticationError, DependencyUnavailableError):
            return  # its owner is gone, out or not to be read: the key would not have been taken
        with unrecorded():
            taken = is_allowed(replace(ctx, restricted_to=frozenset(key.permissions)), required)
        if taken:
            with self._tx.as_tenant(ctx) as t:
                t.audit(self._entry(ctx, _REVOKED_USE, key.id, "denied", request_id))

    def _note_use(self, key: SignInKey, now: datetime) -> None:
        if key.last_used_at is not None and key.last_used_at > now - domain.LAST_USED_EVERY:
            return
        try:
            with self._tx.as_system() as t:
                t.repo.note_use(key.id, now, now - domain.LAST_USED_EVERY)
        except Exception:  # noqa: BLE001 - "last used" is a courtesy: the request goes on without it (KEY-07)
            logger.warning("api_key_last_used_not_written", extra={"key_id": str(key.id)})

    # -- a person's own keys ---------------------------------------------------------------------------------------

    def list(self, ctx: TenantContext) -> list[ApiKey]:
        authorize(ctx, API_KEY_READ)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.listed(ctx, self._clock.now() - domain.SHOW_EXPIRED_FOR, _LIST_LIMIT)

    def capabilities(self, ctx: TenantContext) -> Capabilities:
        return Capabilities(
            create=ctx.actor_external_id is None and is_allowed(ctx, API_KEY_CREATE),
            revoke=is_allowed(ctx, API_KEY_REVOKE),
        )

    def grantable(self, ctx: TenantContext) -> builtins.list[str]:
        """The permissions a new key of this caller may hold, by name."""
        return sorted(name for name, permission in self._grantable.items() if is_allowed(ctx, permission))

    def create(
        self,
        ctx: TenantContext,
        name: str,
        permissions: Sequence[str],
        expires_in_days: int,
        request_id: str | None,
    ) -> tuple[ApiKey, str]:
        """The new key as stored, and its text, which is shown once and stored nowhere."""
        if not self.enabled:
            raise NotConfiguredError("API keys are turned off in this environment.")
        clean = domain.clean_name(name)
        chosen = domain.chosen_permissions(permissions, self._grantable)
        now = self._clock.now()
        expires_at = domain.expiry(now, expires_in_days)
        token = domain.new_key(self._prefix)

        def add(t: Tx[ApiKeyRepository]) -> ApiKey:
            t.repo.lock_owner(ctx)
            if t.repo.count_live(ctx, now) >= domain.MAX_LIVE_KEYS:
                raise ConflictError(f"You have {domain.MAX_LIVE_KEYS} keys here already. Revoke one first.")
            key = t.repo.add(
                ctx,
                name=clean,
                key_hash=domain.key_hash(token),
                hint=domain.hint(token, self._prefix),
                permissions=[permission.name for permission in chosen],
                created_at=now,
                expires_at=expires_at,
            )
            t.record(KeyCreated(key_id=key.id))
            return key

        key = self._audited(ctx, API_KEY_CREATE, chosen, None, request_id, add)
        return key, token

    def revoke(self, ctx: TenantContext, key_id: UUID, request_id: str | None) -> None:
        def revoke(t: Tx[ApiKeyRepository]) -> None:
            if not t.repo.revoke(ctx, key_id, self._clock.now()):
                raise NotFoundError()

        self._audited(ctx, API_KEY_REVOKE, (), key_id, request_id, revoke)

    def revoke_all(self, user: str) -> tuple[UUID, builtins.list[UUID]] | None:
        """For an operator (``python -m app.cli api-keys revoke``): end every key of one user, in every context, each
        in the audit log with no user as its actor. Returns the user's ID and the keys ended; None: no such user."""
        with self._tx.as_system() as t:
            user_id = t.repo.find_user(user)
            if user_id is None:
                return None
            ended = t.repo.revoke_all_of_user(user_id, self._clock.now())
            for key_id, org_id in ended:
                t.audit(AuditEntry(None, org_id, API_KEY_REVOKE.name, _TARGET, str(key_id), "succeeded", None))
        return user_id, [key_id for key_id, _ in ended]

    def tell_created(self, delivered: Delivered[KeyCreated]) -> None:
        """Outbox handler: a user learns that a key was made in their name (KEY-12), while it works. Who that is comes
        from the key, not from the event, which a request recorded."""
        with self._tx.as_system() as t:
            key = t.repo.find(delivered.event.key_id)
        if key is not None and key.revoked_at is None and key.expires_at > self._clock.now():
            self._notifier.notify(domain.created_notice(key))

    def forget_user(self, delivered: Delivered[UserDeleted]) -> None:
        """Outbox handler: a deleted user's keys go, in every context. They are refused from the deletion's mark on."""
        with self._tx.as_system() as t:
            t.repo.delete_of_user(delivered.event.user_id)

    # -- inside ----------------------------------------------------------------------------------------------------

    def _audited[T](
        self,
        ctx: TenantContext,
        action: Permission,
        also: Sequence[Permission],
        key_id: UUID | None,
        request_id: str | None,
        write: Callable[[Tx[ApiKeyRepository]], T],
    ) -> T:
        """Run ``write`` in the caller's transaction if the caller may do ``action`` and holds each of ``also``, and
        audit what was done or refused (ADM-01), in a personal workspace too: a key opens the API."""
        refusal: DomainError | None = None
        with self._tx.as_tenant(ctx) as t:
            try:
                for permission in (action, *also):
                    require_member(t, ctx, permission)
                if action == API_KEY_CREATE and ctx.actor_external_id is not None:
                    raise ForbiddenError("A session that someone else started cannot make keys.")
            except (ForbiddenError, NotFoundError) as error:
                refusal = error
                t.audit(self._entry(ctx, action.name, key_id, "denied", request_id))
            else:
                result = write(t)
                target = result.id if isinstance(result, ApiKey) else key_id
                t.audit(self._entry(ctx, action.name, target, "succeeded", request_id))
        if refusal is not None:
            raise refusal  # once the block has ended, so that the denial's entry is committed
        return result

    @staticmethod
    def _entry(
        ctx: TenantContext, action: str, key_id: UUID | None, outcome: str, request_id: str | None
    ) -> AuditEntry:
        target = None if key_id is None else str(key_id)
        return AuditEntry(ctx.user_id, ctx.org_id, action, _TARGET, target, outcome, request_id)

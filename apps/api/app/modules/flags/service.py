"""The flags' use cases, and their adapter of the kernel's ``Flags``.

An evaluation reads the store each time (no cache between requests), once for all the keys it is asked, as the worker:
on a connection of its own, so that a read that fails answers the declared defaults and leaves the caller's work as it
was. Changing what is stored is for operators (FLAG-04): the policy of the diagnostics routes, and 404 for anyone else.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from uuid import UUID, uuid4

from app.kernel.application.rate_limit import RateLimiter, hit_write_limit
from app.kernel.errors import ConflictError, NotFoundError, RateLimitedError
from app.kernel.events import Delivered
from app.kernel.flags import Flag, FlagRegistry
from app.kernel.ports import AuditEntry, Clock, Transactions
from app.kernel.tenancy import TenantContext
from app.modules.flags.domain import Override, Rule, decide
from app.modules.flags.ports import FlagRepository
from app.modules.identity.api import UserDeleted

UPDATE_ACTION = "flag:update"
DELETE_ACTION = "flag:clear"

_CHANGED = "The flag's rule was changed since you loaded it. Load it again, then make your change."

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FlagState:
    """One flag as an operator sees it. ``flag`` is None for a rule whose flag no module declares any more: it says
    nothing to anyone until a flag of that key is declared again, so an operator is shown it to delete it."""

    key: str
    flag: Flag | None
    override: Override | None


class FlagService:
    def __init__(
        self,
        *,
        tx: Transactions[FlagRepository],
        declared: FlagRegistry,
        may_operate: Callable[[TenantContext], bool],
        rate_limiter: RateLimiter,
        clock: Clock,
        writes_per_minute: int,
    ) -> None:
        self._tx = tx
        self._declared = declared
        self._may_operate = may_operate
        self._rate_limiter = rate_limiter
        self._clock = clock
        self._writes_per_minute = writes_per_minute

    # -- The kernel's port ---------------------------------------------------------------------------------------

    def is_on(self, ctx: TenantContext, key: str) -> bool:
        return self.values(ctx, [key])[key]

    def values(self, ctx: TenantContext, keys: Collection[str]) -> dict[str, bool]:
        flags = [self._declared.require(key) for key in keys]
        if not flags:
            return {}
        try:
            with self._tx.as_system() as t:
                matches = t.repo.match([flag.key for flag in flags], ctx.user_id, ctx.org_id)
        except Exception as error:  # noqa: BLE001 - whatever stops the read, the caller gets the default (FLAG-06)
            # The type only: a database error's message can quote what was sent.
            logger.warning(
                "flag_read_failed", extra={"error_type": type(error).__name__, "flags": [f.key for f in flags]}
            )
            return {flag.key: flag.default for flag in flags}
        return {flag.key: decide(flag, matches.get(flag.key), user_id=ctx.user_id, org_id=ctx.org_id) for flag in flags}

    # -- Operators ----------------------------------------------------------------------------------------------

    def admit_reader(self, ctx: TenantContext) -> None:
        """The gate of the operators' read: ``NotFoundError`` for anyone else, as for a route that is not there."""
        self._require_operator(ctx)

    def admit_change(self, ctx: TenantContext, action: str, key: str | None, request_id: str | None) -> None:
        """The gate of the operators' writes, before anything the request sends is read: ``NotFoundError`` for anyone
        else, with the refusal in the audit log, then the operator's write limit. ``key`` is what the path named, as
        it came."""
        if not self._may_operate(ctx):
            self._audit_refusal(ctx, action, key, request_id)
            raise NotFoundError()
        hit_write_limit(self._rate_limiter, ctx.external_user_id, self._writes_per_minute)

    def report(self, ctx: TenantContext) -> list[FlagState]:
        """Every declared flag by key, each with its rule, then the rules whose flag is declared no more."""
        self._require_operator(ctx)
        with self._tx.as_system() as t:
            stored = {override.key: override for override in t.repo.overrides()}
        declared = [FlagState(flag.key, flag, stored.pop(flag.key, None)) for flag in self._declared.all()]
        return declared + [FlagState(key, None, override) for key, override in sorted(stored.items())]

    def set_rule(
        self, ctx: TenantContext, key: str, rule: Rule, replaces: UUID | None, request_id: str | None
    ) -> FlagState:
        """Store ``rule`` as the whole rule of a declared flag, in place of the rule of revision ``replaces`` (None:
        of no rule); a rule that says nothing deletes it. ``ConflictError``, and nothing changed, when what is stored
        is no longer that. Nothing is looked up about the users and organizations it names, so the answer says nothing
        about which exist."""
        self._require_operator(ctx)
        if (flag := self._declared.get(key)) is None:
            raise NotFoundError()
        stored = None if rule.says_nothing else Override(key, rule, self._clock.now(), uuid4())
        with self._tx.as_system() as t:
            if stored is None:
                done = t.repo.revision(key) is None if replaces is None else t.repo.delete(key, replaces)
            else:
                done = t.repo.create(stored) if replaces is None else t.repo.replace(stored, replaces)
            if not done:
                raise ConflictError(_CHANGED)
            t.audit(AuditEntry(ctx.user_id, None, UPDATE_ACTION, "flag", key, "succeeded", request_id))
        logger.info(
            "flag_override_changed",
            extra={
                "flag": key,
                "everyone": rule.everyone,
                "percentage": rule.percentage,
                "users": len(rule.users),
                "organizations": len(rule.organizations),
            },
        )
        return FlagState(key, flag, stored)

    def clear(self, ctx: TenantContext, key: str, replaces: UUID, request_id: str | None) -> None:
        """Delete a flag's rule of revision ``replaces``, also one whose flag is declared no more.
        ``ConflictError``, and nothing changed, when another rule is stored: a deletion made from an old page would
        undo what was done since, such as turning the flag off. A declared flag that has no rule is left as it is,
        which is what was asked. ``NotFoundError`` for a key that is neither declared nor stored."""
        self._require_operator(ctx)
        with self._tx.as_system() as t:
            if not t.repo.delete(key, replaces):
                if t.repo.revision(key) is not None:
                    raise ConflictError(_CHANGED)
                if self._declared.get(key) is None:
                    raise NotFoundError()
            t.audit(AuditEntry(ctx.user_id, None, DELETE_ACTION, "flag", key, "succeeded", request_id))
        logger.info("flag_override_cleared", extra={"flag": key})

    # -- Cleanup --------------------------------------------------------------------------------------------------

    def forget_user(self, delivered: Delivered[UserDeleted]) -> None:
        """Outbox handler: a deleted user is taken out of every rule's users. An organization's ID stays."""
        user_id: UUID = delivered.event.user_id
        with self._tx.as_system() as t:
            t.repo.forget_user(user_id, self._clock.now())

    # -- Inside ---------------------------------------------------------------------------------------------------

    def _require_operator(self, ctx: TenantContext) -> None:
        if not self._may_operate(ctx):
            raise NotFoundError()

    def _audit_refusal(self, ctx: TenantContext, action: str, key: str | None, request_id: str | None) -> None:
        # Anyone signed in can be refused, and the audit log is kept: at most as many a minute as a user's writes.
        try:
            self._rate_limiter.hit(f"flags:denied:{ctx.user_id}", self._writes_per_minute, 60)
        except RateLimitedError:
            return  # still a 404: a 429 would reveal the route to someone who is no operator
        # The path's key is not yet validated: only the key of a declared flag is kept.
        target = key if key is not None and self._declared.get(key) is not None else None
        with self._tx.as_system() as t:
            t.audit(AuditEntry(ctx.user_id, None, action, "flag", target, "denied", request_id))

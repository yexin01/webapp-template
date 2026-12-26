"""Whether a flag is on for a caller (the ``Flags`` port and the routes' use case), and the changes the operator's
command makes (FLAG-02 to FLAG-05).

A request's answers come from one read of the rules it may see (``read_once``), as the API's role. Work that has no
request (``enabled_for``) reads as the worker, once for each question. The command reads and changes rules as the
worker, and writes each change to the audit log in the same transaction (ADM-01).
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from app.kernel.authorization import authorize
from app.kernel.errors import InvalidRequestError
from app.kernel.feature_flags import FeatureFlag, FlagDeclarations, read_once
from app.kernel.ports import AuditEntry, Transactions, Tx
from app.kernel.tenancy import TenantContext
from app.modules.feature_flags.domain import (
    FLAGS_READ,
    Change,
    FlagListing,
    Rule,
    StoredRule,
    describe,
    resolve,
    subject_label,
)
from app.modules.feature_flags.ports import FlagRuleRepository


class FlagService:
    def __init__(self, tx: Transactions[FlagRuleRepository], declarations: FlagDeclarations) -> None:
        self._tx = tx
        self._declarations = declarations

    def enabled(self, ctx: TenantContext, flag: FeatureFlag) -> bool:
        declared = self._declared(flag)
        return resolve(declared, self._rules(ctx), user_id=ctx.user_id, org_id=ctx.org_id)

    def enabled_for(self, flag: FeatureFlag, *, user_id: UUID, org_id: UUID | None) -> bool:
        declared = self._declared(flag)
        with self._tx.as_system() as t:
            rules = t.repo.visible_rules(user_id, org_id)
        return resolve(declared, rules, user_id=user_id, org_id=org_id)

    def public_values(self, ctx: TenantContext) -> dict[str, bool]:
        public = [flag for flag in self._declarations.all() if flag.public]
        if not public:
            return {}
        rules = self._rules(ctx)
        return {flag.key: resolve(flag, rules, user_id=ctx.user_id, org_id=ctx.org_id) for flag in public}

    def values(self, ctx: TenantContext) -> dict[str, bool]:
        """The routes' use case: the caller's value of each public flag, and nothing else (FLAG-05)."""
        authorize(ctx, FLAGS_READ)
        return self.public_values(ctx)

    def _declared(self, flag: FeatureFlag) -> FeatureFlag:
        declared = self._declarations.get(flag.key)
        if declared is None:
            raise RuntimeError(
                f"feature flag {flag.key!r} is not declared: list it in the Contribution.feature_flags of its module"
            )
        return declared

    def _rules(self, ctx: TenantContext) -> Sequence[Rule]:
        return read_once((ctx.user_id, ctx.org_id), lambda: self._read(ctx))

    def _read(self, ctx: TenantContext) -> list[Rule]:
        with self._tx.as_tenant(ctx) as t:
            return t.repo.visible_rules(ctx.user_id, ctx.org_id)

    # -- The operator's command (FLAG-03): no route calls these ------------------------------------------------------

    def listing(self) -> list[FlagListing]:
        """Every declared flag and every key that has rules, by key, each with its rules."""
        with self._tx.as_system() as t:
            stored = t.repo.all_rules()
        by_key: dict[str, list[StoredRule]] = {flag.key: [] for flag in self._declarations.all()}
        for rule in stored:
            by_key.setdefault(rule.rule.key, []).append(rule)
        return [FlagListing(key, self._declarations.get(key), tuple(by_key[key])) for key in sorted(by_key)]

    def set_rule(
        self,
        key: str,
        *,
        on: bool,
        percent: int | None = None,
        organization: str | None = None,
        user: str | None = None,
    ) -> Change:
        """Set the one rule of ``key`` for everyone, for an organization or for a user: on or off, and for everyone,
        on for ``percent`` of users (all of them without it). Refused, with nothing written, for a key no module
        declares and a subject that does not exist."""
        if self._declarations.get(key) is None:
            raise InvalidRequestError(_undeclared(key))
        _check_share(percent, on=on, everyone=organization is None and user is None)
        with self._tx.as_system() as t:
            org_id, user_id, subject = _subject(t.repo, organization, user)
            before = t.repo.lock_rule(key, org_id, user_id)
            everyone = org_id is None and user_id is None
            share = (100 if percent is None else percent) if everyone else None
            after = Rule(key, org_id, user_id, on, share)
            change = Change(key, subject, describe(before), describe(after))
            if change.changed:
                t.repo.save_rule(after)
                _audit(t, "set", change)
        return change

    def clear_rule(
        self, key: str, *, organization: str | None = None, user: str | None = None, undeclared: bool = False
    ) -> Change:
        """Delete the rule of ``key`` for that subject, if it has one. A key no module declares is refused unless
        ``undeclared``: that is how the rules of a flag that was removed are deleted."""
        if not undeclared and self._declarations.get(key) is None:
            raise InvalidRequestError(
                f"{_undeclared(key)} A flag that was removed keeps its rules until they are cleared with --undeclared."
            )
        with self._tx.as_system() as t:
            org_id, user_id, subject = _subject(t.repo, organization, user)
            change = Change(key, subject, describe(t.repo.lock_rule(key, org_id, user_id)), "none")
            if change.changed:
                t.repo.delete_rule(key, org_id, user_id)
                _audit(t, "clear", change)
        return change


def _undeclared(key: str) -> str:
    return f"No module declares the flag {key!r}: `python -m app.cli flags list` shows the declared keys."


def _check_share(percent: int | None, *, on: bool, everyone: bool) -> None:
    if percent is None:
        return
    if not everyone:
        raise InvalidRequestError("A share goes with everyone's rule only: leave --percent out with --org or --user.")
    if not on:
        raise InvalidRequestError("A share goes with a rule that is on: a rule that is off admits nobody.")
    if not 0 <= percent <= 100:
        raise InvalidRequestError("A share is 0 to 100 percent of users.")


def _subject(
    repo: FlagRuleRepository, organization: str | None, user: str | None
) -> tuple[UUID | None, UUID | None, str]:
    """The organization or user a rule is for, as ``(org_id, user_id, label)``, locked against deletion until the
    transaction ends; everyone when neither is named."""
    if organization is not None and user is not None:
        raise InvalidRequestError("A rule is for one organization or one user, not both.")
    if organization is not None:
        found = repo.lock_organization(_uuid(organization), organization)
        if found is None:
            raise InvalidRequestError(
                f"No organization has the ID {organization!r}: give its Clerk ID (org_...), as the API's paths show "
                "it, or its ID in app.organizations."
            )
        return found[0], None, subject_label(found[1], None)
    if user is not None:
        user_id = _uuid(user)
        if user_id is None or not repo.lock_user(user_id):
            raise InvalidRequestError(
                f"No user has the ID {user!r}: give the user's ID in this application, the user_id of GET /api/v1/me."
            )
        return None, user_id, subject_label(None, user_id)
    return None, None, subject_label(None, None)


def _uuid(text: str) -> UUID | None:
    try:
        return UUID(text)
    except ValueError:
        return None


def _audit(t: Tx[FlagRuleRepository], verb: str, change: Change) -> None:
    """The change, in its transaction (ADM-01). The actor is the command, not a user: no actor is named. Nor is the
    entry an organization's: a key can name a feature nobody was told of, and an organization's administrators may
    read its entries. The target says whose rule it is."""
    target = f"{change.key} {change.subject}: {change.before} -> {change.after}"
    t.audit(AuditEntry(None, None, f"feature_flags:{verb}", "feature_flag", target, "succeeded", None))

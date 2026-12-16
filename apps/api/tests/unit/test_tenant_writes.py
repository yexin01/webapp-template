"""The rules for a write in a tenant context, with a fake transaction (TEN-05, TEN-07, NT-06, NT-07, ADM-01)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any

import pytest

from app.kernel.application.tenant_writes import guarded_write, require_member
from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission, recording_evaluations
from app.kernel.errors import ForbiddenError, NotFoundError
from app.kernel.ports import AuditEntry
from app.kernel.tenancy import ContextKind, Role, TenantContext

USER, ORG = uuid.uuid4(), uuid.uuid4()
TARGET = uuid.uuid4()
DELETE = Permission("thing:delete", personal=True, org_roles=ADMIN_ONLY)
CREATE = Permission("thing:create", personal=True, org_roles=ALL_ROLES)
NOT_PERSONAL = Permission("thing:delete", personal=False, org_roles=ADMIN_ONLY)
# What a write returns: ``guarded_write`` hands it back as it is.
WRITTEN = object()


class FakeTx:
    """What the rules use of a transaction: the role the database holds now, the audit log, and the writes made."""

    def __init__(self, role: Role | None) -> None:
        self.role = role
        self.locked: list[uuid.UUID] = []
        self.audits: list[AuditEntry] = []
        self.writes = 0
        self.repo = object()

    def lock_my_role(self, org_id: uuid.UUID) -> Role | None:
        self.locked.append(org_id)
        return self.role

    def audit(self, entry: AuditEntry) -> None:
        self.audits.append(entry)

    def record(self, event: Any) -> None:
        raise AssertionError("the rules record no events")


class FakeTransactions:
    """Opens the one fake transaction and notes how its block ended: ``None`` is a commit, an error a rollback."""

    def __init__(self, role: Role | None) -> None:
        self.tx = FakeTx(role)
        self.ended: list[BaseException | None] = []

    @contextmanager
    def as_tenant(self, ctx: TenantContext) -> Iterator[FakeTx]:
        try:
            yield self.tx
        except BaseException as exc:
            self.ended.append(exc)
            raise
        self.ended.append(None)


def personal() -> TenantContext:
    return TenantContext(USER, "user_a", ContextKind.PERSONAL)


def member_of_org(role: Role) -> TenantContext:
    return TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, "org_x", role)


def write(t: FakeTx) -> object:
    t.writes += 1
    return WRITTEN


def delete(transactions: FakeTransactions, ctx: TenantContext, permission: Permission = DELETE) -> object:
    return guarded_write(
        transactions,  # type: ignore[arg-type]
        ctx,
        permission,
        target_type="thing",
        target_id=TARGET,
        request_id="req-1",
        write=write,  # type: ignore[arg-type]
    )


def test_an_admin_whose_role_still_holds_deletes_and_is_audited() -> None:
    transactions = FakeTransactions(Role.ADMIN)
    assert delete(transactions, member_of_org(Role.ADMIN)) is WRITTEN
    assert transactions.tx.writes == 1
    assert transactions.tx.locked == [ORG]
    assert transactions.tx.audits == [AuditEntry(USER, ORG, "thing:delete", "thing", str(TARGET), "succeeded", "req-1")]
    assert transactions.ended == [None]


def test_a_role_downgraded_since_the_context_was_resolved_is_refused_and_the_denial_commits() -> None:
    transactions = FakeTransactions(Role.MEMBER)  # the database says member; the context still says admin
    with pytest.raises(ForbiddenError):
        delete(transactions, member_of_org(Role.ADMIN))
    assert transactions.tx.writes == 0
    assert transactions.tx.audits == [AuditEntry(USER, ORG, "thing:delete", "thing", str(TARGET), "denied", "req-1")]
    assert transactions.ended == [None]  # the block ended normally, so the audit entry commits


def test_a_member_removed_since_the_context_was_resolved_is_not_found_and_audited() -> None:
    transactions = FakeTransactions(None)
    with pytest.raises(NotFoundError):
        delete(transactions, member_of_org(Role.ADMIN))
    assert transactions.tx.writes == 0
    assert [a.outcome for a in transactions.tx.audits] == ["denied"]
    assert transactions.ended == [None]


def test_a_context_that_already_lacks_the_permission_is_refused_without_taking_the_lock() -> None:
    transactions = FakeTransactions(Role.ADMIN)
    with pytest.raises(ForbiddenError):
        delete(transactions, member_of_org(Role.MEMBER))
    assert transactions.tx.writes == 0
    assert transactions.tx.locked == []
    assert [a.outcome for a in transactions.tx.audits] == ["denied"]


def test_a_personal_context_needs_no_lock_and_a_success_is_not_audited() -> None:
    transactions = FakeTransactions(None)
    assert delete(transactions, personal()) is WRITTEN
    assert transactions.tx.writes == 1
    assert transactions.tx.locked == []
    assert transactions.tx.audits == []


def test_a_personal_context_the_permission_does_not_grant_is_audited_without_an_organization() -> None:
    transactions = FakeTransactions(None)
    with pytest.raises(ForbiddenError):
        delete(transactions, personal(), NOT_PERSONAL)
    assert transactions.tx.writes == 0
    assert transactions.tx.audits == [AuditEntry(USER, None, "thing:delete", "thing", str(TARGET), "denied", "req-1")]


def test_nothing_to_write_is_not_found_and_rolls_back_without_an_audit_entry() -> None:
    transactions = FakeTransactions(Role.ADMIN)

    def nothing_matched(t: Any) -> None:
        raise NotFoundError()

    with pytest.raises(NotFoundError):
        guarded_write(
            transactions,  # type: ignore[arg-type]
            member_of_org(Role.ADMIN),
            DELETE,
            target_type="thing",
            target_id=TARGET,
            request_id=None,
            write=nothing_matched,
        )
    assert transactions.tx.audits == []
    assert isinstance(transactions.ended[0], NotFoundError)


@pytest.mark.parametrize("ctx", [personal(), member_of_org(Role.ADMIN), member_of_org(Role.MEMBER)])
def test_the_declared_permission_is_evaluated_whatever_the_outcome(ctx: TenantContext) -> None:
    """``requires()`` fails a route closed when its permission is never evaluated: every path evaluates it."""
    with recording_evaluations() as seen, suppress(ForbiddenError):
        delete(FakeTransactions(Role.ADMIN), ctx)
    assert seen == {"thing:delete"}


def test_create_rechecks_the_membership_and_the_permission_under_the_lock() -> None:
    tx = FakeTx(Role.MEMBER)
    require_member(tx, member_of_org(Role.ADMIN), CREATE)  # type: ignore[arg-type]  # still granted to members
    assert tx.locked == [ORG]
    with pytest.raises(ForbiddenError):  # the same call once creating is for admins only
        require_member(tx, member_of_org(Role.ADMIN), Permission("thing:create", personal=True, org_roles=ADMIN_ONLY))  # type: ignore[arg-type]
    with pytest.raises(NotFoundError):
        require_member(FakeTx(None), member_of_org(Role.MEMBER), CREATE)  # type: ignore[arg-type]
    personal_tx = FakeTx(None)
    require_member(personal_tx, personal(), CREATE)  # type: ignore[arg-type]
    assert personal_tx.locked == []

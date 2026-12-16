"""Writes in a tenant context: the checks that run inside the writing transaction.

A request resolves its context (user, organization, role) before a use case writes, so a removal or a
downgrade can commit in between. These rules close that gap once for every module (TEN-05, TEN-07, NT-06):

- ``require_member`` re-reads the caller's membership under a row lock that holds until the transaction
  ends, so a removal or a downgrade that arrives meanwhile waits for the write. A member removed since the
  context was resolved is a non-member, ``NotFoundError`` (404), not a row-level-security error.
- ``guarded_write`` is a write that needs a permission and leaves an audit trail (NT-07, ADM-01): it applies
  the declared permission to the locked role, runs the write, and audits the outcome. A refusal is audited
  and raised after the transaction block has ended normally, because a block that raises rolls back, and the
  denial's audit entry with it.

Both evaluate the permission with ``is_allowed``, so a route that declares it with ``requires()`` is
satisfied (TEN-02). Pass the module's own ``Permission`` on every call.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any
from uuid import UUID

from app.kernel.authorization import Permission, is_allowed
from app.kernel.errors import DomainError, ForbiddenError, NotFoundError
from app.kernel.ports import AuditEntry, Transactions, Tx
from app.kernel.tenancy import ContextKind, Role, TenantContext


def _locked_role(t: Tx[Any], ctx: TenantContext) -> Role | None:
    """The caller's current role in the context organization, locked until the transaction ends."""
    return None if ctx.org_id is None else t.lock_my_role(ctx.org_id)


def _refusal(t: Tx[Any], ctx: TenantContext, permission: Permission) -> DomainError | None:
    """Why the caller may not do this, decided inside the writing transaction."""
    if not is_allowed(ctx, permission):
        return ForbiddenError()
    if ctx.kind is not ContextKind.ORGANIZATION:
        return None
    # Re-read under a row lock, so a concurrent downgrade cannot commit first (TEN-07, NT-06).
    role = _locked_role(t, ctx)
    if role is None:
        return NotFoundError()  # removed since the context was resolved: a non-member (TEN-05)
    return None if is_allowed(replace(ctx, role=role), permission) else ForbiddenError()


def require_member(t: Tx[Any], ctx: TenantContext, permission: Permission) -> None:
    """Inside a write's transaction: refuse a caller who may no longer do it (TEN-05, TEN-07).

    A personal context needs no lock: ``permission`` alone decides it, and ``ForbiddenError`` refuses one it is
    not granted in. In an organization context the membership is re-read and locked until the transaction ends:
    ``NotFoundError`` when it is gone, ``ForbiddenError`` when the locked role is no longer granted
    ``permission``. Nothing is audited: use ``guarded_write`` for an action that is.
    """
    refusal = _refusal(t, ctx, permission)
    if refusal is not None:
        raise refusal


def guarded_write[R, T](
    transactions: Transactions[R],
    ctx: TenantContext,
    permission: Permission,
    *,
    target_type: str,
    target_id: UUID | str,
    request_id: str | None,
    write: Callable[[Tx[R]], T],
) -> T:
    """Run ``write`` in a tenant transaction if the caller may, and audit the outcome (NT-07, ADM-01).

    ``write`` returns the result, and raises ``NotFoundError`` when nothing matched (which rolls the block
    back, with nothing to audit). An organization write that succeeds is audited ``succeeded``; any refusal
    is audited ``denied`` and raised once the block has ended.
    """
    with transactions.as_tenant(ctx) as t:
        refusal = _refusal(t, ctx, permission)
        if refusal is None:
            result = write(t)
            if ctx.kind is ContextKind.ORGANIZATION:
                t.audit(_entry(ctx, permission, target_type, target_id, "succeeded", request_id))
        else:
            # The block ends normally so the denial's audit entry commits (ADM-01, NT-07).
            t.audit(_entry(ctx, permission, target_type, target_id, "denied", request_id))
    if refusal is not None:
        raise refusal
    return result


def _entry(
    ctx: TenantContext,
    permission: Permission,
    target_type: str,
    target_id: UUID | str,
    outcome: str,
    request_id: str | None,
) -> AuditEntry:
    return AuditEntry(ctx.user_id, ctx.org_id, permission.name, target_type, str(target_id), outcome, request_id)

"""SQL fragments that scope a statement to the caller's tenant, for module adapters (DB-02, API-03).

Row-level security filters every statement by the transaction's role and context. The predicates here are
the explicit, independent second guard, and they are also what lets a list page walk the page index and
stop at the limit: the policy only filters the rows a query reads, so every statement on a tenant table
keeps them. Fragments are constants and every value is a bound parameter (``%s``).
"""

from __future__ import annotations

from uuid import UUID

from app.kernel.pagination import PageCursor
from app.kernel.tenancy import ContextKind, TenantContext

# The order of every list, which the cursor encodes and the page indexes serve: newest first.
KEYSET_ORDER = "ORDER BY created_at DESC, id DESC"


def tenant_filter(ctx: TenantContext) -> tuple[str, tuple[object, ...]]:
    """The predicate that selects the context's own rows, and its parameters."""
    if ctx.kind is ContextKind.ORGANIZATION:
        return "org_id = %s", (ctx.org_id,)
    return "owner_user_id = %s AND org_id IS NULL", (ctx.user_id,)


def keyset_filter(after: PageCursor | None) -> tuple[str, tuple[object, ...]]:
    """The predicate for the page after ``after``, or none for the first page (append it to ``tenant_filter``)."""
    if after is None:
        return "", ()
    return "AND (created_at, id) < (%s, %s)", (after.created_at, after.id)


def owner_columns(ctx: TenantContext) -> tuple[UUID | None, UUID | None]:
    """``(org_id, owner_user_id)`` for an INSERT: exactly one is set, which the table's CHECK also requires."""
    if ctx.kind is ContextKind.ORGANIZATION:
        return ctx.org_id, None
    return None, ctx.user_id

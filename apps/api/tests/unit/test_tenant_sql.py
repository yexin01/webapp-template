"""The SQL fragments that scope a statement to the caller's tenant (DB-02, API-03)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.kernel.infrastructure.tenant_sql import KEYSET_ORDER, keyset_filter, owner_columns, tenant_filter
from app.kernel.pagination import PageCursor
from app.kernel.tenancy import ContextKind, Role, TenantContext

USER, ORG = uuid.uuid4(), uuid.uuid4()
PERSONAL = TenantContext(USER, "user_a", ContextKind.PERSONAL)
ORGANIZATION = TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, "org_x", Role.MEMBER)


def test_an_organization_context_selects_its_own_rows() -> None:
    assert tenant_filter(ORGANIZATION) == ("org_id = %s", (ORG,))


def test_a_personal_context_selects_only_the_users_own_personal_rows() -> None:
    assert tenant_filter(PERSONAL) == ("owner_user_id = %s AND org_id IS NULL", (USER,))


def test_the_first_page_has_no_cursor_predicate_and_a_later_one_resumes_after_the_cursor() -> None:
    assert keyset_filter(None) == ("", ())
    after = PageCursor(datetime(2026, 1, 1, tzinfo=UTC), uuid.uuid4())
    assert keyset_filter(after) == ("AND (created_at, id) < (%s, %s)", (after.created_at, after.id))
    assert KEYSET_ORDER == "ORDER BY created_at DESC, id DESC"  # the order the cursor and the page indexes follow


def test_an_insert_names_exactly_one_owner() -> None:
    assert owner_columns(ORGANIZATION) == (ORG, None)
    assert owner_columns(PERSONAL) == (None, USER)

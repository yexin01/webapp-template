"""The documents of the knowledge base, as the search over the application's rows finds them by title (FIND-02,
FIND-04, T-32): the rules of ``tests/search_source_rules.py``, against PostgreSQL as the runtime role under forced
row-level security. This file leaves with the knowledge base, and with the search."""

from __future__ import annotations

import pytest

from app.modules.rag.adapters.repository import PgKnowledgeRepository
from tests.conftest import Harness
from tests.rag_helpers import add_text, added, base
from tests.search_source_rules import (
    Rows,
    assert_a_deleted_row_is_not_found,
    assert_each_guard_holds_alone,
    assert_found_only_in_its_context,
    assert_matches_titles_the_one_way,
    assert_not_found_after_leaving,
    assert_read_with_the_permission_of_the_list,
    assert_reads_as_the_caller_read_only_within_two_seconds,
    assert_the_best_hits_come_first,
)

pytestmark = pytest.mark.db


def add_document(harness: Harness, user: str, org: str | None, title: str) -> str:
    # A text of its own for each title: the same text twice is one document.
    return added(add_text(harness, user, title, f"Notes under the title {title}.", org=org))


def remove_document(harness: Harness, user: str, org: str | None, document_id: str) -> None:
    # A member deletes what they added themselves.
    path = f"{base(org)}/documents/{document_id}"
    assert harness.client.delete(path, headers=harness.login(user)).status_code == 204


ROWS = Rows(
    kind="documents",
    page="/knowledge",
    listed="GET /api/v1/rag/documents",
    table="app.rag_documents",
    add=add_document,
    remove=remove_document,
    repository=PgKnowledgeRepository,
)


def test_a_document_is_found_only_in_the_context_it_belongs_to(harness: Harness) -> None:
    """FIND-02, T-32: not another user's, and not another organization's of the same user."""
    assert_found_only_in_its_context(harness, ROWS)


def test_documents_are_read_with_the_permission_of_their_list(harness: Harness) -> None:
    """FIND-01, FIND-02: a caller who may not list the documents has no group of them."""
    assert_read_with_the_permission_of_the_list(harness, ROWS)


def test_a_document_of_an_organization_the_user_left_is_not_found(harness: Harness) -> None:
    """FIND-02, TEN-05: also for a request that still holds the context of the membership that ended."""
    assert_not_found_after_leaving(harness, ROWS)


def test_a_deleted_document_is_not_found(harness: Harness) -> None:
    """FIND-02: a row deleted between the search and the click."""
    assert_a_deleted_row_is_not_found(harness, ROWS)


def test_the_tenant_predicate_and_the_tables_policy_each_hold_alone(harness: Harness) -> None:
    """FIND-02, DB-06: two guards, each proven without the other."""
    assert_each_guard_holds_alone(harness, ROWS)


def test_titles_are_matched_by_the_kernels_one_function(harness: Harness) -> None:
    """FIND-04: every word, any letter case, and ``%``, ``_`` and the backslash are text."""
    assert_matches_titles_the_one_way(harness, ROWS)


def test_titles_that_begin_with_the_query_come_first_then_the_newest(harness: Harness) -> None:
    """FIND-04."""
    assert_the_best_hits_come_first(harness, ROWS)


def test_the_read_is_the_callers_read_only_and_ends_within_two_seconds(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIND-02, FIND-05: one transaction as the runtime role, with the caller's context."""
    assert_reads_as_the_caller_read_only_within_two_seconds(harness, ROWS, monkeypatch)

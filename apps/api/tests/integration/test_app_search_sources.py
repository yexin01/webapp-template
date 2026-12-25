"""What the sources of the application's own modules find (FIND-02, FIND-04, T-32), against PostgreSQL as the runtime
role under forced row-level security: the rules of ``tests/search_source_rules.py`` for each of them.

A source that another pack declares is tested in a file that leaves with that pack, by the same rules."""

from __future__ import annotations

import pytest

from app.modules.files.adapters.repository import PgFileRepository  # pack:files
from app.modules.projects.adapters import PgProjectRepository
from tests.conftest import Harness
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


def _projects(org: str | None) -> str:
    return "/api/v1/projects" if org is None else f"/api/v1/orgs/{org}/projects"


def add_project(harness: Harness, user: str, org: str | None, title: str) -> str:
    created = harness.client.post(_projects(org), json={"name": title}, headers=harness.login(user))
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def remove_project(harness: Harness, user: str, org: str | None, project_id: str) -> None:
    # Deleting an organization's project is an admin's: Bob is Acme's admin (search_source_rules.people).
    deleter = user if org is None else "user_bob"
    assert harness.client.delete(f"{_projects(org)}/{project_id}", headers=harness.login(deleter)).status_code == 204


# pack:files:start
def _files(org: str | None) -> str:
    return "/api/v1/files" if org is None else f"/api/v1/orgs/{org}/files"


def add_file(harness: Harness, user: str, org: str | None, title: str) -> str:
    # A declared upload is a file of the list already, before its bytes arrive.
    declared = harness.client.post(
        _files(org), json={"name": title, "media_type": "text/plain", "size_bytes": 12}, headers=harness.login(user)
    )
    assert declared.status_code == 201, declared.text
    return str(declared.json()["file"]["id"])


def remove_file(harness: Harness, user: str, org: str | None, file_id: str) -> None:
    # A member deletes what they uploaded themselves.
    assert harness.client.delete(f"{_files(org)}/{file_id}", headers=harness.login(user)).status_code == 204


# pack:files:end
SOURCES = [
    Rows(
        kind="projects",
        page="/dashboard",
        listed="GET /api/v1/projects",
        table="app.projects",
        add=add_project,
        remove=remove_project,
        repository=PgProjectRepository,
    ),
    # pack:files:start
    Rows(
        kind="files",
        page="/files",
        listed="GET /api/v1/files",
        table="app.files",
        add=add_file,
        remove=remove_file,
        repository=PgFileRepository,
    ),
    # pack:files:end
]


@pytest.fixture(params=SOURCES, ids=lambda rows: rows.kind)
def rows(request: pytest.FixtureRequest) -> Rows:
    return request.param  # type: ignore[no-any-return]


def test_a_row_is_found_only_in_the_context_it_belongs_to(harness: Harness, rows: Rows) -> None:
    """FIND-02, T-32: not another user's, and not another organization's of the same user."""
    assert_found_only_in_its_context(harness, rows)


def test_a_kind_is_read_with_the_permission_of_its_list(harness: Harness, rows: Rows) -> None:
    """FIND-01, FIND-02: a caller who may not list a kind has no group of it."""
    assert_read_with_the_permission_of_the_list(harness, rows)


def test_a_row_of_an_organization_the_user_left_is_not_found(harness: Harness, rows: Rows) -> None:
    """FIND-02, TEN-05: also for a request that still holds the context of the membership that ended."""
    assert_not_found_after_leaving(harness, rows)


def test_a_deleted_row_is_not_found(harness: Harness, rows: Rows) -> None:
    """FIND-02: a row deleted between the search and the click."""
    assert_a_deleted_row_is_not_found(harness, rows)


def test_the_tenant_predicate_and_the_tables_policy_each_hold_alone(harness: Harness, rows: Rows) -> None:
    """FIND-02, DB-06: two guards, each proven without the other."""
    assert_each_guard_holds_alone(harness, rows)


def test_titles_are_matched_the_kernels_one_way(harness: Harness, rows: Rows) -> None:
    """FIND-04: every word, any letter case, and the wildcards of LIKE are text."""
    assert_matches_titles_the_one_way(harness, rows)


def test_titles_that_begin_with_the_query_come_first_then_the_newest(harness: Harness, rows: Rows) -> None:
    """FIND-04."""
    assert_the_best_hits_come_first(harness, rows)


def test_the_read_is_the_callers_read_only_and_ends_within_two_seconds(
    harness: Harness, rows: Rows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIND-02, FIND-05: one transaction as ``app_api`` with the caller's context."""
    assert_reads_as_the_caller_read_only_within_two_seconds(harness, rows, monkeypatch)

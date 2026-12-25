"""The row format of projects (CSV-01, CSV-02): the rules every format keeps (``tests/row_format_rules.py``)."""

from __future__ import annotations

import pytest

from tests import row_format_rules as rules
from tests.conftest import Harness

pytestmark = pytest.mark.db


def add(harness: Harness, user: str, org: str | None, name: str) -> None:
    response = harness.client.post(f"{rules.base(org)}/projects", json={"name": name}, headers=harness.login(user))
    assert response.status_code == 201, response.text


PROJECTS = rules.Rows(
    kind="projects",
    column="name",
    listed="GET /api/v1/projects",
    created="POST /api/v1/projects",
    event="projects.created",
    add=add,
)


def test_the_format_asks_the_permissions_of_the_project_routes(harness: Harness) -> None:
    rules.assert_the_format_asks_what_the_routes_ask(harness, PROJECTS)


def test_an_export_holds_only_what_the_caller_may_list(harness: Harness) -> None:
    rules.assert_an_export_holds_only_what_the_caller_may_list(harness, PROJECTS)


def test_an_import_makes_each_row_with_the_create_of_projects(harness: Harness) -> None:
    rules.assert_an_import_makes_each_row_with_the_create(harness, PROJECTS)


def test_an_import_of_projects_that_fails_writes_nothing(harness: Harness) -> None:
    rules.assert_an_import_that_fails_writes_nothing(harness, PROJECTS)


def test_an_export_can_be_imported_again(harness: Harness) -> None:
    rules.assert_an_export_can_be_imported_again(harness, PROJECTS)

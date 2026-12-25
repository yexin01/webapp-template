"""CSV export over HTTP (CSV-01 to CSV-03, CSV-07): the formats a caller is offered, the file as a download, the next
file of a long list, kinds that are only exported, and the permissions a module may keep to some."""

from __future__ import annotations

import csv
import dataclasses
import io
import re
from collections.abc import Callable
from typing import Any

import pytest

from app.kernel.authorization import ADMIN_ONLY, Permission
from app.modules.import_export import service as import_export_service
from app.modules.projects.domain import PROJECT_DELETE
from tests import row_format_rules as rules
from tests.conftest import Harness
from tests.row_format_rules import ACME, ALICE, BOB

pytestmark = pytest.mark.db


def add(harness: Harness, name: str, user: str = ALICE, org: str | None = None) -> None:
    response = harness.client.post(f"{rules.base(org)}/projects", json={"name": name}, headers=harness.login(user))
    assert response.status_code == 201, response.text


def get(harness: Harness, path: str, user: str = ALICE) -> Any:
    return harness.client.get(path, headers=harness.login(user))


def rows_of(response: Any) -> list[dict[str, str]]:
    assert response.status_code == 200, response.text
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))


def next_of(response: Any) -> str | None:
    """The path of the next file, from the ``Link`` header."""
    if (link := response.headers.get("link")) is None:
        return None
    found = re.fullmatch(r'<([^>]+)>; rel="next"', link)
    assert found is not None, link
    return found[1]


def listed(harness: Harness, path: str, user: str = ALICE) -> dict[str, dict[str, Any]]:
    response = get(harness, path, user)
    assert response.status_code == 200, response.text
    return {entry["kind"]: entry for entry in response.json()["formats"]}


def test_the_formats_are_listed_with_their_columns_and_what_the_caller_may_do(harness: Harness) -> None:
    rules.people(harness)

    body = get(harness, "/api/v1/row-formats").json()

    assert (body["max_import_rows"], body["max_export_rows"]) == (1_000, 10_000)
    assert listed(harness, "/api/v1/row-formats")["projects"] == {
        "kind": "projects",
        "label": "Projects",
        "columns": [
            {"name": "name", "type": "string", "required": True, "exported_only": False},
            {"name": "id", "type": "string", "required": False, "exported_only": True},
            {"name": "created_at", "type": "datetime", "required": False, "exported_only": True},
        ],
        "can": {"export": True, "import": True},
    }
    assert listed(harness, f"/api/v1/orgs/{ACME}/row-formats")["projects"]["can"] == {"export": True, "import": True}


def test_an_export_is_a_file_to_save_never_a_page_to_show(harness: Harness) -> None:
    add(harness, "Apollo")

    response = get(harness, "/api/v1/exports/projects")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="projects-2026-06-01.csv"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert "link" not in response.headers
    assert response.content.startswith(b"\xef\xbb\xbfname,id,created_at\r\n")


def test_rows_are_in_the_order_of_the_list_and_a_formula_is_written_as_text(harness: Harness) -> None:
    for name in ['=HYPERLINK("x")', "+1", "-2", "@sum", "plain"]:
        add(harness, name)

    exported = rows_of(get(harness, "/api/v1/exports/projects"))
    items = get(harness, "/api/v1/projects").json()["items"]

    assert [row["id"] for row in exported] == [item["id"] for item in items]
    assert [row["name"] for row in exported] == ["plain", "'@sum", "'-2", "'+1", '\'=HYPERLINK("x")']


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_a_list_longer_than_a_file_is_split_and_each_file_links_to_the_next(
    make_harness: Callable[..., Harness], org: str | None
) -> None:
    harness = rules.people(make_harness({"import_export_max_export_rows": 2}))
    for place in range(5):
        add(harness, f"p{place}", org=org)

    path: str | None = f"{rules.base(org)}/exports/projects"
    files = []
    while path is not None:
        response = get(harness, path)
        files.append([row["name"] for row in rows_of(response)])
        path = next_of(response)
        assert path is None or path.startswith(f"{rules.base(org)}/exports/projects?cursor=")

    assert [len(found) for found in files] == [2, 2, 1]
    assert sorted(name for found in files for name in found) == ["p0", "p1", "p2", "p3", "p4"]


def test_a_row_deleted_between_two_files_loses_no_other_row(make_harness: Callable[..., Harness]) -> None:
    harness = make_harness({"import_export_max_export_rows": 2})
    for place in range(5):
        add(harness, f"p{place}")
    first = get(harness, "/api/v1/exports/projects")
    [kept, cursor_row] = rows_of(first)
    elsewhere = get(harness, "/api/v1/projects").json()["items"][3]

    for gone in (cursor_row["id"], elsewhere["id"]):  # the row the next file starts after, and one still to come
        deleted = harness.client.delete(f"/api/v1/projects/{gone}", headers=harness.login(ALICE))
        assert deleted.status_code == 204, deleted.text
    rest = []
    path = next_of(first)
    while path is not None:
        response = get(harness, path)
        rest += [row["name"] for row in rows_of(response)]
        path = next_of(response)

    every = {f"p{place}" for place in range(5)}
    assert sorted([kept["name"], cursor_row["name"], *rest]) == sorted(every - {elsewhere["name"]})


@pytest.mark.parametrize("kind", ["projects", "nothing"])
def test_a_cursor_that_is_not_one_is_refused_whatever_the_kind(harness: Harness, kind: str) -> None:
    refused = get(harness, f"/api/v1/exports/{kind}?cursor=abc")
    assert (refused.status_code, refused.json()["code"]) == (400, "INVALID_REQUEST")
    assert get(harness, f"/api/v1/exports/{kind}?cursor={'a' * 201}").status_code == 422


def test_a_kind_no_module_declares_is_not_found(harness: Harness) -> None:
    rules.people(harness)
    for org in (None, ACME):
        assert get(harness, f"{rules.base(org)}/exports/nothing").status_code == 404
        for action in ("/imports/nothing/check", "/imports/nothing"):
            response = harness.client.post(
                f"{rules.base(org)}{action}", json={"text": "name\r\nx\r\n"}, headers=harness.login(ALICE)
            )
            assert response.status_code == 404, response.text


def test_a_kind_without_a_create_is_exported_and_never_imported(harness: Harness) -> None:
    projects = rules.format_of(harness, "projects")
    archive = dataclasses.replace(projects, kind="archive", create_permission=None, check=None, create=None)
    harness.container.import_export.formats.register([archive])
    add(harness, "Apollo")

    assert [row["name"] for row in rows_of(get(harness, "/api/v1/exports/archive"))] == ["Apollo"]
    for action in ("/imports/archive/check", "/imports/archive"):
        response = harness.client.post(f"/api/v1{action}", json={"text": "name\r\nx\r\n"}, headers=harness.login(ALICE))
        assert response.status_code == 404, response.text
    assert listed(harness, "/api/v1/row-formats")["archive"]["can"] == {"export": True, "import": False}


def test_who_may_create_no_row_imports_none_and_checks_none(harness: Harness) -> None:
    rules.people(harness)
    projects = rules.format_of(harness, "projects")
    # Creating a restricted row asks what only admins hold (a project's deletion, here).
    restricted = dataclasses.replace(projects, kind="restricted", create_permission=PROJECT_DELETE)
    harness.container.import_export.formats.register([restricted])
    alone = harness.client.post(f"/api/v1/orgs/{ACME}/projects", json={"name": "x"}, headers=harness.login(ALICE))
    refusal = harness.client.delete(
        f"/api/v1/orgs/{ACME}/projects/{alone.json()['id']}", headers=harness.login(ALICE)
    ).json()
    assert refusal["code"] == "FORBIDDEN"

    for action in ("/imports/restricted/check", "/imports/restricted"):
        response = harness.client.post(
            f"/api/v1/orgs/{ACME}{action}", json={"text": "name\r\nnew\r\n"}, headers=harness.login(ALICE)
        )
        assert response.status_code == 403, response.text
        assert (response.json()["code"], response.json()["detail"]) == (refusal["code"], refusal["detail"])

    assert [row["name"] for row in rules.export(harness, "restricted", ALICE, ACME)] == ["x"]
    path = f"/api/v1/orgs/{ACME}/row-formats"
    assert listed(harness, path, ALICE)["restricted"]["can"] == {"export": True, "import": False}
    assert listed(harness, path, BOB)["restricted"]["can"] == {"export": True, "import": True}
    assert rules.imported(harness, "restricted", BOB, ACME, "name\r\nnew\r\n").status_code == 201


def test_an_app_may_keep_exports_to_admins(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    rules.people(harness)
    admins = Permission("rows:export", personal=True, org_roles=ADMIN_ONLY)
    monkeypatch.setattr(import_export_service, "ROWS_EXPORT", admins)

    refused = get(harness, f"/api/v1/orgs/{ACME}/exports/projects", ALICE)
    allowed = get(harness, f"/api/v1/orgs/{ACME}/exports/projects", BOB)

    assert (refused.status_code, refused.json()["code"]) == (403, "FORBIDDEN")
    assert allowed.status_code == 200, allowed.text
    path = f"/api/v1/orgs/{ACME}/row-formats"
    assert listed(harness, path, ALICE)["projects"]["can"] == {"export": False, "import": True}
    assert listed(harness, path, BOB)["projects"]["can"] == {"export": True, "import": True}
    assert get(harness, "/api/v1/exports/projects", ALICE).status_code == 200  # their own rows stay theirs

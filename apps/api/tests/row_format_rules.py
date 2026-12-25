"""Rules every row format keeps (CSV-01, CSV-02, CSV-05): an export holds what the caller may list in the context it
was asked in and nothing else, an import makes each row with the module's create and writes every row or none, and the
format asks exactly the permissions of the module's list and create routes.

Call them for each format from its module's test (``tests/integration/test_import_export_projects.py`` for the core's;
a module made by ``pnpm new:module`` gets its own). ``Rows`` says how the test makes rows of that kind.
"""

from __future__ import annotations

import csv
import dataclasses
import io
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.bootstrap import declarations
from app.kernel.errors import ConflictError
from app.kernel.row_formats import RowFormat
from app.kernel.tenancy import Role, TenantContext
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query

ALICE, BOB = "user_alice", "user_bob"
ACME, GLOBEX = "org_acme", "org_globex"


@dataclass(frozen=True)
class Rows:
    """How a test makes rows of one kind, as their users do, and what the format says of them.

    ``add(harness, user, org, name)`` creates a row whose ``column`` is ``name``, for ``user``, personal or in the
    Clerk organization ``org``, through the module's create route. ``column`` is a column an import reads.
    ``listed`` and ``created`` are the module's list and create routes in the personal context, as
    ``GET /api/v1/projects``. ``event`` is the type of the event one create records, or None.
    """

    kind: str
    column: str
    listed: str
    created: str
    event: str | None
    add: Callable[[Harness, str, str | None, str], None]


def people(harness: Harness) -> Harness:
    """Alice belongs to Acme and to Globex, Bob to Acme only."""
    harness.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER), ExternalMembership(GLOBEX, Role.ADMIN)])
    harness.directory.set(BOB, [ExternalMembership(ACME, Role.ADMIN)])
    return harness


def format_of(harness: Harness, kind: str) -> RowFormat:
    declared = harness.container.import_export.formats.get(kind)
    assert declared is not None, f"no row format of kind {kind!r}"
    return declared


def base(org: str | None) -> str:
    return "/api/v1" if org is None else f"/api/v1/orgs/{org}"


def exported(harness: Harness, kind: str, user: str, org: str | None = None) -> str:
    """The file ``user`` gets, in the personal context or in ``org``."""
    response = harness.client.get(f"{base(org)}/exports/{kind}", headers=harness.login(user))
    assert response.status_code == 200, response.text
    return response.content.decode("utf-8")


def export(harness: Harness, kind: str, user: str, org: str | None = None) -> list[dict[str, str]]:
    """The rows of that file."""
    text = exported(harness, kind, user, org).removeprefix("\ufeff")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def imported(harness: Harness, kind: str, user: str, org: str | None, text: str) -> Any:
    return harness.client.post(f"{base(org)}/imports/{kind}", json={"text": text}, headers=harness.login(user))


def events_of(harness: Harness, event: str) -> int:
    sql = "SELECT count(*) FROM app.outbox WHERE event_type = %s"
    return int(superuser_query(harness.database_url, sql, (event,))[0][0])


def assert_the_format_asks_what_the_routes_ask(harness: Harness, rows: Rows) -> None:
    declared = dict(declarations(harness.container.contributions()))
    found = format_of(harness, rows.kind)

    assert found.read_permission == declared[rows.listed]
    assert found.create_permission == declared[rows.created]


def assert_an_export_holds_only_what_the_caller_may_list(harness: Harness, rows: Rows) -> None:
    people(harness)
    rows.add(harness, ALICE, None, "alice personal")
    rows.add(harness, ALICE, ACME, "alice in acme")
    rows.add(harness, ALICE, GLOBEX, "alice in globex")
    rows.add(harness, BOB, None, "bob personal")

    def names(user: str, org: str | None) -> list[str]:
        return [row[rows.column] for row in export(harness, rows.kind, user, org)]

    assert names(ALICE, None) == ["alice personal"]
    assert names(BOB, None) == ["bob personal"]
    assert names(BOB, ACME) == ["alice in acme"]  # the organization's, whoever made it
    assert names(ALICE, GLOBEX) == ["alice in globex"]
    refused = harness.client.get(f"{base(GLOBEX)}/exports/{rows.kind}", headers=harness.login(BOB))
    assert refused.status_code == 404, refused.text


def assert_an_import_makes_each_row_with_the_create(harness: Harness, rows: Rows) -> None:
    """Bob, an admin of Acme, imports into it (an app may keep imports to admins) the export of two rows of his own, so
    that a kind with more required columns has them all."""
    people(harness)
    for name in ("first", "second"):
        rows.add(harness, BOB, None, name)
    file = exported(harness, rows.kind, BOB)
    before = events_of(harness, rows.event) if rows.event else 0

    response = imported(harness, rows.kind, BOB, ACME, file)

    assert response.status_code == 201, response.text
    assert response.json() == {"kind": rows.kind, "created": 2}

    def names(org: str | None) -> list[str]:
        return sorted(row[rows.column] for row in export(harness, rows.kind, BOB, org))

    assert names(ACME) == ["first", "second"]
    assert names(None) == ["first", "second"]  # the two it was made of, and no more
    # Nobody checks a file for, or imports into, an organization they are not in: Bob is not in Globex.
    for path in (f"{base(GLOBEX)}/imports/{rows.kind}", f"{base(GLOBEX)}/imports/{rows.kind}/check"):
        outsider = harness.client.post(path, json={"text": file}, headers=harness.login(BOB))
        assert outsider.status_code == 404, outsider.text
    assert export(harness, rows.kind, ALICE, GLOBEX) == []
    if rows.event:
        assert events_of(harness, rows.event) - before == 2  # one for each row, as one create records


def assert_an_import_that_fails_writes_nothing(harness: Harness, rows: Rows) -> None:
    """The create writes through the request's transaction, so a row refused while writing undoes the rows before it.
    A create that commits, or that writes on a connection of its own, leaves them."""
    people(harness)
    for name in ("first", "second", "third"):
        rows.add(harness, BOB, None, name)
    declared = format_of(harness, rows.kind)
    made: list[object] = []

    def refuses_the_third(ctx: TenantContext, values: Mapping[str, Any]) -> object:
        if len(made) == 2:
            raise ConflictError("The third row is refused here.")
        assert declared.create is not None
        made.append(declared.create(ctx, values))
        return made[-1]

    refusing = dataclasses.replace(declared, kind="refusing", create=refuses_the_third)
    harness.container.import_export.formats.register([refusing])
    before = events_of(harness, rows.event) if rows.event else 0

    response = imported(harness, "refusing", BOB, ACME, exported(harness, rows.kind, BOB))

    assert response.status_code == 409, response.text
    assert len(made) == 2  # two rows were made before the third was refused
    assert export(harness, rows.kind, BOB, ACME) == []
    if rows.event:
        assert events_of(harness, rows.event) == before


def assert_an_export_can_be_imported_again(harness: Harness, rows: Rows) -> None:
    """What an export holds, an import of it makes again, formulas and quotes included."""
    people(harness)
    names = ["=2+2", '"quoted", and; more', "plain"]
    for name in names:
        rows.add(harness, ALICE, None, name)
    again = imported(harness, rows.kind, BOB, ACME, exported(harness, rows.kind, ALICE))

    assert again.status_code == 201, again.text
    assert sorted(row[rows.column] for row in export(harness, rows.kind, BOB, ACME)) == sorted(
        row[rows.column] for row in export(harness, rows.kind, ALICE, None)
    )

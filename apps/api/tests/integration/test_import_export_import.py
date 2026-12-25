"""CSV check and import over HTTP (CSV-04 to CSV-06): a check writes nothing, an import makes every row or none, a
caller removed meanwhile gets nothing, one Idempotency-Key makes one import, and the bounds hold."""

from __future__ import annotations

import dataclasses
import json
import threading
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from app.kernel.errors import ConflictError, InvalidRequestError
from app.kernel.http.idempotency import HEADER, REPLAYED_HEADER
from app.kernel.row_formats import MAX_COLUMNS
from app.kernel.tenancy import Role, TenantContext
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import MAX_NAME_LENGTH, PROJECT_DELETE, clean_name
from tests import row_format_rules as rules
from tests.conftest import Harness, superuser_query
from tests.idempotency import key_in_flight, key_scope
from tests.lock_waits import wait_for_lock_wait
from tests.membership_races import DOWNGRADE, REMOVE, change_after_resolution
from tests.row_format_rules import ACME, ALICE, BOB

pytestmark = pytest.mark.db

KEY = "0b7f3a2e-import-export-0001"


def send(harness: Harness, path: str, text: str, headers: dict[str, str] | None = None, org: str | None = None) -> Any:
    return harness.client.post(
        f"{rules.base(org)}{path}", json={"text": text}, headers={**harness.login(ALICE), **(headers or {})}
    )


def check(harness: Harness, text: str, kind: str = "projects", org: str | None = None) -> Any:
    return send(harness, f"/imports/{kind}/check", text, org=org)


def imported(
    harness: Harness, text: str, kind: str = "projects", org: str | None = None, key: str | None = None
) -> Any:
    return send(harness, f"/imports/{kind}", text, headers={HEADER: key} if key else None, org=org)


def projects(harness: Harness) -> int:
    return int(superuser_query(harness.database_url, "SELECT count(*) FROM app.projects")[0][0])


def events(harness: Harness) -> int:
    return rules.events_of(harness, "projects.created")


def wrapped(harness: Harness, kind: str, before: Callable[[Mapping[str, Any]], object]) -> None:
    """A format of ``kind`` whose create is the projects one, with ``before`` run first on each row."""
    found = rules.format_of(harness, "projects")
    real = found.create
    assert real is not None

    def create(ctx: TenantContext, values: Mapping[str, Any]) -> object:
        before(values)
        return real(ctx, values)

    harness.container.import_export.formats.register([dataclasses.replace(found, kind=kind, create=create)])


def refusal_of(name: str) -> str:
    """What the create says of ``name``, which it refuses."""
    with pytest.raises(InvalidRequestError) as refused:
        clean_name(name)
    return refused.value.public_message


# ------------------------------------------------------------------------------------------------------------- check


def test_a_check_counts_the_rows_and_names_what_is_wrong_writing_nothing(harness: Harness) -> None:
    response = check(harness, f"Name,Colour\r\nfine,red\r\n\r\n , \r\n{'x' * 121},blue\r\n")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "rows": 2,
        "delimiter": ",",
        "columns_ignored": ["colour"],
        "error_count": 1,
        "errors": [{"row": 5, "column": None, "message": refusal_of("x" * 121)}],
    }
    assert (projects(harness), events(harness)) == (0, 0)


def test_a_check_reads_a_semicolon_file_with_a_byte_order_mark(harness: Harness) -> None:
    response = check(harness, "\ufeffid;name\r\n7;A, B; C\r\n")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["delimiter"], body["columns_ignored"]) == (";", ["id"])
    assert [(e["row"], e["message"]) for e in body["errors"]] == [
        (2, "This row has more cells than the header has names.")
    ]


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_a_table_written_with_its_index_is_split_by_its_tabs(harness: Harness, org: str | None) -> None:
    """The first name of its header is empty, so the file begins with the tab that separates it."""
    rules.people(harness)

    response = imported(harness, "\tname\r\n0\tApollo\r\n1\tVega\r\n", org=org)

    assert response.status_code == 201, response.text
    assert response.json() == {"kind": "projects", "created": 2}
    made = superuser_query(harness.database_url, "SELECT name FROM app.projects ORDER BY name")
    assert [name for (name,) in made] == ["Apollo", "Vega"]


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_rows_are_numbered_from_the_first_line_of_the_file_that_was_sent(harness: Harness, org: str | None) -> None:
    rules.people(harness)

    response = check(harness, "\r\n\r\nname,colour\r\n,red\r\n", org=org)

    assert response.status_code == 200, response.text
    assert response.json()["errors"] == [{"row": 4, "column": "name", "message": "A value is required."}]


def test_a_file_that_holds_nul_is_refused(harness: Harness) -> None:
    for path in ("/imports/projects/check", "/imports/projects"):
        refused = send(harness, path, "name\r\nApo\x00llo\r\n")

        assert (refused.status_code, refused.json()["code"]) == (422, "VALIDATION_FAILED"), refused.text
    assert projects(harness) == 0


def test_more_rows_than_an_import_takes_are_refused(make_harness: Callable[..., Harness]) -> None:
    harness = make_harness({"import_export_max_import_rows": 3})
    text = "name\r\na\r\nb\r\nc\r\nd\r\n"

    assert check(harness, text).json()["errors"] == [
        {"row": 5, "column": None, "message": "The file has more than 3 rows: import it in parts."}
    ]
    refused = imported(harness, text)

    assert (refused.status_code, refused.json()["code"]) == (400, "INVALID_REQUEST")
    assert (projects(harness), events(harness)) == (0, 0)


def test_a_file_over_the_request_s_bytes_is_refused(harness: Harness) -> None:
    for path in ("/imports/projects/check", "/imports/projects"):
        assert send(harness, path, "name\r\n" + "x" * 1_000_000).status_code == 413
    assert projects(harness) == 0


def test_the_largest_file_an_import_takes_is_checked_and_imported(harness: Harness) -> None:
    """SEC-09: the most rows, the most columns and names at their bound, in a body of exactly the most bytes."""
    others = [f"c{place}" for place in range(1, MAX_COLUMNS)]
    names = [f"{number:04d}".ljust(MAX_NAME_LENGTH, "x") for number in range(1_000)]

    def body(filler: list[int]) -> bytes:
        rows = [[name, "y" * size, *[""] * (MAX_COLUMNS - 2)] for name, size in zip(names, filler, strict=True)]
        text = "".join(",".join(row) + "\r\n" for row in [["name", *others], *rows])
        return json.dumps({"text": text}).encode()

    # The first column that is not read holds what is left of the bytes: each letter of it is one byte of the body.
    limit = harness.container.settings.max_request_body_bytes
    spare = limit - len(body([0] * len(names)))
    largest = body([spare // len(names) + (number < spare % len(names)) for number in range(len(names))])
    assert len(largest) == limit

    headers = {**harness.login(ALICE), "Content-Type": "application/json"}
    checked = harness.client.post(f"{rules.base(None)}/imports/projects/check", content=largest, headers=headers)
    assert checked.status_code == 200, checked.text
    assert (checked.json()["rows"], checked.json()["error_count"]) == (1_000, 0)
    assert checked.json()["columns_ignored"] == others
    made = harness.client.post(f"{rules.base(None)}/imports/projects", content=largest, headers=headers)
    assert made.status_code == 201, made.text
    assert made.json() == {"kind": "projects", "created": 1_000}
    assert (projects(harness), events(harness)) == (1_000, 1_000)


# ------------------------------------------------------------------------------------------------------------ import


def test_an_import_answers_what_it_made(harness: Harness) -> None:
    response = imported(harness, "name\r\nApollo\r\nVega\r\n")

    assert (response.status_code, response.json()) == (201, {"kind": "projects", "created": 2})
    assert (projects(harness), events(harness)) == (2, 2)


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_a_file_with_an_error_imports_nothing_and_says_how_many_it_has(harness: Harness, org: str | None) -> None:
    rules.people(harness)

    refused = imported(harness, f'name\r\nfine\r\n{"x" * 121}\r\n\r\n""\r\n', org=org)

    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == "The file has 1 error: check it to see them."
    assert (projects(harness), events(harness)) == (0, 0)


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_a_body_that_cannot_be_read_is_refused(harness: Harness, org: str | None) -> None:
    rules.people(harness)
    headers = {**harness.login(ALICE), "Content-Type": "application/json"}

    for path in ("/imports/projects/check", "/imports/projects"):
        refused = harness.client.post(
            f"{rules.base(org)}{path}", content=b'{"text": "name\\r\\n\xff"}', headers=headers
        )
        assert (refused.status_code, refused.json()["code"]) == (400, "INVALID_REQUEST"), refused.text
    assert projects(harness) == 0


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_a_row_refused_while_it_is_written_undoes_every_row(harness: Harness, org: str | None) -> None:
    rules.people(harness)

    def refuse(values: Mapping[str, Any]) -> None:
        if values["name"] == "row 700":
            raise ConflictError("A project of that name exists.")

    wrapped(harness, "fragile", refuse)
    text = "name\r\n" + "".join(f"row {number}\r\n" for number in range(2, 1001))

    refused = imported(harness, text, "fragile", org)

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert (body["code"], body["detail"]) == ("CONFLICT", "Row 700: A project of that name exists.")
    assert (projects(harness), events(harness)) == (0, 0)
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.audit_log") == [(0,)]


def test_a_create_that_commits_early_fails_the_import_and_writes_nothing(harness: Harness) -> None:
    def release(values: Mapping[str, Any]) -> None:
        if values["name"] == "second":
            harness.container.kernel.store.release()  # what a create does before a slow call to a provider

    wrapped(harness, "hasty", release)

    failed = imported(harness, "name\r\nfirst\r\nsecond\r\n", "hasty")

    assert failed.status_code == 500, failed.text
    assert (projects(harness), events(harness)) == (0, 0)


# ------------------------------------------------------------------------------------------- a membership that changes


def test_a_caller_removed_after_the_request_resolved_them_imports_nothing(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    rules.people(harness)
    change_after_resolution(harness, monkeypatch, REMOVE)

    refused = imported(harness, "name\r\nfirst\r\nsecond\r\n", org=ACME)

    assert (refused.status_code, refused.json()["code"]) == (404, "NOT_FOUND")
    assert (projects(harness), events(harness)) == (0, 0)


def test_a_removal_that_arrives_between_two_rows_waits_for_the_whole_import(harness: Harness) -> None:
    """The first row locks the membership until the import commits, so no row is written without it."""
    rules.people(harness)
    ctx = harness.context(ALICE, ACME)
    removal = threading.Thread(target=superuser_query, args=(harness.database_url, REMOVE, (ctx.org_id, ctx.user_id)))
    waited = []

    def remove_before_the_second(values: Mapping[str, Any]) -> None:
        if values["name"] == "second":
            removal.start()
            wait_for_lock_wait(harness.database_url)
            waited.append(removal.is_alive())

    wrapped(harness, "raced", remove_before_the_second)

    response = imported(harness, "name\r\nfirst\r\nsecond\r\nthird\r\n", "raced", ACME)
    removal.join(10)

    assert response.status_code == 201, response.text
    assert waited == [True]
    assert not removal.is_alive()
    assert projects(harness) == 3


def test_a_permission_lost_between_the_check_and_the_import_imports_nothing(harness: Harness) -> None:
    rules.people(harness)
    found = rules.format_of(harness, "projects")
    # Creating a restricted row asks what only admins hold (a project's deletion, here).
    harness.container.import_export.formats.register(
        [dataclasses.replace(found, kind="restricted", create_permission=PROJECT_DELETE)]
    )
    text, path = {"text": "name\r\nApollo\r\n"}, f"{rules.base(ACME)}/imports/restricted"
    assert harness.client.post(f"{path}/check", json=text, headers=harness.login(BOB)).status_code == 200

    ctx = harness.context(BOB, ACME)
    superuser_query(harness.database_url, DOWNGRADE, (ctx.org_id, ctx.user_id))
    harness.directory.set(BOB, [ExternalMembership(ACME, Role.MEMBER)])
    refused = harness.client.post(path, json=text, headers=harness.login(BOB))

    assert (refused.status_code, refused.json()["code"]) == (403, "FORBIDDEN"), refused.text
    assert (projects(harness), events(harness)) == (0, 0)


# ------------------------------------------------------------------------------------------------------- one effect


def test_one_key_imports_a_file_once(harness: Harness) -> None:
    text = "name\r\nApollo\r\n"

    first = imported(harness, text, key=KEY)
    again = imported(harness, text, key=KEY)

    assert (first.status_code, first.headers.get(REPLAYED_HEADER)) == (201, None)
    assert (again.status_code, again.headers.get(REPLAYED_HEADER)) == (201, "true")
    assert again.content == first.content
    assert (projects(harness), events(harness)) == (1, 1)


def test_the_same_file_sent_twice_at_once_with_one_key_is_imported_once(harness: Harness) -> None:
    inside, go_on = threading.Event(), threading.Event()

    def hold(values: Mapping[str, Any]) -> None:
        inside.set()
        assert go_on.wait(10), "the test never let the first import go on"

    wrapped(harness, "held", hold)
    # The user is known before either import: a first request writes them, and a second one would wait for it.
    assert check(harness, "name\r\nx\r\n").status_code == 200
    outcomes: list[Any] = []
    first = threading.Thread(target=lambda: outcomes.append(imported(harness, "name\r\nApollo\r\n", "held", key=KEY)))
    first.start()
    try:
        assert inside.wait(10), "the first import never reached its create"
        second = imported(harness, "name\r\nApollo\r\n", "held", key=KEY)
    finally:
        go_on.set()
        first.join(20)

    assert not first.is_alive()
    assert (second.status_code, second.json()["code"]) == (409, "IDEMPOTENCY_KEY_IN_USE")
    [made] = outcomes
    assert made.status_code == 201, made.text
    assert projects(harness) == 1


def test_a_key_still_in_flight_is_refused_and_runs_once_it_is_free(harness: Harness) -> None:
    rules.people(harness)
    assert check(harness, "name\r\nx\r\n").status_code == 200  # the user exists from here on
    scope = key_scope(harness.database_url, user=ALICE, route="/imports/{kind}", key=KEY)
    with key_in_flight(harness.database_url, scope):
        busy = imported(harness, "name\r\nApollo\r\n", key=KEY)

    assert (busy.status_code, busy.json()["code"]) == (409, "IDEMPOTENCY_KEY_IN_USE")
    assert projects(harness) == 0
    assert imported(harness, "name\r\nApollo\r\n", key=KEY).status_code == 201


def test_without_a_key_the_same_file_is_imported_each_time_it_is_sent(harness: Harness) -> None:
    for _ in range(2):
        assert imported(harness, "name\r\nApollo\r\n").status_code == 201

    assert projects(harness) == 2


# ------------------------------------------------------------------------------------------------------------ limits


def test_the_eleventh_import_of_an_hour_is_refused_before_its_file_is_read(harness: Harness) -> None:
    for number in range(10):
        assert imported(harness, f"name\r\np{number}\r\n").status_code == 201

    refused = imported(harness, "no such header\r\n")  # would be a 400 if the file were read

    assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED")
    assert 0 < int(refused.headers["retry-after"]) <= 3600
    assert projects(harness) == 10


def test_an_import_that_is_undone_still_counts(make_harness: Callable[..., Harness]) -> None:
    """The count is committed apart from the rows: an import refused while writing, after it made rows that were then
    undone, has used its turn all the same."""
    harness = make_harness({"import_export_imports_per_user_per_hour": 1})

    def refuse(values: Mapping[str, Any]) -> None:
        if values["name"] == "second":
            raise ConflictError("A project of that name exists.")

    wrapped(harness, "fragile", refuse)

    assert imported(harness, "name\r\nfirst\r\nsecond\r\n", "fragile").status_code == 409
    again = imported(harness, "name\r\nfirst\r\n")

    assert again.status_code == 429, again.text
    assert projects(harness) == 0


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
@pytest.mark.parametrize(
    ("setting", "action"),
    [("import_export_checks_per_user_per_minute", "check"), ("import_export_exports_per_user_per_minute", "export")],
)
def test_checks_and_exports_have_limits_of_their_own(
    make_harness: Callable[..., Harness], setting: str, action: str, org: str | None
) -> None:
    harness = rules.people(make_harness({setting: 1}))

    def once() -> Any:
        if action == "check":
            return check(harness, "name\r\nx\r\n", org=org)
        return harness.client.get(f"{rules.base(org)}/exports/projects", headers=harness.login(ALICE))

    assert once().status_code == 200
    refused = once()

    assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED")
    assert 0 < int(refused.headers["retry-after"]) <= 60
    assert imported(harness, "name\r\nx\r\n", org=org).status_code == 201  # another limit's

"""What the import and export use cases do with a module's format (CSV-02, CSV-05, CSV-06), with fakes: the pages an
export reads, the files it cuts, the limits, the places, and an import that makes every row or none. The routes and
the database are in tests/integration/test_import_export_*.py."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission
from app.kernel.errors import (
    ForbiddenError,
    InvalidRequestError,
    NotFoundError,
    RateLimitedError,
)
from app.kernel.pagination import PageCursor
from app.kernel.row_formats import Column, Row, RowFormat, RowFormats
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.import_export import service as import_export_service
from app.modules.import_export.service import ImportExportService

THING_READ = Permission("things:read", personal=True, org_roles=ALL_ROLES)
THING_CREATE = Permission("things:create", personal=True, org_roles=ADMIN_ONLY)
USER = UUID("00000000-0000-4000-8000-000000000001")
ORG = UUID("00000000-0000-4000-8000-000000000002")
NOW = datetime(2026, 12, 25, 23, 30, tzinfo=UTC)


def personal() -> TenantContext:
    return TenantContext(user_id=USER, external_user_id="user_a", kind=ContextKind.PERSONAL)


def member() -> TenantContext:
    return TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, "org_a", Role.MEMBER)


@dataclass
class Things:
    """A module of rows, newest first as a list is: its pages, checks and creates, each recorded."""

    names: list[str] = field(default_factory=list)
    most_per_page: int = 1_000
    more_than_asked: int = 0
    asked: list[tuple[int, PageCursor | None]] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    refusals: dict[str, Exception] = field(default_factory=dict)
    read: Permission = THING_READ

    def row(self, place: int) -> Row:
        return Row({"name": self.names[place]}, PageCursor(NOW - timedelta(seconds=place), UUID(int=place + 1)))

    def page(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> Sequence[Row]:
        self.asked.append((limit, after))
        start = 0 if after is None else after.id.int
        count = min(limit, self.most_per_page) + self.more_than_asked
        return [self.row(place) for place in range(start, min(start + count, len(self.names)))]

    def check(self, values: Mapping[str, Any]) -> None:
        self.checked.append(values["name"])
        if values["name"] == "bad":
            raise InvalidRequestError("A thing is never bad.")

    def create(self, ctx: TenantContext, values: Mapping[str, Any]) -> None:
        if refused := self.refusals.get(values["name"]):
            raise refused
        self.created.append(values["name"])

    def format(self, kind: str = "things", create: bool = True) -> RowFormat:
        return RowFormat(
            kind=kind,
            label="Things",
            columns=(Column("name", "string", required=True),),
            read_permission=self.read,
            page=self.page,
            create_permission=THING_CREATE if create else None,
            check=self.check if create else None,
            create=self.create if create else None,
        )


@dataclass
class Writes:
    """The all-or-none block of an import: what it saw leave it."""

    entered: int = 0
    failed: list[BaseException] = field(default_factory=list)

    @contextmanager
    def every_row_or_none(self, ctx: TenantContext) -> Iterator[None]:
        self.entered += 1
        try:
            yield
        except BaseException as exc:
            self.failed.append(exc)
            raise


@dataclass
class Limiter:
    refused: str = ""  # a bucket prefix that is over its limit
    hits: list[tuple[str, int, int]] = field(default_factory=list)

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.hits.append((bucket, limit, window_seconds))
        if self.refused and bucket.startswith(self.refused):
            raise RateLimitedError(retry_after_seconds=30)


class Clock:
    def now(self) -> datetime:
        return NOW


def made(
    things: Things, *, writes: Writes | None = None, limiter: Limiter | None = None, **limits: int
) -> ImportExportService:
    formats = RowFormats()
    formats.register([things.format(), things.format("readonly", create=False)])
    given = {
        "max_import_rows": 1_000,
        "max_export_rows": 10_000,
        "imports_per_user_per_hour": 10,
        "checks_per_user_per_minute": 20,
        "exports_per_user_per_minute": 6,
        "max_concurrent_runs": 2,
        **limits,
    }
    return ImportExportService(formats, writes or Writes(), limiter or Limiter(), Clock(), **given)  # type: ignore[arg-type]


def names_of(content: bytes) -> list[str]:
    return [row["name"] for row in csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))]


# ----------------------------------------------------------------------------------------------------- what is usable


def test_a_format_is_listed_with_what_the_caller_may_do() -> None:
    service = made(Things())

    def usable(ctx: TenantContext) -> list[tuple[str, bool, bool]]:
        return [(u.format.kind, u.can_export, u.can_import) for u in service.usable(ctx)]

    assert usable(personal()) == [("things", True, True), ("readonly", True, False)]
    assert usable(member()) == [("things", True, False), ("readonly", True, False)]  # creating is for admins


# ------------------------------------------------------------------------------------------------------------- export


def test_an_export_names_its_file_by_the_kind_and_the_day() -> None:
    exported = made(Things(["a"])).export(personal(), "things", None)

    assert exported.name == "things-2026-12-25.csv"
    assert exported.next is None
    assert names_of(exported.content) == ["a"]


@pytest.mark.parametrize(("most_per_page", "more_than_asked"), [(1_000, 0), (1, 0), (3, 0), (1_000, 2)], ids=repr)
def test_every_row_is_read_whatever_the_pages_of_the_module_hold(most_per_page: int, more_than_asked: int) -> None:
    things = Things([f"t{i}" for i in range(250)], most_per_page=most_per_page, more_than_asked=more_than_asked)

    exported = made(things).export(personal(), "things", None)

    assert names_of(exported.content) == things.names
    assert exported.next is None
    assert all(1 <= limit <= 100 for limit, _ in things.asked)  # the list's own page size at most


def test_a_list_longer_than_a_file_is_cut_and_the_next_file_starts_after_its_last_row() -> None:
    things = Things([f"t{i}" for i in range(5)])
    service = made(things, max_export_rows=2)

    files, after = [], None
    while True:
        exported = service.export(personal(), "things", after)
        files.append(names_of(exported.content))
        if exported.next is None:
            break
        after = exported.next

    assert files == [["t0", "t1"], ["t2", "t3"], ["t4"]]


def test_a_list_of_exactly_a_file_s_rows_has_no_next_file() -> None:
    exported = made(Things(["a", "b"]), max_export_rows=2).export(personal(), "things", None)

    assert names_of(exported.content) == ["a", "b"]
    assert exported.next is None


def test_a_file_full_of_bytes_is_cut_after_its_last_whole_row(monkeypatch: pytest.MonkeyPatch) -> None:
    header, row = len("\ufeffname\r\n".encode()), len('"t0"\r\n')
    monkeypatch.setattr(import_export_service, "MAX_EXPORT_BYTES", header + 2 * row)
    service = made(Things(["t0", "t1", "t2"]))

    first = service.export(personal(), "things", None)
    second = service.export(personal(), "things", first.next)

    assert (names_of(first.content), names_of(second.content), second.next) == (["t0", "t1"], ["t2"], None)


def test_an_export_of_nothing_is_the_header() -> None:
    exported = made(Things()).export(personal(), "things", None)

    assert exported.content == "\ufeffname\r\n".encode()
    assert exported.next is None


# ------------------------------------------------------------------------------------------------------ check, import


def test_a_check_reads_the_file_and_creates_nothing() -> None:
    things, writes = Things(), Writes()

    reading = made(things, writes=writes).check(personal(), "things", "name\ngood\nbad\n")

    assert (reading.rows, reading.error_count) == (2, 1)
    assert [(e.row, e.message) for e in reading.errors] == [(3, "A thing is never bad.")]
    assert (things.created, writes.entered) == ([], 0)


def test_an_import_creates_every_row_in_order_in_one_block() -> None:
    things, writes = Things(), Writes()

    created = made(things, writes=writes).import_rows(personal(), "things", "name\na\nb\nc\n")

    assert (created, things.created, writes.entered, writes.failed) == (3, ["a", "b", "c"], 1, [])


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("name\nbad\ngood\n", "The file has 1 error: check it to see them."),
        ("name\nbad\nbad\n", "The file has 2 errors: check it to see them."),
        ("", "The file has 1 error: check it to see them."),
    ],
    ids=repr,
)
def test_an_import_of_a_file_with_an_error_creates_nothing(text: str, message: str) -> None:
    things, writes = Things(), Writes()

    with pytest.raises(InvalidRequestError) as refused:
        made(things, writes=writes).import_rows(personal(), "things", text)

    assert refused.value.public_message == message
    assert (things.created, writes.entered) == ([], 0)


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (InvalidRequestError("That name is taken."), 400, "INVALID_REQUEST"),
        (ForbiddenError(), 403, "FORBIDDEN"),
        (NotFoundError(), 404, "NOT_FOUND"),
        (RateLimitedError(retry_after_seconds=42), 429, "RATE_LIMITED"),
    ],
    ids=repr,
)
def test_a_row_the_create_refuses_is_named_in_the_refusal_and_undoes_the_import(
    error: Exception, status: int, code: str
) -> None:
    things, writes = Things(refusals={"c": error}), Writes()

    with pytest.raises(type(error)) as refused:
        made(things, writes=writes).import_rows(personal(), "things", "name\na\nb\n\nc\nd\n")

    raised = refused.value
    assert (raised.status, raised.code, raised.public_message) == (status, code, f"Row 5: {error.public_message}")
    assert str(raised) == raised.public_message
    assert things.created == ["a", "b"]  # inside the block, which undoes them
    assert writes.failed == [raised]
    assert raised is not error  # the module's own error object stays as it was
    assert not error.public_message.startswith("Row")
    if isinstance(raised, RateLimitedError):
        assert raised.retry_after_seconds == 42


def test_a_kind_that_is_only_exported_cannot_be_checked_or_imported() -> None:
    service = made(Things())

    for act in (service.check, service.import_rows):
        with pytest.raises(NotFoundError):
            act(personal(), "readonly", "name\na\n")
    assert service.export(personal(), "readonly", None).content


def test_an_unknown_kind_is_not_found() -> None:
    service = made(Things())

    with pytest.raises(NotFoundError):
        service.export(personal(), "nothing", None)
    with pytest.raises(NotFoundError):
        service.check(personal(), "nothing", "name\na\n")
    with pytest.raises(NotFoundError):
        service.import_rows(personal(), "nothing", "name\na\n")


@pytest.mark.parametrize("permission", ["ROWS_IMPORT", "create"])
def test_who_may_not_create_one_row_cannot_import_or_check(permission: str, monkeypatch: pytest.MonkeyPatch) -> None:
    things, writes = Things(), Writes()
    if permission == "ROWS_IMPORT":
        restricted = Permission("rows:import", personal=True, org_roles=ADMIN_ONLY)
        monkeypatch.setattr(import_export_service, "ROWS_IMPORT", restricted)
    service = made(things, writes=writes)

    for act in (service.check, service.import_rows):
        with pytest.raises(ForbiddenError) as refused:
            act(member(), "things", "name\na\n")
        assert refused.value.public_message == ForbiddenError.default_message  # as one create answers
    assert (things.checked, things.created, writes.entered) == ([], [], 0)


def test_who_may_not_export_is_refused_before_any_row_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    restricted = Permission("rows:export", personal=True, org_roles=ADMIN_ONLY)
    monkeypatch.setattr(import_export_service, "ROWS_EXPORT", restricted)
    things = Things(["a"])

    with pytest.raises(ForbiddenError):
        made(things).export(member(), "things", None)
    assert things.asked == []


def test_who_may_not_read_the_rows_is_not_offered_their_export_and_is_refused_it() -> None:
    """CSV-01: ``rows:export`` alone exports nothing; the format's own list says who reads."""
    things = Things(["a"], read=Permission("things:read", personal=True, org_roles=ADMIN_ONLY))
    service = made(things)

    assert service.usable(member()) == []  # creating them is for admins too, so nothing is left to offer
    with pytest.raises(ForbiddenError):
        service.export(member(), "things", None)
    assert things.asked == []


def test_a_module_that_answers_with_more_rows_than_asked_loses_none_to_the_cut() -> None:
    service = made(Things(["t0", "t1", "t2"], more_than_asked=1), max_export_rows=2)

    first = service.export(personal(), "things", None)
    assert first.next is not None
    second = service.export(personal(), "things", first.next)

    assert (names_of(first.content), names_of(second.content), second.next) == (["t0", "t1"], ["t2"], None)


# ------------------------------------------------------------------------------------------------------------ limits


def test_each_action_is_counted_against_the_caller_s_own_limit() -> None:
    limiter = Limiter()
    service = made(Things(["a"]), limiter=limiter)

    service.export(personal(), "things", None)
    service.check(personal(), "things", "name\na\n")
    service.import_rows(personal(), "things", "name\na\n")

    # The external id, which is the same whatever becomes of the request: the row of a user who is new may be written
    # by the request that an import undoes.
    assert limiter.hits == [
        ("import-export:exports:user_a", 6, 60),
        ("import-export:checks:user_a", 20, 60),
        ("import-export:imports:user_a", 10, 3600),
    ]


def test_an_import_past_the_limit_is_refused_before_its_file_is_read() -> None:
    things, writes = Things(), Writes()
    service = made(things, writes=writes, limiter=Limiter(refused="import-export:imports:"))

    with pytest.raises(RateLimitedError) as refused:
        service.import_rows(personal(), "things", "name\nbad\n")

    assert refused.value.retry_after_seconds == 30
    assert (things.checked, writes.entered) == ([], 0)


def test_only_so_many_files_are_worked_on_at_once() -> None:
    things = Things(["a"])
    service = made(things, max_concurrent_runs=1)
    pages = things.page
    seen: list[int] = []

    def page(ctx: TenantContext, limit: int, after: PageCursor | None) -> Sequence[Row]:
        if not seen:  # once, while the first run holds its place
            seen.append(1)
            with pytest.raises(RateLimitedError) as refused:
                service.check(personal(), "things", "name\na\n")
            seen.append(refused.value.retry_after_seconds)
        return pages(ctx, limit, after)

    object.__setattr__(service._formats.get("things"), "page", page)

    service.export(personal(), "things", None)

    assert seen == [1, 1]
    service.check(personal(), "things", "name\na\n")  # the place is given back

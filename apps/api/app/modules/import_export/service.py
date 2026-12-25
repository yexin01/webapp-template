"""Import and export of the rows of every kind a module declares (CSV-02, CSV-05, CSV-06): each file is written from
the module's own list, and each row of an import is made by the module's own create."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC
from typing import Any

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import DomainError, InvalidRequestError, NotFoundError, RateLimitedError
from app.kernel.pagination import MAX_PAGE_SIZE, PageCursor
from app.kernel.ports import Clock
from app.kernel.row_formats import RowFormat, RowFormats
from app.kernel.tenancy import TenantContext
from app.modules.import_export.domain import MAX_EXPORT_BYTES, ROWS_EXPORT, ROWS_IMPORT, FileWriter, Reading, read
from app.modules.import_export.ports import RowWrites

_MINUTE = 60
_HOUR = 3600

type Check = Callable[[Mapping[str, Any]], object]
type Create = Callable[[TenantContext, Mapping[str, Any]], object]


@dataclass(frozen=True, slots=True)
class _Importable:
    format: RowFormat
    check: Check
    create: Create


@dataclass(frozen=True, slots=True)
class Usable:
    """A format the caller may use in one context, and what they may do with it."""

    format: RowFormat
    can_export: bool
    can_import: bool


@dataclass(frozen=True, slots=True)
class ExportedFile:
    name: str
    content: bytes
    # Where the next file starts, when the list holds more rows than one file.
    next: PageCursor | None


class ImportExportService:
    def __init__(
        self,
        formats: RowFormats,
        writes: RowWrites,
        rate_limiter: RateLimiter,
        clock: Clock,
        *,
        max_import_rows: int,
        max_export_rows: int,
        imports_per_user_per_hour: int,
        checks_per_user_per_minute: int,
        exports_per_user_per_minute: int,
        max_concurrent_runs: int,
    ) -> None:
        self._formats = formats
        self._writes = writes
        self._rate_limiter = rate_limiter
        self._clock = clock
        self.max_import_rows = max_import_rows
        self.max_export_rows = max_export_rows
        self._imports = imports_per_user_per_hour
        self._checks = checks_per_user_per_minute
        self._exports = exports_per_user_per_minute
        # Files being read or written at once, per API instance: each holds its file in memory.
        self._places = threading.BoundedSemaphore(max_concurrent_runs)

    def usable(self, ctx: TenantContext) -> list[Usable]:
        """The formats the caller may export or import in this context, as the two actions would answer them."""
        found = []
        for declared in self._formats.all():
            can_export = is_allowed(ctx, ROWS_EXPORT) and is_allowed(ctx, declared.read_permission)
            can_import = (
                declared.create_permission is not None
                and is_allowed(ctx, ROWS_IMPORT)
                and is_allowed(ctx, declared.create_permission)
            )
            if can_export or can_import:
                found.append(Usable(declared, can_export, can_import))
        return found

    def export(self, ctx: TenantContext, kind: str, after: PageCursor | None) -> ExportedFile:
        """The context's rows of ``kind`` after the cursor, as a file of at most ``max_export_rows`` rows and
        ``MAX_EXPORT_BYTES``, newest first as the module lists them (CSV-03)."""
        authorize(ctx, ROWS_EXPORT)
        declared = self._format(kind)
        authorize(ctx, declared.read_permission)
        with self._place():
            self._count("exports", ctx, self._exports, _MINUTE)
            writer = FileWriter(declared.columns, MAX_EXPORT_BYTES)
            following = self._write(ctx, declared, writer, after)
        day = self._clock.now().astimezone(UTC).date()
        return ExportedFile(f"{declared.kind}-{day.isoformat()}.csv", writer.content(), following)

    def check(self, ctx: TenantContext, kind: str, text: str) -> Reading:
        """What the file holds and what is wrong in it, writing nothing."""
        importable = self._importable(ctx, kind)
        with self._place():
            self._count("checks", ctx, self._checks, _MINUTE)
            return self._read(importable, text)

    def import_rows(self, ctx: TenantContext, kind: str, text: str) -> int:
        """Make every row of the file with the module's create, or none of them (CSV-05); the number made. A file with
        an error makes nothing, and a row the create refuses is named in its refusal."""
        importable = self._importable(ctx, kind)
        with self._place():
            self._count("imports", ctx, self._imports, _HOUR)
            found = self._read(importable, text)
            if found.error_count:
                errors = "1 error" if found.error_count == 1 else f"{found.error_count} errors"
                raise InvalidRequestError(f"The file has {errors}: check it to see them.")
            with self._writes.every_row_or_none(ctx):
                for row in found.values:
                    try:
                        importable.create(ctx, row.values)
                    except DomainError as refused:
                        raise _for_row(refused, row.number) from refused
        return len(found.values)

    def _format(self, kind: str) -> RowFormat:
        if (declared := self._formats.get(kind)) is None:
            raise NotFoundError()
        return declared

    def _importable(self, ctx: TenantContext, kind: str) -> _Importable:
        """The format of ``kind`` for an import by this caller, who holds ``rows:import`` and what a create asks."""
        authorize(ctx, ROWS_IMPORT)
        declared = self._format(kind)
        if declared.create_permission is None or declared.check is None or declared.create is None:
            raise NotFoundError()  # this kind is only exported
        authorize(ctx, declared.create_permission)
        return _Importable(declared, declared.check, declared.create)

    def _read(self, importable: _Importable, text: str) -> Reading:
        return read(text, importable.format.columns, self.max_import_rows, importable.check)

    def _write(
        self, ctx: TenantContext, declared: RowFormat, writer: FileWriter, after: PageCursor | None
    ) -> PageCursor | None:
        """Write the rows of the module's pages into the file until it is full or the list ends; where the next file
        starts, when rows are left. A page is read until one comes back empty, so that a module that returns fewer
        rows than asked does not cut the file short."""
        cursor, written, last = after, 0, None
        while True:
            room = self.max_export_rows - written
            page = declared.page(ctx, max(1, min(MAX_PAGE_SIZE, room)), cursor)
            if not page:
                return None
            if not room:
                return last
            for row in page[:room]:
                if not writer.add(row.cells):
                    return last
                written, last = written + 1, row.after
            cursor = last

    @contextmanager
    def _place(self) -> Iterator[None]:
        if not self._places.acquire(blocking=False):
            raise RateLimitedError(retry_after_seconds=1)
        try:
            yield
        finally:
            self._places.release()

    def _count(self, what: str, ctx: TenantContext, limit: int, window: int) -> None:
        # By the external id, as the kernel counts writes: an import that is undone also undoes the row of a user who
        # is new, whose next request would have another id and a fresh count.
        self._rate_limiter.hit(f"import-export:{what}:{ctx.external_user_id}", limit, window)


def _for_row(refused: DomainError, number: int) -> DomainError:
    """The same refusal, of the same status and code, saying at which row of the file it came."""
    named = type(refused).__new__(type(refused))  # not the constructor: some errors take other arguments
    named.__dict__.update(refused.__dict__)
    named.public_message = f"Row {number}: {refused.public_message}"
    named.args = (named.public_message,)
    return named

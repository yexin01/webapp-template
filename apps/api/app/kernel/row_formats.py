"""Writing the application's rows to a CSV file and reading them back (CSV-01): how a module says what its file holds.

A module declares a ``RowFormat`` in ``Contribution.row_formats``: a kind, a label, the columns and their types, a
function that pages its rows as its list does, and, where a file can be imported, the check of one row and the create
that makes it. The import_export module writes and reads the files through these functions alone, so what a caller may
export or import is what the module's own list and create answer that caller (CSV-02).

The rules of a declaration are here, not in the module that writes files, so that a module that breaks one fails in
every app, when it is composed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, get_args

from app.kernel.authorization import Permission
from app.kernel.pagination import PageCursor
from app.kernel.tenancy import TenantContext
from app.kernel.text import one_line

# A value of one cell, as ``page`` gives it: of its column's type, or None for an empty cell.
type Cell = str | int | float | Decimal | bool | date | datetime | None
ColumnType = Literal["string", "integer", "number", "boolean", "date", "datetime"]
COLUMN_TYPES: tuple[str, ...] = get_args(ColumnType)

MAX_COLUMNS = 50
MAX_KIND_LENGTH = 40
MAX_LABEL_LENGTH = 40
MAX_COLUMN_NAME_LENGTH = 64

_KIND = re.compile(rf"[a-z][a-z0-9_]{{0,{MAX_KIND_LENGTH - 1}}}")
_COLUMN = re.compile(rf"[a-z][a-z0-9_]{{0,{MAX_COLUMN_NAME_LENGTH - 1}}}")


@dataclass(frozen=True, slots=True)
class Column:
    """One column of a file. ``name`` heads it, and names its value in ``Row.cells`` and in the values ``check`` and
    ``create`` take. ``type`` is how a value is written and read back. ``required``: an import refuses a row without a
    value there. ``exported_only``: written to a file and never read from one (an id, a creation time)."""

    name: str
    type: ColumnType
    required: bool = False
    exported_only: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or _COLUMN.fullmatch(self.name) is None:
            raise ValueError(
                f"a column name is a lower-case word of at most {MAX_COLUMN_NAME_LENGTH} characters: {self.name!r}"
            )
        if self.type not in COLUMN_TYPES:
            raise ValueError(f"the type of column {self.name!r} is not one of {', '.join(COLUMN_TYPES)}")
        if self.required and self.exported_only:
            raise ValueError(f"column {self.name!r} is exported only, so no file is asked to hold it")


@dataclass(frozen=True, slots=True)
class Row:
    """One row, as ``page`` returns it: its value for each column, by name (a name left out is an empty cell), and the
    cursor that pages past it, the list's own keyset."""

    cells: Mapping[str, Cell]
    after: PageCursor


@dataclass(frozen=True, slots=True)
class RowFormat:
    """How the rows of one kind are written to a file and read back (CSV-01).

    ``kind`` names them in a request and in a file's name: a lower-case word, declared once in the application.
    ``label`` says it to a person. ``page(ctx, limit, after)`` returns at most ``limit`` rows after the cursor, in the
    list's order, read with the caller's context through the module's own list; ``read_permission`` is the one that
    list asks for. An empty page ends the file.

    A format that can be imported also names ``create_permission``, the one the module's create asks for, ``check``,
    which refuses the values of one row with a ``DomainError`` and changes nothing, and ``create``, the module's own
    create. ``check`` and ``create`` take a value for every column an import reads (None for an empty cell). ``create``
    writes through the caller's transaction only (its module's ``as_tenant``), so that an import that fails at a later
    row undoes it too.
    """

    kind: str
    label: str
    columns: tuple[Column, ...]
    read_permission: Permission
    page: Callable[[TenantContext, int, PageCursor | None], Sequence[Row]]
    create_permission: Permission | None = None
    check: Callable[[Mapping[str, Any]], object] | None = None
    create: Callable[[TenantContext, Mapping[str, Any]], object] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or _KIND.fullmatch(self.kind) is None:
            raise ValueError(
                f"the kind of a row format is a lower-case word of at most {MAX_KIND_LENGTH} characters: {self.kind!r}"
            )
        label = self.label
        if not isinstance(label, str) or not label or one_line(label, MAX_LABEL_LENGTH) != label:
            raise ValueError(f"the label of {self.kind!r} is not 1 to {MAX_LABEL_LENGTH} characters on one line")
        self._check_columns()
        self._check_use_cases()

    def _check_columns(self) -> None:
        if not isinstance(self.columns, tuple) or not 1 <= len(self.columns) <= MAX_COLUMNS:
            raise ValueError(f"the row format {self.kind!r} has 1 to {MAX_COLUMNS} columns, given as a tuple")
        names = [column.name for column in self.columns]
        if len(set(names)) != len(names):
            raise ValueError(f"the row format {self.kind!r} names a column twice")

    def _check_use_cases(self) -> None:
        imports = (self.create_permission, self.check, self.create)
        if any(part is None for part in imports) and not all(part is None for part in imports):
            raise ValueError(f"{self.kind!r}: an import takes a create permission, a check and a create together")
        permissions = (self.read_permission, self.create_permission) if self.create else (self.read_permission,)
        if not all(isinstance(permission, Permission) for permission in permissions):
            raise ValueError(f"a permission of {self.kind!r} is not a Permission")
        functions = (self.page, self.check, self.create) if self.create else (self.page,)
        if not all(callable(function) for function in functions):
            raise ValueError(f"{self.kind!r}: page, check and create are functions")
        if self.create and all(column.exported_only for column in self.columns):
            raise ValueError(f"{self.kind!r} can be imported, but no column of it is read from a file")

    @property
    def importable(self) -> bool:
        return self.create is not None

    @property
    def importable_columns(self) -> tuple[Column, ...]:
        """The columns an import reads: none, where a file cannot be imported."""
        return tuple(column for column in self.columns if not column.exported_only) if self.importable else ()


class RowFormats:
    """The formats the modules declare (``Contribution.row_formats``), in the order they declare them."""

    def __init__(self) -> None:
        self._formats: dict[str, RowFormat] = {}

    def register(self, formats: Iterable[RowFormat]) -> None:
        for declared in formats:
            if declared.kind in self._formats:
                raise ValueError(f"row format {declared.kind!r} is declared twice")
            self._formats[declared.kind] = declared

    def get(self, kind: str) -> RowFormat | None:
        return self._formats.get(kind)

    def all(self) -> list[RowFormat]:
        return list(self._formats.values())

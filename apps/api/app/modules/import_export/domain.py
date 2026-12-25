"""The CSV files of this application: how rows are written and read back, and what a spreadsheet must not evaluate
(CSV-03, CSV-04, CSV-07). No frameworks.

**Nothing in a file is ever evaluated.** A spreadsheet takes a cell that begins with ``=``, ``+``, ``-``, ``@``, a tab
or a line break for a formula, and in some locales their full-width forms too (OWASP, "CSV Injection",
https://owasp.org/www-community/attacks/CSV_Injection, read on 2026-12-25). So a text value that could begin a formula
is written with an apostrophe in front of it, and an import takes away exactly that apostrophe. A cell can begin inside
a value as well: after a semicolon or a tab, where a spreadsheet set to another separator splits the line, and after a
line break, where it starts a row. Spaces, characters that show nothing (``app.kernel.text.shows_something``),
apostrophes and, inside a value, quotes in front of the formula character do not hide it (``escaped``, ``unescaped``).

The file is RFC 4180 with a byte order mark, so that a spreadsheet reads it as UTF-8: a header of column names, CRLF,
text in quotes, numbers with a point and no separators, ``true``/``false``, ISO 8601 dates and times (in UTC), and an
empty cell for no value. A file read is UTF-8 with or without the mark, any line ends, and a comma, a semicolon or a
tab between cells.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import pairwise
from typing import Any

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import DomainError
from app.kernel.row_formats import MAX_COLUMNS, Cell, Column
from app.kernel.text import HIDING, one_line, shows_something, visible

# Who may export and import a context's rows. The module of the rows asks its own permission besides: an export needs
# what its list asks for, an import what its create asks for. ``org_roles=ADMIN_ONLY`` on ROWS_EXPORT, say, keeps an
# organization's exports to its admins.
ROWS_EXPORT = Permission("rows:export", personal=True, org_roles=ALL_ROLES)
ROWS_IMPORT = Permission("rows:import", personal=True, org_roles=ALL_ROLES)

MAX_CELL_LENGTH = 10_000
# The most bytes of one export file: a response of a Vercel function holds 4.5 MB.
MAX_EXPORT_BYTES = 4_000_000
# The errors of a file that are named; all are counted.
MAX_ERRORS_REPORTED = 100
# What is shown of the name of a column, whoever wrote the file.
MAX_NAME_SHOWN = 100
DELIMITERS = (",", ";", "\t")

_UNREADABLE = (
    "This row cannot be read: a quote that never closes, text right after a closing quote, or a cell far over "
    "10,000 characters."
)

# ------------------------------------------------------------------------------------------------- nothing is evaluated

_FORMULA = frozenset("=+-@\uff1d\uff0b\uff0d\uff20")
# After one of these a spreadsheet can begin a cell, whatever separator it is set to.
_SEPARATORS = re.compile(r"[;\t\r\n]")
# What may stand in front of a formula character without hiding it: apostrophes, spaces and characters that show
# nothing (not a tab or a line break, which begin a cell of their own), and inside a value a quote, which a
# spreadsheet may drop. These patterns skip the common ones; ``_begins_a_formula`` skips the rest.
_HIDDEN = "".join(re.escape(chr(point)) for point in HIDING if chr(point) not in "\t\r\n")
_PAST_THE_START = re.compile(rf"(?:[^\S\t\r\n]|['{_HIDDEN}])*")
_PAST_INSIDE = re.compile(rf"(?:[^\S\t\r\n]|['\"{_HIDDEN}])*")


def _cell_starts(text: str) -> Iterator[int]:
    yield 0
    yield from (found.end() for found in _SEPARATORS.finditer(text))


def _begins_a_formula(text: str, start: int, after: int) -> bool:
    """Whether the cell that begins at ``start`` begins a formula, read from ``after`` on. A tab or a line break does
    so only as the first character of the value."""
    pattern = _PAST_INSIDE if start else _PAST_THE_START
    at = after
    while True:
        if (past := pattern.match(text, at)) is not None:  # a * pattern always matches
            at = past.end()
        # The rest of what shows nothing, such as a Hangul filler or a mark of direction; a tab and a line break begin
        # a cell of their own, and are not skipped. A formula character is asked about first, at no cost.
        if at == len(text) or text[at] in _FORMULA or text[at] in "\t\r\n" or shows_something(text[at]):
            break
        at += 1
    if at == len(text):
        return False
    return text[at] in _FORMULA or (start == 0 and text[at] in "\t\r\n")


def escaped(text: str) -> str:
    """``text`` with an apostrophe before every place where a spreadsheet could begin a formula."""
    starts = [start for start in _cell_starts(text) if _begins_a_formula(text, start, start)]
    return "'".join(text[begin:end] for begin, end in pairwise([0, *starts, len(text)]))


def unescaped(text: str) -> str:
    """``text`` without the apostrophes ``escaped`` puts: where a cell begins, one apostrophe is taken away if what
    follows it begins a formula. So ``unescaped(escaped(text)) == text`` for every text."""
    starts = [
        start
        for start in _cell_starts(text)
        if text.startswith("'", start) and _begins_a_formula(text, start, start + 1)
    ]
    return "".join(text[begin + 1 : end] for begin, end in pairwise([-1, *starts, len(text)]))


# -------------------------------------------------------------------------------------------------------------- writing


def _written(column: Column, value: Cell) -> str:
    """One cell of the file. A value that is not of its column's type is a bug of the module that gave it
    (``TypeError``): a number column never holds text, which is not escaped there."""
    if value is None:
        return ""
    kind = column.type
    if kind == "string" and isinstance(value, str):
        return '"' + escaped(value).replace('"', '""') + '"'
    if kind == "integer" and isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if kind == "number" and isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        number = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
        if number.is_finite():
            return format(number, "f")
    if kind == "boolean" and isinstance(value, bool):
        return "true" if value else "false"
    if kind == "date" and type(value) is date:  # a datetime is a date too
        return value.isoformat()
    if kind == "datetime" and isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(UTC).isoformat()
    raise TypeError(f"column {column.name!r} holds a {kind}, not this {type(value).__name__}")


class FileWriter:
    """The file of one export, row by row."""

    def __init__(self, columns: Sequence[Column], max_bytes: int) -> None:
        self._columns = tuple(columns)
        self._max_bytes = max_bytes
        header = ("\ufeff" + ",".join(column.name for column in self._columns) + "\r\n").encode()
        self._lines = [header]
        self._size = len(header)
        self._full = False

    def add(self, cells: Mapping[str, Cell]) -> bool:
        """Write one row; False, writing nothing, once the file would pass its limit of bytes. A first row is written
        whatever its size, so that each file makes progress."""
        if self._full:
            return False
        line = (",".join(_written(column, cells.get(column.name)) for column in self._columns) + "\r\n").encode()
        if len(self._lines) > 1 and self._size + len(line) > self._max_bytes:
            self._full = True
            return False
        self._lines.append(line)
        self._size += len(line)
        return True

    def content(self) -> bytes:
        return b"".join(self._lines)


# -------------------------------------------------------------------------------------------------------------- reading


@dataclass(frozen=True, slots=True)
class Problem:
    """One thing wrong in a file: the row, as a spreadsheet numbers it (the header is row 1), the column, where it is
    about one, and what to do about it."""

    row: int
    column: str | None
    message: str


@dataclass(frozen=True, slots=True)
class ReadRow:
    """One row of a file that can be imported: its number and its value for every column an import reads (None for an
    empty cell)."""

    number: int
    values: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Reading:
    """What a file holds. ``rows`` counts the rows with something in them, after the header; ``ignored`` names the
    columns that are not read; ``errors`` holds the first ``MAX_ERRORS_REPORTED`` of ``error_count``."""

    rows: int
    delimiter: str
    ignored: tuple[str, ...]
    error_count: int
    errors: tuple[Problem, ...]
    values: tuple[ReadRow, ...]


@dataclass(slots=True)
class _Problems:
    count: int = 0
    first: list[Problem] = field(default_factory=list)

    def add(self, row: int, column: str | None, message: str) -> None:
        self.count += 1
        if len(self.first) < MAX_ERRORS_REPORTED:
            self.first.append(Problem(row, column, message))


def _name(cell: str) -> str:
    """A cell of the header as the name it stands for."""
    return visible(cell).strip().casefold()


def _blank(record: Sequence[str]) -> bool:
    return not any(cell.strip() for cell in record)


def _delimiter(text: str, names: frozenset[str]) -> str:
    """The separator that splits the first line with something on it into the most of the format's names; of equals,
    the one that needs no tab taken off a name ("\\tname", the header of a table written with its index, is two cells),
    then the comma."""
    found = re.search(r"[^ \t,;\r\n]", text)
    if found is None:
        return ","
    start = max(text.rfind("\n", 0, found.start()), text.rfind("\r", 0, found.start())) + 1
    ends = [position for position in (text.find("\n", start), text.find("\r", start)) if position >= 0]
    line = text[start : min(ends, default=len(text))]

    def named(delimiter: str) -> tuple[int, int]:
        try:
            cells = next(csv.reader([line], delimiter=delimiter), [])
        except csv.Error:
            return 0, 0
        read = [(cell, _name(cell)) for cell in cells[: MAX_COLUMNS + 1]]
        return len({name for _, name in read} & names), len({name for cell, name in read if "\t" not in cell} & names)

    return max(DELIMITERS, key=named)  # the first of equals


@dataclass(slots=True)
class _Header:
    width: int
    read: dict[int, Column]
    ignored: list[str]
    unnamed: set[int]


def _header(number: int, record: Sequence[str], columns: Sequence[Column], problems: _Problems) -> _Header:
    """What the columns of the header row stand for, with what is wrong about them."""
    importable = {column.name: column for column in columns if not column.exported_only}
    read: dict[int, Column] = {}
    seen: set[str] = set()
    header = _Header(len(record), read, [], set())
    for place, cell in enumerate(record):
        name = _name(cell)
        if not shows_something(name):  # a name of which nothing is seen is no name
            header.unnamed.add(place)
        elif (column := importable.get(name)) is None:
            header.ignored.append(one_line(name, MAX_NAME_SHOWN))
        elif column.name in seen:
            problems.add(number, column.name, f'The column "{column.name}" is named twice.')
        else:
            seen.add(column.name)
            read[place] = column
    for column in importable.values():
        if column.required and column.name not in seen:
            problems.add(number, column.name, f'The file has no column "{column.name}", which every row needs.')
    if not read and not problems.count:  # else each of its rows would be read as an empty one
        problems.add(number, None, "The first row names none of the columns an import reads.")
    return header


_BREAKS = re.compile("(\r\n|\r|\n)")


def _cleaned(text: str) -> str:
    """``text`` without the characters that hide or reorder it, its line breaks as they were written."""
    return "".join(part if place % 2 else visible(part) for place, part in enumerate(_BREAKS.split(text)))


_WHOLE = re.compile(r"-?[0-9]+")
_NUMBER = re.compile(r"-?[0-9]+(\.[0-9]+)?")
_BOOLEANS = {"true": True, "yes": True, "1": True, "false": False, "no": False, "0": False}
_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_TIME = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{1,6}))?)?"
    r"(?:Z|([+-])([0-9]{2}):([0-9]{2}))"
)


class _BadValueError(Exception):
    """A cell that is not of its column's type, with what to write instead."""


def _value(kind: str, text: str) -> Any:
    """The value of a cell that holds something, by its column's type."""
    if kind == "integer":
        if not _WHOLE.fullmatch(text):
            raise _BadValueError("Use a whole number, without a thousands separator, as 1234 or -5.")
        if len(text) > 20 or not -(2**63) <= (number := int(text)) < 2**63:
            raise _BadValueError("This whole number is too large.")
        return number
    if kind == "number":
        if not _NUMBER.fullmatch(text):
            raise _BadValueError("Use a number with a point for decimals and no thousands separator, as 1234.5.")
        return Decimal(text)
    if kind == "boolean":
        if (truth := _BOOLEANS.get(text.casefold())) is None:
            raise _BadValueError("Use true or false (yes or no, 1 or 0).")
        return truth
    if kind == "date":
        return _day(text)
    return _moment(text)


def _day(text: str) -> date:
    if (found := _DATE.fullmatch(text)) is None:
        raise _BadValueError("Use a date as 2026-12-31.")
    try:
        return date(*(int(part) for part in found.groups()))
    except ValueError:
        raise _BadValueError("That day does not exist.") from None


def _moment(text: str) -> datetime:
    if (found := _TIME.fullmatch(text)) is None:
        raise _BadValueError("Use a time with its offset from UTC, as 2026-12-31T13:45:00+01:00.")
    year, month, day, hour, minute, second, fraction, sign, hours, minutes = found.groups()
    try:
        if sign is not None and int(minutes) > 59:
            raise ValueError("an offset of more than 59 minutes")
        offset = timedelta(hours=int(hours or 0), minutes=int(minutes or 0))
        moment = datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(second or 0),
            int((fraction or "").ljust(6, "0") or 0),
            tzinfo=timezone(-offset if sign == "-" else offset),
        )
        return moment.astimezone(UTC)
    except (ValueError, OverflowError):
        raise _BadValueError("That time does not exist.") from None


def _cells(
    number: int, record: Sequence[str], header: _Header, columns: Sequence[Column], problems: _Problems
) -> dict[str, Any] | None:
    """The values of one row, or None where a cell of it is wrong."""
    before = problems.count
    values: dict[str, Any] = {column.name: None for column in columns if not column.exported_only}
    for place, column in header.read.items():
        cell = record[place] if place < len(record) else ""
        text = _cleaned(unescaped(cell))
        if column.type != "string":
            text = text.strip()
        value: Any = None
        if text:
            try:
                value = text if column.type == "string" else _value(column.type, text)
            except _BadValueError as refused:
                problems.add(number, column.name, str(refused))
                continue
        if value is None and column.required:
            problems.add(number, column.name, "A value is required.")
        values[column.name] = value
    return values if problems.count == before else None


def _too_long(number: int, record: Sequence[str], header: Sequence[str], problems: _Problems) -> bool:
    # The apostrophes an export put before formulas do not count, or its own file could not be imported again. Taking
    # them away only shortens a cell, so one short enough as written needs no look.
    long = [
        place
        for place, cell in enumerate(record)
        if len(cell) > MAX_CELL_LENGTH and len(unescaped(cell)) > MAX_CELL_LENGTH
    ]
    for place in long:
        name = one_line(_name(header[place]), MAX_NAME_SHOWN) if place < len(header) else ""
        problems.add(number, name or f"column {place + 1}", "A cell holds at most 10,000 characters.")
    return bool(long)


def read(text: str, columns: Sequence[Column], max_rows: int, check: Callable[[Mapping[str, Any]], object]) -> Reading:
    """The rows of one file and what is wrong in them, for a format of ``columns``. ``check`` refuses a row whose
    values are of their types with a ``DomainError``, and changes nothing. Reading stops at what leaves the rest
    unreadable, and at the first row past ``max_rows``."""
    # The routes hand over no NUL (the input gate refuses it, 422). A caller without that gate gets it taken out, as
    # PostgreSQL text holds none.
    text = text.removeprefix("\ufeff").replace("\x00", "")
    delimiter = _delimiter(text, frozenset(column.name for column in columns))
    problems = _Problems()
    found: list[ReadRow] = []
    names: Sequence[str] = ()
    header: _Header | None = None
    usable = False
    filled: set[int] = set()  # the places of columns without a name that hold something
    rows, number = 0, 0
    try:
        for record in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True):
            number += 1
            if _blank(record):
                continue
            if header is None:
                if len(record) > MAX_COLUMNS:
                    problems.add(number, None, f"The header names more than {MAX_COLUMNS} columns.")
                    break
                names = record
                header = _header(number, record, columns, problems)
                usable = not problems.count
                continue
            if rows == max_rows:
                problems.add(number, None, f"The file has more than {max_rows:,} rows: import it in parts.")
                break
            rows += 1
            filled.update(place for place in header.unnamed if place < len(record) and record[place].strip())
            if not usable:
                continue
            if len(record) > header.width:
                problems.add(number, None, "This row has more cells than the header has names.")
                continue
            if _too_long(number, record, names, problems):
                continue
            if (values := _cells(number, record, header, columns, problems)) is None:
                continue
            try:
                check(values)
            except DomainError as refused:
                problems.add(number, None, refused.public_message)
                continue
            found.append(ReadRow(number, values))
    except csv.Error:
        problems.add(number + 1, None, _UNREADABLE)
    if header is None and not problems.count:
        problems.add(1, None, "The file is empty.")
    ignored = (
        () if header is None else (*header.ignored, *(f"column {place + 1} (no name)" for place in sorted(filled)))
    )
    return Reading(rows, delimiter, ignored, problems.count, tuple(problems.first), tuple(found))

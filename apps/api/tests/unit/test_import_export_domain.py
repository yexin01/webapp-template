"""The file itself (CSV-03, CSV-04, CSV-07): how rows are written and read back, and what a spreadsheet must not
evaluate. ``app/modules/import_export/domain.py``; the use cases are in test_import_export_service.py."""

from __future__ import annotations

import csv
import io
import random
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from app.kernel.errors import InvalidRequestError
from app.kernel.row_formats import Column
from app.modules.import_export.domain import (
    MAX_CELL_LENGTH,
    MAX_ERRORS_REPORTED,
    FileWriter,
    Problem,
    Reading,
    escaped,
    read,
    unescaped,
)
from tests.cpu_budget import within

# A column of every type, and one that is only written.
COLUMNS = (
    Column("name", "string", required=True),
    Column("count", "integer"),
    Column("price", "number"),
    Column("done", "boolean"),
    Column("due", "date"),
    Column("at", "datetime"),
    Column("id", "string", exported_only=True),
)
NAME = (Column("name", "string", required=True),)
TWO = (Column("name", "string"), Column("note", "string"))
TWO_TYPES = (Column("name", "string"), Column("count", "integer"))

# What a spreadsheet may take for the start of a formula (OWASP, "CSV Injection"), full-width forms included.
FORMULA_STARTS = ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")


def written(columns: tuple[Column, ...], *rows: Mapping[str, Any], max_bytes: int = 4_000_000) -> str:
    """The file of these rows, as the text a reader gets."""
    writer = FileWriter(columns, max_bytes)
    for cells in rows:
        assert writer.add(cells)
    return writer.content().decode("utf-8")


def body(columns: tuple[Column, ...], *rows: Mapping[str, Any]) -> str:
    """The data lines of ``written``, without the BOM and the header."""
    text = written(columns, *rows)
    header = "\ufeff" + ",".join(column.name for column in columns) + "\r\n"
    assert text.startswith(header)
    return text.removeprefix(header)


def reading(text: str, columns: tuple[Column, ...] = COLUMNS, max_rows: int = 1_000, check: Any = None) -> Reading:
    return read(text, columns, max_rows, check if check is not None else lambda values: None)


def values(found: Reading) -> list[dict[str, Any]]:
    assert found.errors == ()
    return [row.values for row in found.values]


def messages(found: Reading) -> list[tuple[int, str | None, str]]:
    return [(problem.row, problem.column, problem.message) for problem in found.errors]


# ------------------------------------------------------------------------------------------------------ writing (CSV-03)


def test_a_file_is_utf_8_with_a_byte_order_mark_a_header_and_crlf_lines() -> None:
    cells = {
        "name": 'A, "b"',
        "count": 3,
        "price": Decimal("1.50"),
        "done": True,
        "due": date(2026, 12, 25),
        "at": datetime(2026, 12, 25, 10, 30, tzinfo=UTC),
        "id": "x-1",
    }

    writer = FileWriter(COLUMNS, 4_000_000)
    assert writer.add(cells)

    assert writer.content() == (
        b"\xef\xbb\xbfname,count,price,done,due,at,id\r\n"
        b'"A, ""b""",3,1.50,true,2026-12-25,2026-12-25T10:30:00+00:00,"x-1"\r\n'
    )


def test_an_empty_cell_is_nothing_and_empty_text_is_two_quotes() -> None:
    assert body(COLUMNS, {"name": "", "count": None}) == '"",,,,,,\r\n'
    assert body(COLUMNS, {}) == ",,,,,,\r\n"


def test_a_file_of_no_rows_is_its_header() -> None:
    assert written(NAME) == "\ufeffname\r\n"


@pytest.mark.parametrize(
    ("column", "value", "cell"),
    [
        ("integer", 0, "0"),
        ("integer", -12, "-12"),
        ("number", 7, "7"),
        ("number", -0.5, "-0.5"),
        ("number", 1e-7, "0.0000001"),
        ("number", 1e22, "10000000000000000000000"),
        ("number", Decimal("1E+3"), "1000"),
        ("number", Decimal("-12.340"), "-12.340"),
        ("boolean", False, "false"),
        ("date", date(5, 1, 2), "0005-01-02"),
        (
            "datetime",
            datetime(2026, 12, 25, 12, 0, 0, 5, tzinfo=timezone(timedelta(hours=2))),
            "2026-12-25T10:00:00.000005+00:00",
        ),
    ],
    ids=repr,
)
def test_each_type_has_one_written_form_in_plain_notation(column: Any, value: Any, cell: str) -> None:
    assert body((Column("v", column),), {"v": value}) == f"{cell}\r\n"


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("string", 5),
        ("integer", "5"),
        ("integer", True),
        ("integer", 1.0),
        ("number", "1.5"),
        ("number", True),
        ("number", float("nan")),
        ("number", Decimal("Infinity")),
        ("boolean", 1),
        ("date", datetime(2026, 12, 25, tzinfo=UTC)),
        ("datetime", datetime(2026, 12, 25)),  # a time without an offset is what is refused
        ("datetime", date(2026, 12, 25)),
    ],
    ids=repr,
)
def test_a_value_that_is_not_of_its_column_s_type_is_a_bug_never_written(column: Any, value: Any) -> None:
    with pytest.raises(TypeError):
        written((Column("v", column),), {"v": value})


def test_a_line_break_and_quotes_stay_inside_the_quoted_cell() -> None:
    assert body(TWO, {"name": 'one\r\n"two"', "note": "three\nfour"}) == '"one\r\n""two""","three\nfour"\r\n'


def test_the_file_stops_before_the_byte_limit_but_always_holds_a_first_row() -> None:
    header = len("\ufeffname\r\n".encode())
    writer = FileWriter(NAME, header + 2 * len('"aaaa"\r\n'))

    assert writer.add({"name": "aaaa"})
    assert writer.add({"name": "bbbb"})
    assert not writer.add({"name": "c"})
    assert writer.content().decode() == '\ufeffname\r\n"aaaa"\r\n"bbbb"\r\n'

    small = FileWriter(NAME, 1)
    assert small.add({"name": "one row larger than the limit is still written"})
    assert not small.add({"name": "x"})


def test_a_file_that_refused_a_row_takes_no_shorter_one_after_it() -> None:
    writer = FileWriter(NAME, len("\ufeffname\r\n".encode()) + 2 * len('"aaaa"\r\n'))

    assert writer.add({"name": "aaaa"})
    assert not writer.add({"name": "too long for what is left"})
    assert not writer.add({"name": "b"})  # it would fit, and the file would have skipped a row of the list


# ------------------------------------------------------------------------------------------ nothing is evaluated (CSV-04)


@pytest.mark.parametrize(
    ("value", "stored"),
    [
        ("=1+1", "'=1+1"),
        ("+44 20", "'+44 20"),
        ("-5", "'-5"),
        ("@SUM(A1)", "'@SUM(A1)"),
        *[(f"{start}1", f"'{start}1") for start in FORMULA_STARTS],
        ("\tx", "'\tx"),
        ("\rx", "'\rx"),
        ("\nx", "'\nx"),
        # Spaces and characters that show nothing do not hide a formula: a spreadsheet may trim them.
        (" =1", "' =1"),
        ("\u00a0\u3000=1", "'\u00a0\u3000=1"),
        ("\u200b=1", "'\u200b=1"),
        ("\x0b=1", "'\x0b=1"),
        ("\u3164=1", "'\u3164=1"),  # a Hangul filler
        ("\u200e=1", "'\u200e=1"),  # a mark of direction
        ("\u0301=1", "'\u0301=1"),  # an accent with no letter before it
        ("a;\u3164=1", "a;'\u3164=1"),
        # An apostrophe that was there keeps the value apart from the escaped form of another.
        ("'=1", "''=1"),
        ("''=1", "'''=1"),
        ("' =1", "'' =1"),
        ("'\tx", "''\tx"),
        # A spreadsheet set to another separator, and a line break, start a cell inside the text.
        ("a;=1", "a;'=1"),
        ('a;"=1', "a;'\"=1"),
        ("a\t@x", "a\t'@x"),
        ("list:\n- milk\n- eggs", "list:\n'- milk\n'- eggs"),
        ("a\r\n=x", "a\r\n'=x"),
        ("a;\t\t=x", "a;\t\t'=x"),
        (";=", ";'="),
        (";;;'=", ";;;''="),
    ],
    ids=repr,
)
def test_a_cell_a_spreadsheet_would_evaluate_gets_an_apostrophe(value: str, stored: str) -> None:
    assert escaped(value) == stored
    assert unescaped(stored) == value


@pytest.mark.parametrize(
    "value",
    ["", "a=1", "a,=1", "hello", "'", "''", "'hello", '"=1', ' "=1', ";", "a;b", "1-2", "x\ny", "e\u00ad-mail"],
    ids=repr,
)
def test_any_other_text_is_written_as_it_is(value: str) -> None:
    assert escaped(value) == value
    assert unescaped(value) == value


def test_import_takes_away_one_apostrophe_before_a_formula_and_nothing_else() -> None:
    assert unescaped("'=1") == "=1"  # written by hand: it reads as export writes it
    assert unescaped("'''=1") == "''=1"
    assert unescaped("'word") == "'word"
    assert unescaped("a'=1") == "a'=1"
    assert unescaped("'x;'y") == "'x;'y"


# Every trigger, what hides or trims, the apostrophe, quotes, the separators and the line breaks: every pair and every
# position of them appears many times in a few thousand random values.
ALPHABET = (
    "=",
    "+",
    "-",
    "@",
    "\uff1d",
    "\uff0b",
    "\uff0d",
    "\uff20",
    "\t",
    "\r",
    "\n",
    "'",
    '"',
    ";",
    ",",
    " ",
    "a",
    "1",
    "\u200b",
    "\ufeff",
    "\u00a0",
    "\u3000",
    "\u200e",
    "\u3164",
)
HIDDEN = ("\u200b", "\ufeff", "\u200e", "\u3164")


def random_values(seed: int, count: int, alphabet: tuple[str, ...] = ALPHABET) -> list[str]:
    chosen = random.Random(seed)
    return ["".join(chosen.choice(alphabet) for _ in range(chosen.randrange(0, 12))) for _ in range(count)]


def test_the_apostrophes_are_taken_away_exactly_as_they_were_put() -> None:
    for value in random_values(20_261_225, 20_000):
        assert unescaped(escaped(value)) == value, repr(value)


def as_a_spreadsheet_might_read_it(text: str) -> list[str]:
    """Every cell of the file as a spreadsheet may take it: with the separator we write, or with a semicolon or a tab,
    keeping a quoted cell whole across separators and lines, or splitting it there and reading each piece as a cell."""
    cells: list[str] = []
    for delimiter in (",", ";", "\t"):
        cells += [cell for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter) for cell in row]
    pieces = [piece for delimiter in (";", "\t") for line in text.splitlines() for piece in line.split(delimiter)]
    # A quote at the start of a piece opens a quoted cell, as it does at the start of a line.
    cells += [row[0] for piece in pieces for row in csv.reader([piece], delimiter="\x01") if row]
    return cells


def starts_a_formula(cell: str) -> bool:
    """Whether a spreadsheet may take the cell for a formula, past what it may trim from its front."""
    return cell.lstrip(" \t\r\n\u00a0\u3000\u200b\ufeff\u200e\u3164").startswith(FORMULA_STARTS)


def test_no_cell_a_spreadsheet_reads_starts_a_formula() -> None:
    rows = [{"name": value, "note": other} for value, other in zip(*[iter(random_values(7, 4_000))] * 2, strict=True)]
    text = written(TWO, *rows)

    # Read as it is written, with the comma and its quotes: no cell begins with a formula, a tab or a line break.
    for row in csv.reader(io.StringIO(text, newline="")):
        for cell in row:
            assert not cell.startswith((*FORMULA_STARTS, "\t", "\r", "\n")), repr(cell)
            assert not starts_a_formula(cell), repr(cell)
    # With another separator a cell can begin in the middle of ours, and hold no formula either.
    for cell in as_a_spreadsheet_might_read_it(text):
        assert not starts_a_formula(cell), repr(cell)


def test_what_is_written_is_read_back_the_same() -> None:
    # Without the characters that hide: an import takes those out (see test_hidden_characters_are_removed_...).
    visible_only = tuple(character for character in ALPHABET if character not in HIDDEN)
    notes = random_values(11, 2_000, visible_only)
    rows = [{"name": "row", "note": note} for note in notes]

    found = reading(written(TWO, *rows), TWO, max_rows=2_000)

    # Empty text is an empty cell when it is read back.
    assert [row["note"] for row in values(found)] == [note or None for note in notes]


def test_every_type_written_is_read_back_the_same() -> None:
    cells = {
        "name": "=cmd|' /C calc'!A0",
        "count": -3,
        "price": Decimal("-0.50"),
        "done": False,
        "due": date(2026, 2, 28),
        "at": datetime(2026, 12, 25, 10, 30, 0, 123456, tzinfo=UTC),
        "id": "the-id",
    }

    found = reading(written(COLUMNS, cells))

    assert values(found) == [{key: value for key, value in cells.items() if key != "id"}]
    assert found.ignored == ("id",)


# ------------------------------------------------------------------------------------------------------- reading (CSV-07)


@pytest.mark.parametrize("end", ["\r\n", "\n", "\r"], ids=repr)
@pytest.mark.parametrize("mark", ["", "\ufeff"], ids=repr)
def test_a_byte_order_mark_and_any_line_end_are_read(mark: str, end: str) -> None:
    found = reading(mark + end.join(["name,count", "a,1", "b,2"]) + end, TWO_TYPES)

    assert values(found) == [{"name": "a", "count": 1}, {"name": "b", "count": 2}]
    assert found.delimiter == ","


@pytest.mark.parametrize(
    ("text", "delimiter"),
    [
        ('name;count\n"a;b";1\n', ";"),
        ("name;count\nx, y;1\n", ";"),
        ('name\tcount\n"a\tb";1\t1\n', "\t"),
        ('"name";"count"\n"a;b";1\n', ";"),
        ('name,count\n"a,b",1\n', ","),
        ("name\nx;y\n", ","),
        ("count;name,count\n", ","),  # a tie: the comma
        ("\tname\n0\tApollo\n", "\t"),  # a tie with the comma's "\tname": the one that needs no tab taken off a name
        ("name\t,count\n1,2\n", ","),  # more names: the comma, whatever the tab beside one
    ],
    ids=repr,
)
def test_the_delimiter_is_the_one_that_names_the_most_columns(text: str, delimiter: str) -> None:
    assert reading(text, TWO_TYPES).delimiter == delimiter


def test_a_table_written_with_its_index_reads_its_names_and_names_the_index() -> None:
    found = reading("\tname\n0\tApollo\n1\tVega\n", NAME)

    assert values(found) == [{"name": "Apollo"}, {"name": "Vega"}]
    assert found.ignored == ("column 1 (no name)",)


def test_a_semicolon_file_keeps_its_commas_and_quoted_semicolons() -> None:
    assert values(reading('name;count\n"a;b, c";1\n', TWO_TYPES)) == [{"name": "a;b, c", "count": 1}]


def test_header_names_match_whatever_their_case_and_spaces() -> None:
    assert values(reading(" Name ,COUNT\nx,1\n", TWO_TYPES)) == [{"name": "x", "count": 1}]


def test_an_unknown_column_and_an_exported_only_one_are_ignored_and_named() -> None:
    found = reading("id,name,Notes,,\nanything,x,more,,\n", COLUMNS)

    assert values(found)[0]["name"] == "x"
    assert found.ignored == ("id", "notes")


def test_a_column_without_a_name_that_holds_data_is_named_by_its_place() -> None:
    assert reading("name,,count\nx,y,1\n", TWO_TYPES).ignored == ("column 2 (no name)",)
    assert reading("name,,count\nx,,1\n", TWO_TYPES).ignored == ()


@pytest.mark.parametrize("name", ["\u200d", "\u0301", "\u3164", "\u200e \u200d"], ids=repr)
def test_a_name_of_which_nothing_is_seen_is_no_name(name: str) -> None:
    assert reading(f"name,{name},count\nx,y,1\n", TWO_TYPES).ignored == ("column 2 (no name)",)
    assert reading(f"name,{name},count\nx,,1\n", TWO_TYPES).ignored == ()


def test_a_long_name_of_an_ignored_column_is_cut() -> None:
    found = reading(f"name,{'n' * 500}\nx,y\n", TWO_TYPES)

    assert len(found.ignored[0]) <= 100


@pytest.mark.parametrize(
    ("header", "column", "message"),
    [
        ("name,Name", "name", 'The column "name" is named twice.'),
        ("count", "name", 'The file has no column "name", which every row needs.'),
    ],
    ids=repr,
)
def test_a_header_that_cannot_be_used_is_an_error(header: str, column: str, message: str) -> None:
    found = reading(f"{header}\nx,y\n", COLUMNS)

    assert messages(found) == [(1, column, message)]
    assert found.rows == 1
    assert found.values == ()  # no row is read against a header that is wrong


def test_more_than_fifty_names_are_refused() -> None:
    found = reading(",".join(["name", *[f"c{i}" for i in range(50)]]) + "\nx\n", TWO_TYPES)

    assert messages(found) == [(1, None, "The header names more than 50 columns.")]


@pytest.mark.parametrize("text", ["", "\ufeff", "\n\n", " \r\n\t\r\n", ",,,\n,,\n"], ids=repr)
def test_an_empty_file_is_an_error(text: str) -> None:
    found = reading(text, TWO_TYPES)

    assert messages(found) == [(1, None, "The file is empty.")]
    assert found.rows == 0


def test_a_header_that_names_no_column_to_read_is_an_error() -> None:
    # Where no column is required, such a file would otherwise make one empty row for each of its rows.
    found = reading("title,when\nx,y\n", TWO_TYPES)

    assert messages(found) == [(1, None, "The first row names none of the columns an import reads.")]
    assert found.ignored == ("title", "when")


def test_a_file_of_only_a_header_has_no_rows_and_no_errors() -> None:
    found = reading("name,count\r\n", TWO_TYPES)

    assert (found.rows, found.errors, found.values) == (0, (), ())


# ---------------------------------------------------------------------------------------------- rows and their numbers


def test_rows_are_numbered_as_a_spreadsheet_numbers_them() -> None:
    # The header is row 1; an empty row counts; a cell of several lines is in one row.
    found = reading('name,count\n\n"a\nb",1\nc,x\n', TWO_TYPES)

    assert [row.number for row in found.values] == [3]
    assert messages(found) == [(4, "count", "Use a whole number, without a thousands separator, as 1234 or -5.")]
    assert found.rows == 2


def test_empty_rows_before_the_header_are_counted() -> None:
    found = reading("\r\n\r\nname\r\nx\r\n", NAME)

    assert [row.number for row in found.values] == [4]


def test_empty_rows_are_skipped() -> None:
    assert [row["name"] for row in values(reading("name\nx\n\n ,\n,\ny\n", NAME))] == ["x", "y"]


def test_a_row_longer_than_the_header_is_an_error_a_shorter_one_is_not() -> None:
    found = reading("name,count\nx\ny,1,\n", TWO_TYPES)

    assert [row.values for row in found.values] == [{"name": "x", "count": None}]
    assert messages(found) == [(3, None, "This row has more cells than the header has names.")]


def test_more_rows_than_the_limit_stop_the_reading() -> None:
    found = reading("name\n" + "x\n" * 4, NAME, max_rows=2)

    assert messages(found) == [(4, None, "The file has more than 2 rows: import it in parts.")]
    assert found.rows == 2


def test_a_cell_longer_than_10_000_characters_is_an_error() -> None:
    found = reading(f"name,extra\n{'a' * MAX_CELL_LENGTH},y\n{'b' * (MAX_CELL_LENGTH + 1)},y\nc,{'d' * 10_001}\n", NAME)

    assert [row.number for row in found.values] == [2]
    assert messages(found) == [
        (3, "name", "A cell holds at most 10,000 characters."),
        (4, "extra", "A cell holds at most 10,000 characters."),
    ]


def test_a_text_at_the_bound_is_read_back_from_its_own_export_whatever_apostrophes_it_adds() -> None:
    # Each of its lines begins like a formula: the export's cell is longer than the text by an apostrophe a line.
    note = "- item\n" * 1_428 + "- ab"
    assert len(note) == MAX_CELL_LENGTH

    found = reading(written(TWO, {"name": "row", "note": note}), TWO)
    longer = reading(written(TWO, {"name": "row", "note": note + "c"}), TWO)

    assert values(found) == [{"name": "row", "note": note}]
    assert messages(longer) == [(2, "note", "A cell holds at most 10,000 characters.")]


@pytest.mark.parametrize(
    "text",
    [
        'name\n"never closed\n',
        'name\n"a"b\n',
        'name\n"a" ,b\n',
        f"name\n{'a' * 200_000}\n",  # far past what one cell holds
    ],
    ids=["unclosed quote", "text after a quote", "space after a quote", "a huge cell"],
)
def test_a_row_the_reader_cannot_read_is_named_in_words_of_our_own(text: str) -> None:
    found = reading(text, NAME)

    assert messages(found) == [
        (
            2,
            None,
            "This row cannot be read: a quote that never closes, text right after a closing quote, or a cell far over 10,000 characters.",
        )
    ]


def test_hidden_characters_are_removed_and_line_breaks_stay_as_written() -> None:
    found = reading('name\n"a\u200bb\x00c\r\nd\re\n\u202ef"\n', NAME)

    assert values(found) == [{"name": "abc\r\nd\re\nf"}]


# ------------------------------------------------------------------------------------------------------ values by type


@pytest.mark.parametrize(
    ("column", "cell", "value"),
    [
        ("integer", "5", 5),
        ("integer", " -7 ", -7),
        ("integer", "007", 7),
        ("integer", "9223372036854775807", 2**63 - 1),
        ("number", "1.5", Decimal("1.5")),
        ("number", "-0.50", Decimal("-0.50")),
        ("number", "12", Decimal("12")),
        ("boolean", "TRUE", True),
        ("boolean", "yes", True),
        ("boolean", "1", True),
        ("boolean", "False", False),
        ("boolean", "no", False),
        ("boolean", "0", False),
        ("date", "2026-02-28", date(2026, 2, 28)),
        ("datetime", "2026-12-25T10:30Z", datetime(2026, 12, 25, 10, 30, tzinfo=UTC)),
        ("datetime", "2026-12-25T10:30:00+02:00", datetime(2026, 12, 25, 8, 30, tzinfo=UTC)),
        ("datetime", "2026-12-25T10:30:00.123456-05:30", datetime(2026, 12, 25, 16, 0, 0, 123456, tzinfo=UTC)),
        ("string", " kept ", " kept "),
        ("string", "", None),
        ("integer", "  ", None),
        ("integer", "'-5", -5),
    ],
    ids=repr,
)
def test_a_value_is_read_by_its_column_s_type(column: Any, cell: str, value: Any) -> None:
    quoted = cell.replace('"', '""')
    found = reading(f'v,w\n"{quoted}",x\n', (Column("v", column), Column("w", "string")))

    assert values(found) == [{"v": value, "w": "x"}]
    if value is not None:
        assert type(found.values[0].values["v"]) is type(value)


@pytest.mark.parametrize(
    ("column", "cell", "message"),
    [
        ("integer", "1,000", "Use a whole number, without a thousands separator, as 1234 or -5."),
        ("integer", "+5", "Use a whole number, without a thousands separator, as 1234 or -5."),
        ("integer", "1.0", "Use a whole number, without a thousands separator, as 1234 or -5."),
        ("integer", "\u0661", "Use a whole number, without a thousands separator, as 1234 or -5."),
        ("integer", "9223372036854775808", "This whole number is too large."),
        ("integer", "-9223372036854775809", "This whole number is too large."),
        # Longer than Python turns into a number at all: refused by its length, before it is one.
        pytest.param("integer", "9" * 5_000, "This whole number is too large.", id="integer-of-5000-digits"),
        ("number", "1,5", "Use a number with a point for decimals and no thousands separator, as 1234.5."),
        ("number", "1e3", "Use a number with a point for decimals and no thousands separator, as 1234.5."),
        ("number", ".5", "Use a number with a point for decimals and no thousands separator, as 1234.5."),
        ("number", "nan", "Use a number with a point for decimals and no thousands separator, as 1234.5."),
        ("boolean", "maybe", "Use true or false (yes or no, 1 or 0)."),
        ("date", "2026-02-30", "That day does not exist."),
        ("date", "28/02/2026", "Use a date as 2026-12-31."),
        ("date", "2026-2-3", "Use a date as 2026-12-31."),
        ("datetime", "2026-12-25T10:30", "Use a time with its offset from UTC, as 2026-12-31T13:45:00+01:00."),
        ("datetime", "2026-12-25 10:30Z", "Use a time with its offset from UTC, as 2026-12-31T13:45:00+01:00."),
        ("datetime", "2026-12-25T25:00Z", "That time does not exist."),
        ("datetime", "2026-12-25T10:30+01:75", "That time does not exist."),
        ("datetime", "9999-12-31T23:59:59-01:00", "That time does not exist."),
        ("datetime", "0001-01-01T00:00:00+01:00", "That time does not exist."),
    ],
    ids=repr,
)
def test_a_value_of_the_wrong_form_is_named_by_row_and_column(column: Any, cell: str, message: str) -> None:
    quoted = cell.replace('"', '""')
    found = reading(f'v,w\n"{quoted}",x\n', (Column("v", column), Column("w", "string")))

    assert messages(found) == [(2, "v", message)]
    assert found.values == ()


def test_a_required_value_that_is_empty_is_named() -> None:
    found = reading("name,count\n,1\n", (Column("name", "string", required=True), Column("count", "integer")))

    assert messages(found) == [(2, "name", "A value is required.")]


def test_the_check_of_a_row_refuses_it_by_row() -> None:
    seen: list[dict[str, Any]] = []

    def check(given: Mapping[str, Any]) -> None:
        seen.append(dict(given))
        if given["name"] == "bad":
            raise InvalidRequestError("That name is taken.")

    found = reading("name,count\ngood,1\nbad,\nworse,x\n", TWO_TYPES, check=check)

    assert messages(found) == [
        (3, None, "That name is taken."),
        (4, "count", "Use a whole number, without a thousands separator, as 1234 or -5."),
    ]
    assert [row.number for row in found.values] == [2]
    # A row whose cells cannot be read is not checked; the check gets every column an import reads.
    assert seen == [{"name": "good", "count": 1}, {"name": "bad", "count": None}]


def test_the_first_hundred_errors_are_named_and_all_are_counted() -> None:
    found = reading("count\n" + "x\n" * 250, (Column("count", "integer"),))

    assert len(found.errors) == MAX_ERRORS_REPORTED == 100
    assert found.error_count == 250
    assert found.errors[0] == Problem(2, "count", "Use a whole number, without a thousands separator, as 1234 or -5.")
    assert found.errors[-1].row == 101


# ------------------------------------------------------------------------------------------- the time a file may take


@pytest.mark.parametrize(
    "text",
    [
        "name\n" + "a" * 999_990,
        'name\n"' + '""' * 499_990 + '"',
        "name\n" + "," * 999_990,
        "name\n" + "\n" * 999_990,
        "name\n" + ",\n" * 500_000,
        "name\n" + "a\n" * 500_000,
        "," * 1_000_000,
        "a;" * 500_000,
        "\n" * 500_000 + "name\n" + "\n" * 500_000,
        'name\n"' + "'" * 9_990 + '="',
        "name\n" + ('"' + "'" * 9_990 + '="\n') * 100,
        "name\n" + ('"' + ";" * 9_990 + '="\n') * 100,
        "name\n" + ('"' + "\n" * 9_990 + '="\n') * 100,
        "name,note\n" + ("x," + "\u200d" * 9_990 + "\n") * 100,
        # Cells over the bound as written and not once their apostrophes are taken away.
        "name,note\n" + ('"' + "'-\n" * 3_400 + '",y\n') * 95,
    ],
    ids=lambda text: f"{text[:8]!r}x{len(text)}",
)
def test_the_largest_file_of_any_shape_is_read_in_linear_time(text: str) -> None:
    within(2.0, lambda: reading(text, TWO))


def test_the_largest_export_is_written_in_linear_time() -> None:
    columns = (Column("name", "string"),)

    def export() -> None:
        writer = FileWriter(columns, 4_000_000)
        for _ in range(10_000):
            writer.add({"name": "=;\n" * 100})
        writer.content()

    within(3.0, export)

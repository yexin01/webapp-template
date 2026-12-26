"""What a spreadsheet must not evaluate (CSV-04, AUD-07): ``app/kernel/spreadsheet.py``. That a file the application
writes keeps to it is held by the tests of the module that writes it."""

from __future__ import annotations

import pytest

from app.kernel.spreadsheet import escaped, unescaped
from tests.spreadsheet_values import FORMULA_STARTS, random_values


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
        ("a;  -1;+2", "a;'  -1;'+2"),
        ('a;"=1', "a;'\"=1"),
        ('a; " -1', "a;' \" -1"),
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


def test_reading_takes_away_one_apostrophe_before_a_formula_and_nothing_else() -> None:
    assert unescaped("'=1") == "=1"  # written by hand: it reads as export writes it
    assert unescaped("'''=1") == "''=1"
    assert unescaped("'word") == "'word"
    assert unescaped("a'=1") == "a'=1"
    assert unescaped("'x;'y") == "'x;'y"


def test_the_apostrophes_are_taken_away_exactly_as_they_were_put() -> None:
    for value in random_values(20_261_225, 20_000):
        assert unescaped(escaped(value)) == value, repr(value)

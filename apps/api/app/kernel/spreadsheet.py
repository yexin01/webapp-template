"""What a spreadsheet must not evaluate, for every CSV file the application writes (CSV-04, AUD-07). Standard library
and ``app.kernel.text`` only.

A spreadsheet takes a cell that begins with ``=``, ``+``, ``-``, ``@``, a tab or a line break for a formula, and in
some locales their full-width forms too (OWASP, "CSV Injection",
https://owasp.org/www-community/attacks/CSV_Injection, read on 2026-12-25). So a text value that could begin a formula
is written with an apostrophe in front of it (``escaped``), and a file read back loses exactly that apostrophe
(``unescaped``). A cell can begin inside a value as well: after a semicolon or a tab, where a spreadsheet set to another
separator splits the line, and after a line break, where it starts a row. Spaces, characters that show nothing
(``app.kernel.text.shows_something``), apostrophes and, inside a value, quotes in front of the formula character do not
hide it.

Write the value of ``escaped`` as a cell in quotes, its own quotes doubled.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import pairwise

from app.kernel.text import HIDING, shows_something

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

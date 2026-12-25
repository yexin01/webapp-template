"""Cutting a long text into parts a model reads one at a time, and putting the parts back (TXT-02).

A part ends where a paragraph ends. A paragraph longer than a part is cut where a line or a sentence ends, a
sentence longer than a part between two words, and a word longer than a part after a whole character: not before a
combining mark, a variation selector or a joiner, where one of the 64 places before the limit avoids it. (A Python
string is made of code points, so a character outside the basic plane is never cut in two.)

What stood between two parts is kept apart from them (``gaps``), so that parts that were translated go back between
the same blank lines. The same text gives the same parts, and the work grows with the length of the text and no
faster: every pattern starts at one character that cannot start it twice, and every walk over whitespace passes each
character once. Standard library only.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

# Two line ends with nothing but spaces between them, and all the whitespace after: a blank line or several. It
# starts at a line end, never at a space, so a long run of spaces is read once.
_BLANK_LINES = re.compile(r"\n[^\S\n]*\n\s*")
# Where a paragraph may be cut: after the mark that ends a sentence (. ! ? and the ellipsis) and what closes a
# quotation or a bracket after it, when whitespace follows; after the full-width marks (the ideographic full stop,
# the full-width ! and ?), which no space follows; at a line end.
_CLOSING = "\"')\\]\u00bb\u201d\u2019"  # " ' ) ] and the closing guillemet and curly quotes
_WIDE_CLOSING = "\u300d\u300f\uff09"  # the closing corner brackets and the full-width parenthesis
_SENTENCE_END = re.compile(
    rf"(?P<spaced>[.!?\u2026][{_CLOSING}]*)\s+"
    rf"|(?P<unspaced>[\u3002\uff01\uff1f][{_CLOSING}{_WIDE_CLOSING}]*)\s*"
    r"|\n\s*"
)
_WORD_SEARCH = 200  # how far before the limit a space is looked for
_MARK_SEARCH = 64  # and how far a place that does not cut a character
_MARKS = frozenset({"Mn", "Mc", "Me"})
_JOINER = "\u200d"

Span = tuple[int, int]


@dataclass(frozen=True)
class Parts:
    """A text as its parts and what stood around them: ``lead``, then each part followed by its gap (one fewer
    than the parts), then ``trail``. No part is empty, and none starts or ends with whitespace."""

    lead: str
    parts: tuple[str, ...]
    gaps: tuple[str, ...]
    trail: str

    def joined(self, parts: Sequence[str], between: str = "") -> str:
        """The text again with ``parts`` in the places of its own: as many, in the same order. ``between`` goes where
        nothing stood between two parts, as after a full stop of Chinese."""
        if len(parts) != len(self.parts):
            raise ValueError("as many parts as the text was cut into")
        pieces = [self.lead]
        for part, gap in zip(parts, (*(gap or between for gap in self.gaps), ""), strict=False):
            pieces += (part, gap)
        return "".join((*pieces, self.trail))


def split_into_parts(text: str, limit: int) -> Parts:
    """``text`` in parts of at most ``limit`` characters. A text of whitespace alone has no part."""
    if limit < 1:
        raise ValueError("a part holds at least one character")
    first = len(text) - len(text.lstrip())
    last = len(text.rstrip())
    if first >= last:
        return Parts(text, (), (), "")
    spans: list[Span] = []
    start = first
    for piece_start, piece_end in _pieces(text, first, last, limit):
        if spans and piece_end - start <= limit:
            spans[-1] = (start, piece_end)  # this piece too is in the part
        else:
            start = piece_start
            spans.append((piece_start, piece_end))
    return Parts(
        lead=text[:first],
        parts=tuple(text[start:end] for start, end in spans),
        gaps=tuple(text[end:start] for (_, end), (start, _) in pairwise(spans)),
        trail=text[last:],
    )


def _pieces(text: str, first: int, last: int, limit: int) -> Iterator[Span]:
    """The smallest pieces a part is made of, each no longer than ``limit``: paragraphs, and of a paragraph that is
    too long its sentences, and of a sentence that is too long its runs of words or of characters."""
    for start, end in _between(text, first, last, _BLANK_LINES):
        if end - start <= limit:
            yield start, end
            continue
        for sentence_start, sentence_end in _between(text, start, end, _SENTENCE_END):
            while sentence_end - sentence_start > limit:
                cut, after = _cut(text, sentence_start, sentence_start + limit)
                yield sentence_start, cut
                sentence_start = after
            if sentence_start < sentence_end:
                yield sentence_start, sentence_end


def _between(text: str, first: int, last: int, gap: re.Pattern[str]) -> Iterator[Span]:
    """What stands between the matches of ``gap`` in ``text[first:last]``, without the whitespace at its end."""
    start = first
    for found in gap.finditer(text, first, last):
        index = found.lastgroup
        end = _before_spaces(text, start, found.end(index) if index else found.start())
        if end > start:
            yield start, end
        start = max(start, found.end())
    if start < last:
        yield start, last


def _cut(text: str, start: int, limit: int) -> Span:
    """Where a run longer than a part ends, and where the next one starts: at the last space near ``limit``, or
    else at a place near it that cuts no character in two, or else at ``limit``."""
    for index in range(limit, max(start, limit - _WORD_SEARCH), -1):
        if text[index].isspace():
            after = index + 1
            while text[after].isspace():  # the run does not end in whitespace, so this stops inside it
                after += 1
            return _before_spaces(text, start, index), after
    for index in range(limit, max(start, limit - _MARK_SEARCH), -1):
        if not _continues(text, index):
            return index, index
    return limit, limit


def _before_spaces(text: str, start: int, end: int) -> int:
    while end > start and text[end - 1].isspace():
        end -= 1
    return end


def _continues(text: str, index: int) -> bool:
    """Whether the character at ``index`` belongs to the one before it: a combining mark, a variation selector, a
    skin tone, or either side of a zero-width joiner."""
    character = text[index]
    return (
        unicodedata.category(character) in _MARKS
        or "\ufe00" <= character <= "\ufe0f"
        or "\U0001f3fb" <= character <= "\U0001f3ff"
        or "\U000e0100" <= character <= "\U000e01ef"
        or character == _JOINER
        or text[index - 1] == _JOINER
    )

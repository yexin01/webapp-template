"""How a document is cut into passages (RAG-04). A passage is about ``CHUNK_CHARACTERS`` long and never longer. It is
cut where the text has a seam: before a heading, between paragraphs, at the end of a sentence, between words, and only
then anywhere, though never between a letter and its mark. Each passage after the first of a run repeats the end of
the one before, so that a sentence on the seam is whole in one of them; ``overlap`` says how many characters, and a
reader of several neighbours takes them out again.

A passage keeps the label of its place (a page, a sheet, a heading). Parts with different labels share a passage only
when both are short. No passage is made of pieces of which nothing is seen (``kernel.text.shows_something``).

A passage is embedded under a line that says what it is about, its document's title and its place in it
(``embedded_text``): a passage seldom says that itself. The passage as it is stored, returned and given to a model is
its own text.

A document's text is from outside, so cutting it takes no longer than in proportion to its length, whatever it holds:
a pattern begins a match only where a run begins and gives nothing back, a search looks a bounded way, and lengths
are counted as pieces are added, never by joining them again."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.kernel.text import one_line, shows_something, visible

CHUNK_CHARACTERS = 1_800
OVERLAP_CHARACTERS = 200
# A part shorter than this may share a passage with a neighbour of another label, if the neighbour is short too.
SHORT_PART_CHARACTERS = 600
MAX_CHUNKS = 2_000
_MAX_LABEL = 200
_MAX_HEADING = 100
_MAX_ABOUT = 200  # the line above a passage as it is embedded
# The longest piece that fits beside the repeated end of the passage before it and a paragraph break.
_PIECE = CHUNK_CHARACTERS - OVERLAP_CHARACTERS - 2
# How far back a cut through characters looks for a place that does not split a letter from its marks.
_LOOK_BACK = 32

# A blank line, or a run of them: any whitespace between two newlines.
_BLANK_LINES = re.compile(r"\n(?:[^\S\n]*+\n)++")
# A longer run of spaces says nothing that one does not.
_LONG_GAP = re.compile(r"(?<![^\S\n])[^\S\n]{200,}+")
_HEADING = re.compile(r"#{1,6}[ \t]+[^\n]+")
# A line that opens a fenced block of code, as CommonMark has it but with any indentation (a block in a list): three or
# more backticks with no other backtick on the line, or three or more tildes. It ends at a fence of the same mark, at
# least as long, with nothing after it.
_FENCE_OPENING = re.compile(r"[ \t]*+(`{3,}+(?=[^`]*+\Z)|~{3,}+)")
_FENCE_CLOSING = re.compile(r"[ \t]*+(`{3,}+|~{3,}+)[ \t]*+")
# Where a sentence ends: a Latin stop with the quotes and brackets after it, before a space; the Chinese or Japanese
# full stop, exclamation or question mark (U+3002, U+FF01, U+FF1F) with what closes after it; a newline.
_SENTENCE_END = re.compile(
    r"(?<![.!?\u2026])[.!?\u2026]++[\"'\u201d\u2019\u00bb)\]]*+\s+"
    r"|[\u3002\uff01\uff1f]++[\"'\u201d\u2019\u300d\u300f\uff09\u3011]*+\s*|\n"
)
_WORD_END = re.compile(r"\s+")
_SEAM = re.compile(r"\s+|[\u3002\uff01\uff1f]")


@dataclass(frozen=True, slots=True)
class Chunk:
    label: str
    text: str
    overlap: int  # its first characters repeat the end of the passage before it
    # It begins a run of its own, so that nothing of the passage before it goes on into it: a search that joins the
    # two puts a blank line between them. A cut inside a run of text leaves no such line, with an overlap or without.
    starts_run: bool


class Cut(Protocol):
    """What ``joined`` reads of a passage as it was cut."""

    @property
    def text(self) -> str: ...
    @property
    def overlap(self) -> int: ...
    @property
    def starts_run(self) -> bool: ...


def joined(passages: Sequence[Cut]) -> str:
    """The text of passages that follow each other in their document: each without what it repeats of the one before
    it, with a blank line before one that begins a run of its own. "" for none."""
    return "".join(
        passage.text if n == 0 else ("\n\n" if passage.starts_run else "") + passage.text[passage.overlap :]
        for n, passage in enumerate(passages)
    )


@dataclass(frozen=True, slots=True)
class _Unit:
    """A piece that is never cut again: a heading, a paragraph, or a part of one."""

    joiner: str  # what stands between it and the piece before it in the text
    text: str
    label: str  # of its part
    short: bool  # whether its part is short
    heading: str  # the heading it stands under, its own when it is one
    is_heading: bool


class _Filling:
    """The passage being filled: its pieces, and their length, counted as they are added."""

    def __init__(self, prefix: str = "", *, follows: bool = False) -> None:
        self.units: list[_Unit] = []
        self.prefix = prefix  # the repeated end of the passage before
        self.follows = follows  # whether a passage of this run stands before it: the joiner before a piece is kept
        self.short = True  # whether every part its pieces come from is short
        self._joined = 0

    def add(self, unit: _Unit) -> None:
        self.units.append(unit)
        self.short = self.short and unit.short
        self._joined += len(unit.joiner) + len(unit.text)

    def take_last(self) -> _Unit:
        unit = self.units.pop()
        self._joined -= len(unit.joiner) + len(unit.text)
        return unit

    def length(self, more: _Unit | None = None) -> int:
        """The length of its text, with ``more`` added to it."""
        joined = self._joined + (len(more.joiner) + len(more.text) if more else 0)
        return len(self.prefix) + joined if self.follows else joined - len(self.units[0].joiner)

    def close(self, chunks: list[Chunk]) -> Chunk | None:
        """Add its passage to ``chunks`` and return it; None, adding nothing, when nothing is seen of its own pieces.
        Such a passage would be embedded under its document's title, found by the title alone, and show nothing."""
        seen = any(shows_something(unit.text) for unit in self.units)
        if not (seen or (self.follows and self._goes_on_a_letter(chunks[-1].text))):
            return None
        chunks.append(self.chunk())
        return chunks[-1]

    def _goes_on_a_letter(self, before: str) -> bool:
        """Whether it goes on, without a break, from the letter that ``before`` ends in: the marks of a letter that has
        more of them than a passage holds. Cut from their letter, they are still seen on it."""
        first = self.units[0]
        return not (first.joiner or before[-1].isspace()) and _joined(before[-1] + first.text[0], 1)

    def chunk(self) -> Chunk:
        joined = "".join(unit.joiner + unit.text for unit in self.units)
        text = self.prefix + joined if self.follows else joined[len(self.units[0].joiner) :]
        labels = list(dict.fromkeys(unit.label for unit in self.units if unit.label))
        label = one_line(", ".join(labels) if labels else self.units[0].heading, _MAX_LABEL)
        return Chunk(label, text, len(self.prefix), starts_run=not self.follows)


def split_into_passages(parts: Iterable[tuple[str, str]]) -> list[Chunk]:
    """``parts`` (label, text) as passages in order. Cutting stops at one past ``MAX_CHUNKS``: a caller that gets
    more refuses the document."""
    chunks: list[Chunk] = []
    filling = _Filling()
    for unit in _units(parts):
        if filling.units and unit.label != filling.units[-1].label and not (unit.short and filling.short):
            filling.close(chunks)
            filling = _Filling()
        elif filling.units and (
            filling.length(unit) > CHUNK_CHARACTERS or (unit.is_heading and filling.length() > CHUNK_CHARACTERS // 2)
        ):
            # A heading goes with what follows it, never at the end of a passage.
            room = CHUNK_CHARACTERS - len(unit.joiner) - len(unit.text)
            carried = [filling.take_last() for _ in range(_headings_to_carry(filling.units, room))][::-1]
            closed = filling.close(chunks)
            rest = sum(len(u.joiner) + len(u.text) for u in [*carried, unit])
            most = min(OVERLAP_CHARACTERS, CHUNK_CHARACTERS - rest)
            # After a passage that is not made there is nothing to repeat: the next one begins a run of its own.
            filling = _Filling(_tail(closed.text, most), follows=True) if closed else _Filling()
            for heading in carried:
                filling.add(heading)
        filling.add(unit)
        if len(chunks) > MAX_CHUNKS:
            return chunks[: MAX_CHUNKS + 1]
    if filling.units:
        filling.close(chunks)
    return chunks[: MAX_CHUNKS + 1]


def _headings_to_carry(units: list[_Unit], room: int) -> int:
    """How many headings at the end of ``units`` go on to the next passage, which has ``room`` left for them: all that
    stand there together, as far as they fit. A passage of nothing but headings gives only its last one away, so that
    a list of headings does not become one passage each."""
    standing = next((count for count, unit in enumerate(reversed(units)) if not unit.is_heading), len(units))
    if standing == len(units):
        standing = min(1, len(units) - 1)
    carried = 0
    while carried < standing:
        room -= len(units[-1 - carried].joiner) + len(units[-1 - carried].text)
        if room < 0:
            break
        carried += 1
    return carried


def embedded_text(title: str, label: str, text: str) -> str:
    """What the embedding model is sent for a passage (RAG-04, RAG-05): one line with the document's ``title`` and,
    where there is one, the passage's ``label``, then the text. Three contracts from one template can then be told apart
    by whom they are with."""
    about = f"{title} ({label})" if label else title
    return f"{one_line(about, _MAX_ABOUT)}\n\n{text}"


def content_hash(parts: Iterable[tuple[str, str]]) -> bytes:
    """What "the same content" is: the text as it is kept, labels aside."""
    texts = [text for text in (_kept(raw) for _, raw in parts) if text]
    return hashlib.sha256("\n\n".join(texts).encode()).digest()


def _kept(text: str) -> str:
    """A part's text as passages keep it: without hidden characters, a run of blank lines as one, a long run of
    spaces as one. The blank lines between two pieces would otherwise make a passage longer than it may be."""
    return _LONG_GAP.sub(" ", _BLANK_LINES.sub("\n\n", visible(text))).strip()


class _Code:
    """Whether the lines read so far leave the text inside a fenced block of code, where a "#" line is a comment."""

    def __init__(self) -> None:
        self.fence = ""  # what opened the block that is open
        self.wrapper = ""  # the fence a whole part stands in, which opens nothing

    def holds(self, line: str) -> bool:
        """Whether ``line`` is code, or a fence of it. Every line is given here, in order."""
        if self.fence:
            closing = _FENCE_CLOSING.fullmatch(line)
            if closing and closing[1].startswith(self.fence):
                self.fence = ""
            return True
        opening = _FENCE_OPENING.match(line)
        if opening and opening[1] != self.wrapper:
            self.fence = opening[1]
        return opening is not None


def _wrapper(text: str) -> str:
    """The fence that ``text`` as a whole stands in, or "". The web reader shows a text file as one block of code
    (SCR-07), in a bare fence that nothing in the file repeats: the headings of such a text are still its headings."""
    opening = _FENCE_OPENING.fullmatch(text.partition("\n")[0])
    if opening is None:
        return ""
    fence = opening[1]
    return fence if text.endswith(f"\n{fence}") and text.count(fence) == 2 else ""


def _units(parts: Iterable[tuple[str, str]]) -> Iterator[_Unit]:
    heading, code = "", _Code()
    for raw_label, raw_text in parts:
        label, text = one_line(raw_label, _MAX_LABEL), _kept(raw_text)
        if not text:
            continue
        short = len(text) < SHORT_PART_CHARACTERS
        code.wrapper = _wrapper(text)
        for block in text.split("\n\n"):
            for segment, joiner, is_heading in _segments(block, code):
                if is_heading:
                    heading = one_line(segment.lstrip("#"), _MAX_HEADING)
                for position, piece in enumerate(_pieces(segment)):
                    yield _Unit(joiner if position == 0 else "", piece, label, short, heading, is_heading)


def _segments(block: str, code: _Code) -> Iterator[tuple[str, str, bool]]:
    """A block as its headings and what stands between them, each with what precedes it and whether it is one."""
    lines: list[str] = []
    before = "\n\n"
    for line in block.split("\n"):
        # A heading is one piece: a line too long to be one is text.
        if not code.holds(line) and len(line) <= _PIECE and _HEADING.fullmatch(line):
            if lines:
                yield "\n".join(lines), before, False
                lines, before = [], "\n"
            yield line, before, True
            before = "\n"
            continue
        lines.append(line)
    if lines:
        yield "\n".join(lines), before, False


def _pieces(segment: str) -> Iterator[str]:
    if len(segment) <= _PIECE:
        yield segment
        return
    for sentence in _split_after(segment, _SENTENCE_END):
        if len(sentence) <= _PIECE:
            yield sentence
            continue
        for word in _split_after(sentence, _WORD_END):
            yield from _by_characters(word)


def _split_after(text: str, seam: re.Pattern[str]) -> Iterator[str]:
    """``text`` cut after each match of ``seam``: nothing is lost, the whitespace stays with the piece before."""
    start = 0
    for match in seam.finditer(text):
        yield text[start : match.end()]
        start = match.end()
    if start < len(text):
        yield text[start:]


def _by_characters(text: str) -> Iterator[str]:
    start = 0
    while len(text) - start > _PIECE:
        end = start + _PIECE
        cut = next((at for at in range(end, end - _LOOK_BACK, -1) if not _joined(text, at)), end)
        yield text[start:cut]
        start = cut
    yield text[start:]


def _joined(text: str, at: int) -> bool:
    """Whether the character at ``at`` (above 0) belongs to the one before it: a combining mark, or what a joiner
    ties to it."""
    return unicodedata.category(text[at]).startswith("M") or text[at] == "\u200d" or text[at - 1] == "\u200d"


def _tail(text: str, limit: int) -> str:
    """The end of ``text``, at most ``limit`` characters, started at a word or a sentence where one is near."""
    if limit <= 0:
        return ""
    cut = max(0, len(text) - limit)
    if cut and not text[cut - 1].isspace() and (seam := _SEAM.search(text, cut, cut + limit // 2)):
        cut = seam.end()
    while 0 < cut < len(text) and _joined(text, cut):
        cut += 1
    return text[cut:]

"""How a document is cut into passages (RAG-04). A passage is about ``CHUNK_CHARACTERS`` long and never longer. It is
cut where the text has a seam: before a heading, between paragraphs, at the end of a sentence, between words, and only
then anywhere, though never between a letter and its mark. Each passage after the first of a run repeats the end of
the one before, so that a sentence on the seam is whole in one of them; ``overlap`` says how many characters, and a
reader of several neighbours takes them out again.

A passage keeps the label of its place (a page, a sheet, a heading). Parts with different labels share a passage only
when both are short."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from app.kernel.text import one_line, visible

CHUNK_CHARACTERS = 1_800
OVERLAP_CHARACTERS = 200
# A part shorter than this may share a passage with a neighbour of another label, if the neighbour is short too.
SHORT_PART_CHARACTERS = 600
MAX_CHUNKS = 2_000
_MAX_LABEL = 200
_MAX_HEADING = 100
# The longest piece that fits beside the repeated end of the passage before it and a paragraph break.
_PIECE = CHUNK_CHARACTERS - OVERLAP_CHARACTERS - 2

_BLANK_LINES = re.compile(r"(\n(?:[ \t]*\n)+)")
_HEADING = re.compile(rf"#{{1,6}}[ \t]+([^\n]{{1,{_MAX_HEADING}}})")
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’»)\]]*\s+|[。！？]+[\"'”’」』）】]*\s*|\n")
_WORD_END = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class Chunk:
    label: str
    text: str
    overlap: int  # its first characters repeat the end of the passage before it


@dataclass(frozen=True, slots=True)
class _Unit:
    """A piece that is never cut again: a heading, a paragraph, or a part of one."""

    joiner: str  # what stands between it and the piece before it in the text
    text: str
    label: str  # of its part
    short: bool  # whether its part is short
    heading: str  # the heading it stands under, its own when it is one
    is_heading: bool


def split_into_passages(parts: Iterable[tuple[str, str]]) -> list[Chunk]:
    """``parts`` (label, text) as passages in order. Cutting stops at one past ``MAX_CHUNKS``: a caller that gets
    more refuses the document."""
    chunks: list[Chunk] = []
    body: list[_Unit] = []
    prefix = ""  # the repeated end of the passage before
    started = False  # whether a passage of this run of labels exists, so that the joiner before a piece is kept

    def text_of(pieces: list[_Unit]) -> str:
        joined = "".join(unit.joiner + unit.text for unit in pieces)
        return prefix + joined if started else joined[len(pieces[0].joiner) :]

    def emit(pieces: list[_Unit]) -> str:
        text = text_of(pieces)
        labels = list(dict.fromkeys(unit.label for unit in pieces if unit.label))
        label = one_line(", ".join(labels) if labels else pieces[0].heading, _MAX_LABEL)
        chunks.append(Chunk(label, text, len(prefix) if started else 0))
        return text

    for unit in _units(parts):
        if body and unit.label != body[-1].label and not (unit.short and all(u.short for u in body)):
            emit(body)
            body, prefix, started = [], "", False
        elif body and (
            len(text_of([*body, unit])) > CHUNK_CHARACTERS
            or (unit.is_heading and len(text_of(body)) > CHUNK_CHARACTERS // 2)
        ):
            # A heading goes with what follows it, never at the end of a passage.
            carried = [body.pop()] if body[-1].is_heading and len(body) > 1 else []
            previous = emit(body)
            body, started = carried, True
            rest = "".join(u.joiner + u.text for u in [*carried, unit])
            prefix = _tail(previous, min(OVERLAP_CHARACTERS, CHUNK_CHARACTERS - len(rest)))
        body.append(unit)
        if len(chunks) > MAX_CHUNKS:
            return chunks[: MAX_CHUNKS + 1]
    if body:
        emit(body)
    return chunks[: MAX_CHUNKS + 1]


def content_hash(parts: Iterable[tuple[str, str]]) -> bytes:
    """What "the same content" is: the text as it is kept, without hidden characters, labels aside."""
    texts = [text for text in (visible(raw).strip() for _, raw in parts) if text]
    return hashlib.sha256("\n\n".join(texts).encode()).digest()


def _units(parts: Iterable[tuple[str, str]]) -> Iterator[_Unit]:
    heading = ""
    for raw_label, raw_text in parts:
        label, text = one_line(raw_label, _MAX_LABEL), visible(raw_text).strip()
        if not text:
            continue
        short = len(text) < SHORT_PART_CHARACTERS
        joiner = "\n\n"
        for index, block in enumerate(_BLANK_LINES.split(text)):
            if index % 2:  # the blank lines between two blocks
                joiner = block
                continue
            for segment, before, is_heading in _segments(block, joiner):
                if is_heading:
                    heading = one_line(segment.lstrip("#"), _MAX_HEADING)
                for position, piece in enumerate(_pieces(segment)):
                    yield _Unit(before if position == 0 else "", piece, label, short, heading, is_heading)


def _segments(block: str, joiner: str) -> Iterator[tuple[str, str, bool]]:
    """A block as its headings and what stands between them, each with what precedes it and whether it is one."""
    lines: list[str] = []
    before = joiner
    for line in block.split("\n"):
        if _HEADING.fullmatch(line):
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
        cut = start + _PIECE
        while cut > start + 1 and _joined(text, cut):
            cut -= 1
        yield text[start:cut]
        start = cut
    yield text[start:]


def _joined(text: str, at: int) -> bool:
    """Whether the character at ``at`` belongs to the one before it: a combining mark, or what follows a joiner."""
    return unicodedata.category(text[at]).startswith("M") or text[at] == "\u200d" or text[at - 1] == "\u200d"


def _tail(text: str, limit: int) -> str:
    """The end of ``text``, at most ``limit`` characters, started at a word or a sentence where one is near."""
    if limit <= 0:
        return ""
    cut = max(0, len(text) - limit)
    if cut and not text[cut - 1].isspace():
        seam = re.compile(r"\s+|[。！？]").search(text, cut, cut + limit // 2)
        if seam:
            cut = seam.end()
    while cut < len(text) and _joined(text, cut):
        cut += 1
    return text[cut:]

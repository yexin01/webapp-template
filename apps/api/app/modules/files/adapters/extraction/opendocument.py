"""OpenDocument text, spreadsheet and presentation (FILE-11): a ZIP whose ``content.xml`` holds the document."""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator
from xml.etree.ElementTree import Element

from app.modules.files.adapters.extraction.common import (
    MAX_CHARACTERS,
    MAX_PAGES,
    Archive,
    Parts,
    UnreadableError,
    attribute,
    feed,
    local,
    parse_xml,
    xml_parser,
)
from app.modules.files.adapters.extraction.office import MAX_TAB_GAP, shown_number
from app.modules.files.domain import NO_PLACE_LABEL, ODP, ODS, FileCode

_MANIFEST = "META-INF/manifest.xml"
# The document type OpenOffice.org named at the top of a manifest, and TextEdit and others still name. With no
# declarations of its own, and none loaded, it says nothing, so it is taken off before the XML is read. One with
# declarations stays, and the parser refuses it.
_NAMED_TYPE = re.compile(rb"<!DOCTYPE[^<>\[\]]{0,500}>")
_CONTENT = "content.xml"
_MACRO_FOLDERS = ("Basic/", "Scripts/")  # LibreOffice's Basic macros, and scripts in other languages
_DRAWING = "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
_SVG = "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"
_DESCRIPTIONS = frozenset({f"{_SVG}}}title", f"{_SVG}}}desc"})  # what a picture is said to show
# Elements whose words the document does not show where it shows its text: a deleted change, a comment, a number of a
# note, the small text over a word, a script, and the speaker notes of a slide, which are read on their own.
_NOT_SHOWN = frozenset(
    {"tracked-changes", "annotation", "note-citation", "ruby-text", "scripts", "forms", "object", "object-ole", "notes"}
)
_SLIDE_FIELDS = frozenset({"page-number", "date", "time"})  # they say nothing about the slide
_MAX_SPACES = 100  # that one element can stand for
_WHITE_SPACE = re.compile("[ \t\r\n]+")


def read_opendocument(archive: Archive, kind: str, parts: Parts) -> None:
    """Add the text of the document; ``kind`` is what its ``mimetype`` entry says it is."""
    if _encrypted(archive):
        raise UnreadableError(FileCode.ENCRYPTED)
    if any(name.startswith(_MACRO_FOLDERS) for name in archive.names):
        raise UnreadableError(FileCode.MACROS)
    if kind == ODS:
        _read_sheets(archive, parts)
    elif kind == ODP:
        _read_slides(archive, parts)
    else:
        _read_document(archive, parts)


def _encrypted(archive: Archive) -> bool:
    """Whether the manifest says of any entry, or of the whole package, that it is encrypted."""
    if _MANIFEST not in archive.names:
        return False
    chunks = archive.chunks(_MANIFEST)
    first = _NAMED_TYPE.sub(b"", next(chunks, b""), count=1)
    return any(local(e.tag) == "encryption-data" for e in parse_xml(itertools.chain([first], chunks)).iter())


def _body(archive: Archive, kind: str) -> Element:
    """The ``office:<kind>`` element of ``content.xml``."""
    root = parse_xml(archive.chunks(_CONTENT))
    for body in (e for e in root if local(e.tag) == "body"):
        for found in (e for e in body if local(e.tag) == kind):
            return found
    raise UnreadableError(FileCode.DAMAGED)


def _count(value: str | None) -> int:
    """A count of repetitions: 1 when none is given, and a great one for one too long to be read."""
    if value is None or not (value.isascii() and value.isdigit()):
        return 1
    return max(int(value), 1) if len(value) <= 9 else 10**9


def _collapsed(data: list[str]) -> str:
    return _WHITE_SPACE.sub(" ", "".join(data))


class _Words:
    """The words of a tree of OpenDocument, as its reader sees them: paragraphs, headings and table rows, in order.
    Footnotes and endnotes are collected apart."""

    def __init__(self, *, slide: bool = False) -> None:
        self.footnotes: list[str] = []
        self.endnotes: list[str] = []
        self._slide = slide
        self._stood_for = 0  # the characters that elements stand for, which the file does not hold as text

    def blocks(self, element: Element) -> Iterator[tuple[bool, str]]:
        """(a heading, its text) of each paragraph, heading and table row."""
        for child in element:
            tag = local(child.tag)
            if self._hidden(child):
                continue
            if tag in ("p", "h"):
                boxes: list[Element] = []
                yield tag == "h", self._paragraph(child, boxes)
                for box in boxes:  # what a frame or a shape holds, after the paragraph it is anchored to
                    yield from self.blocks(box)
            elif tag == "table":
                for row in _rows(child):
                    yield False, "\t".join(self._cell(c) for c in row if local(c.tag) == "table-cell")
            else:
                yield from self.blocks(child)

    def lines(self, element: Element) -> str:
        return "\n".join(text for _, text in self.blocks(element) if text.strip())

    def _hidden(self, element: Element) -> bool:
        tag = local(element.tag)
        if tag in _NOT_SHOWN or element.tag in _DESCRIPTIONS or tag.endswith("-source"):  # an index's template
            return True
        return self._slide and tag in _SLIDE_FIELDS

    def _cell(self, cell: Element) -> str:
        return " ".join(text for _, text in self.blocks(cell) if text.strip())

    def _paragraph(self, paragraph: Element, boxes: list[Element]) -> str:
        written: list[str] = []
        data: list[str] = []
        self._inline(paragraph, boxes, written, data)
        written.append(_collapsed(data))
        return "".join(written).strip(" ")

    def _inline(self, element: Element, boxes: list[Element], written: list[str], data: list[str]) -> None:
        """Runs of character data go to ``data``, where white space is one space; what a space, tab or line-break
        element stands for goes to ``written`` as it is."""
        data.append(element.text or "")
        for child in element:
            tag = local(child.tag)
            stands_for = None
            if tag == "s":
                stands_for = " " * min(_count(attribute(child, "c")), _MAX_SPACES)
            elif tag == "tab":
                stands_for = "\t"
            elif tag == "line-break":
                stands_for = "\n"
            elif tag == "note":
                self._note(child)
            elif child.tag.startswith(f"{_DRAWING}}}"):
                boxes.append(child)
            elif not self._hidden(child):
                self._inline(child, boxes, written, data)
            if stands_for is not None:
                self._stood_for += len(stands_for)
                if self._stood_for > MAX_CHARACTERS:
                    raise UnreadableError(FileCode.TOO_LARGE)
                written.extend((_collapsed(data), stands_for))
                data.clear()
            data.append(child.tail or "")

    def _note(self, note: Element) -> None:
        notes = self.endnotes if attribute(note, "note-class") == "endnote" else self.footnotes
        for body in (e for e in note if local(e.tag) == "note-body"):
            notes.extend(text for _, text in self.blocks(body) if text.strip())


def _rows(table: Element) -> Iterator[Element]:
    for child in table:
        tag = local(child.tag)
        if tag == "table-row":
            yield child
        elif tag in ("table-header-rows", "table-rows", "table-row-group"):
            yield from _rows(child)


# -- Text --------------------------------------------------------------------------------------------------------------


def _read_document(archive: Archive, parts: Parts) -> None:
    """A part for each heading's section; then the footnotes and endnotes."""
    words = _Words()
    label, characters = NO_PLACE_LABEL, 0
    lines: list[str] = []
    for heading, text in words.blocks(_body(archive, "text")):
        if not text.strip():
            continue
        if heading:
            parts.add(label, "\n".join(lines))
            label, lines, characters = text, [], 0
        lines.append(text)
        characters += len(text)
        if characters > parts.remaining:
            raise UnreadableError(FileCode.TOO_LARGE)
    parts.add(label, "\n".join(lines))
    parts.add("Footnotes", "\n".join(words.footnotes))
    parts.add("Endnotes", "\n".join(words.endnotes))


# -- Presentation ------------------------------------------------------------------------------------------------------


def _read_slides(archive: Archive, parts: Parts) -> None:
    """A part per slide, in order, with its speaker notes."""
    slides = [e for e in _body(archive, "presentation") if local(e.tag) == "page"]
    if len(slides) > MAX_PAGES:
        raise UnreadableError(FileCode.TOO_LARGE)
    words = _Words(slide=True)
    for number, slide in enumerate(slides, start=1):
        text = words.lines(slide)
        notes = "\n".join(filter(None, (words.lines(n) for n in slide if local(n.tag) == "notes")))
        parts.add(f"Slide {number}", f"{text}\nNotes:\n{notes}" if notes else text)


# -- Spreadsheet -------------------------------------------------------------------------------------------------------


def _read_sheets(archive: Archive, parts: Parts) -> None:
    """A part per sheet, its rows as tab-separated text. ``content.xml`` is streamed, so that the rows and cells that
    repeat by the thousand, mostly empty, cost little."""
    reader = _Sheets(parts)
    parser = xml_parser()
    parser.StartElementHandler = reader.start
    parser.EndElementHandler = reader.end
    parser.CharacterDataHandler = reader.data
    feed(parser, archive.chunks(_CONTENT))


def _value(attributes: dict[str, str]) -> str:
    """A cell that shows no text, as its value says."""
    kind = attributes.get("value-type", "")
    if kind in ("float", "currency", "percentage"):
        return shown_number(attributes.get("value", ""), percent=kind == "percentage")
    if kind == "boolean":
        return attributes.get("boolean-value", "").upper()
    return attributes.get(f"{kind}-value", "") if kind in ("date", "time", "string") else ""


class _Sheets:
    """Collects the rows of each sheet while it is parsed. Every cell counts against the character budget as it is read,
    and every repetition before it is made."""

    def __init__(self, parts: Parts) -> None:
        self._parts = parts
        self._budget = parts.remaining
        self._sheets = 0
        self._name: str | None = None  # of the sheet being read
        self._lines: list[str] = []
        self._cells: list[tuple[int, str, int]] = []  # column, text, how many times in a row
        self._column = 0
        self._row_times = 1
        self._cell: dict[str, str] | None = None  # the attributes of the cell being read
        self._paragraphs: list[str] = []
        self._written: list[str] = []  # of the paragraph being read
        self._data: list[str] | None = None  # its character data, None outside a paragraph
        self._skipped = 0  # how deep inside what is not shown

    def start(self, name: str, attributes: dict[str, str]) -> None:
        if self._skipped:
            self._skipped += 1
            return
        tag = local(name)
        values = {local(key): value for key, value in attributes.items()}
        if tag == "covered-table-cell":  # hidden under a merged one: it keeps its column and gives nothing
            self._column += _count(values.get("number-columns-repeated"))
            self._skipped = 1
        elif self._is_skipped(name, tag):
            self._skipped = 1
        elif tag == "table":
            self._sheets += 1
            if self._sheets > MAX_PAGES:
                raise UnreadableError(FileCode.TOO_LARGE)
            self._name, self._lines = values.get("name", ""), []
        elif tag == "table-row":
            self._cells, self._column, self._row_times = [], 0, _count(values.get("number-rows-repeated"))
        elif tag == "table-cell":
            self._cell, self._paragraphs = values, []
        elif self._cell is not None:
            if tag == "p":
                self._written, self._data = [], []
            elif self._data is not None and tag in ("s", "tab", "line-break"):
                times = min(_count(values.get("c")), _MAX_SPACES) if tag == "s" else 1
                self._spend(times)
                self._written.extend((_collapsed(self._data), " " * times))
                self._data.clear()

    def data(self, text: str) -> None:
        if not self._skipped and self._data is not None:
            self._spend(len(text))  # what a paragraph holds is never collected past the bound
            self._data.append(text)

    def end(self, name: str) -> None:
        if self._skipped:
            self._skipped -= 1
            return
        tag = local(name)
        if tag == "p" and self._data is not None:
            self._paragraphs.append("".join([*self._written, _collapsed(self._data)]).strip(" "))
            self._written, self._data = [], None
        elif tag == "table-cell" and self._cell is not None:
            self._finish_cell()
        elif tag == "table-row" and self._cells:
            self._finish_row()
        elif tag == "table" and self._name is not None:
            self._parts.add(f"Sheet {self._name}", "\n".join(self._lines))
            self._name = None

    def _is_skipped(self, name: str, tag: str) -> bool:
        """Whether nothing within the element is what a sheet shows in its cells."""
        if tag == "table":
            return self._name is not None  # a table within a sheet
        if tag in _NOT_SHOWN or name in _DESCRIPTIONS or name.startswith(f"{_DRAWING}}}"):
            return True
        return tag in ("shapes", "note")  # what is drawn over the sheet, and notes, which a sheet has none of

    def _finish_cell(self) -> None:
        attributes = self._cell or {}
        self._cell = None
        times = _count(attributes.get("number-columns-repeated"))
        text = " ".join(self._paragraphs) or _value(attributes)
        text = text.replace("\t", " ").replace("\n", " ").replace("\r", " ")
        if text:
            self._spend((len(text) + 1) * times - len(" ".join(self._paragraphs)))  # its copies, before they are made
            self._cells.append((self._column, text, times))
        self._column += times

    def _finish_row(self) -> None:
        line: list[str] = []
        position: int | None = None
        for column, text, times in self._cells:
            gap = column if position is None else max(column - position, 1)
            line += ["\t" * min(gap, MAX_TAB_GAP), "\t".join([text] * times)]
            position = column + times - 1
        written = "".join(line)
        # The values were counted as their cells were read; what the row adds is its tabs and the end of its line.
        counted = sum((len(text) + 1) * times for _, text, times in self._cells)
        self._spend(max(len(written) + 1 - counted, 0))
        self._spend((len(written) + 1) * (self._row_times - 1))  # before the row is made as often as it is shown
        self._lines.extend([written] * self._row_times)
        self._cells = []

    def _spend(self, characters: int) -> None:
        self._budget -= characters
        if self._budget < 0:
            raise UnreadableError(FileCode.TOO_LARGE)

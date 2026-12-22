"""Word, PowerPoint and Excel (Office Open XML), read from their parts."""

from __future__ import annotations

import posixpath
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
from app.modules.files.domain import NO_PLACE_LABEL, FileCode

_HEADING_NAME = re.compile(r"heading [1-9]|title")
_HEADING_ID = re.compile(r"(?i)heading[1-9]")
_WRAPPERS = frozenset({"sdt", "sdtContent", "customXml", "ins", "moveTo", "smartTag"})
_NOT_TEXT = frozenset({"pPr", "rPr", "del", "delText", "instrText", "moveFrom", "Fallback"})
_NOTE_SEPARATORS = frozenset({"separator", "continuationSeparator", "continuationNotice"})
_MAX_TAB_GAP = 50  # a cell far to the right is this many tabs on, not thousands
_MAX_SHARED_CHARACTERS = 4 * MAX_CHARACTERS
_MAX_SHARED_STRINGS = 2_000_000


def _children(element: Element, name: str) -> Iterator[Element]:
    """The ``name`` children, through the wrappers that Word puts around rows and cells."""
    for child in element:
        if local(child.tag) == name:
            yield child
        elif local(child.tag) in _WRAPPERS:
            yield from _children(child, name)


def _part_xml(archive: Archive, name: str) -> Element:
    return parse_xml(archive.chunks(name))


def _relationships(archive: Archive, part: str) -> list[tuple[str, str, str]]:
    """(id, type, target's name in the archive) of the relationships of ``part``."""
    folder, name = posixpath.split(part)
    rels = posixpath.join(folder, "_rels", f"{name}.rels")
    if rels not in archive.names:
        return []
    found = []
    for element in _part_xml(archive, rels):
        if element.get("TargetMode") == "External":
            continue
        target = element.get("Target", "")
        absolute = target.startswith("/")
        resolved = target.lstrip("/") if absolute else posixpath.normpath(posixpath.join(folder, target))
        found.append((element.get("Id", ""), element.get("Type", ""), resolved))
    return found


def _relationship_id(element: Element) -> str | None:
    return next((v for k, v in element.attrib.items() if k.endswith("relationships}id")), None)


# -- Word ----------------------------------------------------------------------------------------------------------


def read_docx(archive: Archive, parts: Parts) -> None:
    """A part for each heading's section; then the footnotes and endnotes."""
    heading_styles = _heading_styles(archive)
    root = _part_xml(archive, "word/document.xml")
    body = next((child for child in root if local(child.tag) == "body"), root)
    label, characters = NO_PLACE_LABEL, 0
    lines: list[str] = []
    for text, style, outline in _blocks(body):
        if not text.strip():
            continue
        if outline or (style is not None and (style in heading_styles or _HEADING_ID.fullmatch(style))):
            parts.add(label, "\n".join(lines))
            label, lines, characters = text, [], 0
        lines.append(text)
        characters += len(text)
        if characters > parts.remaining:
            raise UnreadableError(FileCode.TOO_LARGE)
    parts.add(label, "\n".join(lines))
    for entry, name in (("word/footnotes.xml", "Footnotes"), ("word/endnotes.xml", "Endnotes")):
        if entry in archive.names:
            notes = [n for n in _part_xml(archive, entry) if attribute(n, "type") not in _NOTE_SEPARATORS]
            parts.add(name, "\n".join(text for note in notes for text, _, _ in _blocks(note) if text.strip()))


def _heading_styles(archive: Archive) -> set[str]:
    if "word/styles.xml" not in archive.names:
        return set()
    found = set()
    for style in _part_xml(archive, "word/styles.xml"):
        if local(style.tag) != "style":
            continue
        name = next((attribute(c, "val") or "" for c in style if local(c.tag) == "name"), "")
        if _HEADING_NAME.fullmatch(name.lower()) or _outlined(style):
            found.add(attribute(style, "styleId") or "")
    return found


def _outlined(element: Element) -> bool:
    """Whether the element's paragraph properties set an outline level (9 is body text)."""
    for properties in (c for c in element if local(c.tag) == "pPr"):
        for child in properties:
            if local(child.tag) == "outlineLvl":
                level = attribute(child, "val") or ""
                return level.isdigit() and int(level) < 9
    return False


def _blocks(element: Element) -> Iterator[tuple[str, str | None, bool]]:
    """(text, style, outlined) of each paragraph and each table row, in order."""
    for child in element:
        tag = local(child.tag)
        if tag == "p":
            yield from _paragraph(child)
        elif tag == "tbl":
            for row in _children(child, "tr"):
                cells = (" ".join(t for t, _, _ in _blocks(cell) if t.strip()) for cell in _children(row, "tc"))
                yield "\t".join(cells), None, False
        elif tag != "Fallback":  # the old form of what mc:Choice holds
            yield from _blocks(child)


def _paragraph(paragraph: Element) -> Iterator[tuple[str, str | None, bool]]:
    boxes: list[Element] = []
    text = "".join(_inline(paragraph, boxes))
    style = None
    for properties in (c for c in paragraph if local(c.tag) == "pPr"):
        style = next((attribute(c, "val") for c in properties if local(c.tag) == "pStyle"), None)
    yield text, style, _outlined(paragraph)
    for box in boxes:
        yield from _blocks(box)


def _inline(element: Element, boxes: list[Element]) -> Iterator[str]:
    """The text of a paragraph's runs; its text boxes are collected, to be read after it."""
    for child in element:
        tag = local(child.tag)
        if tag == "t":
            yield child.text or ""
        elif tag == "tab":
            yield "\t"
        elif tag in ("br", "cr"):
            yield "\n"
        elif tag == "noBreakHyphen":
            yield "-"
        elif tag == "txbxContent":
            boxes.append(child)
        elif tag not in _NOT_TEXT:
            yield from _inline(child, boxes)


# -- PowerPoint ----------------------------------------------------------------------------------------------------


def read_pptx(archive: Archive, parts: Parts) -> None:
    """A part per slide, in the order of the presentation, with its speaker notes."""
    presentation = _part_xml(archive, "ppt/presentation.xml")
    targets = {i: target for i, _, target in _relationships(archive, "ppt/presentation.xml")}
    slides = [e for e in presentation.iter() if local(e.tag) == "sldId"]
    if len(slides) > MAX_PAGES:
        raise UnreadableError(FileCode.TOO_LARGE)
    for number, slide in enumerate(slides, start=1):
        name = targets.get(_relationship_id(slide) or "")
        if name is None:
            raise UnreadableError(FileCode.DAMAGED)
        text = _drawing_text(archive, name)
        for _, kind, target in _relationships(archive, name):
            if kind.endswith("/notesSlide"):
                notes = _drawing_text(archive, target)
                if notes.strip():
                    text = f"{text}\nNotes:\n{notes}"
                break
        parts.add(f"Slide {number}", text)


def _drawing_text(archive: Archive, name: str) -> str:
    return "\n".join(line for line in _drawing_lines(_part_xml(archive, name)) if line.strip())


def _drawing_lines(element: Element) -> Iterator[str]:
    for child in element:
        tag = local(child.tag)
        if tag == "p":
            yield "".join(_drawing_inline(child))
        elif tag == "tbl":
            for row in _children(child, "tr"):
                yield "\t".join(" ".join(_drawing_lines(cell)) for cell in _children(row, "tc"))
        elif tag != "Fallback":
            yield from _drawing_lines(child)


def _drawing_inline(paragraph: Element) -> Iterator[str]:
    for child in paragraph:
        tag = local(child.tag)
        kind = child.get("type", "")
        # A slide number or a date field says nothing about the slide.
        if tag == "r" or (tag == "fld" and kind != "slidenum" and not kind.startswith("datetime")):
            yield from (t.text or "" for t in child if local(t.tag) == "t")
        elif tag == "br":
            yield "\n"


# -- Excel ---------------------------------------------------------------------------------------------------------


def read_xlsx(archive: Archive, parts: Parts) -> None:
    """A part per sheet, its rows as tab-separated text. Sheets are streamed, so empty rows cost little."""
    workbook = _part_xml(archive, "xl/workbook.xml")
    targets = {i: target for i, _, target in _relationships(archive, "xl/workbook.xml")}
    sheets = [e for e in workbook.iter() if local(e.tag) == "sheet"]
    if len(sheets) > MAX_PAGES:
        raise UnreadableError(FileCode.TOO_LARGE)
    strings = _shared_strings(archive)
    for sheet in sheets:
        target = targets.get(_relationship_id(sheet) or "")
        if target is None:
            raise UnreadableError(FileCode.DAMAGED)
        reader = _Sheet(strings, parts.remaining)
        parser = xml_parser()
        parser.StartElementHandler = reader.start
        parser.EndElementHandler = reader.end
        parser.CharacterDataHandler = reader.data
        feed(parser, archive.chunks(target))
        parts.add(f"Sheet {sheet.get('name', '')}", "\n".join(reader.lines))


def _shared_strings(archive: Archive) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.names:
        return []
    strings: list[str] = []
    current: list[str] = []
    capturing = False
    phonetic = total = 0

    def start(name: str, _: dict[str, str]) -> None:
        nonlocal capturing, phonetic
        tag = local(name)
        if tag == "si":
            current.clear()
        elif tag == "rPh":  # a phonetic guide repeats the text
            phonetic += 1
        elif tag == "t":
            capturing = not phonetic

    def end(name: str) -> None:
        nonlocal capturing, phonetic
        tag = local(name)
        if tag == "si":
            strings.append("".join(current))
            current.clear()  # an element around this one holds none of it
            if len(strings) > _MAX_SHARED_STRINGS:
                raise UnreadableError(FileCode.TOO_LARGE)
        elif tag == "rPh":
            phonetic -= 1
        elif tag == "t":
            capturing = False

    def data(text: str) -> None:
        nonlocal total
        if capturing:
            total += len(text)
            if total > _MAX_SHARED_CHARACTERS:
                raise UnreadableError(FileCode.TOO_LARGE)
            current.append(text)

    parser = xml_parser()
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = data
    feed(parser, archive.chunks("xl/sharedStrings.xml"))
    return strings


def _column(reference: str) -> int | None:
    letters = re.match(r"[A-Z]{1,3}", reference)
    if letters is None:
        return None
    column = 0
    for letter in letters.group():
        column = column * 26 + ord(letter) - ord("A") + 1
    return column - 1


class _Sheet:
    """Collects a sheet's rows while it is parsed. Every cell counts against the character budget as it is read,
    whether or not its row is ever closed, so that cells that all name one long shared string can neither build
    gigabytes nor cost more than the budget to look at."""

    def __init__(self, strings: list[str], budget: int) -> None:
        self.lines: list[str] = []
        self._strings = strings
        self._budget = budget
        self._cells: list[tuple[int, str]] = []
        self._column = -1
        self._kind = "n"
        self._value: list[str] = []
        self._capturing = False
        self._phonetic = 0
        self._pending = 0  # the characters of the cell being read

    def start(self, name: str, attributes: dict[str, str]) -> None:
        tag = local(name)
        if tag == "row":
            self._cells, self._column = [], -1
        elif tag == "c":
            column = _column(attributes.get("r", ""))
            self._column = self._column + 1 if column is None else column
            self._kind = attributes.get("t", "n")
            self._value, self._pending = [], 0
        elif tag == "rPh":
            self._phonetic += 1
        elif tag in ("v", "t"):
            self._capturing = not self._phonetic

    def data(self, text: str) -> None:
        if self._capturing:
            self._pending += len(text)
            if self._pending > self._budget:  # a value as it is written is never collected past the bound
                raise UnreadableError(FileCode.TOO_LARGE)
            self._value.append(text)

    def end(self, name: str) -> None:
        tag = local(name)
        if tag in ("v", "t"):
            self._capturing = False
        elif tag == "rPh":
            self._phonetic -= 1
        elif tag == "c":
            self._cell("".join(self._value))
            self._value = []
        elif tag == "row" and self._cells:
            self._row()

    def _cell(self, value: str) -> None:
        if self._kind == "s" and value:
            index = int(value) if value.isdigit() else -1
            if not 0 <= index < len(self._strings):
                raise UnreadableError(FileCode.DAMAGED)
            value = self._strings[index]
        elif self._kind == "b" and value:
            value = "TRUE" if value == "1" else "FALSE"
        self._spend(len(value))  # before the value is looked at: the look costs as much as the value is long
        value = value.replace("\t", " ").replace("\n", " ").replace("\r", " ")
        if value:
            self._cells.append((self._column, value))

    def _row(self) -> None:
        line: list[str] = []
        position = None
        for column, value in self._cells:
            gap = column if position is None else max(column - position, 1)
            line += ["\t" * min(gap, _MAX_TAB_GAP), value]
            position = column
        text = "".join(line)
        # The values were counted as their cells were read; what the row adds is its tabs (a row of two cells far
        # apart is mostly tabs) and the end of its line.
        self._spend(len(text) - sum(len(value) for _, value in self._cells) + 1)
        self.lines.append(text)
        self._cells = []

    def _spend(self, characters: int) -> None:
        self._budget -= characters
        if self._budget < 0:
            raise UnreadableError(FileCode.TOO_LARGE)

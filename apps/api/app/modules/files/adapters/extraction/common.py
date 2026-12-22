"""What every kind of file is read with (FILE-06, T-31): the bounds, the collector of labelled parts, and the readers
of XML and ZIP that refuse what no document needs and stop at a bound."""

from __future__ import annotations

import io
import zipfile
import zlib
from collections.abc import Iterator
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

from app.modules.files.domain import FileCode

MAX_PAGES = 2_000  # pages, slides, sheets
MAX_ZIP_ENTRIES = 10_000
MAX_DECOMPRESSED_BYTES = 200_000_000
MAX_CHARACTERS = 5_000_000
MAX_PART_CHARACTERS = 100_000
MAX_PARTS = 10_000
MAX_LABEL_CHARACTERS = 200
# A document nests a handful of levels; past this a file is built to exhaust the reader.
MAX_XML_DEPTH = 500
MAX_XML_ELEMENTS = 2_000_000  # of a part that is read into a tree

# Control characters that are not text, and the surrogates that no database or JSON holds.
_STRIPPED = dict.fromkeys((*range(9), 11, 12, *range(14, 32), *range(127, 160), *range(55296, 57344)))


class UnreadableError(Exception):
    """The file gives no text, for the reason in ``code``."""

    def __init__(self, code: FileCode) -> None:
        super().__init__(code.value)
        self.code = code


def clean(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").translate(_STRIPPED)


class Parts:
    """Labelled parts in the order of the document, within the bounds. A long part is cut at line ends."""

    def __init__(self) -> None:
        self.found: list[tuple[str, str]] = []
        self.characters = 0

    @property
    def remaining(self) -> int:
        return MAX_CHARACTERS - self.characters

    def add(self, label: str, text: str) -> None:
        text = clean(text).strip("\n ")
        if not text.strip():
            return
        self.characters += len(text)
        if self.characters > MAX_CHARACTERS:
            raise UnreadableError(FileCode.TOO_LARGE)
        label = " ".join(clean(label).split())[: MAX_LABEL_CHARACTERS - 10] or "Document"
        for number, chunk in enumerate(_chunks(text), start=1):
            self.found.append((label if number == 1 else f"{label} ({number})", chunk))
            if len(self.found) > MAX_PARTS:
                raise UnreadableError(FileCode.TOO_LARGE)


def _chunks(text: str) -> Iterator[str]:
    start = 0
    while len(text) - start > MAX_PART_CHARACTERS:
        end = text.rfind("\n", start + MAX_PART_CHARACTERS // 2, start + MAX_PART_CHARACTERS + 1)
        if end == -1:
            end = start + MAX_PART_CHARACTERS
            yield text[start:end]
            start = end
        else:
            yield text[start:end]
            start = end + 1
    yield text[start:]


# -- XML ---------------------------------------------------------------------------------------------------------------


def _refuse(*_: object) -> None:
    raise UnreadableError(FileCode.UNSAFE_XML)


def xml_parser() -> expat.XMLParserType:
    """An expat parser that refuses a document type and every entity before anything is made of them."""
    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.UnparsedEntityDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse  # type: ignore[assignment]
    parser.buffer_text = True
    return parser


def feed(parser: expat.XMLParserType, chunks: Iterator[bytes]) -> None:
    try:
        for chunk in chunks:
            parser.Parse(chunk, False)
        parser.Parse(b"", True)
    except (expat.ExpatError, LookupError, ValueError) as error:
        raise UnreadableError(FileCode.DAMAGED) from error


def local(name: str) -> str:
    """The name without its namespace: the transitional and the strict forms of Office differ in the namespace only."""
    return name.rpartition("}")[2]


def attribute(element: Element, name: str) -> str | None:
    return next((value for key, value in element.attrib.items() if local(key) == name), None)


def parse_xml(chunks: Iterator[bytes]) -> Element:
    """The document as a tree, within the bounds on its depth and size."""
    builder = TreeBuilder()
    depth = elements = 0

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal depth, elements
        depth += 1
        elements += 1
        if depth > MAX_XML_DEPTH:
            raise UnreadableError(FileCode.DAMAGED)
        if elements > MAX_XML_ELEMENTS:
            raise UnreadableError(FileCode.TOO_LARGE)
        builder.start(name, attributes)

    def end(name: str) -> None:
        nonlocal depth
        depth -= 1
        builder.end(name)

    parser = xml_parser()
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    feed(parser, chunks)
    return builder.close()


# -- ZIP ---------------------------------------------------------------------------------------------------------------


class Archive:
    """A ZIP file whose entries are counted and whose decompressed bytes are counted as they are read, whatever their
    headers declare. Nothing is ever written to disk."""

    def __init__(self, data: bytes) -> None:
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as error:
            raise UnreadableError(FileCode.DAMAGED) from error
        if len(self._zip.infolist()) > MAX_ZIP_ENTRIES:
            raise UnreadableError(FileCode.TOO_LARGE)
        self.names = frozenset(self._zip.namelist())
        self._decompressed = 0

    def chunks(self, name: str) -> Iterator[bytes]:
        if name not in self.names:
            raise UnreadableError(FileCode.DAMAGED)
        info = self._zip.getinfo(name)
        if info.flag_bits & 0x1:
            raise UnreadableError(FileCode.ENCRYPTED)
        try:
            with self._zip.open(info) as entry:
                while chunk := entry.read(65_536):
                    self._decompressed += len(chunk)
                    if self._decompressed > MAX_DECOMPRESSED_BYTES:
                        raise UnreadableError(FileCode.TOO_LARGE)
                    yield chunk
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError) as error:
            raise UnreadableError(FileCode.DAMAGED) from error

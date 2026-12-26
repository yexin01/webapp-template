"""What every kind of file is read with (FILE-06, T-31): the bounds, the collector of labelled parts, and the readers
of XML and ZIP that refuse what no document needs and stop at a bound."""

from __future__ import annotations

import io
import zipfile
import zlib
from collections.abc import Callable, Iterator
from typing import cast
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

from app.kernel.text import one_line, shows_something, visible
from app.modules.files.domain import NO_PLACE_LABEL, FileCode

MAX_PAGES = 2_000  # pages, slides, sheets
MAX_ZIP_ENTRIES = 10_000
MAX_DECOMPRESSED_BYTES = 200_000_000
MAX_CHARACTERS = 5_000_000
MAX_PART_CHARACTERS = 100_000
MAX_PARTS = 10_000
MAX_LABEL_CHARACTERS = 200
# A document nests a handful of levels; past this a file is built to exhaust the reader.
MAX_XML_DEPTH = 500
# Every name in a namespace carries the namespace's whole address, so a long one multiplies the work of a small file.
# The addresses of Office documents are under a hundred characters.
MAX_NAMESPACE_CHARACTERS = 256
MAX_XML_ELEMENTS = 2_000_000  # of a part that is read into a tree


class UnreadableError(Exception):
    """The file gives no text, for the reason in ``code``."""

    def __init__(self, code: FileCode) -> None:
        super().__init__(code.value)
        self.code = code


class Parts:
    """Labelled parts in the order of the document, within the bounds. A long part is cut at line ends."""

    def __init__(self) -> None:
        self.found: list[tuple[str, str]] = []
        self.characters = 0
        self.pages = 0  # of a PDF, as its reader counted them  # pack:ocr

    @property
    def remaining(self) -> int:
        return MAX_CHARACTERS - self.characters

    def add(self, label: str, text: str) -> None:
        # A file's words are text from outside: what would show a person one thing and a model another goes, before
        # anything is counted or stored (app.kernel.text). What is left can still show nothing (a joiner, an accent
        # with no letter, a blank Braille pattern): that is no part, and a file of nothing else has no text.
        text = visible(text).strip("\n ")
        if not shows_something(text):
            return
        self.characters += len(text)
        if self.characters > MAX_CHARACTERS:
            raise UnreadableError(FileCode.TOO_LARGE)
        label = one_line(label, MAX_LABEL_CHARACTERS - 10) or NO_PLACE_LABEL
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


def _bounded_namespace(_prefix: str | None, address: str | None) -> None:
    if address is not None and len(address) > MAX_NAMESPACE_CHARACTERS:
        raise UnreadableError(FileCode.DAMAGED)


def xml_parser() -> expat.XMLParserType:
    """An expat parser that refuses a document type, every entity and a namespace with a very long address before
    anything is made of them."""
    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartNamespaceDeclHandler = _bounded_namespace
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.UnparsedEntityDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse  # type: ignore[assignment]
    parser.buffer_text = True
    return parser


def _bound_depth(parser: expat.XMLParserType) -> None:
    """The parser's element handlers, within ``MAX_XML_DEPTH``: a tree and a streamed part alike."""
    start = cast("Callable[[str, dict[str, str]], object]", parser.StartElementHandler)
    end = cast("Callable[[str], object]", parser.EndElementHandler)
    depth = 0

    def deeper(name: str, attributes: dict[str, str]) -> None:
        nonlocal depth
        depth += 1
        if depth > MAX_XML_DEPTH:
            raise UnreadableError(FileCode.DAMAGED)
        start(name, attributes)

    def shallower(name: str) -> None:
        nonlocal depth
        depth -= 1
        end(name)

    parser.StartElementHandler, parser.EndElementHandler = deeper, shallower


def feed(parser: expat.XMLParserType, chunks: Iterator[bytes]) -> None:
    """Parse ``chunks`` with the handlers the parser has, which are set for its start and end of an element."""
    _bound_depth(parser)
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
    elements = 0

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal elements
        elements += 1
        if elements > MAX_XML_ELEMENTS:
            raise UnreadableError(FileCode.TOO_LARGE)
        builder.start(name, attributes)

    parser = xml_parser()
    parser.StartElementHandler = start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.data
    feed(parser, chunks)
    return builder.close()


# -- ZIP ---------------------------------------------------------------------------------------------------------------


# The two methods an Office document uses. Python inflates the others (bzip2, LZMA) without a limit of its own, so a
# few hundred bytes could take gigabytes before the running total is looked at.
_METHODS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})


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
        if info.compress_type not in _METHODS:  # before it is opened: opening is what picks the decompressor
            raise UnreadableError(FileCode.UNSUPPORTED_TYPE)
        try:
            with self._zip.open(info) as entry:
                while chunk := entry.read(65_536):
                    self._decompressed += len(chunk)
                    if self._decompressed > MAX_DECOMPRESSED_BYTES:
                        raise UnreadableError(FileCode.TOO_LARGE)
                    yield chunk
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError) as error:
            raise UnreadableError(FileCode.DAMAGED) from error

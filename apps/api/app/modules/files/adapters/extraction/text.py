"""Text and HTML: decoded as the bytes show, and refused when they are not text."""

from __future__ import annotations

import codecs
import re
from html.parser import HTMLParser

from app.kernel.text import one_line
from app.modules.files.adapters.extraction.common import MAX_LABEL_CHARACTERS, Parts, UnreadableError
from app.modules.files.domain import NO_PLACE_LABEL, FileCode

_MARKS = (  # UTF-32 before UTF-16: its mark begins with UTF-16's
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
_CHARSET = re.compile(rb"<meta[^>]{0,200}?charset\s*=\s*[\"']?\s*([A-Za-z0-9._-]{1,40})", re.IGNORECASE)
# What a declared type says about text, once the bytes say it is text.
_FLAVOURS = {
    "text/csv": "text/csv",
    "application/vnd.ms-excel": "text/csv",
    "text/markdown": "text/markdown",
    "text/x-markdown": "text/markdown",
    "application/json": "application/json",
    "text/tab-separated-values": "text/tab-separated-values",
}
_PIECE = 1 << 20
_SKIPPED = frozenset({"script", "style", "template"})
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCKS = frozenset(
    [
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "br",
        "caption",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "head",
        "header",
        "hr",
        "html",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "tfoot",
        "thead",
        "title",
        "tr",
        "ul",
    ]
)


def read_text(data: bytes, declared_type: str, parts: Parts) -> str:
    """Add the text and answer the detected type; ``UnreadableError`` for what is not text."""
    text = decode_text(data)
    start = text[:1024].lstrip().lower()
    if declared_type == "text/html" or start.startswith(("<!doctype html", "<html")):
        parts.add(NO_PLACE_LABEL, html_text(text)[0])
        return "text/html"
    parts.add(NO_PLACE_LABEL, text)
    return _FLAVOURS.get(declared_type, "text/plain")


def html_text(text: str) -> tuple[str, str]:
    """The visible text of a page, and the words of its first heading ("" when it has none): HTML files, the chapters
    of an EPUB and the bodies of an email are read by it."""
    reader = _Html()
    reader.feed(text)
    reader.close()
    return "\n".join(reader.lines), reader.heading


def decode_text(data: bytes) -> str:
    """The text of ``data``, whatever it is written in; ``UnreadableError`` for what is not text."""
    codec = next((codec for mark, codec in _MARKS if data.startswith(mark)), None)
    errors = "replace"
    if codec is None and b"\x00" in data:
        codec, errors = _utf16_without_a_mark(data), "strict"
        if codec is None:
            raise UnreadableError(FileCode.UNSUPPORTED_TYPE)  # binary
    if codec is None:
        try:
            text = data.decode()
        except UnicodeDecodeError:
            text = _decode_otherwise(data)
    else:
        try:
            text = data.decode(codec, errors)
        except UnicodeDecodeError as error:
            raise UnreadableError(FileCode.UNSUPPORTED_TYPE) from error
    sample = text[:10_000]
    controls = sum(1 for c in sample if c < " " and c not in "\t\n\r\f")
    if controls > max(16, len(sample) // 20):
        raise UnreadableError(FileCode.UNSUPPORTED_TYPE)
    return text


def _utf16_without_a_mark(data: bytes) -> str | None:
    """UTF-16 of mostly Latin text has a zero in every other byte, on one side only."""
    sample = data[:4096]
    half = len(sample) // 2
    even, odd = sample[0::2].count(0), sample[1::2].count(0)
    if odd > half * 0.3 and even < half * 0.05:
        return "utf-16-le"
    if even > half * 0.3 and odd < half * 0.05:
        return "utf-16-be"
    return None


def _decode_otherwise(data: bytes) -> str:
    """Not all UTF-8: as an HTML page declares; as UTF-8 with the bad bytes marked, if more of it reads as UTF-8 than
    does not (a stray byte, a character cut off at the end); else as Windows-1252, which most of what is left is."""
    declared = _CHARSET.search(data[:4096])
    if declared:
        try:
            return data.decode(declared.group(1).decode())
        except (LookupError, UnicodeDecodeError, ValueError):
            pass
    return data.decode("utf-8" if _mostly_utf8(data) else "cp1252", errors="replace")


def _mostly_utf8(data: bytes) -> bool:
    """Whether more characters past ASCII read as UTF-8 than bytes do not. Counted a piece at a time: the reading
    process may not have room to hold a large file decoded twice."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    good = bad = 0
    for start in range(0, len(data), _PIECE):
        text = decoder.decode(data[start : start + _PIECE], final=start + _PIECE >= len(data))
        marked = text.count("\ufffd")
        bad += marked
        good += len(text) - len(text.encode("ascii", "ignore")) - marked
    return good > bad


class _Html(HTMLParser):
    """The visible text of a page: a line per block, a tab between table cells, preformatted text kept."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._line: list[str] = []
        self._has_text = False  # of the line: asked at every cell, so never by joining the line
        self._skipped = 0
        self._preformatted = 0
        self.heading = ""  # the first heading that shows something
        self._heading: list[str] | None = None  # the words of the one being read

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED:
            self._skipped += 1
        elif tag in ("td", "th"):
            if self._has_text:
                self._line.append("\t")
        elif tag in _BLOCKS:
            self._flush()
            self._preformatted += tag == "pre"
        if tag in _HEADINGS and not self.heading and not self._skipped:
            self._heading = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED:
            self._skipped = max(self._skipped - 1, 0)
        elif tag == "pre" and self._preformatted:
            self._flush()
            self._preformatted -= 1
        elif tag in _BLOCKS:
            self._flush()
        if tag in _HEADINGS and self._heading is not None:
            self.heading, self._heading = one_line("".join(self._heading), MAX_LABEL_CHARACTERS), None

    def handle_data(self, data: str) -> None:
        if self._skipped:
            return
        if self._heading is not None:
            self._heading.append(data)
        if self._preformatted:
            first, *rest = data.split("\n")
            self._append(first)
            for segment in rest:
                self._flush()
                self._append(segment)
            return
        collapsed = re.sub(r"\s+", " ", data)
        if collapsed.strip() or self._line:
            self._append(collapsed)

    def close(self) -> None:
        super().close()
        self._flush()

    def _append(self, piece: str) -> None:
        self._line.append(piece)
        self._has_text = self._has_text or bool(piece.strip())

    def _flush(self) -> None:
        line = "".join(self._line)
        line = line.rstrip() if self._preformatted else line.strip(" ")
        if line.strip():
            self.lines.append(line)
        self._line, self._has_text = [], False

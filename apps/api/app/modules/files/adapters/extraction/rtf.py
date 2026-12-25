"""RTF (FILE-12): a reader of its own, one pass over the bytes, that keeps the words of the document and skips what
holds none. It follows the parts of the RTF specification that say what text is: control words and symbols, groups,
bytes of a code page (``\\'hh``), characters by number (``\\uN``) with the fallback text they replace, binary data
(``\\binN``) and destinations. No object in the file is unpacked."""

from __future__ import annotations

import codecs
import re

from app.modules.files.adapters.extraction.common import Parts, UnreadableError
from app.modules.files.domain import NO_PLACE_LABEL, FileCode

MAX_GROUP_DEPTH = 500
# A control word with its number and the space that ends it, a byte written as hex, a control symbol, a brace, the line
# ends that mean nothing, and text. Each is matched where the last one ended, with no backtracking.
_TOKEN = re.compile(
    rb"\\([a-zA-Z]{1,32}+)(-?[0-9]{1,10}+)?+ ?"
    rb"|\\'([0-9a-fA-F]{2})"
    rb"|\\(.)"
    rb"|([{}])"
    rb"|[\r\n]++"
    rb"|([^\\{}\r\n]++)",
    re.DOTALL,
)
_WORD, _NUMBER, _HEX, _SYMBOL, _BRACE, _TEXT = range(1, 7)
# Destinations that hold no text of the document: its fonts (read for their code pages only), colours, styles,
# information, pictures, embedded objects, headers and footers, comments, index entries, the numbers of lists and
# notes, the fallback of a shape, and what a program keeps for itself. A group that \* begins is one too.
_SKIPPED = frozenset(
    b"colortbl stylesheet info pict object header headerl headerr headerf footer footerl footerr footerf annotation"
    b" atnid atnauthor atndate atntime atnref atrfstart atrfend xe tc tcn rxe txe bxe ixe pntext listtext private"
    b" filetbl revtbl nonshppict nonesttables themedata colorschememapping datastore latentstyles listtable"
    b" listoverridetable rsidtbl generator userprops fldinst bkmkstart bkmkend ftnsep ftnsepc aftnsep aftnsepc ftncn"
    b" aftncn pnseclvl falt panose fname shprslt".split()
)
# What a control word stands for.
_WORDS = {
    b"par": "\n",
    b"sect": "\n",
    b"page": "\n",
    b"line": "\n",
    b"softline": "\n",
    b"column": "\n",
    b"row": "\n",
    b"nestrow": "\n",
    b"tab": "\t",
    b"cell": "\t",
    b"nestcell": "\t",
    b"emdash": "\u2014",
    b"endash": "\u2013",
    b"emspace": "\u2003",
    b"enspace": "\u2002",
    b"qmspace": "\u2005",
    b"bullet": "\u2022",
    b"lquote": "\u2018",
    b"rquote": "\u2019",
    b"ldblquote": "\u201c",
    b"rdblquote": "\u201d",
    b"zwj": "\u200d",
    b"zwnj": "\u200c",
}
# And a control symbol: what a backslash writes as it is, a space that does not break, a hyphen that does not, and a
# line end, which ends a paragraph.
_SYMBOLS = {b"\\": "\\", b"{": "{", b"}": "}", b"~": "\u00a0", b"_": "-", b"\r": "\n", b"\n": "\n"}
# The character sets a font names, as the code pages that write them (Windows' numbers).
_CHARSETS = {
    0: "cp1252",
    77: "mac_roman",
    128: "cp932",
    129: "cp949",
    130: "johab",
    134: "cp936",
    136: "cp950",
    161: "cp1253",
    162: "cp1254",
    163: "cp1258",
    177: "cp1255",
    178: "cp1256",
    186: "cp1257",
    204: "cp1251",
    222: "cp874",
    238: "cp1250",
    254: "cp437",
    255: "cp850",
}
_PAGE_NAMES = {1361: "johab", 10000: "mac_roman", 65001: "utf-8"}


def _codec(page: int) -> str | None:
    """The codec of a code page, if this Python has one."""
    # No other number names one, and the interpreter keeps every name it looks up: a file can write millions of them.
    if page not in _PAGE_NAMES and not 0 < page < 2_000:
        return None
    name = _PAGE_NAMES.get(page, f"cp{page}")
    try:
        codecs.lookup(name)
    except (LookupError, ValueError):
        return None
    return name


class _Group:
    """What holds within braces: where the text goes, and how it is read."""

    __slots__ = ("deleted", "font", "fonts", "into", "shape", "uc")

    def __init__(self, into: list[str] | None) -> None:
        self.into = into  # None: nowhere
        self.fonts = False  # within the font table
        self.shape: list[str] | None = None  # within a shape's instructions: where its text box's words go
        self.deleted = False
        self.font: int | None = None
        self.uc = 1  # how many characters of fallback text follow a \u

    def inner(self) -> _Group:
        group = _Group(self.into)
        group.fonts, group.shape = self.fonts, self.shape
        group.deleted, group.font, group.uc = self.deleted, self.font, self.uc
        return group


class _Reader:
    def __init__(self, budget: int) -> None:
        self.body: list[str] = []
        self.footnotes: list[str] = []
        self.endnotes: list[str] = []
        self._budget = budget
        self._page = "cp1252"  # of the document
        self._fonts: dict[int, str] = {}  # the code page of each font that names one
        self._default_font: int | None = None
        self._listed_font: int | None = None  # of the font table, being read
        self._bytes = bytearray()  # bytes not yet decoded: a character may take two
        self._bytes_codec, self._bytes_into = self._page, self.body
        self._fallback = 0  # characters of fallback text still to skip

    def read(self, data: bytes) -> None:
        position = len(codecs.BOM_UTF8) if data.startswith(codecs.BOM_UTF8) else 0
        end, match = len(data), _TOKEN.match
        parents: list[_Group] = []
        group = _Group(self.body)
        opening = ignorable = False  # just after "{", where a destination is named; after "\*"
        while position < end:
            token = match(data, position)
            if token is None:  # a backslash that ends the file
                break
            position = token.end()
            kind = token.lastindex
            if kind == _BRACE:
                self._decode()
                self._fallback = 0
                if token[_BRACE] == b"{":
                    parents.append(group)
                    if len(parents) > MAX_GROUP_DEPTH:
                        raise UnreadableError(FileCode.DAMAGED)
                    group, opening, ignorable = group.inner(), True, False
                    continue
                parent = parents.pop()
                if group.into is not None and group.into is not parent.into:  # a note or a text box ends its line
                    self._add(group.into, "\n")
                group, opening = parent, False
                if not parents:  # the group of the document has closed: what follows is not the document
                    return
            elif kind in (_WORD, _NUMBER):
                word = token[_WORD]
                number = None if token[_NUMBER] is None else int(token[_NUMBER])
                if word == b"bin":  # binary data, which may hold braces and backslashes
                    length = number or 0
                    if not 0 <= length <= end - position:
                        raise UnreadableError(FileCode.DAMAGED)
                    position += length
                if self._fallback:  # binary data counts as one character of fallback, as a word does
                    self._fallback -= 1
                elif word != b"bin" and not (opening and self._destination(group, word, ignorable)):
                    self._control(group, word, number)
                opening = False
            elif kind == _SYMBOL:
                if token[_SYMBOL] == b"*" and opening:
                    ignorable = True
                    continue
                if self._fallback:
                    self._fallback -= 1
                else:
                    self._emit(group, _SYMBOLS.get(token[_SYMBOL], ""))
                opening = False
            elif kind == _HEX:
                if self._fallback:
                    self._fallback -= 1
                else:
                    self._keep(group, bytes.fromhex(token[_HEX].decode("ascii")))
                opening = False
            elif kind == _TEXT:
                run = token[_TEXT]
                if self._fallback:
                    skipped = min(self._fallback, len(run))
                    self._fallback -= skipped
                    run = run[skipped:]
                self._keep(group, run)
                opening = False
        raise UnreadableError(FileCode.DAMAGED)  # a group that never closes: the file is cut, or is no RTF

    def _destination(self, group: _Group, word: bytes, ignorable: bool) -> bool:
        """What the first word of a group says about where its text goes; whether it said anything."""
        if word == b"shptxt" and group.shape is not None:  # the text box of a shape: a line of its own
            group.into, group.shape = group.shape, None
            self._add(group.into, "\n")
        elif word == b"footnote":  # also as \*\footnote, which is how LibreOffice writes it
            group.into = None if group.into is None else self.footnotes
        elif ignorable or word == b"shpinst":
            if word == b"nesttableprops" and group.into is not None:  # it ends a row of a table within a table
                self._add(group.into, "\n")
            group.shape, group.into = group.into if word == b"shpinst" else None, None
        elif word in _SKIPPED:
            group.shape, group.into = None, None
        elif word == b"fonttbl":
            group.fonts, group.into = True, None
        else:
            return False
        return True

    def _control(self, group: _Group, word: bytes, number: int | None) -> None:
        if group.fonts:
            self._font_table(word, number)
        elif word in _WORDS:
            self._emit(group, _WORDS[word])
        elif word == b"u" and number is not None:
            code = number + 65_536 if number < 0 else number
            self._emit(group, chr(code) if 0 <= code <= 0x10FFFF else "")
            self._fallback = group.uc
        elif word == b"uc":
            group.uc = max(number or 0, 0)
        elif word == b"f":
            group.font = number
        elif word == b"plain":
            group.font, group.deleted = self._default_font, False
        elif word == b"deleted":
            group.deleted = number != 0
        elif word == b"deff":
            self._default_font = group.font = number
        elif word == b"ftnalt" and group.into is self.footnotes:  # this note is an endnote
            group.into = self.endnotes
        elif word == b"ansicpg" and number is not None:
            self._page = _codec(number) or "cp1252"
        elif word in (b"mac", b"pc", b"pca"):
            self._page = {b"mac": "mac_roman", b"pc": "cp437", b"pca": "cp850"}[word]

    def _font_table(self, word: bytes, number: int | None) -> None:
        if word == b"f":
            self._listed_font = number
        elif self._listed_font is not None and number is not None:
            if word == b"fcharset" and number in _CHARSETS:
                self._fonts[self._listed_font] = _CHARSETS[number]
            elif word == b"cpg" and (codec := _codec(number)) is not None:
                self._fonts[self._listed_font] = codec

    def _keep(self, group: _Group, data: bytes) -> None:
        """Bytes of the group's code page, decoded with those next to them."""
        if group.into is None or group.deleted or not data:
            return
        codec = self._page if group.font is None else self._fonts.get(group.font, self._page)
        if codec != self._bytes_codec or group.into is not self._bytes_into:
            self._decode()
            self._bytes_codec, self._bytes_into = codec, group.into
        self._bytes += data

    def _emit(self, group: _Group, text: str) -> None:
        if group.into is not None and not group.deleted and text:
            self._decode()
            self._add(group.into, text)

    def _decode(self) -> None:
        if self._bytes:
            self._add(self._bytes_into, self._bytes.decode(self._bytes_codec, "replace"))
            self._bytes.clear()

    def _add(self, into: list[str], text: str) -> None:
        self._budget -= len(text)
        if self._budget < 0:
            raise UnreadableError(FileCode.TOO_LARGE)
        into.append(text)


def _lines(pieces: list[str]) -> str:
    """The text of the pieces, with the two halves of a character written as two numbers joined, and without the
    lines that say nothing."""
    text = "".join(pieces).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return "\n".join(line.rstrip(" \t") for line in text.split("\n") if line.strip())


def read_rtf(data: bytes, parts: Parts) -> None:
    """A part for the document's words, and one each for its footnotes and endnotes."""
    reader = _Reader(parts.remaining)
    reader.read(data)
    parts.add(NO_PLACE_LABEL, _lines(reader.body))
    parts.add("Footnotes", _lines(reader.footnotes))
    parts.add("Endnotes", _lines(reader.endnotes))

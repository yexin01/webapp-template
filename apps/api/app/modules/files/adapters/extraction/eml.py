"""Email (FILE-13): a ``.eml`` file, a message as MIME writes it. The standard library's parser splits it, and is given
each header's value as the file writes it: no address, date or other structured header is parsed, and what a header
shows is its text, its encoded words (RFC 2047) read. Attachments are named and never read: an attachment is a file of
its own."""

from __future__ import annotations

import base64
import binascii
import codecs
import itertools
import re
from collections.abc import Callable, Iterator
from email.feedparser import BytesFeedParser
from email.message import Message
from email.policy import Compat32, Policy
from typing import Any

from app.kernel.text import one_line, shows_something
from app.modules.files.adapters.extraction.common import MAX_LABEL_CHARACTERS, Parts, UnreadableError
from app.modules.files.adapters.extraction.text import charset_codec, decode_otherwise, html_text
from app.modules.files.domain import FileCode

_MAX_LINES = 2_000_000  # the parser keeps a text's lines apart while it reads, at a cost per line
_MAX_PARTS = 500  # messages and their parts, together
_MAX_DEPTH = 30  # of parts within parts; each line of the file is looked at once for every level around it
_MAX_ENCLOSED = 5  # messages within messages
_MAX_CONTENT_HEADER = 2_000  # characters of a Content-… header: the library's reading of its parameters can grow faster
_MAX_HEADER = 20_000  # characters of any other
_MAX_CHARSETS = 100  # different charsets a file may name: the interpreter keeps every name it looks up
_SHOWN = ("Subject", "From", "To", "Cc", "Bcc", "Date")
_TEXT_TYPES = ("text/plain", "text/html")
_ENCLOSED = ("message/rfc822", "message/global")
_PKCS7 = ("application/pkcs7-mime", "application/x-pkcs7-mime")
_SEALED = ("enveloped-data", "authenveloped-data")  # the kinds of PKCS #7 that only a key opens
_ENCODED_WORD = re.compile(r"=\?([^?\s]{1,75}+)\?([bBqQ])\?([^?\s]*+)\?=")


class _AsWritten(Compat32):
    """A header's value as the file writes it, cut to a bound, with the bytes past ASCII kept as the parser keeps them.
    Nothing is parsed."""

    def header_source_parse(self, sourcelines: list[str]) -> tuple[str, str]:
        name, value = super().header_source_parse(sourcelines)
        limit = _MAX_CONTENT_HEADER if name.lower().startswith("content-") else _MAX_HEADER
        # Without the white space around it: older 3.12 releases read "base64 " as no transfer encoding.
        return name, value.strip(" \t\r\n")[:limit]

    def header_fetch_parse(self, name: str, value: str) -> str:
        return value


class _Part(Message):
    """A message or a part that knows how deep it is within the file."""

    depth = 0

    def attach(self, payload: Any) -> None:
        payload.depth = self.depth + 1
        if payload.depth > _MAX_DEPTH:
            raise UnreadableError(FileCode.TOO_LARGE)
        super().attach(payload)

    def get_param(self, param: str, failobj: Any = None, header: str = "content-type", unquote: bool = True) -> Any:
        """As the library reads a parameter, ``failobj`` for one it cannot: a file that writes one in both forms of
        RFC 2231 (``filename*=`` and ``filename*0=``) stops the library with a ``TypeError``."""
        try:
            return super().get_param(param, failobj, header, unquote)
        except TypeError:
            return failobj


def _parse(data: bytes) -> Message:
    written = _AsWritten()
    made = 0

    def factory(policy: Policy[Any] = written) -> Message:  # the parser passes its policy
        nonlocal made
        made += 1
        if made > _MAX_PARTS + 1:  # the parser calls it once beforehand, to see how it is called
            raise UnreadableError(FileCode.TOO_LARGE)
        return _Part(policy=policy)

    parser = BytesFeedParser(factory, policy=written)
    parser.feed(data)
    return parser.close()


class _Charsets:
    """The charsets a file has named, each looked up once, and no more of them than ``_MAX_CHARSETS``."""

    def __init__(self) -> None:
        self._codecs: dict[str, str | None] = {"utf-8": "utf-8"}  # what is tried whatever a file names

    def decode(self, data: bytes, charset: str) -> str | None:
        """``data`` in ``charset``, when that names a charset that reads it."""
        if charset not in self._codecs:
            if len(self._codecs) > _MAX_CHARSETS:
                return None
            self._codecs[charset] = charset_codec(charset)
        codec = self._codecs[charset]
        if codec is None:
            return None
        try:
            return data.decode(codec)
        except (LookupError, ValueError):  # UnicodeError among them, and a codec that makes no text
            return None


class _Content:
    """What a message holds besides its body: the names of what is attached, and the messages enclosed in it."""

    def __init__(self, level: int, charsets: _Charsets) -> None:
        self.level = level  # how many messages enclose this one
        self.charsets = charsets
        self.attached: list[str] = []
        self.enclosed: list[Message] = []

    def attach(self, part: Message) -> None:
        name = _quietly(part.get_filename)
        named = one_line(_words(_text_of(name), self.charsets), MAX_LABEL_CHARACTERS) if name else ""
        self.attached.append(named or f"(unnamed, {one_line(part.get_content_type(), MAX_LABEL_CHARACTERS)})")


def read_eml(data: bytes, parts: Parts) -> None:
    """The message's headers, its body (the plain text if there is any, else the HTML as text), the messages enclosed
    in it, and the names of its attachments."""
    if b"\x00" in data[:65_536]:  # what no message holds: a binary file
        raise UnreadableError(FileCode.UNSUPPORTED_TYPE)
    if data.count(b"\n") + data.count(b"\r") - data.count(b"\r\n") > _MAX_LINES:
        raise UnreadableError(FileCode.TOO_LARGE)
    _read_message(_parse(data.removeprefix(codecs.BOM_UTF8)), _Content(0, _Charsets()), parts, itertools.count(1))


def _read_message(message: Message, content: _Content, parts: Parts, numbers: Iterator[int]) -> None:
    level = content.level
    body = "\n\n".join(text.strip("\n") for _, text in _bodies(message, content, root=True))
    headers = _headers(message, content.charsets)
    if level:
        attached = "Attachments:\n" + "\n".join(content.attached) if content.attached else ""
        parts.add(f"Enclosed message {next(numbers)}", "\n\n".join(filter(None, (headers, body, attached))))
    else:
        parts.add("Headers", headers)
        parts.add("Body", body)
    for enclosed in content.enclosed:
        _read_message(enclosed, _Content(level + 1, content.charsets), parts, numbers)
    if not level:
        parts.add("Attachments", "\n".join(content.attached))


def _headers(message: Message, charsets: _Charsets) -> str:
    lines = []
    for name in _SHOWN:
        for value in message.get_all(name, []):
            shown = " ".join(_words(_text_of(value), charsets).split())
            if shown:
                lines.append(f"{name}: {shown}")
    return "\n".join(lines)


def _bodies(part: Message, content: _Content, *, root: bool = False, related: bool = False) -> list[tuple[str, str]]:
    """("plain" or "html", its text) of each part that is the message's body and shows something, in order. What is
    attached or enclosed is noted in ``content``."""
    kind, disposition = part.get_content_type(), part.get_content_disposition()
    if kind == "multipart/encrypted" or (
        kind in _PKCS7
        and (root or disposition != "attachment")
        and _quietly(lambda: str(part.get_param("smime-type", "enveloped-data")).lower()) in (*_SEALED, None)
    ):
        raise UnreadableError(FileCode.ENCRYPTED)
    if part.is_multipart():
        if part.get_content_maintype() == "multipart":
            inside = part.get_content_subtype()
            children = [
                _bodies(child, content, related=inside == "related")
                for child in part.get_payload()
                if isinstance(child, Message)
            ]
            return _preferred(children) if inside == "alternative" else [b for child in children for b in child]
        encoded = str(part.get("content-transfer-encoding", "")).strip().lower() not in ("", "7bit", "8bit", "binary")
        if kind in _ENCLOSED and disposition != "attachment" and content.level < _MAX_ENCLOSED and not encoded:
            content.enclosed.extend(m for m in part.get_payload() if isinstance(m, Message))
        else:  # a message that is attached, one too deep, or a report of a delivery
            content.attach(part)
        return []
    # A multipart whose boundary the file never writes is read as the text it is.
    if (kind in _TEXT_TYPES or part.get_content_maintype() == "multipart") and disposition != "attachment":
        text = _body_text(part, content.charsets)
        form, text = ("html", html_text(text, title=False)[0]) if kind == "text/html" else ("plain", text)
        return [(form, text)] if shows_something(text) else []  # looked at here only, however deep the part lies
    if not (related and part.get("content-id") and disposition != "attachment"):  # not a picture the body shows
        content.attach(part)
    return []


def _preferred(alternatives: list[list[tuple[str, str]]]) -> list[tuple[str, str]]:
    """Of the forms of one body: the first with plain text, else the first with any."""
    plain = (bodies for bodies in alternatives if any(form == "plain" for form, _ in bodies))
    return next(itertools.chain(plain, filter(None, alternatives)), [])


def _body_text(part: Message, charsets: _Charsets) -> str:
    payload = part.get_payload(decode=True)
    data = payload if isinstance(payload, bytes) else b""
    charset = _quietly(part.get_content_charset)
    for name in (charset, "utf-8"):
        if name and (text := charsets.decode(data, name)) is not None:
            return text
    return decode_otherwise(data)


def _quietly(read: Callable[[], str | None]) -> str | None:
    """What ``read`` answers, or None: the library raises for some parameters that no message has."""
    try:
        return read()
    except (LookupError, ValueError):
        return None


def _text_of(value: str) -> str:
    """A value of a header as text: the parser keeps bytes past ASCII apart, and they are read as UTF-8, or else as
    Windows-1252."""
    try:
        data = value.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:  # half of a character that a parameter's own charset made: it shows nothing
        return value
    try:
        return data.decode()
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def _words(value: str, charsets: _Charsets) -> str:
    """``value`` with its encoded words (RFC 2047) read. Words that follow each other in one charset are read together,
    since some programs cut a character in two."""
    pieces: list[str] = []
    pending, charset, position = bytearray(), None, 0
    for word in _ENCODED_WORD.finditer(value):
        data = _word_bytes(word[2], word[3])
        if data is None:
            continue  # it stays as it is written
        between, name = value[position : word.start()], word[1].partition("*")[0].lower()
        if charset is not None and (between.strip() or name != charset):
            pieces.append(_decode_word(bytes(pending), charset, charsets))
            pending.clear()
        if charset is None or between.strip():
            pieces.append(between)
        pending += data
        charset, position = name, word.end()
    if charset is not None:
        pieces.append(_decode_word(bytes(pending), charset, charsets))
    pieces.append(value[position:])
    return "".join(pieces)


def _word_bytes(encoding: str, text: str) -> bytes | None:
    try:
        if encoding in "bB":
            return base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
        return binascii.a2b_qp(text.encode(), header=True)
    except (binascii.Error, ValueError):
        return None


def _decode_word(data: bytes, charset: str, charsets: _Charsets) -> str:
    for name in (charset, "utf-8"):
        if (text := charsets.decode(data, name)) is not None:
            return text
    return data.decode("cp1252", "replace")

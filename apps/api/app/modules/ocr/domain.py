"""Reading scans (OCR-01 to OCR-03): what a recognizer may be given, what of its answer is a page's text, and what can
go wrong.

A scan is a PDF without a text layer, or a picture. What a file is, is decided from its bytes, never from a name or a
declared type. A picture is sent to a recognizer only when it is one as far as its header says (``is_whole_picture``):
bytes that only begin like a PNG are refused before a provider is paid to fail at them. A recognized text is text from
outside: it is given on without the characters that hide or reorder text (``page_text``).

Standard library and kernel only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import BudgetExceededError, DependencyUnavailableError, InvalidRequestError
from app.kernel.text import shows_something, visible

# Anyone signed in may have a scan read: a reading takes nothing from a tenant that the upload of its file did not, and
# the pages of a day bound what it costs (OCR-04).
OCR_RUN = Permission("ocr:run", personal=True, org_roles=ALL_ROLES)

PDF_TYPE = "application/pdf"
PICTURE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/tiff")
# The directories of a TIFF are walked to count its pages: past this many the count stops.
_TIFF_DIRECTORIES = 10_000
# NewSubfileType, and its bit that says a directory holds a reduced copy of another picture.
_NEW_SUBFILE_TYPE, _REDUCED_COPY = 254, 1
# How many segments of a JPEG are walked to find its frame: more than the profiles and the metadata of a large one fill.
_JPEG_SEGMENTS = 10_000
# Markers that begin a frame (SOF0 to SOF15) without the three of that range that begin something else.
_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# Markers that stand alone, without a length: TEM and the eight restarts.
_ALONE = frozenset({0x01, *range(0xD0, 0xD8)})


class UnreadableDocumentError(InvalidRequestError):
    """The recognizer cannot read what it was given: a damaged file, said as one."""

    default_message = "The text recognizer cannot read this file."


class DocumentTooLargeError(InvalidRequestError):
    """More bytes, or a PDF of more pages, than the recognizer takes."""

    default_message = "This file is larger than the text recognizer takes."


class UnansweredError(DependencyUnavailableError):
    """The recognizer may have run the call and billed it: its answer was lost, too late or unusable. It is not sent
    again (ADR-0010 G16 item 4)."""

    default_message = "The text recognizer did not answer."


class ScanLimitError(BudgetExceededError):
    """Fewer of this deployment's pages for the day are left than a reading needs, the caller's own or everyone's
    (OCR-04). A plan of the provider that is used up is the kernel's plain ``BudgetExceededError``: waiting a while may
    end it."""

    default_message = "Too few of today's pages for reading scans are left. Upload the file again tomorrow."


@dataclass(frozen=True, slots=True)
class Recognition:
    """What a reading gave: the text of each page that was asked for, in the file's order, "" for a page without any;
    the pages the provider billed; and whether the file has pages that were not asked for.

    Its repr leaves the texts out: they are the file's, and belong in no log line or trace (OCR-05).
    """

    pages: tuple[str, ...] = field(repr=False)
    pages_billed: int
    cut: bool = False


@dataclass(frozen=True, slots=True)
class Usage:
    """A caller's pages of today (OCR-04): what they used, what a day allows them, and what is left, which is never more
    than what everyone's day has left."""

    pages_used_today: int
    pages_per_day: int
    pages_left_today: int


def media_type(data: bytes) -> str | None:
    """What ``data`` is by its first bytes: a PDF as the files pack knows one, or one of ``PICTURE_TYPES``."""
    if data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-"):
        return PDF_TYPE
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    return None


def is_whole_picture(data: bytes) -> bool:
    """Whether ``data`` is a picture as far as its header says: a kind of ``PICTURE_TYPES`` with a size and, for a
    JPEG, a frame before the picture's data. Not a promise that every byte of it can be read: the recognizer says so."""
    match media_type(data):
        case "image/png":
            # The header chunk comes first: its length, its name, the width and the height.
            sized = data[8:16] == b"\x00\x00\x00\x0dIHDR" and len(data) >= 33
            return sized and int.from_bytes(data[16:20]) > 0 and int.from_bytes(data[20:24]) > 0
        case "image/jpeg":
            return _jpeg_frame(data)
        case "image/webp":
            return data[12:16] in (b"VP8 ", b"VP8L", b"VP8X") and len(data) >= 20
        case "image/tiff":
            return _tiff_directory(data)
        case _:
            return False


def _jpeg_frame(data: bytes) -> bool:
    """Whether a frame header that names a width stands before the data of a JPEG. Each step passes at least one byte,
    and no more than ``_JPEG_SEGMENTS`` segments are read."""
    position, end, segments = 2, len(data), 0
    while position + 1 < end and segments < _JPEG_SEGMENTS:
        if data[position] != 0xFF:
            return False
        marker = data[position + 1]
        if marker == 0xFF:  # a fill byte before a marker
            position += 1
            continue
        segments += 1
        if marker in _ALONE:
            position += 2
            continue
        if marker in (0xD9, 0xDA):  # the end, or the picture's data, before any frame
            return False
        length = int.from_bytes(data[position + 2 : position + 4])
        if length < 2:
            return False
        if marker in _FRAMES:
            # Precision (1), height (2), width (2). A height of 0 is given later in the data; a width never is.
            return position + 9 <= end and int.from_bytes(data[position + 7 : position + 9]) > 0
        position += 2 + length
    return False


def _tiff_directory(data: bytes) -> bool:
    """Whether the header of a TIFF points at a directory of at least one entry that the bytes hold."""
    if len(data) < 8:
        return False
    order = _byte_order(data)
    return _directory_end(data, order, int.from_bytes(data[4:8], order)) is not None


def _byte_order(data: bytes) -> Literal["little", "big"]:
    return "little" if data[:2] == b"II" else "big"


def _directory_end(data: bytes, order: Literal["little", "big"], offset: int) -> int | None:
    """Where the entries of the TIFF directory at ``offset`` end; None for one of no entry, or that ``data`` does not
    hold."""
    if not 8 <= offset <= len(data) - 2:
        return None
    entries = int.from_bytes(data[offset : offset + 2], order)
    end = offset + 2 + 12 * entries
    return end if entries > 0 and end <= len(data) else None


def picture_pages(data: bytes) -> int:
    """The pages a picture holds: the image directories of a TIFF, each naming the next, without those that are a
    reduced copy (a thumbnail); 1 for any other. A recognizer reads a picture as one page (OCR-04), so this says what
    of a TIFF of several it left unread."""
    if media_type(data) != "image/tiff" or len(data) < 8:
        return 1
    order = _byte_order(data)
    offset, seen, pages = int.from_bytes(data[4:8], order), set[int](), 0
    while offset not in seen and len(seen) < _TIFF_DIRECTORIES:
        end = _directory_end(data, order, offset)
        if end is None:  # 0 after the last one
            break
        seen.add(offset)
        # A directory's tags stand in rising order, so this one, the lowest a reader meets, comes first.
        reduced = int.from_bytes(data[offset + 2 : offset + 4], order) == _NEW_SUBFILE_TYPE
        pages += not (reduced and int.from_bytes(data[offset + 10 : offset + 14], order) & _REDUCED_COPY)
        offset = int.from_bytes(data[end : end + 4], order) if end + 4 <= len(data) else 0
    return max(pages, 1)


def page_text(text: str) -> str:
    """A recognized page as it is given on: without the characters that hide or reorder text (``kernel.text.visible``)
    and without empty lines around it; "" when nothing of it can be seen."""
    cleaned = visible(text).strip("\n ")
    return cleaned if shows_something(cleaned) else ""

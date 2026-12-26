"""What the ocr pack takes a file for, which of its bytes it sends, and the errors of a reading (OCR-01, OCR-02,
OCR-03)."""

from __future__ import annotations

import struct

import pytest

from app.kernel.authorization import ALL_ROLES
from app.kernel.errors import BudgetExceededError, DependencyUnavailableError, InvalidRequestError
from app.modules.ocr.domain import (
    OCR_RUN,
    PICTURE_TYPES,
    DocumentTooLargeError,
    Recognition,
    ScanLimitError,
    UnansweredError,
    UnreadableDocumentError,
    is_whole_picture,
    media_type,
    page_text,
    picture_pages,
)
from tests.cpu_budget import within
from tests.ocr_pictures import jpeg, png, tiff, webp

PICTURES = {
    "image/png": png(),
    "image/jpeg": jpeg(),
    "image/webp": webp(),
    "image/tiff": tiff(),
}


@pytest.mark.parametrize(("kind", "data"), [*PICTURES.items(), ("image/tiff", tiff(b"MM"))])
def test_a_picture_is_known_by_its_first_bytes(kind: str, data: bytes) -> None:
    assert media_type(data) == kind
    assert is_whole_picture(data)


def test_the_kinds_of_pictures_are_the_ones_the_first_bytes_name() -> None:
    assert set(PICTURES) == set(PICTURE_TYPES)


@pytest.mark.parametrize(
    "data",
    [b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n", b"\xef\xbb\xbf \r\n%PDF-1.4\n"],
    ids=["plain", "after a mark and spaces"],
)
def test_a_pdf_is_known_by_its_first_bytes(data: bytes) -> None:
    assert media_type(data) == "application/pdf"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"text",
        b"GIF89a\x01\x00\x01\x00",
        b"RIFF\x24\x00\x00\x00WAVEfmt ",
        b"x %PDF-1.7",
        b" " * 1020 + b"%PDF-1.7",  # past the first 1,024 bytes, as the files pack reads them
        b"II\x2b\x00\x08\x00\x00\x00",  # BigTIFF, which no reader here claims
    ],
    ids=["nothing", "text", "gif", "wave", "pdf after text", "pdf too late", "bigtiff"],
)
def test_anything_else_is_nothing_a_recognizer_is_given(data: bytes) -> None:
    assert media_type(data) is None
    assert not is_whole_picture(data)


@pytest.mark.parametrize(
    "data",
    [
        b"\x89PNG\r\n\x1a\n" + b"garbage, and more of it" * 4,  # a signature and nothing of a picture
        b"\x89PNG\r\n\x1a\n",
        png()[:30],
        png(width=0),
        png(height=0),
        b"\xff\xd8\xff" + b"not a segment at all" * 3,
        b"\xff\xd8\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00",  # the picture's data begins before any frame header
        b"\xff\xd8\xff\xd9",
        jpeg(width=0),
        jpeg()[:24],
        b"RIFF\x10\x00\x00\x00WEBPJUNK\x04\x00\x00\x00abcd",
        webp()[:14],
        b"II*\x00" + struct.pack("<I", 500) + b"\x00" * 16,  # its directory is past the end
        b"II*\x00" + struct.pack("<I", 8) + struct.pack("<H", 0) + b"\x00" * 16,  # a directory of nothing
        b"II*\x00",
        b"MM\x00*\x00\x00\x00\x08\x00\x09",  # nine entries in ten bytes
        b"\xff\xd8\xff\xda\x00\x02" + jpeg()[2:],  # the picture's data begins, and only then a frame
        webp()[:18],  # it names its chunk and ends within that chunk's length
        b"II*\x00" + struct.pack("<I", 4) + b"\x00" * 60,  # its directory would be inside the header
        b"\xff\xd8\xff\xc0\x00\x00\x08\x00\x01\x00\x01",  # a frame header that says it has no length
    ],
    ids=[
        "png signature and garbage",
        "png signature alone",
        "png cut off",
        "png of no width",
        "png of no height",
        "jpeg start and garbage",
        "jpeg data before a frame",
        "jpeg without a frame",
        "jpeg of no width",
        "jpeg cut off",
        "webp of no picture chunk",
        "webp cut off",
        "tiff directory past the end",
        "tiff directory of nothing",
        "tiff header alone",
        "tiff cut off",
        "jpeg data before a frame that follows",
        "webp cut off after the chunk's name",
        "tiff directory inside the header",
        "jpeg frame of no length",
    ],
)
def test_bytes_that_only_begin_like_a_picture_are_not_one(data: bytes) -> None:
    """A recognizer is not paid to fail at them (OCR-02)."""
    assert media_type(data) in PICTURE_TYPES
    assert not is_whole_picture(data)


@pytest.mark.parametrize("byte_order", [b"II", b"MM"])
def test_a_tiff_says_how_many_pages_it_holds(byte_order: bytes) -> None:
    """A recognizer reads one page of a picture, so a reading of a TIFF of several says that it was cut (OCR-04)."""
    assert picture_pages(tiff(byte_order)) == 1
    assert picture_pages(tiff(byte_order, 3)) == 3
    assert picture_pages(tiff(byte_order, 2, thumbnail=True)) == 2  # a reduced copy is not a page
    assert picture_pages(tiff(byte_order, 1, thumbnail=True)) == 1
    assert picture_pages(tiff(byte_order, 2, loop=True)) == 2
    assert picture_pages(tiff(byte_order, 3)[:-4]) == 3  # its last directory lacks the offset of a next one
    assert picture_pages(png()) == picture_pages(jpeg()) == picture_pages(webp()) == 1


def test_the_walk_over_a_tiff_of_many_directories_is_bounded() -> None:
    data = tiff(pages=200_000)  # 3.6 MB of directories
    assert within(2.0, lambda: picture_pages(data)) == 10_000


def test_fill_bytes_and_other_segments_do_not_hide_a_jpeg_frame() -> None:
    frame = jpeg()
    padded = frame[:2] + b"\xff\xff\xff" + frame[2:]  # fill bytes before the first segment
    restarts = frame[:2] + b"\xff\xd0\xff\x01" + frame[2:]  # markers without a length
    assert is_whole_picture(padded)
    assert is_whole_picture(restarts)


@pytest.mark.parametrize(
    "unit",
    [b"\xff", b"\xff\xfe\x00\x02", b"\xff\xd0"],
    ids=["fill bytes", "tiny comments", "restart markers"],
)
def test_the_walk_over_a_hostile_jpeg_grows_no_faster_than_it(unit: bytes) -> None:
    data = b"\xff\xd8\xff" + unit * (20_000_000 // len(unit))
    assert within(2.0, lambda: is_whole_picture(data)) is False


def test_a_page_is_given_on_without_what_hides_or_reorders_text() -> None:
    assert page_text("Invoice\x00 \u202e42\u202c\r\nTotal\u200b: 7 €\n\n") == "Invoice 42\nTotal: 7 €"
    assert page_text("<script>alert(1)</script> & co") == "<script>alert(1)</script> & co"  # text, never markup to run


@pytest.mark.parametrize("nothing", ["", "   \n\n", "\u200b\ufeff", "\u0301\u0301"])
def test_a_page_of_which_nothing_is_seen_has_no_text(nothing: str) -> None:
    assert page_text(nothing) == ""


def test_a_reading_leaves_its_texts_out_of_its_repr() -> None:
    reading = Recognition(pages=("a secret of the file",), pages_billed=1)
    assert "secret" not in repr(reading)
    assert reading.cut is False


def test_what_can_go_wrong_is_said_with_the_kernels_errors() -> None:
    assert isinstance(UnreadableDocumentError(), InvalidRequestError)
    assert isinstance(DocumentTooLargeError(), InvalidRequestError)
    assert isinstance(UnansweredError(), DependencyUnavailableError)
    limit = ScanLimitError(3_600)
    assert isinstance(limit, BudgetExceededError)
    assert limit.retry_after_seconds == 3_600
    assert "tomorrow" in limit.public_message


def test_reading_is_allowed_to_anyone_signed_in() -> None:
    """A reading takes nothing from a tenant that its upload did not: what bounds it are the pages of a day."""
    assert OCR_RUN.name == "ocr:run"
    assert OCR_RUN.personal
    assert OCR_RUN.org_roles == ALL_ROLES

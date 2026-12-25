"""The diagnostics check of reading scans (OCR-01): one picture of one word, drawn here, read once.

It is made only when an operator runs the check (the /integrations page, ``pnpm check:setup``), and it costs what a
page costs: it counts against the pages of the day and against the provider's plan.
"""

from __future__ import annotations

import struct
import zlib

from app.kernel.diagnostics import IntegrationInfo, Outcome, Verdict
from app.kernel.tenancy import TenantContext
from app.modules.ocr.service import OcrService

PROBE_WORD = "SCAN"
# The letters of the word on a grid of 5 by 7, a row a number whose bits are its dots from the left.
_LETTERS = {
    "S": (0b01111, 0b10000, 0b10000, 0b01110, 0b00001, 0b00001, 0b11110),
    "C": (0b01110, 0b10001, 0b10000, 0b10000, 0b10000, 0b10001, 0b01110),
    "A": (0b01110, 0b10001, 0b10001, 0b11111, 0b10001, 0b10001, 0b10001),
    "N": (0b10001, 0b11001, 0b10101, 0b10011, 0b10001, 0b10001, 0b10001),
}
_DOT, _MARGIN = 8, 16  # pixels


def probe_picture() -> bytes:
    """A greyscale PNG of ``PROBE_WORD``, black on white."""
    width = 2 * _MARGIN + _DOT * (6 * len(PROBE_WORD) - 1)
    height = 2 * _MARGIN + 7 * _DOT
    rows = []
    for y in range(height):
        row = bytearray(b"\xff" * width)
        line = (y - _MARGIN) // _DOT
        if 0 <= line < 7:
            for place, letter in enumerate(PROBE_WORD):
                for column in range(5):
                    if _LETTERS[letter][line] >> (4 - column) & 1:
                        start = _MARGIN + _DOT * (6 * place + column)
                        row[start : start + _DOT] = b"\x00" * _DOT
        rows.append(b"\x00" + bytes(row))  # each row begins with its filter: none
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + _chunk(b"IEND", b"")
    )


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


class OcrProbe:
    def __init__(self, info: IntegrationInfo, ocr: OcrService) -> None:
        self._info = info
        self._ocr = ocr

    @property
    def info(self) -> IntegrationInfo:
        return self._info

    def check(self, ctx: TenantContext) -> Verdict:
        reading = self._ocr.recognize(ctx, probe_picture())
        # A provider that answers is reachable, whatever it read: a model that reads no text is said to have read
        # something else, never taken for a failure of the key.
        read = PROBE_WORD.lower() in reading.pages[0].lower()
        doubt = "" if read else " Check that OCR_MODEL names an OCR model."
        found = "read its word" if read else "did not read its word"
        return Verdict(
            Outcome.PASSED,
            f'The recognizer answered: shown a picture of the word "{PROBE_WORD}", it {found}.{doubt} The check is one '
            "page, which counts against the pages of the day and against your plan.",
        )

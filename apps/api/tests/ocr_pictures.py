"""The smallest pictures that are pictures, for the tests of the ocr pack: each as its format says it must begin, and
no more of it than the pack reads (``app.modules.ocr.domain.is_whole_picture``)."""

from __future__ import annotations

import struct
import zlib


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width: int = 2, height: int = 2) -> bytes:
    """A real greyscale PNG, black."""
    rows = b"".join(b"\x00" + b"\x00" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b"")


def jpeg(width: int = 1, height: int = 1) -> bytes:
    """A JPEG up to its frame header: the start, a JFIF segment, the frame, the end."""
    jfif = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    frame = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    return (
        b"\xff\xd8"
        + b"\xff\xe0"
        + struct.pack(">H", len(jfif) + 2)
        + jfif
        + b"\xff\xc0"
        + struct.pack(">H", len(frame) + 2)
        + frame
        + b"\xff\xd9"
    )


def webp() -> bytes:
    """A WebP container with a lossy chunk."""
    chunk = b"VP8 " + struct.pack("<I", 10) + b"\x00" * 10
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def tiff(byte_order: bytes = b"II", pages: int = 1, *, thumbnail: bool = False, loop: bool = False) -> bytes:
    """A classic TIFF of ``pages`` image file directories of one entry each, the width. With ``thumbnail``, one more
    follows that says it is a reduced copy (NewSubfileType 1); with ``loop``, the last points back at the first."""
    order = "<" if byte_order == b"II" else ">"
    entries = [struct.pack(order + "HHII", 256, 4, 1, 2)] * pages
    entries += [struct.pack(order + "HHII", 254, 4, 1, 1)] if thumbnail else []
    size = 2 + 12 + 4
    last = len(entries) - 1
    body = []
    for position, entry in enumerate(entries):
        following = (8 if loop else 0) if position == last else 8 + size * (position + 1)
        body.append(struct.pack(order + "H", 1) + entry + struct.pack(order + "I", following))
    return byte_order + struct.pack(order + "HI", 42, 8) + b"".join(body)

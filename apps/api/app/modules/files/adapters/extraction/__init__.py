"""Text from a file's bytes, as labelled parts, by pure functions (FILE-06, FILE-10 to FILE-13). What kind of file it
is comes from the bytes: ``%PDF``; a ZIP whose ``mimetype`` entry names an EPUB or an OpenDocument file, else one with
the parts of a Word, PowerPoint or Excel document; ``{\\rtf``; else text. The declared type only says which flavour of
text it is, an email among them: a ``.eml`` file has no magic bytes."""

from __future__ import annotations

import codecs
import re
from dataclasses import replace  # pack:ocr

from app.modules.files.adapters.extraction.common import Archive, Parts, UnreadableError
from app.modules.files.adapters.extraction.eml import read_eml
from app.modules.files.adapters.extraction.epub import read_epub
from app.modules.files.adapters.extraction.office import read_docx, read_pptx, read_xlsx
from app.modules.files.adapters.extraction.opendocument import read_opendocument
from app.modules.files.adapters.extraction.pdf import read_pdf
from app.modules.files.adapters.extraction.rtf import read_rtf
from app.modules.files.adapters.extraction.text import read_text
from app.modules.files.domain import (
    DOCX,
    EMAIL,
    EPUB,
    ODP,
    ODS,
    ODT,
    PPTX,
    RTF,
    XLSX,
    Extraction,
    FileCode,
    FileStatus,
    unreadable,
)

_OFFICE = (
    ("word/document.xml", DOCX, read_docx),
    ("ppt/presentation.xml", PPTX, read_pptx),
    ("xl/workbook.xml", XLSX, read_xlsx),
)
_OPENDOCUMENT = (ODT, ODS, ODP)
_ZIP = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # an old Office file, or a password-protected new one
_FLAT_ROOT = re.compile(rb"<office:document[\s>]")
_BINARY = (
    b"\x89PNG",
    b"\xff\xd8\xff",
    b"GIF8",
    b"\x1f\x8b",
    b"\x7fELF",
    b"RIFF",
    b"OggS",
    b"7z\xbc\xaf",
    b"Rar!",
    b"II*\x00",  # a TIFF picture, in either byte order: never read as text  # pack:ocr
    b"MM\x00*",  # pack:ocr
)


def _named_kind(archive: Archive) -> str:
    """What the ``mimetype`` entry, with which an EPUB and an OpenDocument file begin, says the archive is, or ""."""
    if "mimetype" not in archive.names:
        return ""
    return next(archive.chunks("mimetype"), b"")[:200].decode("ascii", "replace").strip()


def _flat_opendocument(data: bytes) -> bool:
    """Whether the bytes are OpenDocument as one XML file (``.fodt`` and the others), which is not read."""
    start = data[:65_536].lstrip(b"\xef\xbb\xbf \t\r\n")
    if not start.startswith((b"<?xml", b"<office:document")):
        return False
    return _FLAT_ROOT.search(start) is not None and b"urn:oasis:names:tc:opendocument:xmlns:office:1.0" in start


def extract(data: bytes, declared_type: str) -> Extraction:
    """The parts of ``data``, or why there are none. Never raises: a file that breaks a reader is ``damaged``."""
    parts = Parts()
    detected: str | None = None
    try:
        if data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-"):
            detected = "application/pdf"
            read_pdf(data, parts)
        elif data.startswith(_ZIP):
            detected = "application/zip"
            archive = Archive(data)
            office = next(((kind, read) for name, kind, read in _OFFICE if name in archive.names), None)
            # Whatever the archive says it is: an entry that names another kind would otherwise let Office macros in.
            if any(name.lower().endswith("vbaproject.bin") for name in archive.names):
                detected = office[0] if office else detected
                raise UnreadableError(FileCode.MACROS)
            kind = _named_kind(archive)
            if kind == EPUB:
                detected = EPUB
                read_epub(archive, parts)
            elif kind in _OPENDOCUMENT:
                detected = kind
                read_opendocument(archive, kind, parts)
            elif office is None:
                raise UnreadableError(FileCode.UNSUPPORTED_TYPE)
            else:
                detected, read = office
                read(archive, parts)
        elif data.removeprefix(codecs.BOM_UTF8).startswith(b"{\\rtf"):
            detected = RTF
            read_rtf(data, parts)
        elif data.startswith(_OLE):
            encrypted = "EncryptedPackage".encode("utf-16-le") in data
            raise UnreadableError(FileCode.ENCRYPTED if encrypted else FileCode.UNSUPPORTED_TYPE)
        elif data.startswith(_BINARY) or _flat_opendocument(data):
            raise UnreadableError(FileCode.UNSUPPORTED_TYPE)
        elif declared_type == EMAIL:  # a message has no magic bytes: it is text that its declared type names
            detected = EMAIL
            read_eml(data, parts)
        else:
            detected = read_text(data, declared_type, parts)
        if not parts.found:
            raise UnreadableError(FileCode.NO_TEXT)
    except UnreadableError as refusal:
        # pack:ocr:start
        if refusal.code is FileCode.NO_TEXT and parts.pages:  # a PDF without a text layer: a scan, perhaps
            return replace(unreadable(refusal.code, detected), pages=parts.pages)
        # pack:ocr:end
        return unreadable(refusal.code, detected)
    except MemoryError:
        return unreadable(FileCode.TOO_LARGE, detected)
    except Exception:  # noqa: BLE001 - whatever a hostile file breaks, it is the file that is damaged
        return unreadable(FileCode.DAMAGED, detected)
    return Extraction(FileStatus.READY, None, detected, tuple(parts.found))

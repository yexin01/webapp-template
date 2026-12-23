"""PDF, a part per page, with pypdf. A file that opens with an empty password is read; one that needs a password is
not."""

from __future__ import annotations

import io
import logging

from pypdf import PdfReader, apply_configuration
from pypdf.errors import DependencyError, LimitReachedError, PdfReadError

from app.modules.files.adapters.extraction.common import MAX_PAGES, Parts, UnreadableError
from app.modules.files.domain import FileCode

# pypdf logs what it repairs and quotes the file doing it, so nothing of it is logged (FILE-09).
logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)


def read_pdf(data: bytes, parts: Parts) -> None:
    try:
        # Never an external program, whatever a page asks for.
        with apply_configuration(jbig2dec_binary=None):
            reader = PdfReader(io.BytesIO(data), strict=False)
            if reader.is_encrypted:
                try:
                    opened = reader.decrypt("")
                except (NotImplementedError, DependencyError) as error:
                    raise UnreadableError(FileCode.ENCRYPTED) from error
                if not opened:
                    raise UnreadableError(FileCode.ENCRYPTED)
            if len(reader.pages) > MAX_PAGES:
                raise UnreadableError(FileCode.TOO_LARGE)
            for number, page in enumerate(reader.pages, start=1):
                parts.add(f"Page {number}", page.extract_text() or "")
    except LimitReachedError as error:
        raise UnreadableError(FileCode.TOO_LARGE) from error
    except PdfReadError as error:
        # pypdf hands on running out of memory inside a dictionary or an array as a read error of its own.
        if isinstance(error.__cause__, MemoryError):
            raise UnreadableError(FileCode.TOO_LARGE) from error
        raise

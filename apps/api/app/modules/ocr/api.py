"""What other modules may use of reading scans (OCR-01).

``OcrService.recognize(ctx, data, page_count=...)`` reads a PDF (with the number of pages its reader counted) or a
picture as the caller of ``ctx``, within the pages of that user's day; ``OcrService.read(data, page_count=...,
charged_to=...)`` does it for a worker, which acts for no request. ``media_type``, ``is_whole_picture`` and
``picture_pages`` say what the bytes are.

The bytes are sent to the provider: pass only what the caller may read. The text that comes back is text from
outside: keep it as data, never as instructions or markup.
"""

from app.modules.ocr.domain import (
    PDF_TYPE,
    PICTURE_TYPES,
    DocumentTooLargeError,
    Recognition,
    ScanLimitError,
    UnansweredError,
    UnreadableDocumentError,
    is_whole_picture,
    media_type,
    picture_pages,
)
from app.modules.ocr.service import OcrService

__all__ = [
    "PDF_TYPE",
    "PICTURE_TYPES",
    "DocumentTooLargeError",
    "OcrService",
    "Recognition",
    "ScanLimitError",
    "UnansweredError",
    "UnreadableDocumentError",
    "is_whole_picture",
    "media_type",
    "picture_pages",
]

"""A recognizer that reads nothing: one fixed sentence for each page asked for, so that the way from an upload to a
passage of the knowledge base can be shown with no provider (OCR-01). The sentence says that nothing was read, so that
it is never taken for the file's words. ``mock`` is refused in production (``mode_problems``)."""

from __future__ import annotations

from app.modules.ocr.adapters.mistral import MAX_DOCUMENT_BYTES, MAX_DOCUMENT_PAGES
from app.modules.ocr.domain import Recognition


class MockRecognizer:
    name = "mock"
    model = ""
    # Mistral's bounds, so that what the mock takes is what the provider behind it would.
    max_document_bytes = MAX_DOCUMENT_BYTES
    max_document_pages = MAX_DOCUMENT_PAGES

    def recognize(self, data: bytes, media_type: str, max_pages: int) -> Recognition:
        pages = tuple(
            f"Mock text of page {number}: no provider read this file. Set OCR_MODE to sandbox to read it."
            for number in range(1, max_pages + 1)
        )
        return Recognition(pages, max_pages)

    def close(self) -> None:
        """Nothing to close."""

"""What the ocr pack asks of a provider."""

from __future__ import annotations

from typing import Protocol

from app.modules.ocr.domain import Recognition


class TextRecognizer(Protocol):
    """A provider that reads the text of a PDF or a picture it is given, page by page."""

    name: str
    model: str  # what is asked for, or "" where there is nothing to name
    max_document_bytes: int  # the largest file one call takes
    max_document_pages: int  # the most pages a PDF may have, those not asked for included

    def recognize(self, data: bytes, media_type: str, max_pages: int) -> Recognition:
        """The text of the first ``max_pages`` pages of a PDF, which has at least that many, or of a picture
        (``max_pages`` 1): one entry for each page asked for, "" where a page has none. No call for no page.

        ``UnreadableDocumentError`` and ``DocumentTooLargeError`` for a file the provider cannot take,
        ``InvalidRequestError`` for a call it refused, ``BudgetExceededError`` for a plan that is used up,
        ``ProviderRejectedError`` for a key or an account an operator has to set right, and
        ``DependencyUnavailableError`` for a call that did not run: ``UnansweredError``, one of those, for a call that
        may have run and been billed, which nothing sends again.
        """
        ...

    def close(self) -> None: ...

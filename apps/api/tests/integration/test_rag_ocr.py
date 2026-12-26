"""A scan in the knowledge base (OCR-01, OCR-03): uploaded, read page by page, added, and found again with the page its
words come from. It needs the ocr, files and rag packs, so it goes when any of them does."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from app.modules.ocr.api import Recognition
from tests.conftest import Harness
from tests.files_documents import pdf
from tests.integration.test_files_api import new_harness_fixture  # noqa: F401 - the fixture of the files API
from tests.rag_helpers import add_file, added, search, upload

pytestmark = pytest.mark.db


# Each page is longer than a short part, which would share a passage with its neighbour (rag's chunking).
OFFICE = "The office closes at noon on Fridays. " * 20
REFUNDS = "Refunds are paid within fourteen days of the request. " * 15


class Reader:
    """A recognizer that reads two pages of different things."""

    name, model = "fake", ""
    max_document_bytes, max_document_pages = 50_000_000, 1_000

    def recognize(self, data: bytes, media_type: str, max_pages: int) -> Recognition:
        pages = (OFFICE, REFUNDS)
        return Recognition(pages[:max_pages], pages_billed=max_pages)

    def close(self) -> None:
        pass


def test_the_mock_shows_the_way_from_a_scan_to_a_passage_with_no_provider(
    new_harness: Callable[..., Harness],
) -> None:
    h = new_harness(settings_overrides={"ocr_mode": "mock"})
    file_id = upload(h, "user_alice", "letter.pdf", pdf(["", ""]), media_type="application/pdf")
    added(add_file(h, "user_alice", file_id))
    answered: Any = search(h, "user_alice", "which provider read this file?")
    assert answered.status_code == 200, answered.text
    passages = [each for each in answered.json()["passages"] if "no provider read this file" in each["text"]]
    assert passages, answered.text
    assert all("(scan)" in each["label"] for each in passages), answered.text


def test_a_scanned_pdf_is_found_in_the_knowledge_base_with_its_page(new_harness: Callable[..., Harness]) -> None:
    h = new_harness(settings_overrides={"ocr_mode": "mock"}, text_recognizer=Reader())
    file_id = upload(h, "user_alice", "rules.pdf", pdf(["", ""]), media_type="application/pdf")
    added(add_file(h, "user_alice", file_id))
    answered: Any = search(h, "user_alice", "when are refunds paid?")
    assert answered.status_code == 200, answered.text
    refunds = [passage["label"] for passage in answered.json()["passages"] if "Refunds" in passage["text"]]
    assert refunds, "nothing of the second page was found"
    assert all("Page 2 (scan)" in label for label in refunds)  # an overlap may carry page 1's end with it

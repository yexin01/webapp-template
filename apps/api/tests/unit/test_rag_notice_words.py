"""A notice of a document that failed says why in the words of the page /knowledge (NTF-02, RAG-03)."""

from __future__ import annotations

import re

from app.kernel.infrastructure.config import REPO_ROOT
from app.modules.rag.domain import REASONS, DocumentCode
from app.modules.rag.domain.model import why_failed


def test_a_notice_says_why_in_the_words_of_the_page() -> None:
    """A notice links to the page, so both must say the same. The page's words are its own (``CODES``)."""
    assert REPO_ROOT is not None
    page = (REPO_ROOT / "apps" / "web" / "src" / "features" / "knowledge" / "describe.ts").read_text(encoding="utf-8")
    table = re.search(r"^const CODES: [^\n]* = \{\n(.*?)^\};$", page, re.MULTILINE | re.DOTALL)
    assert table is not None, "describe.ts no longer declares CODES as a table: tie its new form here"
    # A long line's words stand on their own line, under the code.
    said = dict(re.findall(r'^\s+([a-z_]+):\s+"([^"]*)",$', table[1], re.MULTILINE))
    assert said == {code.value: reason for code, reason in REASONS.items()}
    assert set(REASONS) == set(DocumentCode), "a new code needs its words, on the page and in the notice"


def test_a_code_without_words_is_said_as_the_page_says_it() -> None:
    """A code a newer version stored has no words here, as on a page older than the API."""
    assert REPO_ROOT is not None
    page = (REPO_ROOT / "apps" / "web" / "src" / "features" / "knowledge" / "describe.ts").read_text(encoding="utf-8")
    unknown = why_failed("Title", None).removeprefix("Title: ")
    assert f'CODES[code] ?? "{unknown}"' in page

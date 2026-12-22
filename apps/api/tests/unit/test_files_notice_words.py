"""A notice of a file that cannot be read says why in the words of the page /files (NTF-02). It reads the page's
source, so it stays behind when the module is taken elsewhere."""

from __future__ import annotations

import re

from app.kernel.infrastructure.config import REPO_ROOT
from app.modules.files.domain import REASONS, FileCode


def test_a_notice_says_why_in_the_words_of_the_page() -> None:
    """NTF-02: a notice links to the page, so both must say the same. The page's words are its own (``WHY``)."""
    assert REPO_ROOT is not None
    page = REPO_ROOT / "apps" / "web" / "src" / "features" / "files" / "describe.ts"
    table = re.search(
        r"^const WHY: [^\n]* = \{\n(.*?)^\};$", page.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL
    )
    assert table is not None, "describe.ts no longer declares WHY as a table: tie its new form here"
    said = dict(re.findall(r'^\s+([a-z_]+): "([^"]*)",$', table[1], re.MULTILINE))
    assert said == {code.value: reason for code, reason in REASONS.items()}
    assert set(REASONS) == set(FileCode), "a new code needs its words, on the page and in the notice"

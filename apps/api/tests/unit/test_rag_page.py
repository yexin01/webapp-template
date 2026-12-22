"""What the page /knowledge and the API have to agree on (RAG-07)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.kernel.infrastructure.config import REPO_ROOT
from app.modules.rag.domain import ANSWER_SECONDS, NO_ROOM_ANSWER


def _web(*parts: str) -> Path:
    """A file of the web app, in an app that has the page: without it there is nothing to agree with."""
    if REPO_ROOT is None or not (REPO_ROOT / "apps" / "web" / "src" / "features" / "knowledge").is_dir():
        pytest.skip("this app has no page /knowledge")
    return REPO_ROOT.joinpath("apps", "web", "src", *parts)


def test_an_answer_ends_before_the_browser_gives_up() -> None:
    """The browser waits this long for a call that reaches a provider. The server ends ten seconds sooner at the
    latest, so that it is the server that says what went wrong, and nothing is paid for that nobody waits for."""
    deadlines = _web("lib", "api", "deadlines.ts").read_text(encoding="utf-8")
    declared = re.search(r"^export const PROVIDER_TIMEOUT_MS = ([\d_]+);$", deadlines, re.MULTILINE)
    assert declared is not None, (
        "deadlines.ts no longer declares PROVIDER_TIMEOUT_MS as a number: tie its new form here"
    )
    assert 0 < ANSWER_SECONDS <= int(declared[1]) / 1000 - 10


def test_the_page_knows_the_words_of_an_answer_with_no_words() -> None:
    """The page adds no line of its own beside them, and knows them by their words."""
    results = _web("features", "knowledge", "results.tsx").read_text(encoding="utf-8")
    declared = re.search(r'^const NO_ROOM =\s*"([^"]*)";$', results, re.MULTILINE)
    assert declared is not None, "results.tsx no longer declares NO_ROOM as a string: tie its new form here"
    assert declared[1] == NO_ROOM_ANSWER

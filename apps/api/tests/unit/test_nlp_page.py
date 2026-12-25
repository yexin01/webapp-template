"""What the page /text-tools and the API have to agree on (TXT-02)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.kernel.infrastructure.config import REPO_ROOT
from app.modules.nlp.settings import NlpSettings


def _web(*parts: str) -> Path:
    """A file of the web app, in an app that has the page: without it there is nothing to agree with."""
    if REPO_ROOT is None or not (REPO_ROOT / "apps" / "web" / "src" / "features" / "nlp").is_dir():
        pytest.skip("this app has no page /text-tools")
    return REPO_ROOT.joinpath("apps", "web", "src", *parts)


def test_an_operation_ends_before_the_browser_gives_up() -> None:
    """The browser waits this long for a call that reaches a provider. As it is configured at first, the server ends
    ten seconds sooner at the latest, so that it is the server that says what went wrong, and nothing is paid for
    that nobody waits for. An app that raises NLP_RUN_SECONDS past it serves callers that wait longer than a
    browser does."""
    deadlines = _web("lib", "api", "deadlines.ts").read_text(encoding="utf-8")
    declared = re.search(r"^export const PROVIDER_TIMEOUT_MS = ([\d_]+);$", deadlines, re.MULTILINE)
    assert declared is not None, (
        "deadlines.ts no longer declares PROVIDER_TIMEOUT_MS as a number: tie its new form here"
    )
    assert 0 < NlpSettings().nlp_run_seconds <= int(declared[1]) / 1000 - 10

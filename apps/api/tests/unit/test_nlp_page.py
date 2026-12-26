"""What the page /text-tools and the API have to agree on (TXT-02)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.kernel.infrastructure.config import REPO_ROOT
from app.modules.nlp import domain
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


# What the page declares as ``export const NAME = number;``, and where the API has it.
_SHARED_BOUNDS = {
    "MAX_SUMMARIZE_CHARACTERS": domain.MAX_SUMMARIZE_CHARACTERS,
    "MAX_CLASSIFY_CHARACTERS": domain.MAX_CLASSIFY_CHARACTERS,
    "MAX_EXTRACT_CHARACTERS": domain.MAX_EXTRACT_CHARACTERS,
    "MAX_TRANSLATE_CHARACTERS": domain.MAX_TRANSLATE_CHARACTERS,
    "MAX_REDACT_CHARACTERS": domain.MAX_REDACT_CHARACTERS,
    "OWN_SUMMARY_CHARACTERS": domain.OWN_SUMMARY_CHARACTERS,
    "SHORT_SUMMARY_WORDS": domain.SummaryLength.SHORT.words,
    "MEDIUM_SUMMARY_WORDS": domain.SummaryLength.MEDIUM.words,
    "LONG_SUMMARY_WORDS": domain.SummaryLength.LONG.words,
    "MIN_LABELS": domain.MIN_LABELS,
    "MAX_LABELS": domain.MAX_LABELS,
    "MAX_LABEL_NAME_LENGTH": domain.MAX_LABEL_NAME_LENGTH,
    "MAX_DESCRIPTION_LENGTH": domain.MAX_DESCRIPTION_LENGTH,
    "MIN_FIELDS": domain.MIN_FIELDS,
    "MAX_FIELDS": domain.MAX_FIELDS,
    "MAX_FIELD_NAME_LENGTH": domain.MAX_FIELD_NAME_LENGTH,
    "MIN_CHOICES": domain.MIN_CHOICES,
    "MAX_CHOICES": domain.MAX_CHOICES,
    "MAX_CHOICE_LENGTH": domain.MAX_CHOICE_LENGTH,
}


def test_the_page_refuses_what_the_api_refuses() -> None:
    """The page says what is wrong with a text, a label or a field before it sends anything, from bounds of its
    own. Each is the API's: a page with a smaller one refuses what the API takes, and one with a larger one sends
    what comes back as an error the reader cannot place."""
    source = _web("features", "nlp", "operations.ts").read_text(encoding="utf-8")
    declared = {
        name: int(number)
        for name, number in re.findall(r"^export const ([A-Z][A-Z_]+) = ([\d_]+);$", source, re.MULTILINE)
    }
    assert declared == _SHARED_BOUNDS


def test_the_page_offers_what_the_api_takes() -> None:
    """The kinds redaction takes out, the types a field has and the types a list can be of are written out on the
    page: each is the API's, in the API's order."""
    source = _web("features", "nlp", "operations.ts").read_text(encoding="utf-8")

    def listed(name: str, key: str) -> list[str]:
        block = re.search(rf"^export const {name}\b[^=]*= \[\n(.*?)\n\];$", source, re.DOTALL | re.MULTILINE)
        assert block is not None, f"operations.ts no longer declares {name} as a list: tie its new form here"
        return re.findall(rf'{key}: "([a-z]+)"', block[1])

    listable = re.search(r"^export const LISTABLE\b[^=]*= new Set<FieldType>\(\[([^\]]*)\]\);$", source, re.MULTILINE)
    assert listable is not None, "operations.ts no longer declares LISTABLE as a set of types: tie its new form here"
    assert listed("KINDS", "id") == [kind.value for kind in domain.ALL_KINDS]
    assert listed("FIELD_TYPES", "value") == [field_type.value for field_type in domain.FieldType]
    assert set(re.findall(r'"([a-z]+)"', listable[1])) == {field_type.value for field_type in domain.LISTABLE}

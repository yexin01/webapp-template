"""Every text operation gives an answer on the mock model (LLM-08, TXT-01): with ``LLM_MODE=mock`` the page works on
the first run, without a key, and each answer says that the mock wrote it.

What the mock writes is not a summary and not a translation: it says so itself. A classification names the first
label, and an extraction holds the simplest value of each type. One thing the mock cannot do is fill a required
date, which the last test pins so that the guide stays true.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import BaseModel

from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.llm.adapters import MockChatModel
from app.modules.llm.api import LanguageModelService
from app.modules.nlp.domain import (
    SUMMARY_NOW,
    TRANSLATION_NOW,
    Field,
    FieldType,
    Label,
    RedactionKind,
    UnusableAnswerError,
    language_of,
)
from app.modules.nlp.service import TextService

CTX = TenantContext(user_id=uuid.uuid4(), external_user_id="user_a", kind=ContextKind.PERSONAL)
MOCK = "This is the mock model: LLM_MODE is mock, so no provider was called. You wrote: "
REPORT = "The quarterly report says that revenue grew by a tenth while costs stayed where they were. " * 6


class Unlimited:
    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        return None


@pytest.fixture
def texts() -> TextService:
    return TextService(
        LanguageModelService(MockChatModel()),
        Unlimited(),  # type: ignore[arg-type]
        run_seconds=80.0,
        max_concurrent_runs=2,
        calls_per_user_per_minute=20,
    )


def test_a_summary_on_the_mock_says_that_the_mock_wrote_it(texts: TextService) -> None:
    """The mock says back the last paragraph it was sent, which is the application's own line: nothing of the text
    is repeated, and nothing passes as a summary of it."""
    made = texts.summarize(CTX, REPORT)
    assert made.text == MOCK + SUMMARY_NOW
    assert (made.unchanged, made.parts, made.run.provider, made.run.model, made.run.calls) == (
        False,
        1,
        "mock",
        "mock-model",
        1,
    )
    assert made.run.input_tokens > 0
    assert made.run.output_tokens > 0


def test_a_long_text_is_summarized_on_the_mock_in_as_many_calls_as_a_model_would_take(texts: TextService) -> None:
    long_text = "\n\n".join([REPORT * 14] * 3)  # three paragraphs of about 7,600 characters
    made = texts.summarize(CTX, long_text)
    assert (made.text, made.parts, made.run.calls) == (MOCK + SUMMARY_NOW, 3, 4)


def test_a_classification_on_the_mock_names_the_first_label_or_none(texts: TextService) -> None:
    labels = [Label("invoice"), Label("complaint"), Label("other")]
    assert texts.classify(CTX, REPORT, labels).labels == ("invoice",)
    assert texts.classify(CTX, REPORT, labels, multiple=True).labels == ()
    assert texts.classify(CTX, REPORT, labels).run.provider == "mock"


def test_an_extraction_on_the_mock_holds_the_simplest_value_of_each_type(texts: TextService) -> None:
    fields = [
        Field("customer", required=True),
        Field("note"),
        Field("total", FieldType.NUMBER, required=True),
        Field("items", FieldType.INTEGER, required=True),
        Field("paid", FieldType.BOOLEAN, required=True),
        Field("due", FieldType.DATE),
        Field("status", FieldType.CHOICE, values=("open", "paid"), required=True),
        Field("tags", many=True),
        Field("amounts", FieldType.NUMBER, many=True, required=True),
    ]
    found = texts.extract(CTX, REPORT, fields)
    assert found.values == {
        "customer": "mock",
        "note": None,
        "total": 0,
        "items": 0,
        "paid": False,
        "due": None,
        "status": "open",
        "tags": (),
        "amounts": (0,),
    }
    assert (found.run.provider, found.run.calls) == ("mock", 1)


def test_a_model_of_the_callers_own_is_filled_on_the_mock(texts: TextService) -> None:
    class Invoice(BaseModel):
        customer: str
        total: float
        paid: bool = False

    assert texts.extract_as(CTX, REPORT, Invoice) == Invoice(customer="mock", total=0)


def test_a_translation_on_the_mock_says_that_the_mock_wrote_it(texts: TextService) -> None:
    made = texts.translate(CTX, "Revenue grew by a tenth.", "de")
    assert made.text == MOCK + TRANSLATION_NOW
    assert (made.target, made.source, made.unchanged, made.run.provider) == (language_of("de"), None, False, "mock")


def test_with_redact_the_mock_is_sent_the_text_without_its_numbers(texts: TextService) -> None:
    made = texts.summarize(CTX, f"{REPORT} Write to ada@example.com.", redact=True)
    assert made.removed is not None
    assert made.removed[RedactionKind.EMAIL] == 1
    assert made.text == MOCK + SUMMARY_NOW


def test_a_required_date_is_what_the_mock_cannot_fill(texts: TextService) -> None:
    """The mock writes the word "mock" for every text, and a date is checked: asked twice, then the pack's error.
    The guide says so, and the page's example asks for no required date."""
    with pytest.raises(UnusableAnswerError):
        texts.extract(CTX, REPORT, [Field("due", FieldType.DATE, required=True)])

"""The text operations over HTTP, for a person and for an organization (TXT-01, TXT-02).

Each is a ``POST``, so that a text reaches no access log. The four that ask the model, and redaction of a long text,
run on threads of their own (``OwnThreads``): none holds a request thread or a request-scoped transaction. A request
outside its bounds is the validation problem (422), which names the field and never repeats what was sent.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from collections.abc import Callable, Mapping
from typing import Annotated, Any, ClassVar, Self

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from app.kernel.errors import InvalidRequestError
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.own_threads import OwnThreads
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.tenancy import TenantContext
from app.modules.nlp import domain
from app.modules.nlp.domain import (
    ALL_KINDS,
    MAX_CHOICE_LENGTH,
    MAX_CHOICES,
    MAX_CLASSIFY_CHARACTERS,
    MAX_DESCRIPTION_LENGTH,
    MAX_EXTRACT_CHARACTERS,
    MAX_FIELD_NAME_LENGTH,
    MAX_FIELDS,
    MAX_LABEL_NAME_LENGTH,
    MAX_LABELS,
    MAX_REDACT_CHARACTERS,
    MAX_SUMMARIZE_CHARACTERS,
    MAX_TAG_LENGTH,
    MAX_TRANSLATE_CHARACTERS,
    MIN_CHOICES,
    MIN_FIELDS,
    MIN_LABELS,
    NLP_RUN,
    OWN_SUMMARY_CHARACTERS,
    RAW_TEXT_FACTOR,
    Classification,
    Extraction,
    FieldType,
    Redacted,
    RedactionKind,
    Run,
    Summary,
    SummaryFormat,
    SummaryLength,
    Translation,
    clean_fields,
    clean_labels,
    clean_text,
    language_of,
)
from app.modules.nlp.service import TextService

# What an operation that asks the model can answer (besides 422, and the 413 and 500 of any operation): 400 a body
# the framework could not read (JSON that is not UTF-8), a text the model declined to work on, or one longer than
# the model reads at once; 429 every place taken, the caller's operations of the minute, or a limit or a budget of
# the model's; 503 no model configured, a provider that cannot be reached, an answer that failed its check twice (a
# translation that did not end: once), or a text that needs more time than a request has. Redaction asks no model: its
# 400 is the body that could not be read, which every route that takes a body answers. An organization route also
# answers 404 to a caller who is not a member (TEN-05).
MODEL_ERRORS = errors(400, 401, 403, 429, 503)
REDACTION_ERRORS = errors(400, 401, 403, 429, 503)
LANGUAGE_ERRORS = errors(401, 403, 503)
NOT_A_MEMBER = errors(404)

_REDACT_FIRST = (
    "Take IBANs, email addresses, IP addresses, card numbers and phone numbers out of the text before the model "
    "sees it. The answer says how many of each (removed). It does not find names or street addresses."
)
_A_TAG = "a tag of GET /api/v1/nlp/languages, in any case"


def _checked[T](rule: Callable[[], T]) -> T:
    """What a rule of the domain makes of an input, its refusal as the validation problem of the field."""
    try:
        return rule()
    except InvalidRequestError as refused:
        raise ValueError(refused.public_message) from None


def _at_most(most: int, value: object, refusal: str) -> object:
    """Refuses a list that is too long before its items are read: each would be validated first."""
    if isinstance(value, list) and len(value) > most:
        raise ValueError(refusal)
    return value


def _text(most: int) -> Any:
    return Field(
        min_length=1,
        max_length=RAW_TEXT_FACTOR * most,
        description=f"1 to {most:,} characters, counted without the characters that show nothing and without the "
        "whitespace around the text.",
    )


class TextRun(BaseModel):
    provider: str | None = Field(description="The provider whose model answered, mock for the mock model")
    model: str | None = Field(description="The model that answered; null, like the provider, when none was asked")
    calls: int = Field(description="The calls to the model the answer took, second tries included")
    input_tokens: int
    output_tokens: int

    @classmethod
    def of(cls, run: Run) -> Self:
        return cls(
            provider=run.provider,
            model=run.model,
            calls=run.calls,
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
        )


class RedactionCounts(BaseModel):
    """How many matches of each kind were replaced: 0 for a kind that was not asked for or not found."""

    iban: int
    email: int
    ip: int
    card: int
    phone: int

    @classmethod
    def of(cls, counts: Mapping[RedactionKind, int]) -> Self:
        return cls(**{kind.value: counts[kind] for kind in RedactionKind})

    @classmethod
    def before_the_model(cls, counts: Mapping[RedactionKind, int] | None) -> Self | None:
        return None if counts is None else cls.of(counts)


_REMOVED = "What was taken out of the text before the model saw it; null when redact was not asked for"


class SummarizeRequest(StrictInput):
    text: str = _text(MAX_SUMMARIZE_CHARACTERS)
    length: SummaryLength = Field(
        default=SummaryLength.MEDIUM, description="About how many words: short 60, medium 150, long 400"
    )
    format: SummaryFormat = Field(default=SummaryFormat.PARAGRAPH, description="Running text, or a list of points")
    language: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_TAG_LENGTH,
        description=f"The language of the summary: {_A_TAG}. Left out: the language of the text.",
    )
    redact: bool = Field(default=False, description=_REDACT_FIRST)

    @field_validator("text")
    @classmethod
    def _within_bounds(cls, value: str) -> str:
        return _checked(lambda: clean_text(value, MAX_SUMMARIZE_CHARACTERS))

    @field_validator("language")
    @classmethod
    def _of_the_table(cls, value: str | None) -> str | None:
        return None if value is None else _checked(lambda: language_of(value).tag)


class SummaryOut(BaseModel):
    summary: str = Field(description="Plain text, written by a model from a text someone else wrote")
    unchanged: bool = Field(
        description=f"The text was shorter than {OWN_SUMMARY_CHARACTERS} characters, so it is its own summary: no "
        "model was asked"
    )
    parts: int = Field(description="How many parts the text was read in, one call to the model each")
    run: TextRun
    removed: RedactionCounts | None = Field(description=_REMOVED)

    @classmethod
    def of(cls, made: Summary) -> Self:
        return cls(
            summary=made.text,
            unchanged=made.unchanged,
            parts=made.parts,
            run=TextRun.of(made.run),
            removed=RedactionCounts.before_the_model(made.removed),
        )


class ClassifyLabel(StrictInput):
    name: str = Field(
        min_length=1,
        max_length=RAW_TEXT_FACTOR * MAX_LABEL_NAME_LENGTH,
        description=f"1 to {MAX_LABEL_NAME_LENGTH} characters on one line; no two labels with the same name, "
        "whatever the case",
    )
    description: str = Field(
        default="",
        max_length=RAW_TEXT_FACTOR * MAX_DESCRIPTION_LENGTH,
        description=f"What belongs under the label, in at most {MAX_DESCRIPTION_LENGTH} characters",
    )

    def as_label(self) -> domain.Label:
        return domain.Label(self.name, self.description)


class ClassifyRequest(StrictInput):
    text: str = _text(MAX_CLASSIFY_CHARACTERS)
    # Their number is checked below, before one of them is read; ``max_length`` puts the bound in the schema too.
    labels: list[ClassifyLabel] = Field(
        max_length=MAX_LABELS, description=f"{MIN_LABELS} to {MAX_LABELS} labels to sort the text into"
    )
    multiple: bool = Field(
        default=False, description="Every label that fits, none included, instead of the one that fits best"
    )
    redact: bool = Field(default=False, description=_REDACT_FIRST)

    @field_validator("text")
    @classmethod
    def _within_bounds(cls, value: str) -> str:
        return _checked(lambda: clean_text(value, MAX_CLASSIFY_CHARACTERS))

    @field_validator("labels", mode="before")
    @classmethod
    def _few_enough(cls, value: object) -> object:
        return _at_most(MAX_LABELS, value, f"A text is sorted into {MIN_LABELS} to {MAX_LABELS} labels.")

    @field_validator("labels")
    @classmethod
    def _usable(cls, value: list[ClassifyLabel]) -> list[ClassifyLabel]:
        _checked(lambda: clean_labels([label.as_label() for label in value]))
        return value

    def as_labels(self) -> list[domain.Label]:
        return [label.as_label() for label in self.labels]


class ClassificationOut(BaseModel):
    labels: list[str] = Field(
        description="Names of the labels that were offered, as they were written and in their order: exactly one, "
        "or with multiple any number of them"
    )
    run: TextRun
    removed: RedactionCounts | None = Field(description=_REMOVED)

    @classmethod
    def of(cls, made: Classification) -> Self:
        return cls(
            labels=list(made.labels),
            run=TextRun.of(made.run),
            removed=RedactionCounts.before_the_model(made.removed),
        )


class ExtractField(StrictInput):
    name: str = Field(
        min_length=1,
        max_length=MAX_FIELD_NAME_LENGTH,
        description="Lower-case letters, digits and underscores, starting with a letter; the key of the value in "
        "the answer",
    )
    type: FieldType = Field(
        default=FieldType.STRING, description="A date is written YYYY-MM-DD; a choice is one of values"
    )
    description: str = Field(
        default="",
        max_length=RAW_TEXT_FACTOR * MAX_DESCRIPTION_LENGTH,
        description=f"What to look for, in at most {MAX_DESCRIPTION_LENGTH} characters",
    )
    required: bool = Field(
        default=False,
        description="The text must give it: an answer without it fails. Left false, a value the text does not "
        "give is null",
    )
    many: bool = Field(default=False, description="A list of values; of strings, numbers or integers only")
    # Their number is checked below, as that of the fields is.
    values: list[str] = Field(
        default_factory=list,
        max_length=MAX_CHOICES,
        description=f"The values of a choice: {MIN_CHOICES} to {MAX_CHOICES}, each of at most {MAX_CHOICE_LENGTH} "
        "characters. Empty for every other type",
    )

    @field_validator("values", mode="before")
    @classmethod
    def _few_enough(cls, value: object) -> object:
        return _at_most(MAX_CHOICES, value, f"A choice has {MIN_CHOICES} to {MAX_CHOICES} values.")

    def as_field(self) -> domain.Field:
        return domain.Field(self.name, self.type, self.description, self.required, self.many, tuple(self.values))


class ExtractRequest(StrictInput):
    # What 30 fields of 50 choices each hold, every member sent, rounded up (1,713 at those bounds).
    max_items: ClassVar[int] = 2_000

    text: str = _text(MAX_EXTRACT_CHARACTERS)
    fields: list[ExtractField] = Field(
        max_length=MAX_FIELDS, description=f"{MIN_FIELDS} to {MAX_FIELDS} fields to read the text for"
    )
    redact: bool = Field(default=False, description=_REDACT_FIRST)

    @field_validator("text")
    @classmethod
    def _within_bounds(cls, value: str) -> str:
        return _checked(lambda: clean_text(value, MAX_EXTRACT_CHARACTERS))

    @field_validator("fields", mode="before")
    @classmethod
    def _few_enough(cls, value: object) -> object:
        return _at_most(MAX_FIELDS, value, f"A text is read for {MIN_FIELDS} to {MAX_FIELDS} fields.")

    @field_validator("fields")
    @classmethod
    def _usable(cls, value: list[ExtractField]) -> list[ExtractField]:
        _checked(lambda: clean_fields([field.as_field() for field in value]))
        return value

    def as_fields(self) -> list[domain.Field]:
        return [field.as_field() for field in self.fields]


class ExtractionOut(BaseModel):
    values: dict[str, str | int | float | bool | list[str] | list[int] | list[float] | None] = Field(
        description="Every field that was asked for, by its name and of its type, as a model read it from a text "
        "someone else wrote. null where the text does not give a field that is not required; a list may be empty"
    )
    run: TextRun
    removed: RedactionCounts | None = Field(description=_REMOVED)

    @classmethod
    def of(cls, made: Extraction) -> Self:
        values = {name: list(value) if isinstance(value, tuple) else value for name, value in made.values.items()}
        return cls(values=values, run=TextRun.of(made.run), removed=RedactionCounts.before_the_model(made.removed))


class TranslateRequest(StrictInput):
    text: str = _text(MAX_TRANSLATE_CHARACTERS)
    target: str = Field(
        min_length=1, max_length=MAX_TAG_LENGTH, description=f"The language to translate into: {_A_TAG}"
    )
    source: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_TAG_LENGTH,
        description=f"The language of the text, if it is known: {_A_TAG}. With the target's own tag the text comes "
        "back unchanged, and no model is asked.",
    )
    redact: bool = Field(default=False, description=_REDACT_FIRST)

    @field_validator("text")
    @classmethod
    def _within_bounds(cls, value: str) -> str:
        return _checked(lambda: clean_text(value, MAX_TRANSLATE_CHARACTERS))

    @field_validator("target", "source")
    @classmethod
    def _of_the_table(cls, value: str | None) -> str | None:
        return None if value is None else _checked(lambda: language_of(value).tag)


class TranslationOut(BaseModel):
    translation: str = Field(description="Plain text, written by a model from a text someone else wrote")
    target: str = Field(description="The tag of the language it was translated into")
    source: str | None = Field(description="The tag of the language the request named as the text's, if it named one")
    unchanged: bool = Field(description="The source named is the target, so the text is as it was: no model was asked")
    parts: int = Field(description="How many parts the text was translated in, one call to the model each")
    run: TextRun
    removed: RedactionCounts | None = Field(description=_REMOVED)

    @classmethod
    def of(cls, made: Translation) -> Self:
        return cls(
            translation=made.text,
            target=made.target.tag,
            source=made.source.tag if made.source else None,
            unchanged=made.unchanged,
            parts=made.parts,
            run=TextRun.of(made.run),
            removed=RedactionCounts.before_the_model(made.removed),
        )


class RedactRequest(StrictInput):
    text: str = _text(MAX_REDACT_CHARACTERS)
    kinds: list[RedactionKind] = Field(
        default_factory=lambda: list(ALL_KINDS),
        max_length=len(ALL_KINDS),
        description="What to take out, each kind named once. Left out: every kind",
    )

    @field_validator("text")
    @classmethod
    def _within_bounds(cls, value: str) -> str:
        return _checked(lambda: clean_text(value, MAX_REDACT_CHARACTERS))

    @field_validator("kinds", mode="before")
    @classmethod
    def _few_enough(cls, value: object) -> object:
        return _at_most(len(ALL_KINDS), value, "Name each kind once.")

    @field_validator("kinds")
    @classmethod
    def _each_once(cls, value: list[RedactionKind]) -> list[RedactionKind]:
        if not value or len(set(value)) != len(value):
            raise ValueError("Name at least one kind, and each kind once.")
        return value


class RedactionOut(BaseModel):
    text: str = Field(description="The text with [iban], [email], [ip], [card] or [phone] where a match stood")
    counts: RedactionCounts

    @classmethod
    def of(cls, made: Redacted) -> Self:
        return cls(text=made.text, counts=RedactionCounts.of(made.counts))


class LanguageOut(BaseModel):
    tag: str = Field(description="The BCP 47 tag to ask for the language with")
    name: str = Field(description="Its name in English")


class LanguageList(BaseModel):
    languages: list[LanguageOut]


def build_router(texts: TextService, auth: AuthDeps, threads: OwnThreads, request_transaction: Any) -> APIRouter:
    # The operations wait for a model, so each runs on a thread of its own and holds no request-scoped transaction.
    # The list of languages only asks the database who the caller is, so it runs in one: a burst then waits at the
    # request transactions' gate instead of being refused a connection.
    # The service counts the caller's operations of the minute and the model's budgets, so the routes are not
    # counted as writes (SEC-09).
    router = APIRouter(tags=["nlp"], dependencies=[Depends(auth.authenticate)])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    async def summary(ctx: TenantContext, body: SummarizeRequest) -> SummaryOut:
        def work() -> Summary:
            return texts.summarize(
                ctx, body.text, length=body.length, layout=body.format, language=body.language, redact=body.redact
            )

        return SummaryOut.of(await threads.run(work))

    async def classification(ctx: TenantContext, body: ClassifyRequest) -> ClassificationOut:
        def work() -> Classification:
            return texts.classify(ctx, body.text, body.as_labels(), multiple=body.multiple, redact=body.redact)

        return ClassificationOut.of(await threads.run(work))

    async def extraction(ctx: TenantContext, body: ExtractRequest) -> ExtractionOut:
        return ExtractionOut.of(
            await threads.run(lambda: texts.extract(ctx, body.text, body.as_fields(), redact=body.redact))
        )

    async def translation(ctx: TenantContext, body: TranslateRequest) -> TranslationOut:
        def work() -> Translation:
            return texts.translate(ctx, body.text, body.target, source=body.source, redact=body.redact)

        return TranslationOut.of(await threads.run(work))

    async def redaction(ctx: TenantContext, body: RedactRequest) -> RedactionOut:
        return RedactionOut.of(await threads.run(lambda: texts.redact(ctx, body.text, body.kinds)))

    @router.get(
        "/nlp/languages",
        response_model=LanguageList,
        responses=LANGUAGE_ERRORS,
        dependencies=[Depends(request_transaction, scope="function"), requires(NLP_RUN)],
    )
    def list_languages(ctx: Personal) -> LanguageList:
        """The languages a text can be translated to or summarized in, each with the tag to ask for it with."""
        found = texts.languages(ctx)
        return LanguageList(languages=[LanguageOut(tag=language.tag, name=language.name) for language in found])

    @router.post("/nlp/summarize", response_model=SummaryOut, responses=MODEL_ERRORS, dependencies=[requires(NLP_RUN)])
    async def run_summary(body: SummarizeRequest, ctx: Personal) -> SummaryOut:
        """A summary of the text. The text goes to the provider of the language model."""
        return await summary(ctx, body)

    @router.post(
        "/orgs/{org_id}/nlp/summarize",
        response_model=SummaryOut,
        responses={**MODEL_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(NLP_RUN)],
    )
    async def run_org_summary(body: SummarizeRequest, ctx: Organization) -> SummaryOut:
        """A summary of the text, as a member of the organization. The limits are the user's and everyone's."""
        return await summary(ctx, body)

    @router.post(
        "/nlp/classify", response_model=ClassificationOut, responses=MODEL_ERRORS, dependencies=[requires(NLP_RUN)]
    )
    async def run_classification(body: ClassifyRequest, ctx: Personal) -> ClassificationOut:
        """The labels the text fits, of those offered. The text and the labels go to the provider of the model."""
        return await classification(ctx, body)

    @router.post(
        "/orgs/{org_id}/nlp/classify",
        response_model=ClassificationOut,
        responses={**MODEL_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(NLP_RUN)],
    )
    async def run_org_classification(body: ClassifyRequest, ctx: Organization) -> ClassificationOut:
        """The labels the text fits, of those offered, as a member of the organization."""
        return await classification(ctx, body)

    @router.post("/nlp/extract", response_model=ExtractionOut, responses=MODEL_ERRORS, dependencies=[requires(NLP_RUN)])
    async def run_extraction(body: ExtractRequest, ctx: Personal) -> ExtractionOut:
        """The value of each field in the text. The text and the fields go to the provider of the model."""
        return await extraction(ctx, body)

    @router.post(
        "/orgs/{org_id}/nlp/extract",
        response_model=ExtractionOut,
        responses={**MODEL_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(NLP_RUN)],
    )
    async def run_org_extraction(body: ExtractRequest, ctx: Organization) -> ExtractionOut:
        """The value of each field in the text, as a member of the organization."""
        return await extraction(ctx, body)

    @router.post(
        "/nlp/translate", response_model=TranslationOut, responses=MODEL_ERRORS, dependencies=[requires(NLP_RUN)]
    )
    async def run_translation(body: TranslateRequest, ctx: Personal) -> TranslationOut:
        """The text in another language. The text goes to the provider of the language model."""
        return await translation(ctx, body)

    @router.post(
        "/orgs/{org_id}/nlp/translate",
        response_model=TranslationOut,
        responses={**MODEL_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(NLP_RUN)],
    )
    async def run_org_translation(body: TranslateRequest, ctx: Organization) -> TranslationOut:
        """The text in another language, as a member of the organization."""
        return await translation(ctx, body)

    @router.post(
        "/nlp/redact", response_model=RedactionOut, responses=REDACTION_ERRORS, dependencies=[requires(NLP_RUN)]
    )
    async def run_redaction(body: RedactRequest, ctx: Personal) -> RedactionOut:
        """The text without what has the form of an IBAN, an address or a number. No model, and nothing leaves."""
        return await redaction(ctx, body)

    @router.post(
        "/orgs/{org_id}/nlp/redact",
        response_model=RedactionOut,
        responses={**REDACTION_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(NLP_RUN)],
    )
    async def run_org_redaction(body: RedactRequest, ctx: Organization) -> RedactionOut:
        """The text without what has the form of an IBAN, an address or a number, as a member of the organization."""
        return await redaction(ctx, body)

    return router

"""The text operations as every caller runs them (TXT-01 to TXT-06): the routes, and other modules through ``api.py``.

Before anything costs, in this order (TXT-02): the permission; the bounds of what was sent; that a model is
configured; a place among the operations in flight; the caller's operations of the minute. Then each model call
passes the ``llm`` pack's own limits and budgets, and is counted there under a feature of this pack.

A text reaches the model as data (TXT-03, ``domain.prompts``), under a boundary made for the request, and with
``redact`` only after what has the form of an IBAN, an address or a number was taken out of it: the model never sees
the original.

Every answer is checked (TXT-04, ``domain.checking``). One that fails is sent back once with what was wrong, and when
the second fails too it is ``UnusableAnswerError``. A translation that did not end is not sent back: asked again, a
model would shorten it. A refusal is ``RefusedError`` at once. One deadline holds for all
the calls of a request. Whatever fails, the request fails with it: nothing of the parts that were done is returned,
and the tokens they used stay counted (LLM-15).

Nothing of a text, a label, a field or an answer is logged, and no error repeats one (TXT-06).
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace

from pydantic import BaseModel, ValidationError

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize
from app.kernel.errors import DependencyUnavailableError, NotConfiguredError, RateLimitedError
from app.kernel.tenancy import TenantContext
from app.modules.llm.api import Caller, ChatRequest, ChatResult, LanguageModelService, Message, StopReason, Usage
from app.modules.nlp.domain import (
    ALL_KINDS,
    LABELS_NOW,
    LANGUAGES,
    MAX_CLASSIFY_CHARACTERS,
    MAX_EXTRACT_CHARACTERS,
    MAX_REDACT_CHARACTERS,
    MAX_SUMMARIZE_CHARACTERS,
    MAX_TRANSLATE_CHARACTERS,
    NLP_RUN,
    OUT_OF_TIME,
    OWN_SUMMARY_CHARACTERS,
    REFUSED,
    SUMMARY_NOW,
    SUMMARY_PART_CHARACTERS,
    TEXT,
    TRANSLATION_NOW,
    TRANSLATION_PART_CHARACTERS,
    UNFINISHED,
    UNUSABLE,
    VALUES_NOW,
    Classification,
    Extraction,
    Field,
    Label,
    Language,
    Redacted,
    RedactionKind,
    RefusedError,
    Run,
    Summary,
    SummaryFormat,
    SummaryLength,
    Translation,
    Unusable,
    UnusableAnswerError,
    asked_again,
    block,
    checked_labels,
    checked_object,
    checked_text,
    checked_values,
    classification_instructions,
    clean_fields,
    clean_labels,
    clean_text,
    cleaned,
    extraction_instructions,
    fields_block,
    fields_schema,
    labels_block,
    labels_schema,
    language_of,
    message,
    most_characters_for,
    object_instructions,
    output_tokens_for,
    part_summary_instructions,
    part_words_for,
    redact,
    split_into_parts,
    summaries_instructions,
    summary_instructions,
    translation_instructions,
)

_log = logging.getLogger(__name__)

# What the model calls of each operation are counted under (LLM-15).
SUMMARIZE = "nlp.summarize"
CLASSIFY = "nlp.classify"
EXTRACT = "nlp.extract"
TRANSLATE = "nlp.translate"

_NO_MODEL = (
    "No language model is configured in this environment, and this operation needs one. Set LLM_MODE, and with "
    "sandbox or live LLM_PROVIDER and LLM_API_KEY. Redaction works without a model."
)
_MINUTE = 60
_PARTS_BEFORE_A_FORECAST = 2  # one slow call is no pace

type Removed = Mapping[RedactionKind, int] | None
type Check[T] = Callable[[str, StopReason], T]  # of an answer's text, and why the model stopped writing it


class TextService:
    def __init__(
        self,
        model: LanguageModelService,
        rate_limiter: RateLimiter,
        *,
        run_seconds: float,
        max_concurrent_runs: int,
        calls_per_user_per_minute: int,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._model = model
        self._rate_limiter = rate_limiter
        self._run_seconds = run_seconds
        self._per_minute = calls_per_user_per_minute
        # Operations in flight, per instance, whoever starts them.
        self._in_flight = threading.BoundedSemaphore(max_concurrent_runs)
        self._monotonic = monotonic

    @property
    def available(self) -> bool:
        """Whether a model is configured. Without one only ``redact`` works."""
        return self._model.available

    def languages(self, ctx: TenantContext) -> tuple[Language, ...]:
        """The languages a text can be translated to or summarized in."""
        authorize(ctx, NLP_RUN)
        return LANGUAGES

    def summarize(
        self,
        ctx: TenantContext,
        text: str,
        *,
        length: SummaryLength = SummaryLength.MEDIUM,
        layout: SummaryFormat = SummaryFormat.PARAGRAPH,
        language: str | None = None,
        redact: bool = False,
    ) -> Summary:
        """A summary of ``text`` of about ``length.words`` words, in ``language`` (a tag of the table) or else in
        the language of the text.

        A text shorter than ``OWN_SUMMARY_CHARACTERS`` is its own summary: it comes back as it is, ``unchanged``,
        and no model is asked, whatever language was named. One longer than ``SUMMARY_PART_CHARACTERS`` is read in
        parts, one call each and one after the other, and the summary is made from the summaries of the parts.
        """
        authorize(ctx, NLP_RUN)
        text = clean_text(text, MAX_SUMMARIZE_CHARACTERS)
        wanted = language_of(language) if language is not None else None
        with self._running(ctx, SUMMARIZE) as run:
            text, removed = _prepared(text, redact)
            if len(text) < OWN_SUMMARY_CHARACTERS:
                return Summary(text, unchanged=True, parts=1, run=Run(), removed=removed)
            words = length.words
            if len(text) <= SUMMARY_PART_CHARACTERS:
                instructions = summary_instructions(run.boundary, words, layout, wanted)
                return Summary(run.summary(instructions, text, words), False, 1, run.spent, removed)
            parts = split_into_parts(text, SUMMARY_PART_CHARACTERS).parts
            summaries = "\n\n".join(run.summaries(parts, words))
            if len(summaries) > SUMMARY_PART_CHARACTERS:  # still more than one call reads: once more, the same way
                again = split_into_parts(summaries, SUMMARY_PART_CHARACTERS).parts
                summaries = "\n\n".join(run.summaries(again, words))
            instructions = summaries_instructions(run.boundary, words, layout, wanted)
            return Summary(run.summary(instructions, summaries, words), False, len(parts), run.spent, removed)

    def classify(
        self, ctx: TenantContext, text: str, labels: Sequence[Label], *, multiple: bool = False, redact: bool = False
    ) -> Classification:
        """The labels ``text`` fits, of those offered and as they were written: exactly one, or with ``multiple``
        every one that fits, none included."""
        authorize(ctx, NLP_RUN)
        text = clean_text(text, MAX_CLASSIFY_CHARACTERS)
        offered = clean_labels(labels)
        with self._running(ctx, CLASSIFY) as run:
            text, removed = _prepared(text, redact)
            request = ChatRequest(
                system=classification_instructions(run.boundary, multiple),
                messages=(Message.user(message(LABELS_NOW, run.wrapped(text), labels_block(offered, run.boundary))),),
                output_schema=labels_schema(offered, multiple),
            )
            chosen = run.ask(request, lambda answer, stop: checked_labels(answer, offered, multiple, cut=_cut(stop)))
            return Classification(chosen, run.spent, removed)

    def extract(self, ctx: TenantContext, text: str, fields: Sequence[Field], *, redact: bool = False) -> Extraction:
        """The value of each of ``fields`` in ``text``, every field in the answer and each of its type. A field that
        is not required is ``None`` where the text does not give it, and a list is empty."""
        authorize(ctx, NLP_RUN)
        text = clean_text(text, MAX_EXTRACT_CHARACTERS)
        asked = clean_fields(fields)
        with self._running(ctx, EXTRACT) as run:
            text, removed = _prepared(text, redact)
            request = ChatRequest(
                system=extraction_instructions(run.boundary),
                messages=(Message.user(message(VALUES_NOW, run.wrapped(text), fields_block(asked, run.boundary))),),
                output_schema=fields_schema(asked),
            )
            values = run.ask(request, lambda answer, stop: checked_values(answer, asked, cut=_cut(stop)))
            return Extraction(values, run.spent, removed)

    def extract_as[T: BaseModel](self, ctx: TenantContext, text: str, schema: type[T], *, redact: bool = False) -> T:
        """``text`` read into a Pydantic model of the calling module's own: validated by it, asked once more with
        its errors, and then ``UnusableAnswerError``. The schema is the application's: its names and descriptions
        reach the model as they are, so build none of them from what a user wrote."""
        authorize(ctx, NLP_RUN)
        text = clean_text(text, MAX_EXTRACT_CHARACTERS)
        with self._running(ctx, EXTRACT) as run:
            text, _ = _prepared(text, redact)
            request = ChatRequest(
                system=object_instructions(run.boundary),
                messages=(Message.user(message(VALUES_NOW, run.wrapped(text))),),
                output_schema=schema.model_json_schema(),
            )
            return run.ask(request, lambda answer, stop: _validated(schema, answer, _cut(stop)))

    def translate(
        self, ctx: TenantContext, text: str, target: str, *, source: str | None = None, redact: bool = False
    ) -> Translation:
        """``text`` in the language ``target`` (a tag of the table), its paragraphs where they were.

        With a ``source`` that is the target the text comes back as it is, ``unchanged``, and no model is asked.
        A text longer than ``TRANSLATION_PART_CHARACTERS`` is translated in parts, one call each and one after the
        other, and the parts go back between the blank lines that stood between them.
        """
        authorize(ctx, NLP_RUN)
        text = clean_text(text, MAX_TRANSLATE_CHARACTERS)
        into = language_of(target)
        origin = language_of(source) if source is not None else None
        with self._running(ctx, TRANSLATE) as run:
            text, removed = _prepared(text, redact)
            if origin == into:
                return Translation(text, into, origin, unchanged=True, parts=1, run=Run(), removed=removed)
            cut = split_into_parts(text, TRANSLATION_PART_CHARACTERS)
            instructions = translation_instructions(run.boundary, into, origin, part_of_more=len(cut.parts) > 1)
            translated = run.each(
                cut.parts,
                lambda _, part: run.ask(
                    ChatRequest(
                        system=instructions,
                        messages=(Message.user(message(TRANSLATION_NOW, run.wrapped(part))),),
                    ),
                    _checked_prose,
                    again_when_stopped=False,
                ),
            )
            whole = cut.joined(translated, into.between_sentences)
            return Translation(whole, into, origin, False, len(cut.parts), run.spent, removed)

    def redact(self, ctx: TenantContext, text: str, kinds: Collection[RedactionKind] = ALL_KINDS) -> Redacted:
        """``text`` with a mark where a match of ``kinds`` stood, and how many of each kind. No model is asked, and
        the text leaves the process for nowhere. Under the permission and the limits of the other operations; the
        function ``redact`` of ``api.py`` is the same work without them."""
        authorize(ctx, NLP_RUN)
        text = clean_text(text, MAX_REDACT_CHARACTERS)
        with self._admitted(ctx):
            return redact(text, kinds)

    @contextmanager
    def _running(self, ctx: TenantContext, feature: str) -> Iterator[_Run]:
        """One operation that asks the model: refused where none is configured, before it takes a place."""
        if not self._model.available:
            raise NotConfiguredError(_NO_MODEL)
        with self._admitted(ctx):
            yield _Run(self._model, Caller.of(ctx, feature), self._monotonic() + self._run_seconds, self._monotonic)

    @contextmanager
    def _admitted(self, ctx: TenantContext) -> Iterator[None]:
        """A place among the operations in flight, then the caller's operations of the minute: one that finds no
        place uses none of its minute."""
        if not self._in_flight.acquire(blocking=False):
            raise RateLimitedError(retry_after_seconds=1)
        try:
            self._rate_limiter.hit(f"nlp:calls:{ctx.user_id}", self._per_minute, _MINUTE)
            yield
        finally:
            self._in_flight.release()


class _Run:
    """One operation at work: the calls it makes for its caller, what they used, and the time it has left."""

    def __init__(
        self, model: LanguageModelService, caller: Caller, ends: float, monotonic: Callable[[], float]
    ) -> None:
        self._model = model
        self._caller = caller
        self._ends = ends
        self._monotonic = monotonic
        self._calls = 0
        self._usage = Usage()
        self._answered: ChatResult | None = None
        # Made for this request: a text cannot know it, so it cannot close its block.
        self.boundary = secrets.token_hex(8)

    @property
    def spent(self) -> Run:
        """Who answered, in how many calls, and their tokens."""
        last = self._answered
        return Run(
            provider=last.provider if last else None,
            model=last.model if last else None,
            calls=self._calls,
            input_tokens=self._usage.input_tokens,
            output_tokens=self._usage.output_tokens,
        )

    def wrapped(self, text: str) -> str:
        return block(TEXT, text, self.boundary)

    def summary(self, instructions: str, text: str, words: int) -> str:
        """A summary of about ``words`` words, as ``instructions`` ask for it."""
        request = ChatRequest(
            system=instructions,
            messages=(Message.user(message(SUMMARY_NOW, self.wrapped(text))),),
            max_output_tokens=output_tokens_for(words),
        )
        most = most_characters_for(words)
        return self.ask(request, lambda answer, stop: _checked_prose(answer, stop, most=most))

    def summaries(self, parts: Sequence[str], words: int) -> list[str]:
        """The summary of each part, in their order, for a summary of ``words`` words of the whole."""
        each = part_words_for(words, len(parts))
        return self.each(
            parts,
            lambda number, part: self.summary(
                part_summary_instructions(self.boundary, each, number, len(parts)), part, each
            ),
        )

    def each[T](self, parts: Sequence[str], answer: Callable[[int, str], T]) -> list[T]:
        """``answer(number, part)`` of each part, one after the other.

        Once two parts are done, the run stops as one that is out of time when the parts still to read cannot be
        read in the time that is left even at the best pace so far: what a run that cannot end would go on to spend
        is not spent.
        """
        answers: list[T] = []
        ahead = sum(map(len, parts))
        best: float | None = None  # the fewest seconds one character of a part took
        for number, part in enumerate(parts, start=1):
            started = self._monotonic()
            answers.append(answer(number, part))
            pace = (self._monotonic() - started) / len(part)
            best = pace if best is None else min(best, pace)
            ahead -= len(part)
            if number >= _PARTS_BEFORE_A_FORECAST and best * ahead > self._left():
                raise DependencyUnavailableError(OUT_OF_TIME)
        return answers

    def ask[T](self, request: ChatRequest, check: Check[T], *, again_when_stopped: bool = True) -> T:
        """What ``check`` makes of the model's answer to ``request``. An answer that fails the check is sent back
        once, with what was wrong with it; without ``again_when_stopped`` not one that stopped before its end."""
        first = self._answer(request)
        try:
            return check(first.text, first.stop_reason)
        except Unusable as unusable:
            if not again_when_stopped and first.stop_reason is not StopReason.END:
                self._log_unusable(first, unusable)
                raise UnusableAnswerError(UNFINISHED) from None
            problems = unusable.problems
        # The answer is shown back only where a provider takes it: an empty turn says nothing.
        shown = (first.message,) if first.message.parts and not first.tool_calls else ()
        again = replace(request, messages=(*request.messages, *shown, Message.user(asked_again(problems))))
        second = self._answer(again)
        try:
            return check(second.text, second.stop_reason)
        except Unusable as unusable:
            self._log_unusable(second, unusable)
            raise UnusableAnswerError(UNUSABLE) from None

    def _log_unusable(self, answered: ChatResult, unusable: Unusable) -> None:
        """Who answered what could not be used, and how much was wrong with it: never a word of it (TXT-06)."""
        _log.warning(
            "nlp_answer_unusable",
            extra={
                "feature": self._caller.feature,
                "provider": answered.provider,
                "model": answered.model,
                "problems": len(unusable.problems),
            },
        )

    def _answer(self, request: ChatRequest) -> ChatResult:
        """One call, with the time the run has left as its own."""
        left = self._left()
        if left <= 0:
            raise DependencyUnavailableError(OUT_OF_TIME)
        try:
            result = self._model.generate(self._caller, replace(request, timeout_seconds=left))
        except DependencyUnavailableError as error:
            if self._left() >= 1:  # it failed with time to spare, so its own words are true
                raise
            raise DependencyUnavailableError(OUT_OF_TIME) from error
        self._calls += 1
        self._usage += result.usage
        self._answered = result
        if result.stop_reason is StopReason.REFUSAL:  # asking again would be refused again, and billed again
            raise RefusedError(REFUSED)
        return result

    def _left(self) -> float:
        return self._ends - self._monotonic()


def _prepared(text: str, taking_out: bool) -> tuple[str, Removed]:
    """The text the model is given, and what was taken out of it first, if that was asked for."""
    if not taking_out:
        return text, None
    redacted = redact(text)
    return redacted.text, redacted.counts


def _cut(stop: StopReason) -> bool:
    return stop is StopReason.MAX_TOKENS


def _checked_prose(answer: str, stop: StopReason, *, most: int | None = None) -> str:
    """A summary or a translation, which is whole only where the model ended it itself (TXT-04): an answer of JSON that
    stopped early does not parse, and a text that stopped early reads as a whole one."""
    return checked_text(answer, cut=_cut(stop), stopped=stop is not StopReason.END, most=most)


def _validated[T: BaseModel](schema: type[T], answer: str, cut: bool) -> T:
    found = checked_object(answer, cut=cut)
    try:
        return schema.model_validate(cleaned(found))
    except ValidationError as error:
        # Each problem is its place and what is wrong there, without the value, which the model wrote itself.
        problems = (f'"{".".join(map(str, e["loc"])) or "the object"}": {e["msg"]}' for e in error.errors())
        raise Unusable(*problems) from None

"""What is counted, and when a call is refused (LLM-15, LLM-17): the rules of the meter and of the two services,
against a store kept in memory. The SQL, the roles and the route are in tests/integration/test_llm_usage.py."""

from __future__ import annotations

import gc
import json
import logging
import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    NotConfiguredError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.modules.llm.adapters import MockEmbeddingModel
from app.modules.llm.adapters.anthropic import AnthropicProvider
from app.modules.llm.adapters.embeddings import OpenAIEmbeddings
from app.modules.llm.adapters.gemini import GeminiProvider
from app.modules.llm.adapters.mistral import MistralProvider
from app.modules.llm.adapters.openai import OpenAIProvider
from app.modules.llm.adapters.openai_compatible import OpenAICompatibleProvider
from app.modules.llm.api import (
    Caller,
    ChatRequest,
    Completed,
    ContextTooLongError,
    EmbeddingService,
    LanguageModelService,
    Message,
    StopReason,
    TextDelta,
    Usage,
)
from app.modules.llm.domain import (
    EMBEDDING_DIMENSIONS,
    ChatResult,
    Counted,
    EmbeddingPurpose,
    Embeddings,
    FeatureUsage,
    ModelEvent,
    UnansweredError,
    estimated_tokens,
)
from app.modules.llm.service.limits import CallLimits, Places
from app.modules.llm.service.usage import UsageMeter
from tests.frozen_clock import FrozenClock
from tests.llm_fakes import ScriptedChatModel, Step, call, calls, says
from tests.llm_stubs import AMPLE_SECONDS, KEY, Reply, provider_stub, sse

NOW = datetime(2026, 6, 1, 23, 59, tzinfo=UTC)
CALLER = Caller(uuid4(), None, "test")
HELLO = ChatRequest((Message.user("x" * 30),))  # 10 tokens by the estimate


def still() -> float:
    """A clock for counts that must not depend on how long the test ran."""
    return 0.0


class MemoryStore:
    def __init__(self) -> None:
        self.added: list[tuple[date, Caller, str, str, Usage]] = []
        self.fail: Exception | None = None

    def add(self, day: date, caller: Caller, provider: str, model: str, usage: Usage) -> None:
        if self.fail:
            raise self.fail
        self.added.append((day, caller, provider, model, usage))

    def tokens(self, day: date, user_id: UUID | None) -> tuple[int, int]:
        of_day = [row for row in self.added if row[0] == day]
        mine = sum(row[4].total_tokens for row in of_day if row[1].user_id == user_id)
        return mine, sum(row[4].total_tokens for row in of_day)

    def by_feature(self, day: date, user_id: UUID) -> list[FeatureUsage]:
        return []

    def prune(self, before: date, limit: int) -> int:
        return 0

    @property
    def usages(self) -> list[Usage]:
        return [row[4] for row in self.added]


class MemoryTransactions:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    @contextmanager
    def as_system(self) -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(repo=self.store)


def meter(
    store: MemoryStore | None = None,
    *,
    clock: FrozenClock | None = None,
    per_user: int = 1_000_000,
    overall: int = 10_000_000,
) -> UsageMeter:
    return UsageMeter(
        MemoryTransactions(store or MemoryStore()),  # type: ignore[arg-type]
        clock or FrozenClock(NOW),
        tokens_per_user_per_day=per_user,
        tokens_global_per_day=overall,
    )


class TestWhatIsCounted:
    def test_a_call_with_its_feature_provider_and_model(self) -> None:
        store = MemoryStore()
        LanguageModelService(ScriptedChatModel(says("Hi.", usage=Usage(12, 3, 2))), usage=meter(store)).generate(
            CALLER, HELLO
        )
        assert store.added == [(NOW.date(), CALLER, "scripted", "scripted-model", Usage(12, 3, 2))]

    def test_also_when_the_caller_raises_after_it(self) -> None:
        class Answer(BaseModel):
            name: str

        store = MemoryStore()
        service = LanguageModelService(ScriptedChatModel(says("no"), says("no")), usage=meter(store))
        with pytest.raises(DependencyUnavailableError):
            service.generate_object(CALLER, HELLO, Answer)
        assert store.usages == [Usage(10, 5), Usage(10, 5)]

    def test_where_the_provider_said_nothing_the_characters_are_counted(self) -> None:
        store = MemoryStore()
        answer = calls(call("look_up", {"word": "otter"}), text="Looking.", usage=Usage())
        LanguageModelService(ScriptedChatModel(answer), usage=meter(store)).generate(CALLER, HELLO)
        written = len("Looking.") + len('{"word": "otter"}')
        assert store.usages == [Usage(estimated_tokens(30), estimated_tokens(written))]

    def test_a_request_a_filter_turned_away_before_it_ran_costs_nothing(self) -> None:
        store = MemoryStore()
        turned_away = says("", StopReason.REFUSAL, Usage())
        LanguageModelService(ScriptedChatModel(turned_away), usage=meter(store)).generate(CALLER, HELLO)
        assert store.usages == [Usage()]

    def test_a_call_that_ran_and_was_lost_counts_what_was_sent(self) -> None:
        store = MemoryStore()
        service = LanguageModelService(ScriptedChatModel(UnansweredError()), usage=meter(store), monotonic=still)
        with pytest.raises(UnansweredError):
            service.generate(CALLER, HELLO)
        assert store.usages == [Usage(estimated_tokens(30))]

    def test_a_whole_call_that_fails_in_no_foreseen_way_counts_what_was_sent(self) -> None:
        """LLM-15: as a stream does. An answer this code cannot read is one the provider ran and bills; the failure is
        raised as it is, so that the log says where it came from."""
        store = MemoryStore()
        model = ScriptedChatModel(KeyError("candidates"))
        with pytest.raises(KeyError):
            LanguageModelService(model, usage=meter(store), monotonic=still).generate(CALLER, HELLO)
        assert store.usages == [Usage(estimated_tokens(30))]

    @pytest.mark.parametrize("refusal", [DependencyUnavailableError(), ProviderRejectedError(), ContextTooLongError()])
    def test_a_call_the_provider_never_ran_costs_nothing(self, refusal: Exception) -> None:
        store = MemoryStore()
        with pytest.raises(type(refusal)):
            LanguageModelService(ScriptedChatModel(refusal), usage=meter(store)).generate(CALLER, HELLO)
        assert store.added == []

    def test_a_record_that_cannot_be_written_does_not_lose_the_answer(self, caplog: pytest.LogCaptureFixture) -> None:
        store = MemoryStore()
        store.fail = RuntimeError("database gone, row (user, secret words)")
        service = LanguageModelService(ScriptedChatModel(says("Hi.")), usage=meter(store))
        with caplog.at_level(logging.WARNING):
            assert service.generate(CALLER, HELLO).text == "Hi."
        [record] = [r for r in caplog.records if r.message == "llm_usage_not_recorded"]
        assert (record.error_type, record.tokens) == ("RuntimeError", 15)
        assert "secret words" not in caplog.text


class TestStreams:
    def test_read_to_its_end_it_counts_what_the_provider_said(self) -> None:
        store = MemoryStore()
        service = LanguageModelService(
            ScriptedChatModel(says("A long answer.", usage=Usage(20, 8))), usage=meter(store)
        )
        events = list(service.stream(CALLER, HELLO))
        assert isinstance(events[-1], Completed)
        assert store.usages == [Usage(20, 8)]

    def test_it_is_counted_at_its_last_event_even_if_the_iterator_is_kept(self) -> None:
        store = MemoryStore()
        stream = LanguageModelService(ScriptedChatModel(says("Hi.")), usage=meter(store)).stream(CALLER, HELLO)
        while not isinstance(next(stream), Completed):
            pass
        assert store.usages == [Usage(10, 5)]

    def test_stopped_early_it_counts_the_characters_seen(self) -> None:
        store = MemoryStore()
        model = ScriptedChatModel(says("otters " * 12), says("Hi."))
        service = LanguageModelService(model, usage=meter(store), places=Places(1), monotonic=still)
        stream = service.stream(CALLER, HELLO)
        seen = next(stream)
        assert isinstance(seen, TextDelta)
        assert store.added == []
        stream.close()  # type: ignore[attr-defined]
        stream.close()  # type: ignore[attr-defined]
        assert store.usages == [Usage(estimated_tokens(30), estimated_tokens(len(seen.text)))]
        service.generate(CALLER, HELLO)  # and its place is free again

    def test_one_that_is_only_dropped_gives_its_place_back_and_asks_the_database_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A garbage collector runs on whatever thread allocates, the event loop's included, and at times when the
        pools are closed: the finalizer writes a log line and no more."""
        store = MemoryStore()
        model = ScriptedChatModel(says("otters " * 12), says("Hi."))
        service = LanguageModelService(model, usage=meter(store), places=Places(1))
        stream = service.stream(CALLER, HELLO)
        next(stream)
        assert stream._dropped.atexit is False  # type: ignore[attr-defined]
        del stream
        gc.collect()
        assert store.added == []
        [line] = [record for record in caplog.records if record.message == "llm_stream_dropped"]
        assert (line.levelname, line.provider, line.model) == ("WARNING", model.provider, model.model)
        service.generate(CALLER, HELLO)

    def test_one_read_to_its_last_event_owes_nothing_more(self, caplog: pytest.LogCaptureFixture) -> None:
        """A caller may stop at ``Completed``: the answer is whole and counted, and no place is kept."""
        store = MemoryStore()
        model = ScriptedChatModel(says("Hi."), says("Hi."))
        service = LanguageModelService(model, usage=meter(store), places=Places(1))
        stream = service.stream(CALLER, HELLO)
        next(event for event in stream if isinstance(event, Completed))
        service.generate(CALLER, HELLO)  # the place is free although the iterator is still held
        del stream
        gc.collect()
        assert len(store.usages) == 2
        assert "llm_stream_dropped" not in caplog.messages

    def test_closed_before_anything_was_read_it_counts_what_was_sent(self) -> None:
        store = MemoryStore()
        service = LanguageModelService(ScriptedChatModel(says("Hi.")), usage=meter(store), monotonic=still)
        stream = service.stream(CALLER, HELLO)
        stream.close()  # type: ignore[attr-defined]
        assert store.usages == [Usage(estimated_tokens(30))]

    def test_broken_off_it_counts_what_came(self) -> None:
        store = MemoryStore()
        model = ScriptedChatModel(says("otters " * 12), break_after=1)
        stream = LanguageModelService(model, usage=meter(store)).stream(CALLER, HELLO)
        with pytest.raises(ConnectionError):
            list(stream)
        [counted] = store.usages
        assert counted.input_tokens == estimated_tokens(30)
        assert counted.output_tokens > 0

    def test_a_stream_the_provider_never_answered_counts_what_was_sent(self) -> None:
        store = MemoryStore()
        service = LanguageModelService(ScriptedChatModel(UnansweredError()), usage=meter(store), monotonic=still)
        with pytest.raises(UnansweredError):
            service.stream(CALLER, HELLO)
        assert store.usages == [Usage(estimated_tokens(30))]

    def test_it_is_counted_on_the_day_it_ends(self) -> None:
        store, clock = MemoryStore(), FrozenClock(NOW)
        service = LanguageModelService(ScriptedChatModel(says("Hi.")), usage=meter(store, clock=clock))
        stream = service.stream(CALLER, HELLO)
        next(stream)
        clock.advance(minutes=2)
        list(stream)
        assert [row[0] for row in store.added] == [date(2026, 6, 2)]


def test_a_caller_names_its_feature() -> None:
    """The count of a call without a feature could not be stored, and no budget would ever see its tokens."""
    with pytest.raises(ValueError, match="feature"):
        Caller(uuid4(), None, "")


# No call here is meant to run out of time (a lost reply is one the stub cuts off or closes), and every one of them is
# about what is counted: a limit that a busy machine reaches would count a good reply as a lost one.
OPTIONS = {
    "model": "model-x",
    "api_key": KEY,
    "timeout_seconds": AMPLE_SECONDS,
    "answer_timeout_seconds": AMPLE_SECONDS,
}
FAILED = {"error": {"code": "server_error", "message": "boom"}}
SPENT = {"input_tokens": 1000, "output_tokens": 800}


def counted_of(*replies: Reply, stream: bool = False) -> tuple[Exception, list[Usage]]:
    """What a call of the OpenAI adapter against ``replies`` raised, and what was counted."""
    store = MemoryStore()
    with provider_stub(*replies) as stub:
        model = OpenAIProvider(base_url=stub.url, sleep=lambda _: None, **OPTIONS)
        service = LanguageModelService(model, usage=meter(store), monotonic=still)
        try:
            if stream:
                list(service.stream(CALLER, HELLO))
            else:
                service.generate(CALLER, HELLO)
        except DomainError as error:
            return error, store.usages
    raise AssertionError("the call was answered")


def embedded_of(*replies: Reply) -> tuple[Exception, list[Usage]]:
    """What embedding 30 characters against ``replies`` raised, and what was counted."""
    store = MemoryStore()
    with provider_stub(*replies) as stub:
        model = OpenAIEmbeddings(base_url=stub.url, sleep=lambda _: None, **OPTIONS)
        try:
            EmbeddingService(model, usage=meter(store)).embed_query(CALLER, "x" * 30)
        except DomainError as error:
            return error, store.usages
    raise AssertionError("the call was answered")


class TestWhatRanAtTheProvider:
    """A call that ran is billed, so it is counted however it ends (LLM-15)."""

    def test_an_answer_that_failed_counts_what_it_says_was_used(self) -> None:
        error, usages = counted_of(Reply(body={"status": "failed", **FAILED, "usage": SPENT}))
        assert isinstance(error, UnansweredError)
        assert usages == [Usage(1000, 800)]

    def test_a_stream_that_failed_counts_what_it_says_was_used(self) -> None:
        failed = sse({"type": "response.failed", "response": {**FAILED, "usage": SPENT}}, "response.failed")
        error, usages = counted_of(Reply(chunks=[failed]), stream=True)
        assert isinstance(error, UnansweredError)
        assert usages == [Usage(1000, 800)]

    def test_an_answer_that_failed_without_saying_counts_what_was_sent(self) -> None:
        error, usages = counted_of(Reply(body={"status": "failed", **FAILED}))
        assert isinstance(error, UnansweredError)
        assert usages == [Usage(estimated_tokens(30))]

    @pytest.mark.parametrize("code", ["rate_limit_exceeded", "insufficient_quota", "context_length_exceeded"])
    def test_an_answer_that_says_the_request_was_not_run_counts_nothing(self, code: str) -> None:
        error, usages = counted_of(Reply(body={"status": "failed", "error": {"code": code, "message": "no"}}))
        assert not isinstance(error, UnansweredError)
        assert usages == []

    @pytest.mark.parametrize("status", [502, 504, 520, 521, 522, 523, 524])
    def test_an_answer_lost_on_the_way_is_counted(self, status: int) -> None:
        lost = Reply(status=status, body={"error": {"message": "gateway"}})
        for error, usages in (counted_of(lost), embedded_of(lost)):
            assert isinstance(error, UnansweredError)
            assert usages == [Usage(estimated_tokens(30))]

    @pytest.mark.parametrize("status", [400, 408, 429, 500, 503, 529])
    def test_the_providers_own_word_that_it_failed_or_did_not_start_counts_nothing(self, status: int) -> None:
        refused = Reply(status=status, body={"error": {"message": "no"}})
        for error, usages in (counted_of(refused), embedded_of(refused)):
            assert not isinstance(error, UnansweredError)
            assert usages == []

    def test_a_generation_the_model_could_not_finish_is_counted(self) -> None:
        unfinished = {"error": {"message": "failed", "failed_generation": "{"}}
        error, usages = counted_of(Reply(status=400, body=unfinished))
        assert isinstance(error, UnansweredError)
        assert usages == [Usage(estimated_tokens(30))]


class TestALostEmbeddingAttempt:
    """An attempt that was sent and lost may have run, whatever a later one says. It is counted once."""

    LOST = Reply(truncated=True, body={"data": []})

    @pytest.mark.parametrize(
        ("last", "raised"),
        [
            (Reply(status=429, body={}, headers={"retry-after": "600"}), UnansweredError),
            (Reply(status=503, body={}, headers={"retry-after": "600"}), UnansweredError),
            (Reply(status=402, body={}), UnansweredError),
            (Reply(status=401, body={}), ProviderRejectedError),
            (Reply(status=400, body={"error": {"code": "context_length_exceeded"}}), ContextTooLongError),
            (Reply(status=400, body={"error": {"code": "content_filter"}}), ProviderRejectedError),
        ],
        ids=["rate limit", "overloaded", "quota", "rejected", "too long", "filtered"],
    )
    def test_whatever_the_last_attempt_says(self, last: Reply, raised: type[Exception]) -> None:
        error, usages = embedded_of(self.LOST, last)
        assert type(error) is raised
        assert usages == [Usage(estimated_tokens(30))]

    def test_three_lost_attempts_are_counted_once(self) -> None:
        error, usages = embedded_of(self.LOST)
        assert isinstance(error, UnansweredError)
        assert usages == [Usage(estimated_tokens(30))]

    def test_a_later_attempt_that_is_answered_counts_the_answer_alone(self) -> None:
        store = MemoryStore()
        good = Reply(body={"data": [{"index": 0, "embedding": [1.0]}], "usage": {"prompt_tokens": 7}})
        with provider_stub(self.LOST, good) as stub:
            model = OpenAIEmbeddings(base_url=stub.url, sleep=lambda _: None, **OPTIONS)
            EmbeddingService(model, usage=meter(store)).embed_query(CALLER, "x" * 30)
        assert store.usages == [Usage(7)]

    def test_an_answer_that_cannot_be_used_counts_what_it_says_was_used(self) -> None:
        error, usages = embedded_of(Reply(body={"data": [], "usage": {"prompt_tokens": 1000}}))
        assert isinstance(error, UnansweredError)
        assert usages == [Usage(1000)]


def _anthropic(kind: str, **data: Any) -> bytes:
    return sse({"type": kind, **data}, kind)


# What each provider that says so before the end writes first: 5,000 tokens of input, then a word.
STARTS: list[tuple[type[Any], list[bytes]]] = [
    (
        AnthropicProvider,
        [
            _anthropic(
                "message_start",
                message={"usage": {"input_tokens": 4000, "cache_read_input_tokens": 1000, "output_tokens": 1}},
            ),
            _anthropic("content_block_start", index=0, content_block={"type": "text", "text": ""}),
            _anthropic("content_block_delta", index=0, delta={"type": "text_delta", "text": "Hello"}),
        ],
    ),
    (
        GeminiProvider,
        [
            sse(
                {
                    "candidates": [{"content": {"role": "model", "parts": [{"text": "Hello"}]}}],
                    "usageMetadata": {"promptTokenCount": 5000, "cachedContentTokenCount": 1000},
                }
            )
        ],
    ),
    *(
        (
            adapter,
            [
                sse(
                    {
                        "choices": [{"index": 0, "delta": {"content": "Hello"}}],
                        "usage": {"prompt_tokens": 5000, "prompt_tokens_details": {"cached_tokens": 1000}},
                    }
                )
            ],
        )
        for adapter in (OpenAICompatibleProvider, MistralProvider)
    ),
]


class TestWhatAStreamHadUsed:
    """A provider that says during a stream what it has used is believed when the stream does not reach its end."""

    @pytest.mark.parametrize(("adapter", "start"), STARTS, ids=lambda value: getattr(value, "name", ""))
    def test_a_stream_closed_halfway_counts_the_input_the_provider_reported(
        self, adapter: type[Any], start: list[bytes]
    ) -> None:
        store = MemoryStore()
        with provider_stub(Reply(chunks=start)) as stub:
            model = adapter(base_url=stub.url, **OPTIONS)
            events = LanguageModelService(model, usage=meter(store), monotonic=still).stream(CALLER, HELLO)
            assert next(events) == TextDelta("Hello")
            events.close()
        assert store.usages == [Usage(5000, estimated_tokens(5), 1000)]

    def test_what_anthropic_says_at_the_end_of_the_words_counts_too(self) -> None:
        # The connection is lost between the last words and the last event.
        cut = [
            *STARTS[0][1],
            _anthropic("message_delta", delta={"stop_reason": "end_turn"}, usage={"output_tokens": 300}),
        ]
        store = MemoryStore()
        with provider_stub(Reply(chunks=cut)) as stub:
            model = AnthropicProvider(base_url=stub.url, **OPTIONS)
            with pytest.raises(UnansweredError):
                list(LanguageModelService(model, usage=meter(store), monotonic=still).stream(CALLER, HELLO))
        assert store.usages == [Usage(5000, 300, 1000)]


def streamed(adapter: type[Any], *chunks: bytes) -> tuple[list[Any], Exception, list[Usage]]:
    """What reading a stream of ``chunks`` passed on and raised, and what was counted."""
    store = MemoryStore()
    passed: list[Any] = []
    with provider_stub(Reply(chunks=list(chunks))) as stub:
        model = adapter(base_url=stub.url, **OPTIONS)
        try:
            for event in LanguageModelService(model, usage=meter(store), monotonic=still).stream(CALLER, HELLO):
                passed.append(event)
        except DomainError as error:
            return passed, error, store.usages
    raise AssertionError("the stream was read to its end")


def _openai_failed(code: str, **said: Any) -> bytes:
    response = {"status": "failed", "error": {"code": code, "message": "no"}, **said}
    return sse({"type": "response.failed", "response": response}, "response.failed")


class TestARefusalInsideAStream:
    """A stream can end in a refusal that a status would have said before it (LLM-15). With no word passed on and no
    figure of usage said, the provider did not run the request, and nothing is counted, as for a whole answer."""

    @pytest.mark.parametrize("code", ["rate_limit_exceeded", "insufficient_quota", "context_length_exceeded"])
    def test_openais_failed_response_counts_nothing(self, code: str) -> None:
        created = sse({"type": "response.created", "response": {"status": "in_progress"}}, "response.created")
        _, error, usages = streamed(OpenAIProvider, created, _openai_failed(code))
        assert not isinstance(error, UnansweredError)
        assert usages == []

    def test_anthropics_error_event_counts_nothing(self) -> None:
        refused = _anthropic("error", error={"type": "rate_limit_error", "message": "no"})
        _, error, usages = streamed(AnthropicProvider, refused)
        assert not isinstance(error, UnansweredError)
        assert usages == []

    @pytest.mark.parametrize("framed", [True, False], ids=["an event", "lines of their own"])
    def test_geminis_error_counts_nothing(self, framed: bool) -> None:
        refused = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "no"}}
        _, error, usages = streamed(GeminiProvider, sse(refused) if framed else json.dumps(refused, indent=2).encode())
        assert not isinstance(error, UnansweredError)
        assert usages == []

    @pytest.mark.parametrize("adapter", [OpenAICompatibleProvider, MistralProvider])
    def test_the_error_chunk_of_a_chat_completion_counts_nothing(self, adapter: type[Any]) -> None:
        _, error, usages = streamed(adapter, sse({"error": {"type": "rate_limit_error", "message": "no"}}))
        assert not isinstance(error, UnansweredError)
        assert usages == []

    def test_after_a_word_of_the_answer_it_is_counted(self) -> None:
        word = sse({"type": "response.output_text.delta", "delta": "Hello"}, "response.output_text.delta")
        passed, _, usages = streamed(OpenAIProvider, word, _openai_failed("rate_limit_exceeded"))
        assert passed == [TextDelta("Hello")]
        assert usages == [Usage(estimated_tokens(30), estimated_tokens(5))]

    def test_after_the_provider_said_what_it_used_it_is_counted(self) -> None:
        _, _, usages = streamed(OpenAIProvider, _openai_failed("insufficient_quota", usage=SPENT))
        assert usages == [Usage(1000, 800)]
        started = STARTS[0][1][0]  # Anthropic says the input before the first word
        refused = _anthropic("error", error={"type": "rate_limit_error", "message": "no"})
        _, _, usages = streamed(AnthropicProvider, started, refused)
        assert usages == [Usage(5000, 1, 1000)]

    def test_a_failure_that_is_no_refusal_is_counted_without_either(self) -> None:
        overloaded = _anthropic("error", error={"type": "overloaded_error", "message": "no"})
        _, error, usages = streamed(AnthropicProvider, overloaded)
        assert isinstance(error, UnansweredError)
        assert usages == [Usage(estimated_tokens(30))]


class Stopwatch:
    """``time.monotonic`` as a test sets it."""

    def __init__(self) -> None:
        self.seconds = 100.0

    def __call__(self) -> float:
        return self.seconds


class Reporting(ScriptedChatModel):
    """A stream in which the provider says what it has used before it is done."""

    def __init__(self, reported: Usage) -> None:
        super().__init__(says("otters " * 12))
        self._reported = reported

    def stream(self, request: ChatRequest) -> Iterator[ModelEvent]:
        pieces = super().stream(request)
        yield Counted(self._reported)
        yield from pieces


def lost_after(watch: Stopwatch, seconds: float) -> Step:
    def step(request: ChatRequest) -> ChatResult:
        watch.seconds += seconds
        raise UnansweredError

    return step


class TestACallThatEndsWithoutItsUsage:
    """A model that thinks says nothing for a while and is billed all the same: such a call counts at least 100 tokens
    of output a second, up to what it was allowed to write."""

    def service(
        self, model: ScriptedChatModel, store: MemoryStore, watch: Stopwatch, most: int = 8192
    ) -> LanguageModelService:
        return LanguageModelService(model, usage=meter(store), monotonic=watch, max_output_tokens=most)

    @pytest.mark.parametrize(("seconds", "output"), [(30, 3000), (200, 8192)])
    def test_a_lost_answer(self, seconds: int, output: int) -> None:
        store, watch = MemoryStore(), Stopwatch()
        with pytest.raises(UnansweredError):
            self.service(ScriptedChatModel(lost_after(watch, seconds)), store, watch).generate(CALLER, HELLO)
        assert store.usages == [Usage(10, output)]

    def test_no_more_than_the_request_allowed(self) -> None:
        store, watch = MemoryStore(), Stopwatch()
        service = self.service(ScriptedChatModel(lost_after(watch, 30)), store, watch)
        with pytest.raises(UnansweredError):
            service.generate(CALLER, replace(HELLO, max_output_tokens=500))
        assert store.usages == [Usage(10, 500)]

    def test_a_stream_that_was_never_answered(self) -> None:
        store, watch = MemoryStore(), Stopwatch()
        with pytest.raises(UnansweredError):
            self.service(ScriptedChatModel(lost_after(watch, 7)), store, watch).stream(CALLER, HELLO)
        assert store.usages == [Usage(10, 700)]

    def test_a_stream_stopped_before_its_first_word(self) -> None:
        store, watch = MemoryStore(), Stopwatch()
        stream = self.service(ScriptedChatModel(says("Hi.")), store, watch).stream(CALLER, HELLO)
        watch.seconds += 5
        stream.close()  # type: ignore[attr-defined]
        assert store.usages == [Usage(10, 500)]

    def test_what_was_written_counts_when_it_is_more(self) -> None:
        store, watch = MemoryStore(), Stopwatch()
        model = ScriptedChatModel(says("otters " * 100), break_after=60)
        stream = self.service(model, store, watch).stream(CALLER, HELLO)

        def read() -> None:
            for _ in stream:
                watch.seconds += 0.001

        with pytest.raises(ConnectionError):
            read()
        [counted] = store.usages
        assert counted.output_tokens == estimated_tokens(len("otters " * 60) - 1)

    @pytest.mark.parametrize(
        ("reported", "counted"),
        [(Usage(25, 900, 5), Usage(25, 900, 5)), (Usage(4, 1), Usage(10, 500))],
    )
    def test_what_the_provider_had_reported_counts_when_it_is_more(self, reported: Usage, counted: Usage) -> None:
        store, watch = MemoryStore(), Stopwatch()
        stream = self.service(Reporting(reported), store, watch).stream(CALLER, HELLO)
        assert isinstance(next(stream), TextDelta)  # the report is the service's, and is not passed on
        watch.seconds += 5
        stream.close()  # type: ignore[attr-defined]
        assert store.usages == [counted]

    def test_an_answered_call_counts_what_the_provider_said_however_long_it_took(self) -> None:
        store, watch = MemoryStore(), Stopwatch()
        stream = self.service(Reporting(Usage(12, 2)), store, watch).stream(CALLER, HELLO)
        events = []
        for event in stream:
            watch.seconds += 60
            events.append(event)
        assert all(isinstance(event, TextDelta | Completed) for event in events)
        assert store.usages == [Usage(10, 5)]


class TestBudgets:
    def test_a_used_up_day_refuses_the_next_call_before_the_model_is_asked(self) -> None:
        store, model = MemoryStore(), ScriptedChatModel(says("Hi.", usage=Usage(90, 20)))
        service = LanguageModelService(model, usage=meter(store, per_user=100), places=Places(1))
        service.generate(CALLER, HELLO)  # under way it may pass the budget by its own size
        for again in (service.generate, service.stream):
            with pytest.raises(BudgetExceededError) as refused:
                again(CALLER, HELLO)
            assert refused.value.retry_after_seconds == 60  # until midnight UTC
            assert "00:00 UTC on 2026-06-02" in refused.value.public_message
        assert len(model.requests) == 1

    def test_at_the_limit_is_past_it_and_under_it_is_not(self) -> None:
        for limit, allowed in ((16, True), (15, False)):
            store = MemoryStore()
            store.add(NOW.date(), CALLER, "p", "m", Usage(15))
            service = LanguageModelService(ScriptedChatModel(says("Hi.")), usage=meter(store, per_user=limit))
            if allowed:
                service.generate(CALLER, HELLO)
            else:
                with pytest.raises(BudgetExceededError):
                    service.generate(CALLER, HELLO)

    def test_a_budget_lowered_below_what_was_used_refuses_at_once(self) -> None:
        store = MemoryStore()
        store.add(NOW.date(), CALLER, "p", "m", Usage(5000))
        with pytest.raises(BudgetExceededError):
            LanguageModelService(ScriptedChatModel(says("Hi.")), usage=meter(store, per_user=100)).generate(
                CALLER, HELLO
            )

    def test_everyones_budget_stops_a_user_who_has_used_nothing(self) -> None:
        store = MemoryStore()
        store.add(NOW.date(), Caller(uuid4(), None, "other"), "p", "m", Usage(500))
        service = LanguageModelService(ScriptedChatModel(says("Hi.")), usage=meter(store, overall=500))
        with pytest.raises(BudgetExceededError, match="for everyone"):
            service.generate(CALLER, HELLO)

    def test_tomorrow_the_day_is_new(self) -> None:
        store, clock = MemoryStore(), FrozenClock(NOW)
        service = LanguageModelService(
            ScriptedChatModel(says("Hi."), says("Hi.")), usage=meter(store, clock=clock, per_user=10)
        )
        service.generate(CALLER, HELLO)
        with pytest.raises(BudgetExceededError):
            service.generate(CALLER, HELLO)
        clock.advance(minutes=1)
        service.generate(CALLER, HELLO)

    def test_it_is_said_once_a_day_for_each_of_the_two_budgets(self, caplog: pytest.LogCaptureFixture) -> None:
        store, clock = MemoryStore(), FrozenClock(NOW)
        store.add(NOW.date(), CALLER, "p", "m", Usage(100))
        counting = meter(store, clock=clock, per_user=100, overall=200)
        service = LanguageModelService(ScriptedChatModel(), usage=counting)
        with caplog.at_level(logging.WARNING):
            for _ in range(3):
                with pytest.raises(BudgetExceededError):
                    service.generate(CALLER, HELLO)
            store.add(NOW.date(), Caller(uuid4(), None, "other"), "p", "m", Usage(100))
            with pytest.raises(BudgetExceededError, match="for everyone"):
                service.generate(Caller(uuid4(), None, "other"), HELLO)
        said = [r for r in caplog.records if r.message == "llm_budget_exhausted"]
        assert [r.scope for r in said] == ["user", "global"]
        assert str(CALLER.user_id) not in caplog.text

    def test_a_refused_call_gives_its_place_back(self) -> None:
        store = MemoryStore()
        store.add(NOW.date(), CALLER, "p", "m", Usage(100))
        service = LanguageModelService(ScriptedChatModel(), usage=meter(store, per_user=100), places=Places(1))
        for _ in range(2):
            with pytest.raises(BudgetExceededError):  # not RateLimitedError, which a place kept would raise
                service.generate(CALLER, HELLO)
        assert not issubclass(RateLimitedError, BudgetExceededError)


class Vectors(MockEmbeddingModel):
    """A model that answers with the vectors it was given, in batches of ``size``; a step may be an error."""

    provider, model, max_batch_characters = "scripted", "vectors-1", 1000

    def __init__(self, *steps: Sequence[float] | Exception, size: int = 100) -> None:
        super().__init__()
        self.steps, self.max_batch_texts, self.batches = list(steps), size, list[list[str]]()

    def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings:
        self.batches.append(list(texts))
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        return Embeddings(tuple(tuple(step) for _ in texts), Usage(len(texts)), self.provider, self.model)


class TestEmbeddingVectors:
    def test_every_vector_has_the_spaces_numbers_and_length_1(self) -> None:
        [vector] = EmbeddingService(Vectors([3.0, 4.0])).embed_documents(CALLER, ["a"])
        assert len(vector) == EMBEDDING_DIMENSIONS
        assert vector[:2] == (0.6, 0.8)
        assert set(vector[2:]) == {0.0}
        assert math.isclose(math.hypot(*vector), 1.0)

    def test_a_longer_one_is_refused_and_the_model_named(self) -> None:
        store = MemoryStore()
        longer = EMBEDDING_DIMENSIONS + 1
        service = EmbeddingService(Vectors([1.0] * longer), usage=meter(store))
        with pytest.raises(ProviderRejectedError, match=f"scripted/vectors-1 returns {longer}"):
            service.embed_query(CALLER, "a")
        assert store.usages == [Usage(1)]  # it ran and is billed all the same

    @pytest.mark.parametrize("vector", [[0.0, 0.0], [float("nan"), 1.0], [float("inf")]])
    def test_a_vector_with_no_direction_is_refused(self, vector: list[float]) -> None:
        with pytest.raises(DependencyUnavailableError):
            EmbeddingService(Vectors(vector)).embed_query(CALLER, "a")

    def test_the_space_has_its_dimensions_whatever_the_model_returns(self) -> None:
        assert EmbeddingService(MockEmbeddingModel(64)).dimensions == EMBEDDING_DIMENSIONS


class TestEmbeddingCalls:
    def test_the_texts_go_in_batches_the_provider_takes(self) -> None:
        model = Vectors([1.0], size=2)
        texts = ["a", "b", "c", "d", "e" * 999, "f" * 2000, "g", "h"]
        vectors = EmbeddingService(model).embed_documents(CALLER, texts)
        assert len(vectors) == len(texts)
        assert model.batches == [["a", "b"], ["c", "d"], ["e" * 999], ["f" * 2000], ["g", "h"]]

    def test_no_texts_are_no_call(self) -> None:
        model = Vectors([1.0])
        assert EmbeddingService(model, usage=meter(per_user=0)).embed_documents(CALLER, []) == ()
        assert model.batches == []

    def test_a_text_longer_than_a_call_may_send_is_refused_before_any_call(self) -> None:
        model = Vectors([1.0])
        with pytest.raises(ContextTooLongError):
            EmbeddingService(model, max_input_characters=10).embed_documents(CALLER, ["ok", "x" * 11])
        assert model.batches == []

    def test_an_empty_text_is_refused_before_any_call_and_named(self) -> None:
        """Providers refuse one, with the whole batch it is in: it is a mistake of the calling code."""
        model = Vectors([1.0], size=1)
        service = EmbeddingService(model)
        with pytest.raises(ValueError, match=r"texts\[2\] is empty"):
            service.embed_documents(CALLER, ["a", "b", "", "d"])
        with pytest.raises(ValueError, match=r"texts\[0\] is empty"):
            service.embed_query(CALLER, "")
        assert model.batches == []

    def test_a_batch_that_fails_halfway_leaves_the_earlier_ones_counted(self) -> None:
        store, model = MemoryStore(), Vectors([1.0], DependencyUnavailableError(), size=2)
        with pytest.raises(DependencyUnavailableError):
            EmbeddingService(model, usage=meter(store)).embed_documents(CALLER, ["a", "b", "c", "d"])
        assert store.usages == [Usage(2)]
        assert len(model.batches) == 2

    def test_a_batch_that_was_lost_counts_what_was_sent(self) -> None:
        store = MemoryStore()
        with pytest.raises(UnansweredError):
            EmbeddingService(Vectors(UnansweredError()), usage=meter(store)).embed_query(CALLER, "x" * 30)
        assert store.usages == [Usage(estimated_tokens(30))]

    def test_a_batch_that_fails_in_no_foreseen_way_counts_what_was_sent(self) -> None:
        store = MemoryStore()
        with pytest.raises(KeyError):
            EmbeddingService(Vectors(KeyError("data")), usage=meter(store)).embed_query(CALLER, "x" * 30)
        assert store.usages == [Usage(estimated_tokens(30))]

    def test_a_model_that_counts_nothing_is_counted_by_the_characters(self) -> None:
        class Silent(Vectors):
            def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings:
                return Embeddings(((1.0,),), Usage(), self.provider, self.model)

        store = MemoryStore()
        EmbeddingService(Silent([1.0]), usage=meter(store)).embed_query(CALLER, "x" * 30)
        assert store.usages == [Usage(estimated_tokens(30))]

    def test_the_budget_is_asked_before_each_batch(self) -> None:
        store, model = MemoryStore(), Vectors([1.0], size=2)
        service = EmbeddingService(model, usage=meter(store, per_user=2))
        with pytest.raises(BudgetExceededError):
            service.embed_documents(CALLER, ["a", "b", "c", "d"])
        assert len(model.batches) == 1
        with pytest.raises(BudgetExceededError):
            service.embed_query(CALLER, "e")
        assert len(model.batches) == 1


class TestEmbeddingInParts:
    def test_the_parts_answered_before_a_request_fails_are_the_callers(self) -> None:
        store = MemoryStore()
        model = Vectors([1.0, 0.0], [0.0, 1.0], DependencyUnavailableError(), size=2)
        parts = EmbeddingService(model, usage=meter(store)).embed_in_batches(CALLER, ["a", "b", "c", "d", "e"])
        kept = [next(parts), next(parts)]
        with pytest.raises(DependencyUnavailableError):
            next(parts)
        assert [[vector[:2] for vector in part] for part in kept] == [[(1.0, 0.0)] * 2, [(0.0, 1.0)] * 2]
        assert store.usages == [Usage(2), Usage(2)]

    def test_a_caller_that_stops_asking_has_paid_for_what_it_took(self) -> None:
        store, model = MemoryStore(), Vectors([1.0], size=2)
        parts = EmbeddingService(model, usage=meter(store)).embed_in_batches(CALLER, ["a", "b", "c"])
        assert model.batches == []  # nothing is sent before the first part is asked for
        assert len(next(parts)) == 2
        assert store.usages == [Usage(2)]  # counted before the part was handed over
        del parts
        assert model.batches == [["a", "b"]]

    def test_a_budget_used_up_on_the_way_stops_before_the_next_request(self) -> None:
        model = Vectors([1.0], size=2)
        parts = EmbeddingService(model, usage=meter(per_user=2)).embed_in_batches(CALLER, ["a", "b", "c"])
        assert len(next(parts)) == 2
        with pytest.raises(BudgetExceededError):
            next(parts)
        assert model.batches == [["a", "b"]]

    def test_what_is_checked_before_any_call_is_checked_at_the_first_step(self) -> None:
        model = Vectors([1.0], size=2)
        parts = EmbeddingService(model, max_input_characters=10).embed_in_batches(CALLER, ["a", "b", "x" * 11])
        with pytest.raises(ContextTooLongError):
            next(parts)
        assert model.batches == []
        with pytest.raises(NotConfiguredError):
            next(EmbeddingService(None).embed_in_batches(CALLER, ["a"]))
        assert list(EmbeddingService(None).embed_in_batches(CALLER, [])) == []  # no text, so no call

    def test_the_texts_are_those_of_the_first_step(self) -> None:
        """A caller may shorten its list as it stores the parts."""
        model, texts = Vectors([1.0], size=2), ["a", "b", "c"]
        parts = EmbeddingService(model).embed_in_batches(CALLER, texts)
        next(parts)
        texts.clear()
        assert [len(part) for part in parts] == [1]
        assert model.batches == [["a", "b"], ["c"]]


class TestPlaces:
    """One instance's calls in flight, generations and embeddings together (specification 15.3)."""

    def test_no_place_free_refuses_an_embedding_before_the_budget_and_the_provider(self) -> None:
        places, model = Places(1), Vectors([1.0])
        stream = LanguageModelService(ScriptedChatModel(says("Hi.")), places=places).stream(CALLER, HELLO)
        with pytest.raises(RateLimitedError) as refused:
            # A budget of nothing: had it been asked, it would have refused first.
            EmbeddingService(model, usage=meter(per_user=0), places=places).embed_query(CALLER, "a")
        assert (refused.value.retry_after_seconds, model.batches) == (1, [])
        stream.close()

    def test_no_place_is_held_while_the_caller_has_a_part(self) -> None:
        places = Places(1)
        parts = EmbeddingService(Vectors([1.0], size=1), places=places).embed_in_batches(CALLER, ["a", "b"])
        next(parts)
        LanguageModelService(ScriptedChatModel(says("Hi.")), places=places).generate(CALLER, HELLO)
        assert len(list(parts)) == 1

    def test_a_batch_that_fails_gives_its_place_back(self) -> None:
        service = EmbeddingService(Vectors(DependencyUnavailableError()), places=Places(1))
        for _ in range(2):
            with pytest.raises(DependencyUnavailableError):
                service.embed_query(CALLER, "a")


def test_what_a_provider_did_not_count_is_three_characters_a_token() -> None:
    assert [estimated_tokens(n) for n in (0, 1, 3, 4, 30)] == [0, 1, 1, 2, 10]


class NoMinute:
    """A rate limiter that no call of the application's own work may reach."""

    def hit(self, bucket: str, limit: int, seconds: int) -> None:
        raise AssertionError(f"counted against {bucket}")


def test_the_applications_own_work_is_held_to_everyones_day_alone() -> None:
    store = MemoryStore()
    own = Caller(None, None, "rag")
    tokens = meter(store, per_user=100, overall=1_000)
    tokens.record(own, "mock", "mock-model", Usage(500, 0))

    tokens.check(own)  # no person's budget is asked, though this is far past one
    CallLimits(rate_limiter=NoMinute(), calls_per_user_per_minute=1).enter(own)()  # type: ignore[arg-type]

    tokens.record(own, "mock", "mock-model", Usage(500, 0))
    with pytest.raises(BudgetExceededError, match="everyone"):
        tokens.check(own)

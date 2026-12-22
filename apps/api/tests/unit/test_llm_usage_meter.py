"""What is counted, and when a call is refused (LLM-15, LLM-17): the rules of the meter and of the two services,
against a store kept in memory. The SQL, the roles and the route are in tests/integration/test_llm_usage.py."""

from __future__ import annotations

import gc
import logging
import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.modules.llm.adapters import MockEmbeddingModel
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
    EmbeddingPurpose,
    Embeddings,
    FeatureUsage,
    UnansweredError,
    estimated_tokens,
)
from app.modules.llm.service.usage import UsageMeter
from tests.conftest import FrozenClock
from tests.llm_fakes import ScriptedChatModel, call, calls, says

NOW = datetime(2026, 6, 1, 23, 59, tzinfo=UTC)
CALLER = Caller(uuid4(), None, "test")
HELLO = ChatRequest((Message.user("x" * 30),))  # 10 tokens by the estimate


class MemoryStore:
    def __init__(self) -> None:
        self.added: list[tuple[date, Caller, str, str, Usage]] = []
        self.fail: Exception | None = None

    def add(self, day: date, caller: Caller, provider: str, model: str, usage: Usage) -> None:
        if self.fail:
            raise self.fail
        self.added.append((day, caller, provider, model, usage))

    def tokens(self, day: date, user_id: UUID) -> tuple[int, int]:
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
        service = LanguageModelService(ScriptedChatModel(UnansweredError()), usage=meter(store))
        with pytest.raises(UnansweredError):
            service.generate(CALLER, HELLO)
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

    @pytest.mark.parametrize("ends", ["closed", "dropped"])
    def test_stopped_early_it_counts_the_characters_seen(self, ends: str) -> None:
        store = MemoryStore()
        model = ScriptedChatModel(says("otters " * 12), says("Hi."))
        service = LanguageModelService(model, usage=meter(store), max_concurrent_calls=1)
        stream = service.stream(CALLER, HELLO)
        seen = next(stream)
        assert isinstance(seen, TextDelta)
        assert store.added == []
        if ends == "closed":
            stream.close()  # type: ignore[attr-defined]
            stream.close()  # type: ignore[attr-defined]
        else:
            del stream
            gc.collect()
        assert store.usages == [Usage(estimated_tokens(30), estimated_tokens(len(seen.text)))]
        service.generate(CALLER, HELLO)  # and its place is free again

    def test_closed_before_anything_was_read_it_counts_what_was_sent(self) -> None:
        store = MemoryStore()
        stream = LanguageModelService(ScriptedChatModel(says("Hi.")), usage=meter(store)).stream(CALLER, HELLO)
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
        service = LanguageModelService(ScriptedChatModel(UnansweredError()), usage=meter(store))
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


class TestBudgets:
    def test_a_used_up_day_refuses_the_next_call_before_the_model_is_asked(self) -> None:
        store, model = MemoryStore(), ScriptedChatModel(says("Hi.", usage=Usage(90, 20)))
        service = LanguageModelService(model, usage=meter(store, per_user=100), max_concurrent_calls=1)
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
        service = LanguageModelService(ScriptedChatModel(), usage=meter(store, per_user=100), max_concurrent_calls=1)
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
    def test_every_vector_has_1024_numbers_and_length_1(self) -> None:
        [vector] = EmbeddingService(Vectors([3.0, 4.0])).embed_documents(CALLER, ["a"])
        assert len(vector) == 1024
        assert vector[:2] == (0.6, 0.8)
        assert set(vector[2:]) == {0.0}
        assert math.isclose(math.hypot(*vector), 1.0)

    def test_a_longer_one_is_refused_and_the_model_named(self) -> None:
        store = MemoryStore()
        service = EmbeddingService(Vectors([1.0] * 1025), usage=meter(store))
        with pytest.raises(ProviderRejectedError, match="scripted/vectors-1 returns 1025"):
            service.embed_query(CALLER, "a")
        assert store.usages == [Usage(1)]  # it ran and is billed all the same

    @pytest.mark.parametrize("vector", [[0.0, 0.0], [float("nan"), 1.0], [float("inf")]])
    def test_a_vector_with_no_direction_is_refused(self, vector: list[float]) -> None:
        with pytest.raises(DependencyUnavailableError):
            EmbeddingService(Vectors(vector)).embed_query(CALLER, "a")

    def test_the_space_has_1024_dimensions_whatever_the_model_returns(self) -> None:
        assert EmbeddingService(MockEmbeddingModel(64)).dimensions == 1024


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


def test_what_a_provider_did_not_count_is_three_characters_a_token() -> None:
    assert [estimated_tokens(n) for n in (0, 1, 3, 4, 30)] == [0, 1, 1, 2, 10]

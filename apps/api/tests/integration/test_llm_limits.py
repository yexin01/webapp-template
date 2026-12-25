"""The limits and resilience of the LLM module. Of the check: an outage stays inside the feature, the caller's own
limit is told apart from the budget every account shares (LLM-02), and a per-instance bound caps the checks in flight
(LLM-05). Of a call to the model: what is asked before the provider is, and in which order (LLM-17)."""

from __future__ import annotations

import gc
from typing import Any
from uuid import uuid4

import pytest

from app.kernel.errors import DependencyUnavailableError, NotConfiguredError, RateLimitedError
from app.modules.llm.adapters import MockLLMProvider
from app.modules.llm.api import (
    Caller,
    ChatRequest,
    ContextTooLongError,
    Effort,
    Message,
    ProviderContent,
    Role,
    TextPart,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from tests.llm_fakes import ScriptedChatModel, says

pytestmark = pytest.mark.db

# The LLM check is an operator tool (the diagnostics policy): the users of these tests are operators.
OPERATOR_A = {"diagnostics_operator_ids": "user_a"}
OPERATORS_A_AND_B = {"diagnostics_operator_ids": "user_a,user_b"}


def test_llm_outage_only_affects_llm_feature(make_harness: Any) -> None:
    h = make_harness(OPERATOR_A, llm_provider=MockLLMProvider(ok=False, error_code="unavailable"))
    headers = h.login("user_a")
    body = h.client.post("/api/v1/llm/check", headers=headers).json()
    assert body["ok"] is False
    assert body["error_code"] == "unavailable"
    assert h.client.get("/api/v1/projects", headers=headers).status_code == 200


def test_llm_per_user_and_global_limits(make_harness: Any) -> None:
    h = make_harness({"llm_checks_per_user_per_minute": 2, "llm_checks_global_per_day": 3, **OPERATORS_A_AND_B})
    a, b = h.login("user_a"), h.login("user_b")
    responses = [h.client.post("/api/v1/llm/check", headers=a) for _ in range(3)]
    assert [r.status_code for r in responses] == [200, 200, 429]
    assert responses[2].json()["code"] == "RATE_LIMITED"  # the caller's own limit
    assert h.client.post("/api/v1/llm/check", headers=b).status_code == 200  # global count reaches 3
    exhausted = h.client.post("/api/v1/llm/check", headers=b)
    assert exhausted.status_code == 429
    assert exhausted.json()["code"] == "BUDGET_EXCEEDED"  # LLM-02: told apart from the caller's own limit
    assert int(exhausted.headers["Retry-After"]) > 60
    h.clock.advance(minutes=1)
    still_over = h.client.post("/api/v1/llm/check", headers=a)
    assert still_over.json()["code"] == "BUDGET_EXCEEDED"  # the daily budget outlasts the per-user window


def test_llm_check_refused_by_the_concurrency_bound_uses_no_quota(make_harness: Any) -> None:
    h = make_harness({"llm_checks_per_user_per_minute": 1, "llm_max_concurrent_checks": 1, **OPERATOR_A})
    headers = h.login("user_a")
    service = h.container.llm.service
    assert service._in_flight.acquire(blocking=False)  # another check is in flight
    try:
        assert h.client.post("/api/v1/llm/check", headers=headers).status_code == 429
    finally:
        service._in_flight.release()
    assert h.client.post("/api/v1/llm/check", headers=headers).status_code == 200  # the quota is untouched


def test_llm_checks_in_flight_are_bounded_per_instance(make_harness: Any) -> None:
    """LLM-05: a per-instance concurrency bound, on top of the per-user and global limits."""
    import threading

    from app.modules.llm.domain import LLMCheckResult

    entered, release = threading.Event(), threading.Event()

    class Slow:
        name = "slow"

        def check(self) -> LLMCheckResult:
            entered.set()
            assert release.wait(10)
            return LLMCheckResult(ok=True, provider="slow", model="m", latency_ms=1, error_code=None)

    h = make_harness({"llm_max_concurrent_checks": 1, **OPERATORS_A_AND_B}, llm_provider=Slow())
    codes: list[int] = []
    first = threading.Thread(
        target=lambda: codes.append(h.client.post("/api/v1/llm/check", headers=h.login("user_a")).status_code)
    )
    first.start()
    assert entered.wait(10)
    second = h.client.post("/api/v1/llm/check", headers=h.login("user_b"))
    release.set()
    first.join(10)
    assert second.status_code == 429
    assert codes == [200]


# ------------------------------------------------------------------------------------------- a call to the model

ASK = ChatRequest((Message.user("Hello"),))
ONE_PLACE = {"llm_max_concurrent_calls": 1}


def someone() -> Caller:
    return Caller(uuid4(), None, "test")


def service_of(make_harness: Any, settings: dict[str, Any] | None = None, *steps: Any) -> tuple[Any, Any, Any]:
    """The application's own service, with a scripted model: ``(harness, service, model)``."""
    model = ScriptedChatModel(*(steps or [says("Hi there.")] * 20))
    harness = make_harness(settings, chat_model=model)
    return harness, harness.container.llm.language_model, model


def test_calls_are_counted_per_user_and_minute(make_harness: Any) -> None:
    h, service, model = service_of(make_harness, {"llm_calls_per_user_per_minute": 2})
    ana, bo = someone(), someone()
    service.generate(ana, ASK)
    list(service.stream(ana, ASK))
    with pytest.raises(RateLimitedError) as refused:
        service.generate(ana, ASK)
    assert 0 < refused.value.retry_after_seconds <= 60
    with pytest.raises(RateLimitedError):
        service.stream(ana, ASK)  # by the call itself, not by its first event
    service.generate(bo, ASK)
    h.clock.advance(minutes=1)
    service.generate(ana, ASK)
    assert len(model.requests) == 4


@pytest.mark.parametrize(
    "request_",
    [
        ChatRequest((Message.user("x" * 101),)),
        ChatRequest((Message.user("x" * 60),), system="y" * 41),
        ChatRequest((Message.user("x" * 50), Message.assistant("y" * 30), Message.user("z" * 21))),
        ChatRequest((Message(Role.ASSISTANT, (ToolCall("1", "look", {"q": "x" * 100}),)),)),
        ChatRequest((Message(Role.USER, (ToolResult("1", "look", "x" * 100),)),)),
        ChatRequest((Message.user("x"),), tools=(ToolSpec("look", "y" * 90, {"type": "object"}),)),
        ChatRequest((Message.user("x"),), output_schema={"type": "object", "description": "y" * 100}),
        ChatRequest(
            (
                Message.user("x"),
                Message(Role.ASSISTANT, (TextPart("y"),), ProviderContent("scripted", "scripted-model", ["y" * 99])),
                Message.user("z"),
            )
        ),
    ],
    ids=[
        "a message",
        "with the system prompt",
        "a history",
        "a tool call",
        "a tool result",
        "a tool",
        "a schema",
        "a provider's own content, sent in place of the parts",
    ],
)
def test_what_is_too_long_is_refused_before_anything_else(make_harness: Any, request_: ChatRequest) -> None:
    """Every part that is sent counts, and a refused request takes neither a place nor a call of the minute."""
    settings = {"llm_max_input_characters": 100, "llm_calls_per_user_per_minute": 1, **ONE_PLACE}
    _h, service, model = service_of(make_harness, settings)
    ana = someone()
    for _ in range(2):
        with pytest.raises(ContextTooLongError):
            service.generate(ana, request_)
    service.generate(ana, ChatRequest((Message.user("x" * 100),)))
    assert len(model.requests) == 1


def test_content_that_is_not_sent_is_not_counted(make_harness: Any) -> None:
    """Another model is told what the parts say, so the parts are what counts."""
    _h, service, model = service_of(make_harness, {"llm_max_input_characters": 100})
    theirs = ProviderContent("another-provider", "another-model", ["y" * 200])
    history = (Message.user("x"), Message(Role.ASSISTANT, (TextPart("y"),), theirs), Message.user("z"))
    service.generate(someone(), ChatRequest(history))
    assert len(model.requests) == 1


@pytest.mark.parametrize(("asked", "sent"), [(None, 300), (200, 200), (300, 300), (5000, 300)])
def test_an_answers_length_is_the_limit_or_less(make_harness: Any, asked: int | None, sent: int) -> None:
    _h, service, model = service_of(make_harness, {"llm_max_output_tokens": 300})
    service.generate(someone(), ChatRequest(ASK.messages, max_output_tokens=asked))
    list(service.stream(someone(), ChatRequest(ASK.messages, max_output_tokens=asked)))
    assert [request.max_output_tokens for request in model.requests] == [sent, sent]


def test_the_configured_effort_reaches_the_model(make_harness: Any) -> None:
    _h, service, model = service_of(make_harness, {"llm_effort": "low"})
    service.generate(someone(), ASK)
    assert [request.effort for request in model.requests] == [Effort.LOW]


def test_a_stream_holds_its_place_until_it_is_read_or_closed(make_harness: Any) -> None:
    """With one place and a call of the minute for each that is let through: a refused one costs none."""
    _h, service, _model = service_of(make_harness, {"llm_calls_per_user_per_minute": 4, **ONE_PLACE})
    ana = someone()

    def is_taken() -> None:
        with pytest.raises(RateLimitedError) as refused:
            service.generate(someone(), ASK)
        assert refused.value.retry_after_seconds == 1

    stream = service.stream(ana, ASK)
    is_taken()
    next(stream)
    is_taken()
    list(stream)  # read to its end
    stream = service.stream(ana, ASK)
    next(stream)
    stream.close()  # closed early
    stream.close()  # twice does no harm
    assert list(stream) == []
    stream = service.stream(ana, ASK)
    del stream  # dropped unread
    gc.collect()
    service.generate(ana, ASK)


@pytest.mark.parametrize("stream", [False, True], ids=["generate", "stream"])
def test_a_call_that_fails_gives_its_place_back(make_harness: Any, stream: bool) -> None:
    failure = DependencyUnavailableError("down")
    _h, service, _model = service_of(make_harness, ONE_PLACE, failure, failure, says("Hi."))
    for _ in range(2):
        with pytest.raises(DependencyUnavailableError):
            service.stream(someone(), ASK) if stream else service.generate(someone(), ASK)
    service.generate(someone(), ASK)


def test_a_stream_that_breaks_gives_its_place_back(make_harness: Any) -> None:
    model = ScriptedChatModel(says("one two three"), says("Hi."), break_after=1)
    service = make_harness(ONE_PLACE, chat_model=model).container.llm.language_model
    with pytest.raises(ConnectionError):
        list(service.stream(someone(), ASK))
    service.generate(someone(), ASK)


def test_a_stream_that_cannot_close_gives_its_place_back(make_harness: Any) -> None:
    class Stuck:
        def __iter__(self) -> Any:
            return self

        def __next__(self) -> Any:
            raise StopIteration

        def close(self) -> None:
            raise OSError("the connection would not close")

    class Model(ScriptedChatModel):
        def stream(self, request: ChatRequest) -> Any:
            return Stuck()

    service = make_harness(ONE_PLACE, chat_model=Model(says("Hi."))).container.llm.language_model
    stream = service.stream(someone(), ASK)  # kept: dropping it would give the place back anyway
    with pytest.raises(OSError, match="would not close"):
        stream.close()
    service.generate(someone(), ASK)


def test_a_call_the_minute_refuses_gives_its_place_back(make_harness: Any) -> None:
    _h, service, _model = service_of(make_harness, {"llm_calls_per_user_per_minute": 1, **ONE_PLACE})
    ana = someone()
    service.generate(ana, ASK)
    with pytest.raises(RateLimitedError):
        service.generate(ana, ASK)
    service.generate(someone(), ASK)


def test_the_order_of_the_checks(make_harness: Any) -> None:
    """Configured, then the size of what is sent, then a place, then the user's minute."""
    _h, service, _model = service_of(
        make_harness, {"llm_max_input_characters": 10, "llm_calls_per_user_per_minute": 1, **ONE_PLACE}
    )
    long = ChatRequest((Message.user("x" * 11),))
    ana = someone()
    holding = service.stream(ana, ASK)  # takes the place and ana's only call of the minute
    with pytest.raises(ContextTooLongError):
        service.generate(ana, long)  # not the place, not the minute
    with pytest.raises(RateLimitedError) as refused:
        service.generate(ana, ASK)
    assert refused.value.retry_after_seconds == 1  # the place, not the minute
    holding.close()
    off = make_harness({"llm_mode": "disabled", "llm_max_input_characters": 10}).container.llm.language_model
    with pytest.raises(NotConfiguredError):
        off.generate(ana, long)

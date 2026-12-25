"""One contract for every chat model (LLM-11, LLM-12, LLM-13, LLM-16): the same cases over the five adapters and the
mock. Each adapter is answered by a loopback stub in the shape of its provider's reference (``tests/llm_stubs.py``);
nothing was recorded from a provider, so this is ``mocked``."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from pydantic import BaseModel

from app.kernel.errors import DependencyUnavailableError
from app.modules.llm.adapters import MockChatModel
from app.modules.llm.api import (
    Caller,
    ChatRequest,
    ChatResult,
    Completed,
    LanguageModelService,
    Message,
    ProviderContent,
    Role,
    StopReason,
    TextDelta,
    TextPart,
    ToolCall,
    ToolChoice,
    ToolResult,
    ToolSpec,
    Usage,
)
from app.modules.llm.domain import Counted
from tests.llm_stubs import DIALECTS, KEY, MODEL, Answer, Call, Dialect, Reply, provider_stub, sse

WEATHER = ToolSpec(
    "get_weather",
    "The weather of a city now.",
    {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
)
TIME = ToolSpec("get_time", "The time of a city now.", {"type": "object", "properties": {"city": {"type": "string"}}})
CALLER = Caller(uuid4(), None, "test")

every_adapter = pytest.mark.parametrize("dialect", DIALECTS, ids=[d.name for d in DIALECTS])
both_ways = pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])


def request_of(text: str = "Paris?", **fields: Any) -> ChatRequest:
    return ChatRequest(messages=(Message.user(text),), **fields)


def ask(model: Any, request: ChatRequest, *, stream: bool) -> ChatResult:
    """The answer, and for a stream the proof that its pieces are the answer's text (LLM-13)."""
    if not stream:
        result: ChatResult = model.complete(request)
        return result
    *deltas, done = [event for event in model.stream(request) if not isinstance(event, Counted)]
    assert all(isinstance(event, TextDelta) for event in deltas)
    assert isinstance(done, Completed)
    assert "".join(delta.text for delta in deltas) == done.result.text
    return done.result


def plain(result: ChatResult) -> ChatResult:
    """Without the provider's own content, which a stream and a whole answer may keep in pieces of different sizes."""
    return replace(result, message=replace(result.message, raw=None))


@every_adapter
def test_a_stream_ends_with_the_complete_answer(dialect: Dialect) -> None:
    answer = Answer(text="Paris is the capital of France.")
    results = []
    for stream in (False, True):
        with provider_stub(dialect.reply(answer, stream=stream)) as stub:
            results.append(ask(dialect.model(stub.url), request_of(), stream=stream))
    whole, streamed = results
    assert plain(whole) == plain(streamed)
    assert whole.message == Message(Role.ASSISTANT, (TextPart(answer.text),), raw=whole.message.raw)
    assert (whole.stop_reason, whole.usage) == (StopReason.END, Usage(11, 7, 3))
    assert (whole.provider, whole.model) == (dialect.name, MODEL)
    for result in results:
        assert result.message.raw is not None
        assert (result.message.raw.provider, result.message.raw.model) == (dialect.name, MODEL)


@every_adapter
@both_ways
def test_a_tool_loop_of_two_turns(dialect: Dialect, stream: bool) -> None:
    asks = Answer(calls=(Call("get_weather", {"city": "Paris"}),), stop="tool_use")
    says = Answer(text="It is 18 degrees.")
    with provider_stub(dialect.reply(asks, stream=stream), dialect.reply(says, stream=stream)) as stub:
        model = dialect.model(stub.url)
        request = request_of(tools=(WEATHER,))
        first = ask(model, request, stream=stream)
        assert first.stop_reason is StopReason.TOOL_USE
        assert first.tool_calls == (ToolCall("call00001", "get_weather", {"city": "Paris"}),)
        results = Message(Role.USER, (ToolResult("call00001", "get_weather", "18 degrees"),))
        second = ask(model, replace(request, messages=(*request.messages, first.message, results)), stream=stream)
    assert (second.text, second.stop_reason) == ("It is 18 degrees.", StopReason.END)
    body = stub.bodies[1]
    assert dialect.calls_sent(body) == [("call00001", "get_weather", {"city": "Paris"})]
    assert dialect.results_sent(body) == [("call00001", "18 degrees")]


@every_adapter
@both_ways
def test_calls_in_parallel_and_their_results(dialect: Dialect, stream: bool) -> None:
    asks = Answer(
        text="Looking.",
        calls=(
            Call("get_weather", {"city": "Paris"}, "call00001"),
            Call("get_time", {"city": "Rome"}, "call00002"),
        ),
        stop="tool_use",
    )
    with provider_stub(dialect.reply(asks, stream=stream), dialect.reply(Answer(text="Done."), stream=stream)) as stub:
        model = dialect.model(stub.url)
        request = request_of(tools=(WEATHER, TIME))
        first = ask(model, request, stream=stream)
        assert first.text == "Looking."
        assert [(c.id, c.name, dict(c.arguments)) for c in first.tool_calls] == [
            ("call00001", "get_weather", {"city": "Paris"}),
            ("call00002", "get_time", {"city": "Rome"}),
        ]
        results = Message(
            Role.USER,
            (ToolResult("call00001", "get_weather", "18"), ToolResult("call00002", "get_time", "noon")),
        )
        ask(model, replace(request, messages=(*request.messages, first.message, results)), stream=stream)
    assert dialect.results_sent(stub.bodies[1]) == [("call00001", "18"), ("call00002", "noon")]


@every_adapter
@both_ways
@pytest.mark.parametrize("words", ["Rain.", ""], ids=["with words", "with none"])
def test_a_request_for_no_tool_call_gets_none(dialect: Dialect, stream: bool, words: str) -> None:
    """LLM-12: a server that ignores ``tool_choice`` cannot keep a tool loop going; the tools are still sent."""
    asks = Answer(text=words, calls=(Call("get_weather", {"city": "Paris"}),), stop="tool_use")
    request = request_of(tools=(WEATHER,), tool_choice=ToolChoice.NONE)
    with provider_stub(dialect.reply(asks, stream=stream)) as stub:
        result = ask(dialect.model(stub.url), request, stream=stream)
    assert (result.text, result.tool_calls, result.stop_reason) == (words, (), StopReason.END)
    assert result.message.raw is None
    assert stub.bodies[0]["tools"]


class City(BaseModel):
    name: str
    population: int


@every_adapter
def test_structured_output(dialect: Dialect) -> None:
    answer = Answer(text='{"name": "Paris", "population": 2100000}')
    with provider_stub(dialect.reply(answer, stream=False)) as stub:
        service = LanguageModelService(dialect.model(stub.url))
        city = service.generate_object(CALLER, request_of(), City)
    assert city == City(name="Paris", population=2_100_000)
    sent = dialect.schema_sent(stub.bodies[0])
    assert sent["type"] == "object"
    assert set(sent["properties"]) == {"name", "population"}


@every_adapter
@both_ways
@pytest.mark.parametrize(
    ("stop", "reason"),
    [
        ("end", StopReason.END),
        ("tool_use", StopReason.TOOL_USE),
        ("max_tokens", StopReason.MAX_TOKENS),
        ("refusal", StopReason.REFUSAL),
        ("other", StopReason.OTHER),
    ],
)
def test_every_stop_reason(dialect: Dialect, stream: bool, stop: str, reason: StopReason) -> None:
    calls = (Call("get_weather", {"city": "Paris"}),) if stop == "tool_use" else ()
    answer = Answer(text="" if calls else "Well.", calls=calls, stop=stop)
    with provider_stub(dialect.reply(answer, stream=stream)) as stub:
        result = ask(dialect.model(stub.url), request_of(tools=(WEATHER,)), stream=stream)
    assert result.stop_reason is reason


@every_adapter
@both_ways
def test_words_and_a_call_in_one_answer(dialect: Dialect, stream: bool) -> None:
    asks = Answer(text="Let me look.", calls=(Call("get_weather", {"city": "Paris"}),), stop="tool_use")
    with provider_stub(dialect.reply(asks, stream=stream)) as stub:
        result = ask(dialect.model(stub.url), request_of(tools=(WEATHER,)), stream=stream)
    assert result.message.parts == (TextPart("Let me look."), ToolCall("call00001", "get_weather", {"city": "Paris"}))
    assert result.stop_reason is StopReason.TOOL_USE


@every_adapter
@both_ways
def test_arguments_that_are_no_object_are_marked_and_never_guessed(dialect: Dialect, stream: bool) -> None:
    """LLM-12: the call is there to be answered, and its tool must not run."""
    asks = Answer(calls=(Call("get_weather", '["Paris"]'),), stop="tool_use")
    with provider_stub(dialect.reply(asks, stream=stream)) as stub:
        [call] = ask(dialect.model(stub.url), request_of(tools=(WEATHER,)), stream=stream).tool_calls
    assert (call.name, dict(call.arguments), call.malformed) == ("get_weather", {}, True)


@every_adapter
@both_ways
def test_arguments_nested_past_what_python_recurses_are_read(dialect: Dialect, stream: bool) -> None:
    """A model can be asked to write such arguments. Reading them must not fail: an answer that fails to be read is one
    the provider billed and nobody was given."""
    depth = 1_500  # Python stops at 1,000 calls; the JSON reader goes on to about 10,000
    answer = Answer(calls=(Call("get_weather", '{"a":' * depth + "1" + "}" * depth),), stop="tool_use")
    with provider_stub(dialect.reply(answer, stream=stream)) as stub:
        try:
            [call] = ask(dialect.model(stub.url), request_of(tools=(WEATHER,)), stream=stream).tool_calls
        except RecursionError:  # pytest takes minutes to print the frames of one
            pytest.fail("reading the arguments recursed past Python's limit", pytrace=False)
    value: Any = call.arguments
    for _ in range(depth):
        value = value["a"]
    assert (call.name, call.malformed, value) == ("get_weather", False, 1)


@every_adapter
@both_ways
def test_an_answer_with_nothing_in_it(dialect: Dialect, stream: bool) -> None:
    with provider_stub(dialect.reply(Answer(), stream=stream)) as stub:
        result = ask(dialect.model(stub.url), request_of(), stream=stream)
    assert (result.message.parts, result.message.raw, result.stop_reason) == ((), None, StopReason.END)


@every_adapter
def test_a_character_cut_in_two_between_events_is_passed_on_whole(dialect: Dialect) -> None:
    """A pair of UTF-16 halves, each escaped in an event of its own: no piece of text may hold one half."""
    halves = "ab\ud83d\ude00"  # the stubs cut the text into pieces of three code units
    with provider_stub(dialect.reply(Answer(text=halves), stream=True)) as stub:
        stream = dialect.model(stub.url).stream(request_of())
        *deltas, done = [event for event in stream if not isinstance(event, Counted)]
    assert [delta.text for delta in deltas] == ["ab", "\U0001f600"]
    assert done.result.text == "ab\U0001f600"


@every_adapter
def test_keep_alives_and_events_nobody_knows_change_nothing(dialect: Dialect) -> None:
    noise = b": keep-alive\n\n" + sse({"type": "something_new"}, "something_new")
    answer = Answer(text="Paris is the capital of France.")
    noisy = Reply(chunks=[piece for event in dialect.events(answer) for piece in (noise, event)])
    with provider_stub(noisy) as stub:
        result = ask(dialect.model(stub.url), request_of(), stream=True)
    assert (result.text, result.stop_reason, result.usage) == (answer.text, StopReason.END, Usage(11, 7, 3))


@every_adapter
@both_ways
def test_content_of_another_provider_is_rebuilt_from_the_parts(dialect: Dialect, stream: bool) -> None:
    """LLM-16: what one provider returned goes back to it alone; another is told what the parts say."""
    theirs = Message(
        Role.ASSISTANT,
        (ToolCall("call00001", "get_weather", {"city": "Paris"}),),
        raw=ProviderContent("some-other-provider", MODEL, {"secret_signature": "s1gn4ture"}),
    )
    history = (Message.user("Paris?"), theirs, Message(Role.USER, (ToolResult("call00001", "get_weather", "18"),)))
    with provider_stub(dialect.reply(Answer(text="18."), stream=stream)) as stub:
        ask(dialect.model(stub.url), ChatRequest(messages=history, tools=(WEATHER,)), stream=stream)
    assert dialect.calls_sent(stub.bodies[0]) == [("call00001", "get_weather", {"city": "Paris"})]
    assert b"s1gn4ture" not in stub.requests[0].body


@every_adapter
@pytest.mark.parametrize("inside", [False, True], ids=["between events", "inside an event"])
def test_a_stream_that_ends_without_its_last_event_raises(dialect: Dialect, inside: bool) -> None:
    events = dialect.events(Answer(text="Paris is the capital."))
    cut = events[:-2] if dialect.name in ("mistral", "openai_compatible") else events[:-1]
    if inside:
        cut = [*events[:-1], events[-1][: len(events[-1]) // 2]]
    with provider_stub(Reply(chunks=cut)) as stub:
        stream = dialect.model(stub.url).stream(request_of())
        with pytest.raises(DependencyUnavailableError):
            list(stream)


@every_adapter
def test_a_filter_that_strikes_in_a_stream_keeps_what_was_passed_on(dialect: Dialect) -> None:
    """LLM-13: the end of the stream is the answer the caller saw, however it ended."""
    events = dialect.events(Answer(text="Hello there"))
    chunks = [*events[: len(events) // 2], dialect.stream_error("Output blocked by content filtering policy")]
    with provider_stub(Reply(chunks=chunks)) as stub:
        result = ask(dialect.model(stub.url), request_of(), stream=True)
    assert (result.stop_reason, result.message.raw) == (StopReason.REFUSAL, None)
    assert result.text.startswith("Hel")


@every_adapter
def test_no_answer_holds_the_key(dialect: Dialect) -> None:
    with provider_stub(dialect.reply(Answer(text="Hello."), stream=False)) as stub:
        result = dialect.model(stub.url).complete(request_of())
    assert KEY not in repr(result)


class TestTheMock:
    """The mock keeps the same contract with the parts it can express: it makes at most one call a turn and stops
    only to end or to call."""

    def test_a_stream_ends_with_the_complete_answer(self) -> None:
        model = MockChatModel()
        request = request_of("Tell me about Paris, at some length, so that the answer comes in pieces.")
        whole = ask(model, request, stream=False)
        assert ask(model, request, stream=True) == whole
        assert whole.stop_reason is StopReason.END

    @both_ways
    def test_a_tool_loop_of_two_turns(self, stream: bool) -> None:
        model = MockChatModel()
        request = request_of("What is the weather?", tools=(WEATHER,))
        first = ask(model, request, stream=stream)
        assert first.stop_reason is StopReason.TOOL_USE
        [call] = first.tool_calls
        result = Message(Role.USER, (ToolResult(call.id, call.name, "18 degrees"),))
        second = ask(model, replace(request, messages=(*request.messages, first.message, result)), stream=stream)
        assert (second.stop_reason, "18 degrees" in second.text) == (StopReason.END, True)

    def test_structured_output(self) -> None:
        city = LanguageModelService(MockChatModel()).generate_object(CALLER, request_of(), City)
        assert isinstance(city, City)

    def test_no_tool_is_called_when_none_is_allowed(self) -> None:
        answer = MockChatModel().complete(request_of("weather", tools=(WEATHER,), tool_choice=ToolChoice.NONE))
        assert answer.stop_reason is StopReason.END

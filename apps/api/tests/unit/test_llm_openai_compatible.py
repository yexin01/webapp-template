"""What the adapter for any server of OpenAI's chat completions does of its own, against a stub (LLM-05, LLM-11,
LLM-13, LLM-16). ``test_llm_http.py`` holds what every adapter shares."""

from __future__ import annotations

from typing import Any

import pytest

from app.kernel.errors import BudgetExceededError, DependencyUnavailableError, ProviderRejectedError
from app.modules.llm.domain import (
    ChatRequest,
    ContextTooLongError,
    Message,
    Role,
    StopReason,
    TextPart,
    ToolCall,
    ToolChoice,
    ToolResult,
    ToolSpec,
    Usage,
)
from tests.llm_stubs import KEY, PIECE, PIECES, WITHIN, Answer, CompatibleDialect, Reply, adapted, provider_stub, sse

COMPATIBLE = CompatibleDialect()
CITY = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
TOOLS = (ToolSpec("weather", "The weather.", CITY),)
ASK = ChatRequest((Message.user("x"),))


def answered(request: ChatRequest, *replies: Reply, stream: bool = False, **options: Any) -> tuple[Any, list[Any]]:
    """The result of ``request``, and the requests the server received; ``url`` ends in ``/v1`` as it is configured."""
    with provider_stub(*(replies or (COMPATIBLE.reply(Answer(text="Hi."), stream=stream),))) as stub:
        model = COMPATIBLE.model(f"{stub.url}/v1", **options)
        if stream:
            *_, completed = model.stream(request)
            return completed.result, stub.requests
        return model.complete(request), stub.requests


def choice(message: dict[str, Any], finish: str = "stop") -> dict[str, Any]:
    return {"choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish}]}


def chunk(delta: dict[str, Any], finish: str | None = None) -> bytes:
    return sse({"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})


def test_the_request_is_added_to_the_base_url() -> None:
    conversation = (
        Message.user("Weather?"),
        Message(Role.ASSISTANT, (TextPart("Looking."), ToolCall("call_1", "weather", {}))),
        Message(Role.USER, (ToolResult("call_1", "weather", "rain"),)),
    )
    request = ChatRequest(conversation, system="S.", tools=TOOLS, tool_choice=ToolChoice.REQUIRED)
    _result, [sent] = answered(request)
    assert (sent.method, sent.path) == ("POST", "/v1/chat/completions")
    assert sent.headers["authorization"] == f"Bearer {KEY}"
    assert sent.json() == {
        "model": "model-x",
        "messages": [
            {"role": "system", "content": "S."},
            {"role": "user", "content": "Weather?"},
            {
                "role": "assistant",
                "content": "Looking.",
                "tool_calls": [
                    {"id": "call_1", "type": "function", "function": {"name": "weather", "arguments": "{}"}}
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "rain"},
        ],
        "tools": [
            {"type": "function", "function": {"name": "weather", "description": "The weather.", "parameters": CITY}}
        ],
        "tool_choice": "required",
    }


def test_a_server_without_a_key_gets_none() -> None:
    _result, [sent] = answered(ASK, api_key=None)
    assert "authorization" not in sent.headers


def test_a_stream_asks_for_its_usage() -> None:
    result, [sent] = answered(ASK, stream=True)
    assert sent.json()["stream_options"] == {"include_usage": True}
    assert result.usage == Usage(11, 7, 3)


def test_usage_a_server_does_not_send_is_none_counted() -> None:
    chunks = [chunk({"content": "Hi."}, "stop"), sse("[DONE]")]
    result, _ = answered(ASK, Reply(chunks=chunks), stream=True)
    assert (result.text, result.usage) == ("Hi.", Usage())
    result, _ = answered(ASK, Reply(body=choice({"content": "Hi."})))
    assert result.usage == Usage()


REASONED = [
    chunk({"reasoning_content": "Hmm, "}),
    chunk({"reasoning_content": "rain."}),
    chunk({"content": "Rain."}, "stop"),
    sse("[DONE]"),
]


def test_reasoning_a_server_sends_beside_the_answer_goes_back_with_it() -> None:
    with provider_stub(Reply(chunks=REASONED), COMPATIBLE.reply(Answer(text="Hi."), stream=False)) as stub:
        *_, completed = COMPATIBLE.model(f"{stub.url}/v1").stream(ASK)
        first = completed.result
        # the same server, however its URL is written
        again = ChatRequest((*ASK.messages, first.message, Message.user("y")))
        COMPATIBLE.model(f"{stub.url}/v1/").complete(again)
    assert first.text == "Rain."
    turn = stub.bodies[1]["messages"][1]
    assert turn == {"role": "assistant", "content": "Rain.", "reasoning_content": "Hmm, rain."}


def test_what_one_server_returned_is_not_sent_to_another() -> None:
    """LLM-16: after ``LLM_BASE_URL`` changed, the parts say what was answered, and nothing else is sent."""
    with provider_stub(Reply(chunks=REASONED)) as one, provider_stub(Reply(body=choice({"content": "Hi."}))) as other:
        *_, completed = COMPATIBLE.model(f"{one.url}/v1").stream(ASK)
        history = ChatRequest((*ASK.messages, completed.result.message, Message.user("y")))
        COMPATIBLE.model(f"{other.url}/v1").complete(history)
    assert other.bodies[0]["messages"][1] == {"role": "assistant", "content": "Rain."}
    assert one.url not in repr(completed.result.message.raw)  # the URL is not kept with the answer, a digest of it is


class TestToolCalls:
    def test_pieces_of_parallel_calls_are_put_together_by_index(self) -> None:
        def piece(index: int, **function: str) -> bytes:
            return chunk({"tool_calls": [{"index": index, "function": function}]})

        chunks = [
            chunk({"tool_calls": [{"index": 0, "id": "a", "function": {"name": "weather", "arguments": ""}}]}),
            chunk({"tool_calls": [{"index": 1, "id": "b", "function": {"name": "weather", "arguments": '{"ci'}}]}),
            piece(0, arguments='{"city": "Turin"}'),
            piece(1, arguments='ty": "Rome"}'),
            chunk({}, "tool_calls"),
            sse("[DONE]"),
        ]
        result, _ = answered(ASK, Reply(chunks=chunks), stream=True)
        assert [(c.id, dict(c.arguments)) for c in result.tool_calls] == [
            ("a", {"city": "Turin"}),
            ("b", {"city": "Rome"}),
        ]

    def test_a_server_that_gives_no_index_starts_a_call_with_each_new_id(self) -> None:
        def piece(**call: Any) -> bytes:
            return chunk({"tool_calls": [call]})

        chunks = [
            piece(id="a", function={"name": "weather", "arguments": '{"city": '}),
            piece(function={"arguments": '"Turin"}'}),
            piece(id="b", function={"name": "weather", "arguments": "{}"}),
            chunk({}, "tool_calls"),
            sse("[DONE]"),
        ]
        result, _ = answered(ASK, Reply(chunks=chunks), stream=True)
        assert [(c.id, dict(c.arguments)) for c in result.tool_calls] == [("a", {"city": "Turin"}), ("b", {})]

    def test_two_calls_with_one_id_and_no_index_stay_two(self) -> None:
        def piece(**call: Any) -> bytes:
            return chunk({"tool_calls": [call]})

        chunks = [
            piece(id="a", function={"name": "weather", "arguments": '{"city": "Turin"}'}),
            piece(id="a", function={"name": "weather", "arguments": '{"city": "Rome"}'}),
            piece(id="a", function={"name": "time", "arguments": ""}),
            chunk({}, "tool_calls"),
            sse("[DONE]"),
        ]
        result, _ = answered(ASK, Reply(chunks=chunks), stream=True)
        assert [(c.name, dict(c.arguments)) for c in result.tool_calls] == [
            ("weather", {"city": "Turin"}),
            ("weather", {"city": "Rome"}),
            ("time", {}),
        ]
        assert len({c.id for c in result.tool_calls}) == 3

    def test_a_server_that_names_the_tool_with_every_piece_makes_one_call(self) -> None:
        def piece(**call: Any) -> bytes:
            return chunk({"tool_calls": [call]})

        chunks = [
            piece(id="a", function={"name": "weather", "arguments": '{"city": '}),
            piece(id="a", function={"name": "weather", "arguments": '"Turin"}'}),
            piece(id="a", function={"name": "weather", "arguments": ""}),
            chunk({}, "tool_calls"),
            sse("[DONE]"),
        ]
        result, _ = answered(ASK, Reply(chunks=chunks), stream=True)
        assert [(c.id, dict(c.arguments)) for c in result.tool_calls] == [("a", {"city": "Turin"})]

    def test_ids_that_repeat_in_an_answer_are_made_unique(self) -> None:
        calls = [{"id": "a", "function": {"name": "weather", "arguments": f'{{"n": {n}}}'}} for n in (1, 2)]
        first, _ = answered(ASK, Reply(body=choice({"tool_calls": calls}, "tool_calls")))
        one, two = (c.id for c in first.tool_calls)
        assert one == "a" != two
        assert [c["id"] for c in first.message.raw.content["content"]["tool_calls"]] == [one, two]

    def test_a_call_without_an_id_gets_one_that_its_result_names(self) -> None:
        message = {"tool_calls": [{"function": {"name": "weather", "arguments": "{}"}}]}
        first, _ = answered(ASK, Reply(body=choice(message, "tool_calls")))
        [call] = first.tool_calls
        assert call.id.startswith("call_")
        history = (*ASK.messages, first.message, Message(Role.USER, (ToolResult(call.id, "weather", "rain"),)))
        _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
        _asked, turn, tool = sent.json()["messages"]
        assert (turn["tool_calls"][0]["id"], tool["tool_call_id"]) == (call.id, call.id)

    @pytest.mark.parametrize(("finish", "malformed"), [("tool_calls", False), ("length", True)])
    def test_no_arguments_are_an_empty_object_unless_the_answer_was_cut(self, finish: str, malformed: bool) -> None:
        message = {"tool_calls": [{"id": "a", "function": {"name": "weather", "arguments": ""}}]}
        result, _ = answered(ASK, Reply(body=choice(message, finish)))
        [call] = result.tool_calls
        assert (dict(call.arguments), call.malformed) == ({}, malformed)
        assert result.message.raw.content["content"]["tool_calls"][0]["function"]["arguments"] == "{}"  # it can go back

    def test_a_call_that_stopped_is_a_call_asked_for(self) -> None:
        """Some servers say ``stop`` of an answer that asks for a tool."""
        message = {"tool_calls": [{"id": "a", "function": {"name": "weather", "arguments": "{}"}}]}
        result, _ = answered(ASK, Reply(body=choice(message, "stop")))
        assert result.stop_reason is StopReason.TOOL_USE


class TestEnds:
    @pytest.mark.parametrize(
        "chunks",
        [
            [chunk({"content": "Ra"}, "stop")],  # no [DONE]
            [chunk({"content": "Ra"}), sse("[DONE]")],  # no finish reason
            [chunk({"content": "Ra"})],
            [chunk({"content": "Ra"}), b'data: {"choices": [{"del'],
        ],
        ids=["no end marker", "no finish reason", "neither", "cut in an event"],
    )
    def test_a_stream_without_its_end_is_an_error(self, chunks: list[bytes]) -> None:
        with provider_stub(Reply(chunks=chunks)) as stub, pytest.raises(DependencyUnavailableError):
            list(COMPATIBLE.model(stub.url).stream(ASK))

    def test_an_error_in_a_stream_after_text(self) -> None:
        chunks = [chunk({"content": "Ra"}), sse({"error": {"message": "the model crashed", "type": "server_error"}})]
        with provider_stub(Reply(chunks=chunks)) as stub, pytest.raises(DependencyUnavailableError):
            list(COMPATIBLE.model(stub.url).stream(ASK))

    def test_a_refusal_as_a_field(self) -> None:
        result, _ = answered(ASK, Reply(body=choice({"content": None, "refusal": "No."})))
        assert (result.stop_reason, result.text) == (StopReason.REFUSAL, "No.")

    def test_a_streamed_refusal(self) -> None:
        chunks = [chunk({"refusal": "N"}), chunk({"refusal": "o."}), chunk({}, "stop"), sse("[DONE]")]
        result, _ = answered(ASK, Reply(chunks=chunks), stream=True)
        assert (result.stop_reason, result.text) == (StopReason.REFUSAL, "No.")

    @pytest.mark.parametrize("body", [{}, {"choices": []}, {"choices": [{"message": {"content": "a"}}]}])
    def test_a_200_without_an_answer_is_an_error(self, body: dict[str, Any]) -> None:
        with provider_stub(Reply(body=body)) as stub, pytest.raises(DependencyUnavailableError):
            COMPATIBLE.model(stub.url).complete(ASK)


class TestTheCheck:
    """LLM-05: the model's metadata where the server has that route, else the list of its models."""

    def check(self, *replies: Reply, model: str = "model-x") -> tuple[Any, list[str]]:
        with provider_stub(*replies) as stub:
            result = COMPATIBLE.model(f"{stub.url}/v1", model=model).check()
            return result, [request.path for request in stub.requests]

    def test_the_models_own_route(self) -> None:
        result, paths = self.check(Reply(body={"id": "model-x"}))
        assert (result.ok, paths) == (True, ["/v1/models/model-x"])

    @pytest.mark.parametrize(
        ("listed", "asked"), [("model-x", "model-x"), ("llama3:latest", "llama3"), ("org/name", "org/name")]
    )
    def test_the_list_of_models(self, listed: str, asked: str) -> None:
        replies = (Reply(status=404, body={}), Reply(body={"object": "list", "data": [{"id": listed}]}))
        result, paths = self.check(*replies, model=asked)
        assert result.ok
        assert paths[1] == "/v1/models"

    @pytest.mark.parametrize(
        "listed",
        [
            Reply(body={"data": [{"id": "another"}]}),
            Reply(body={"data": "nonsense"}),
            Reply(status=404, body={}),
            Reply(text="<html>"),
        ],
        ids=["not listed", "not a list", "no list either", "not JSON"],
    )
    def test_a_model_that_is_not_there(self, listed: Reply) -> None:
        result, paths = self.check(Reply(status=404, body={}), listed)
        assert (result.ok, result.error_code, len(paths)) == (False, "invalid_request", 2)

    UNKNOWN_ROUTE = Reply(body={"error": "Unexpected endpoint or method. (GET /v1/models/model-x)"})

    @pytest.mark.parametrize(
        "listed",
        [UNKNOWN_ROUTE, Reply(body={"data": [{"id": "another"}]})],
        ids=["no route at all", "another model"],
    )
    def test_a_200_that_does_not_show_the_model_is_not_taken_for_it(self, listed: Reply) -> None:
        """LM Studio answers a route it does not have with a ``200``: nothing is there to say OK for."""
        result, paths = self.check(self.UNKNOWN_ROUTE, listed)
        assert (result.ok, result.error_code, paths) == (False, "invalid_request", ["/v1/models/model-x", "/v1/models"])

    @pytest.mark.parametrize(
        "found",
        [
            UNKNOWN_ROUTE,
            Reply(body={"id": "another"}),
            Reply(body={"id": ["model-x"]}),
            Reply(text="<html>"),
            Reply(text='{"id": "model-x", "pad": "' + "x" * (4 * 1024 * 1024) + '"}'),
        ],
        ids=["an error", "another model", "an id that is no text", "not JSON", "too much to read"],
    )
    def test_the_list_decides_after_a_200_that_does_not_show_the_model(self, found: Reply) -> None:
        result, paths = self.check(found, Reply(body={"data": [{"id": "model-x"}]}))
        assert (result.ok, len(paths)) == (True, 2)

    def test_a_key_that_is_refused_is_not_asked_twice(self) -> None:
        result, paths = self.check(Reply(status=401, body={}))
        assert (result.ok, result.error_code, len(paths)) == (False, "auth_failed", 1)


def streamed(*deltas: dict[str, Any]) -> tuple[Any, float]:
    """What the adapter makes of an answer that comes in ``deltas``, and the CPU time that took."""
    events: list[dict[str, Any] | str] = [{"choices": [{"delta": delta}]} for delta in deltas]
    events += [{"choices": [{"delta": {}, "finish_reason": "stop"}]}, "[DONE]"]
    return adapted(COMPATIBLE.model("http://127.0.0.1:9/v1"), events)


@pytest.mark.parametrize(
    ("delta", "length"),
    [
        ({"content": PIECE}, lambda result: len(result.message.text)),
        ({"refusal": PIECE}, lambda result: len(result.message.text)),
        ({"reasoning_content": PIECE}, lambda result: len(result.message.raw.content["content"]["reasoning_content"])),
        ({"content": [{"type": "text", "text": PIECE}]}, lambda result: len(result.message.text)),
        (
            {"content": [{"type": "thinking", "thinking": [{"type": "text", "text": PIECE}]}]},
            lambda result: len(result.message.raw.content["content"]["content"][0]["thinking"][0]["text"]),
        ),
    ],
    ids=["text", "a refusal", "reasoning", "text in chunks", "reasoning in chunks"],
)
def test_putting_a_streamed_answer_together_grows_no_faster_than_the_answer(delta: Any, length: Any) -> None:
    """LLM-13: no piece copies what has come of the answer again."""
    result, seconds = streamed(*[delta] * PIECES, {"content": "."})
    assert seconds < WITHIN
    assert length(result) >= PIECES * len(PIECE)


@pytest.mark.parametrize(
    "piece", [PIECE, "{" * 1024, "\u0301" * 512], ids=["one character", "braces never closed", "combining marks"]
)
@pytest.mark.parametrize("indexed", [True, False], ids=["with an index", "with the name and no index"])
def test_putting_streamed_arguments_together_grows_no_faster_than_they_do(piece: str, indexed: bool) -> None:
    """LLM-12: the arguments are read once, when all of them are here."""

    def part(arguments: str) -> dict[str, Any]:
        index = {"index": 0} if indexed else {}
        return {"tool_calls": [{**index, "function": {"name": "weather", "arguments": arguments}}]}

    result, seconds = streamed(part('{"city": "'), *[part(piece)] * PIECES, part('"}'))
    assert seconds < WITHIN
    [call] = result.tool_calls
    assert (call.malformed, dict(call.arguments)) == (False, {"city": piece * PIECES})


@pytest.mark.parametrize(
    "call",
    [
        lambda n: {"id": f"call_{n}", "function": {"name": "weather", "arguments": "{}"}},
        lambda n: {"function": {"name": "weather", "arguments": "{}"}},
    ],
    ids=["each with an id", "each a whole object"],
)
def test_telling_streamed_calls_apart_grows_no_faster_than_their_number(call: Any) -> None:
    """LLM-13: calls without an ``index``, as many as a stream can bring."""
    result, seconds = streamed(*({"tool_calls": [call(n)]} for n in range(PIECES)))
    assert seconds < WITHIN
    assert len({c.id for c in result.tool_calls}) == PIECES


def test_streamed_reasoning_details_go_back_with_the_tool_result() -> None:
    """LLM-16: OpenRouter signs a model's reasoning, and a Gemini model refuses a tool result whose call comes back
    without it (OpenRouter's page on reasoning, read 2026-12-22)."""
    first = {"type": "reasoning.text", "text": "Look it up.", "index": 0}
    second = {"type": "reasoning.encrypted", "data": "c2lnbmF0dXJl", "index": 1}
    call = {"index": 0, "id": "a", "function": {"name": "weather", "arguments": "{}"}}
    chunks = [
        chunk({"reasoning_details": [first]}),
        chunk({"reasoning_details": [second]}),
        chunk({"tool_calls": [call]}),
        chunk({}, "tool_calls"),
        sse("[DONE]"),
    ]
    with provider_stub(Reply(chunks=chunks), COMPATIBLE.reply(Answer(text="Rain."), stream=True)) as stub:
        model = COMPATIBLE.model(stub.url)
        *_, asked = model.stream(ChatRequest((Message.user("x"),), tools=TOOLS))
        history = (Message.user("x"), asked.result.message, Message(Role.USER, (ToolResult("a", "weather", "rain"),)))
        list(model.stream(ChatRequest(history, tools=TOOLS)))
    assert stub.bodies[1]["messages"][1]["reasoning_details"] == [first, second]


def refused(status: int, **error: Any) -> Reply:
    return Reply(status=status, body={"error": {"message": "Provider returned error", "code": status, **error}})


@pytest.mark.parametrize(
    ("status", "metadata", "raised"),
    [
        (400, {"error_type": "context_length_exceeded"}, ContextTooLongError),
        (403, {"limit_source": "workspace_budget"}, BudgetExceededError),
        (403, {"limit_source": "key_limit"}, BudgetExceededError),
        (429, {"error_type": "rate_limit_exceeded"}, DependencyUnavailableError),
        (402, {"limit_source": "openrouter_in_flight_budget"}, DependencyUnavailableError),
        (403, {"limit_source": "something_else"}, ProviderRejectedError),
        (403, {"error_type": ["not a text"]}, ProviderRejectedError),
    ],
)
def test_openrouters_codes_say_what_went_wrong(status: int, metadata: dict[str, Any], raised: type[Exception]) -> None:
    """LLM-02: ``error.metadata`` is read before the general rules."""
    replies = [refused(status, metadata=metadata)] * 3
    with provider_stub(*replies) as stub, pytest.raises(raised):
        COMPATIBLE.model(stub.url).complete(ASK)


@pytest.mark.parametrize("error_type", ["content_policy_violation", "refusal"])
def test_openrouters_filter_is_an_answer(error_type: str) -> None:
    with provider_stub(refused(403, metadata={"error_type": error_type})) as stub:
        result = COMPATIBLE.model(stub.url).complete(ASK)
    assert (result.stop_reason, result.text) == (StopReason.REFUSAL, "")


@pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
def test_a_generation_the_model_failed_is_not_a_setup_error(stream: bool, caplog: pytest.LogCaptureFixture) -> None:
    """LLM-02: Groq answers a tool call its model could not write with a ``400``. Nothing here sends it again."""
    failed = refused(400, type="invalid_request_error", failed_generation="the-model's-own-words")
    with provider_stub(failed) as stub:
        model = COMPATIBLE.model(stub.url)
        with pytest.raises(DependencyUnavailableError):
            list(model.stream(ASK)) if stream else model.complete(ASK)
    assert len(stub.requests) == 1
    assert "the-model's-own-words" not in caplog.text + str([record.__dict__ for record in caplog.records])


@pytest.mark.parametrize(
    ("asked", "raised"),
    [(8191, ContextTooLongError), (8192, ProviderRejectedError), (16384, ProviderRejectedError)],
    ids=["below the context", "the whole context", "above the context"],
)
def test_vllms_overflow_is_the_users_text_only_where_a_shorter_one_would_fit(
    asked: int, raised: type[Exception]
) -> None:
    """LLM-02: the usual overflow there, since a call always names its output limit; the limit is not dropped. An
    output limit of the whole context or more leaves no room for any text: that is the operator's to set right."""
    said = (
        f"'max_tokens' or 'max_completion_tokens' is too large: {asked}. This model's maximum context length is 8192"
        f" tokens and your request has 5000 input tokens ({asked} > 8192 - 5000)."
    )
    body = {"error": {"message": said, "type": "BadRequestError", "param": None, "code": 400}}
    with provider_stub(Reply(status=400, body=body)) as stub, pytest.raises(raised):
        COMPATIBLE.model(stub.url).complete(ChatRequest((Message.user("x"),), max_output_tokens=asked))
    assert len(stub.requests) == 1


@pytest.mark.parametrize(
    ("parts", "asked", "raised"),
    [
        ("5000 in the messages", 8191, ContextTooLongError),
        ("5000 in the messages", 8192, ProviderRejectedError),
        ("4000 in the messages, 1000 in the functions", 16384, ProviderRejectedError),
    ],
    ids=["below the context", "the whole context", "above it, with tools"],
)
def test_the_older_sentence_of_an_overflow_says_the_same(parts: str, asked: int, raised: type[Exception]) -> None:
    """LLM-02: as OpenAI's format words it. Its code says "too long" whatever was asked for the answer."""
    said = (
        f"This model's maximum context length is 8192 tokens. However, you requested {5000 + asked} tokens ({parts},"
        f" {asked} in the completion). Please reduce the length of the messages or completion."
    )
    body = {"error": {"message": said, "type": "invalid_request_error", "code": "context_length_exceeded"}}
    with provider_stub(Reply(status=400, body=body)) as stub, pytest.raises(raised):
        COMPATIBLE.model(stub.url).complete(ChatRequest((Message.user("x"),), max_output_tokens=asked))
    assert len(stub.requests) == 1


def test_a_list_of_allowed_values_is_no_range() -> None:
    """LLM-02: a server that takes only some tool choices says so with a list, and is then asked in words."""
    said = "tool_choice 'required' is not supported, it must be in ['auto', 'none']."
    request = ChatRequest((Message.user("x"),), tools=TOOLS, tool_choice=ToolChoice.REQUIRED)
    _result, sent = answered(request, refused(400, message=said), COMPATIBLE.reply(Answer(text="Hi."), stream=False))
    assert [one.json()["tool_choice"] for one in sent] == ["required", "auto"]

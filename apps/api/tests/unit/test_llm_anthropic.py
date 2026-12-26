"""What Anthropic's adapter does of its own, against a stub that answers as its API reference shows (LLM-11, LLM-12,
LLM-13, LLM-16). ``test_llm_http.py`` holds what every adapter shares."""

from __future__ import annotations

import logging
import re
from typing import Any, ClassVar
from uuid import uuid4

import pytest
from pydantic import BaseModel

from app.kernel.errors import BudgetExceededError, DomainError, ProviderRejectedError
from app.modules.llm.adapters.errors import ProviderError, refused_part
from app.modules.llm.adapters.translate import anthropic_schema, json_words
from app.modules.llm.api import LanguageModelService
from app.modules.llm.domain import (
    Caller,
    ChatRequest,
    Effort,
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
from tests.llm_stubs import KEY, PIECE, PIECES, Answer, AnthropicDialect, Reply, adapted, provider_stub, sse

ANTHROPIC = AnthropicDialect()
CITY = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
CONVERSATION = (
    Message.user("Weather in Turin?"),
    Message(
        Role.ASSISTANT,
        (TextPart("Looking."), ToolCall("toolu_1", "weather", {"city": "Turin"}), ToolCall("toolu_2", "time", {})),
    ),
    Message(
        Role.USER,
        (
            ToolResult("toolu_1", "weather", "rain"),
            ToolResult("toolu_2", "time", "no clock", is_error=True),
            TextPart("And tomorrow?"),
        ),
    ),
)
TOOLS = (ToolSpec("weather", "The weather.", CITY), ToolSpec("time", "The time.", {"type": "object"}))


def answered(request: ChatRequest, *replies: Reply, stream: bool = False) -> tuple[Any, list[Any]]:
    """The result of ``request``, and the requests the provider received."""
    with provider_stub(*(replies or (ANTHROPIC.reply(Answer(text="Hi."), stream=stream),))) as stub:
        model = ANTHROPIC.model(stub.url)
        if stream:
            *_, completed = model.stream(request)
            return completed.result, stub.requests
        return model.complete(request), stub.requests


def answer_with(content: list[dict[str, Any]], stop: str = "end_turn", usage: dict[str, int] | None = None) -> Reply:
    body = {"type": "message", "role": "assistant", "content": content, "stop_reason": stop}
    return Reply(body={**body, "usage": usage or {"input_tokens": 1, "output_tokens": 1}})


def test_the_request() -> None:
    request = ChatRequest(CONVERSATION, system="Be brief.", tools=TOOLS, max_output_tokens=200, temperature=0.1)
    _result, [sent] = answered(request)
    assert (sent.method, sent.path) == ("POST", "/v1/messages")
    assert (sent.headers["x-api-key"], sent.headers["anthropic-version"]) == (KEY, "2023-06-01")
    assert sent.headers["content-type"] == "application/json"
    assert "authorization" not in sent.headers
    assert sent.json() == {
        "model": "model-x",
        "max_tokens": 200,
        "system": "Be brief.",
        "temperature": 0.1,
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Weather in Turin?"}]},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Looking."},
                    {"type": "tool_use", "id": "toolu_1", "name": "weather", "input": {"city": "Turin"}},
                    {"type": "tool_use", "id": "toolu_2", "name": "time", "input": {}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": "rain"},
                    {"type": "tool_result", "tool_use_id": "toolu_2", "content": "no clock", "is_error": True},
                    {"type": "text", "text": "And tomorrow?"},
                ],
            },
        ],
        "tools": [
            {"name": "weather", "description": "The weather.", "input_schema": CITY},
            {"name": "time", "description": "The time.", "input_schema": {"type": "object"}},
        ],
        "tool_choice": {"type": "auto"},
        "cache_control": {"type": "ephemeral"},
    }


@pytest.mark.parametrize(
    ("request_of", "cached"),
    [
        (ChatRequest(CONVERSATION, tools=TOOLS), True),
        (ChatRequest((Message.user("x"),), tools=TOOLS, tool_choice=ToolChoice.REQUIRED), True),
        (ChatRequest((Message.user("x"),), system="S."), False),
        (ChatRequest(CONVERSATION, tools=TOOLS, tool_choice=ToolChoice.NONE), False),
    ],
    ids=["a step of a loop", "a forced tool", "no tools", "the last step of a loop"],
)
def test_what_is_written_to_the_cache_is_what_a_next_step_reads(request_of: ChatRequest, cached: bool) -> None:
    """Writing to the cache costs a quarter more than the input it is. A loop of tools sends everything again at
    each step, so it asks for it; a request with no tool to call, the last step of a loop among them (whose change of
    ``tool_choice`` reads none of the messages back), would pay for what nobody reads."""
    _result, [sent] = answered(request_of)
    assert ("cache_control" in sent.json()) is cached
    if cached:
        assert sent.json()["cache_control"] == {"type": "ephemeral"}


@pytest.mark.parametrize(
    "said",
    [
        "cache_control: Extra inputs are not permitted",
        "Malformed input request: extraneous key [cache_control] is not permitted, please reformat your input.",
    ],
    ids=["a server's validation", "as Bedrock has said it"],
)
def test_an_endpoint_that_refuses_to_cache_is_asked_without_from_then_on(
    said: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Amazon Bedrock's runtime answers ``400`` to the field, and LLM_BASE_URL may lead to such an endpoint."""
    refused = Reply(status=400, body={"type": "error", "error": {"type": "invalid_request_error", "message": said}})
    request = ChatRequest((Message.user("x"),), tools=TOOLS)
    with provider_stub(refused, ANTHROPIC.reply(Answer(text="Hi."), stream=False)) as stub:
        model = ANTHROPIC.model(stub.url)
        with caplog.at_level(logging.WARNING, logger="app.modules.llm"):
            assert model.complete(request).text == "Hi."
        model.complete(request)
    first, second, third = stub.bodies
    assert second == {key: value for key, value in first.items() if key != "cache_control"}
    assert third == second  # remembered
    [record] = [r for r in caplog.records if r.getMessage() == "llm_parameter_dropped"]
    assert record.__dict__["parameter"] == "cache_control"


@pytest.mark.parametrize(("choice", "sent_as"), [(ToolChoice.NONE, "none"), (ToolChoice.REQUIRED, "any")])
def test_the_tool_choice(choice: ToolChoice, sent_as: str) -> None:
    _result, [sent] = answered(ChatRequest((Message.user("x"),), tools=TOOLS, tool_choice=choice))
    assert sent.json()["tool_choice"] == {"type": sent_as}


def test_a_stream_is_asked_for() -> None:
    _result, [sent] = answered(ChatRequest((Message.user("x"),)), stream=True)
    assert sent.json()["stream"] is True


def test_the_api_requires_a_token_limit() -> None:
    _result, [sent] = answered(ChatRequest((Message.user("x"),)))
    assert sent.json()["max_tokens"] == 8192


def test_an_empty_turn_is_left_out_and_turns_of_one_role_are_one() -> None:
    history = (Message.user("one"), Message(Role.ASSISTANT, ()), Message.user("two"))
    _result, [sent] = answered(ChatRequest(history))
    assert sent.json()["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "one"}, {"type": "text", "text": "two"}]}
    ]


@pytest.mark.parametrize(
    "said",
    [
        'tool_choice: type "tool" and "any" are not supported for this model.',
        "Thinking may not be enabled when tool_choice forces tool use.",
    ],
    ids=["a model that forces none", "with thinking"],
)
def test_each_refusal_of_a_forced_tool_is_recognised(said: str) -> None:
    refused = Reply(status=400, body={"type": "error", "error": {"type": "invalid_request_error", "message": said}})
    request = ChatRequest((Message.user("x"),), tools=TOOLS, tool_choice=ToolChoice.REQUIRED)
    _result, [first, again] = answered(request, refused, ANTHROPIC.reply(Answer(text="Hi."), stream=False))
    assert (first.json()["tool_choice"], again.json()["tool_choice"]) == ({"type": "any"}, {"type": "auto"})


def test_a_forced_tool_the_model_refuses_is_left_to_it_and_nothing_else_changes() -> None:
    """A thinking block is bound to the system text, the tools and the messages before it, so the retry says nothing
    about the tool in any of them."""
    refused = Reply(
        status=400,
        body={"type": "error", "error": {"type": "invalid_request_error", "message": "tool_choice forces tool use"}},
    )
    request = ChatRequest((Message.user("x"),), system="S.", tools=TOOLS, tool_choice=ToolChoice.REQUIRED)
    with provider_stub(refused, ANTHROPIC.reply(Answer(text="Hi."), stream=False)) as stub:
        model = ANTHROPIC.model(stub.url)
        answer = model.complete(request)
        model.complete(request)
    first, second, third = stub.bodies
    assert first["tool_choice"] == {"type": "any"}
    assert second == {**first, "tool_choice": {"type": "auto"}}
    assert third == second  # remembered
    assert answer.message.raw is not None  # nothing was added, so what it answered can go back


@pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
def test_a_schema_said_in_words_goes_after_the_last_message_and_keeps_nothing_to_replay(stream: bool) -> None:
    """The system text stays as every turn sends it. The next turn will not hold the words, so the thinking of this
    answer could not be sent back after them."""
    schema = {"type": "object", "properties": {"m": {"type": "object"}}}
    thinking = {"type": "thinking", "thinking": "Hm.", "signature": "c2ln"}
    content = [thinking, {"type": "text", "text": "{}"}]
    request = ChatRequest(CONVERSATION, system="S.", tools=TOOLS, output_schema=schema)
    reply = ANTHROPIC.reply(Answer(text="{}"), stream=True) if stream else answer_with(content)
    result, [sent] = answered(request, reply, stream=stream)
    body = sent.json()
    assert body["system"] == "S."
    last = body["messages"][-1]
    assert [block["type"] for block in last["content"]] == ["tool_result", "tool_result", "text", "text"]
    assert last["content"][-1]["text"] == json_words(schema)
    assert (result.text, result.message.raw) == ("{}", None)


def test_a_schema_the_api_refuses_is_said_the_same_way() -> None:
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    error = {"type": "invalid_request_error", "message": "output_config.format.schema: it is too complex."}
    refused = Reply(status=400, body={"type": "error", "error": error})
    request = ChatRequest((Message.user("x"),), system="S.", output_schema=schema)
    result, [first, again] = answered(request, refused, ANTHROPIC.reply(Answer(text='{"n": 1}'), stream=False))
    assert "output_config" in first.json()
    assert "output_config" not in again.json()
    assert again.json()["system"] == "S."
    assert again.json()["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "x"}, {"type": "text", "text": json_words(schema)}]}
    ]
    assert result.message.raw is None


def refusing(said: str) -> Reply:
    return Reply(status=400, body={"type": "error", "error": {"type": "invalid_request_error", "message": said}})


class TestEffort:
    """LLM-16: how much the model thinks. The newer models take no other setting for it."""

    NUMBER: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {"n": {"type": "integer"}},
        "required": ["n"],
    }
    GOOD: ClassVar[Reply] = ANTHROPIC.reply(Answer(text='{"n": 1}'), stream=False)

    @pytest.mark.parametrize("effort", list(Effort))
    def test_it_is_sent_as_the_api_names_it(self, effort: Effort) -> None:
        _result, [sent] = answered(ChatRequest((Message.user("x"),), effort=effort))
        assert sent.json()["output_config"] == {"effort": effort.value}
        assert [level.value for level in Effort] == ["low", "medium", "high", "xhigh", "max"]

    def test_it_stands_beside_a_schema_in_one_field(self) -> None:
        request = ChatRequest((Message.user("x"),), effort=Effort.LOW, output_schema=self.NUMBER)
        _result, [sent] = answered(request, self.GOOD)
        assert sent.json()["output_config"] == {
            "effort": "low",
            "format": {"type": "json_schema", "schema": anthropic_schema(self.NUMBER)},
        }

    @pytest.mark.parametrize("schema", [None, NUMBER], ids=["alone", "beside a schema"])
    @pytest.mark.parametrize(
        "said",
        [
            "output_config.effort 'xhigh' is not supported when thinking is disabled on this model. Use effort 'high' "
            "or below, or enable thinking.",
            "This model does not support the effort parameter.",
            "output_config.effort: Extra inputs are not permitted",
            "output_config.effort: Input should be 'low', 'medium' or 'high'",
        ],
        ids=["as the reference words it", "as a user reported it", "a server's validation", "a level it does not know"],
    )
    def test_a_model_that_refuses_it_is_asked_without_from_then_on(
        self, said: str, schema: dict[str, Any] | None, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An older model has no such setting, or fewer levels. How the answer is asked for otherwise stays."""
        request = ChatRequest((Message.user("x"),), effort=Effort.XHIGH, output_schema=schema)
        with provider_stub(refusing(said), self.GOOD) as stub:
            model = ANTHROPIC.model(stub.url)
            with caplog.at_level(logging.WARNING, logger="app.modules.llm"):
                assert model.complete(request).text == '{"n": 1}'
            model.complete(request)
        first, second, third = stub.bodies
        without = {key: value for key, value in first["output_config"].items() if key != "effort"}
        rest = {key: value for key, value in first.items() if key != "output_config"}
        assert first["output_config"]["effort"] == "xhigh"
        assert second == (rest | {"output_config": without} if without else rest)
        assert third == second  # remembered
        [record] = [r for r in caplog.records if r.getMessage() == "llm_parameter_dropped"]
        assert record.__dict__["parameter"] == "effort"

    def test_an_endpoint_without_the_field_loses_the_effort_before_the_schema(self) -> None:
        """The schema changes how the answer is asked for, and is asked for again the next time; the effort is not."""
        refused = refusing("output_config: Extra inputs are not permitted")
        request = ChatRequest((Message.user("x"),), effort=Effort.LOW, output_schema=self.NUMBER)
        with provider_stub(refused, refused, self.GOOD) as stub:
            model = ANTHROPIC.model(stub.url)
            model.complete(request)
            model.complete(request)
        assert [sorted(body.get("output_config", {})) for body in stub.bodies] == [
            ["effort", "format"],
            ["format"],
            [],
            ["format"],
        ]

    def test_a_refused_schema_leaves_it_as_it_is(self) -> None:
        refused = refusing("output_config.format.schema: it is too complex.")
        request = ChatRequest((Message.user("x"),), effort=Effort.HIGH, output_schema=self.NUMBER)
        _result, [_first, again] = answered(request, refused, self.GOOD)
        assert again.json()["output_config"] == {"effort": "high"}

    @pytest.mark.parametrize(
        ("field", "dropped"),
        [("output_config.effort", "effort"), ("output_config", "effort"), ("output_config.format.schema", "schema")],
    )
    def test_a_refusal_that_names_its_field_is_told_by_the_name(self, field: str, dropped: str) -> None:
        """A gateway may name the field beside the message, which then says little."""
        error = ProviderError(400, param=field, message="Invalid value: effort.")
        assert refused_part(error, frozenset({"effort", "schema"})) == dropped

    @pytest.mark.parametrize(
        "said",
        [
            "messages.0.content: the text 'effort is not supported' is too odd",
            "The word effort is not permitted in this text.",
        ],
        ids=["quoted", "in a sentence"],
    )
    def test_a_refusal_that_only_holds_the_word_is_a_refusal(self, said: str) -> None:
        """It is a word people write, and a refusal may quote them."""
        with provider_stub(refusing(said)) as stub, pytest.raises(ProviderRejectedError):
            ANTHROPIC.model(stub.url).complete(ChatRequest((Message.user("x"),), effort=Effort.LOW))
        assert len(stub.requests) == 1


@pytest.mark.parametrize("foreign", ["call:1", "fc.2", "functions.weather:0"])
def test_an_id_the_api_does_not_take_is_mapped(foreign: str) -> None:
    history = (
        Message.user("x"),
        Message(Role.ASSISTANT, (ToolCall(foreign, "weather", {}), ToolCall("toolu_ok-1", "weather", {}))),
        Message(Role.USER, (ToolResult(foreign, "weather", "a"), ToolResult("toolu_ok-1", "weather", "b"))),
    )
    _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
    calls = ANTHROPIC.calls_sent(sent.json())
    results = ANTHROPIC.results_sent(sent.json())
    mapped = calls[0][0]
    assert re.fullmatch(r"[a-zA-Z0-9_-]+", mapped)
    assert [calls[1][0], results[0][0], results[1][0]] == ["toolu_ok-1", mapped, "toolu_ok-1"]


class TestStructuredOutput:
    """LLM-12: the schema in the form the API takes; what it cannot say is moved where the model reads it."""

    def test_objects_are_closed_and_limits_become_words(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "n": {"type": "integer", "minimum": 1, "maximum": 9, "description": "How many."},
                "tags": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 4},
                "one": {"oneOf": [{"type": "string"}, {"$ref": "#/$defs/City"}]},
                "code": {"type": "string", "minLength": 2, "maxLength": 3},
                "none": {"type": "object", "properties": {}},
            },
            "required": ["n"],
            "$defs": {"City": {"type": "object", "properties": {"name": {"type": "string", "x-extra": 1}}}},
        }
        _result, [sent] = answered(ChatRequest((Message.user("x"),), output_schema=schema))
        assert sent.json()["output_config"] == {
            "format": {
                "type": "json_schema",
                "schema": {
                    "type": "object",
                    "properties": {
                        "n": {"type": "integer", "description": "How many. (minimum: 1, maximum: 9)"},
                        "tags": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "(maxItems: 4, minItems: 2)",
                        },
                        "one": {"anyOf": [{"type": "string"}, {"$ref": "#/$defs/City"}]},
                        "code": {"type": "string", "description": "(minLength: 2, maxLength: 3)"},
                        "none": {"type": "object", "properties": {}, "additionalProperties": False},
                    },
                    "required": ["n"],
                    "$defs": {
                        "City": {
                            "type": "object",
                            "properties": {"name": {"type": "string"}},
                            "additionalProperties": False,
                        }
                    },
                    "additionalProperties": False,
                },
            }
        }
        assert "system" not in sent.json()

    @pytest.mark.parametrize(
        "schema",
        [
            {"type": "object", "properties": {"m": {"type": "object", "additionalProperties": {"type": "string"}}}},
            {"type": "object", "not": {"required": ["a"]}},
            {"type": "object", "properties": {"m": {"type": "object", "additionalProperties": True}}},
            {"type": "object", "properties": {"m": {"type": "object"}}},
            {"type": "object", "properties": {"m": {"type": ["object", "null"]}}},
            {"type": "object", "properties": {"a": {"type": "string"}}, "additionalProperties": True},
            {"type": "object", "properties": {"next": {"$ref": "#"}}},
            {"$ref": "#/$defs/Node", "$defs": {"Node": {"properties": {"next": {"$ref": "#/$defs/Node"}}}}},
            {"type": "object", "properties": {"n": {"$ref": "https://example.com/schema"}}},
        ],
        ids=[
            "a map",
            "not",
            "any object",
            "an object of nothing",
            "or nothing",
            "extra fields",
            "itself",
            "a recursive definition",
            "a reference elsewhere",
        ],
    )
    def test_a_schema_the_api_cannot_say_is_asked_for_in_words(self, schema: dict[str, Any]) -> None:
        assert anthropic_schema(schema) is None
        _result, [sent] = answered(ChatRequest((Message.user("x"),), output_schema=schema))
        assert "output_config" not in sent.json()
        assert "system" not in sent.json()
        assert sent.json()["messages"][-1]["content"][-1] == {"type": "text", "text": json_words(schema)}

    def test_an_answer_the_api_could_not_hold_to_the_schema_runs_no_tool(self) -> None:
        content = [{"type": "tool_use", "id": "toolu_1", "name": "weather", "input": {"city": "T"}}]
        result, _ = answered(
            ChatRequest((Message.user("x"),), tools=TOOLS), answer_with(content, "schema_enforcement_failed")
        )
        assert (result.stop_reason, result.tool_calls, result.message.raw) == (StopReason.OTHER, (), None)

    @pytest.mark.parametrize("written", [[], [{"type": "text", "text": '{"n": '}]], ids=["nothing", "a part of it"])
    def test_an_object_the_api_could_not_hold_to_the_schema_is_asked_for_once_more(
        self, written: list[dict[str, Any]]
    ) -> None:
        """The reference says to discard such an answer, and that sending the request again can succeed."""

        class Count(BaseModel):
            n: int

        discarded = answer_with(written, "schema_enforcement_failed")
        with provider_stub(discarded, ANTHROPIC.reply(Answer(text='{"n": 1}'), stream=False)) as stub:
            service = LanguageModelService(ANTHROPIC.model(stub.url))
            asked = ChatRequest((Message.user("How many?"),))
            assert service.generate_object(Caller(uuid4(), None, "test"), asked, Count) == Count(n=1)
        first, second = stub.bodies
        assert second["output_config"] == first["output_config"]


def test_a_filtered_stream_counts_the_tokens_it_had_reported() -> None:
    events = ANTHROPIC.events(Answer(text="Hello there"))
    chunks = [*events[:5], ANTHROPIC.stream_error("Output blocked by content filtering policy")]
    result, _ = answered(ChatRequest((Message.user("x"),)), Reply(chunks=chunks), stream=True)
    assert (result.stop_reason, result.usage) == (StopReason.REFUSAL, Usage(11, 1, 3))


class TestWhatComesBack:
    THINKING: ClassVar[dict[str, Any]] = {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"}
    CALL: ClassVar[dict[str, Any]] = {
        "type": "tool_use",
        "id": "toolu_1",
        "name": "weather",
        "input": {"city": "Turin"},
    }

    def test_thinking_goes_back_as_it_came(self) -> None:
        """LLM-16: a thinking block and its signature are sent back unchanged while a tool loop goes on."""
        first, _ = answered(
            ChatRequest((Message.user("x"),), tools=TOOLS), answer_with([self.THINKING, self.CALL], "tool_use")
        )
        assert first.message.raw.content == [self.THINKING, self.CALL]
        history = (
            Message.user("x"),
            first.message,
            Message(Role.USER, (ToolResult("toolu_1", "weather", "rain"),)),
        )
        _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
        assert sent.json()["messages"][1] == {"role": "assistant", "content": [self.THINKING, self.CALL]}

    def test_streamed_thinking_is_put_together(self) -> None:
        def event(kind: str, **data: Any) -> bytes:
            return sse({"type": kind, **data}, kind)

        def delta(index: int, kind: str, **data: str) -> bytes:
            return event("content_block_delta", index=index, delta={"type": kind, **data})

        chunks = [
            event("message_start", message={"usage": {"input_tokens": 5, "output_tokens": 1}}),
            event("content_block_start", index=0, content_block={"type": "thinking", "thinking": "", "signature": ""}),
            delta(0, "thinking_delta", thinking="Let me "),
            delta(0, "thinking_delta", thinking="see."),
            delta(0, "signature_delta", signature="c2ln"),
            event("content_block_stop", index=0),
            event("content_block_start", index=1, content_block={**self.CALL, "input": {}}),
            delta(1, "input_json_delta", partial_json='{"city": '),
            delta(1, "input_json_delta", partial_json='"Turin"}'),
            event("content_block_stop", index=1),
            event("something_new", index=1),
            event("message_delta", delta={"stop_reason": "tool_use"}, usage={"output_tokens": 30}),
            event("message_stop"),
        ]
        result, _ = answered(ChatRequest((Message.user("x"),), tools=TOOLS), Reply(chunks=chunks), stream=True)
        assert result.message.raw.content == [
            {"type": "thinking", "thinking": "Let me see.", "signature": "c2ln"},
            self.CALL,
        ]
        assert (result.text, result.usage) == ("", Usage(5, 30))

    def test_what_the_cache_read_and_wrote_is_part_of_the_input(self) -> None:
        usage = {"input_tokens": 5, "cache_creation_input_tokens": 7, "cache_read_input_tokens": 11, "output_tokens": 3}
        result, _ = answered(
            ChatRequest((Message.user("x"),)), answer_with([{"type": "text", "text": "a"}], "end_turn", usage)
        )
        assert result.usage == Usage(23, 3, 11)

    def test_what_the_cache_read_and_wrote_is_counted_in_a_stream_too(self) -> None:
        answer = Answer(text="Hi.", input_tokens=30, cached_tokens=11, output_tokens=3)
        events = ANTHROPIC.events(answer)
        events[0] = events[0].replace(b'"cache_creation_input_tokens": 0', b'"cache_creation_input_tokens": 7')
        result, _ = answered(ChatRequest((Message.user("x"),), tools=TOOLS), Reply(chunks=events), stream=True)
        assert result.usage == Usage(37, 3, 11)

    @pytest.mark.parametrize(
        ("stop", "reason"),
        [
            ("end_turn", StopReason.END),
            ("stop_sequence", StopReason.END),
            ("max_tokens", StopReason.MAX_TOKENS),
            ("model_context_window_exceeded", StopReason.MAX_TOKENS),
            ("refusal", StopReason.REFUSAL),
            ("pause_turn", StopReason.OTHER),
            ("something_new", StopReason.OTHER),
        ],
    )
    def test_every_stop_reason(self, stop: str, reason: StopReason) -> None:
        result, _ = answered(ChatRequest((Message.user("x"),)), answer_with([{"type": "text", "text": "a"}], stop))
        assert result.stop_reason is reason


@pytest.mark.parametrize(
    ("status", "error", "expected"),
    [
        (400, {"message": "You have reached your specified API usage limits."}, BudgetExceededError),
        (400, {"message": "You have reached your specified workspace API usage limits."}, BudgetExceededError),
        (429, {"message": "No.", "details": {"error_code": "enforced_spend_limit_reached"}}, BudgetExceededError),
        (429, {"message": "No.", "details": {"error_code": "contract_spend_limit_reached"}}, BudgetExceededError),
        (400, {"message": "Your credit balance is too low to access the Anthropic API."}, BudgetExceededError),
        (400, {"message": "temperature: may not be set"}, ProviderRejectedError),  # the request carried none
    ],
)
def test_a_spend_limit_is_a_used_up_budget(status: int, error: dict[str, Any], expected: type[DomainError]) -> None:
    body = {"type": "error", "error": {"type": "invalid_request_error", **error}}
    with provider_stub(Reply(status=status, body=body)) as stub, pytest.raises(expected):
        ANTHROPIC.model(stub.url).complete(ChatRequest((Message.user("x"),)))
    assert len(stub.requests) == 1


@pytest.mark.parametrize(
    ("block", "delta", "key"),
    [
        ({"type": "text", "text": ""}, "text_delta", "text"),
        ({"type": "thinking", "thinking": ""}, "thinking_delta", "thinking"),
        ({"type": "thinking", "thinking": ""}, "signature_delta", "signature"),
    ],
    ids=["text", "thinking", "a signature"],
)
def test_putting_a_streamed_answer_together_grows_no_faster_than_the_answer(
    block: dict[str, Any], delta: str, key: str
) -> None:
    """LLM-13: no piece copies what has come of the answer again."""
    piece = {"type": "content_block_delta", "index": 0, "delta": {"type": delta, key: PIECE}}
    events = [
        {"type": "content_block_start", "index": 0, "content_block": block},
        *[piece] * PIECES,
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": "."}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
        {"type": "message_stop"},
    ]
    result = adapted(ANTHROPIC.model("http://127.0.0.1:9"), events)
    assert result.message.raw
    assert result.message.raw.content[0][key] == PIECE * PIECES

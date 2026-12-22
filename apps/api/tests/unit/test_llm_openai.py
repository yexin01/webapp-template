"""What OpenAI's adapter does of its own, against a stub that answers as its API reference shows (LLM-11, LLM-12,
LLM-13, LLM-16). ``test_llm_http.py`` holds what every adapter shares."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from pydantic import BaseModel, Field

from app.kernel.errors import DependencyUnavailableError
from app.modules.llm.adapters.translate import strict_schema
from app.modules.llm.domain import (
    ChatRequest,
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
from tests.llm_stubs import KEY, Answer, OpenAIDialect, Reply, provider_stub, sse

OPENAI = OpenAIDialect()
CITY = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
TOOLS = (ToolSpec("weather", "The weather.", CITY),)
ASK = ChatRequest((Message.user("x"),))


def answered(request: ChatRequest, *replies: Reply, stream: bool = False) -> tuple[Any, list[Any]]:
    """The result of ``request``, and the requests the provider received."""
    with provider_stub(*(replies or (OPENAI.reply(Answer(text="Hi."), stream=stream),))) as stub:
        model = OPENAI.model(stub.url)
        if stream:
            *_, completed = model.stream(request)
            return completed.result, stub.requests
        return model.complete(request), stub.requests


def response(output: list[dict[str, Any]], status: str = "completed", **more: Any) -> dict[str, Any]:
    return {
        "id": "resp_1",
        "status": status,
        "output": output,
        "usage": {"input_tokens": 1, "output_tokens": 1},
        **more,
    }


def test_the_request() -> None:
    conversation = (
        Message.user("Weather in Turin?"),
        Message(Role.ASSISTANT, (TextPart("Looking."), ToolCall("call_1", "weather", {"city": "Turin"}))),
        Message(Role.USER, (ToolResult("call_1", "weather", "no clock", is_error=True), TextPart("Again?"))),
    )
    request = ChatRequest(conversation, system="Be brief.", tools=TOOLS, max_output_tokens=200, temperature=0.1)
    _result, [sent] = answered(request)
    assert (sent.method, sent.path) == ("POST", "/v1/responses")
    assert sent.headers["authorization"] == f"Bearer {KEY}"
    assert sent.json() == {
        "model": "model-x",
        "store": False,  # nothing is kept on their side
        "instructions": "Be brief.",
        "max_output_tokens": 200,
        "temperature": 0.1,
        "input": [
            {"type": "message", "role": "user", "content": "Weather in Turin?"},
            {"type": "message", "role": "assistant", "content": "Looking."},
            {"type": "function_call", "call_id": "call_1", "name": "weather", "arguments": '{"city": "Turin"}'},
            {"type": "function_call_output", "call_id": "call_1", "output": "Error: no clock"},
            {"type": "message", "role": "user", "content": "Again?"},
        ],
        # Left out, OpenAI turns strict mode on by itself, and an optional parameter comes back as null.
        "tools": [
            {"type": "function", "name": "weather", "description": "The weather.", "parameters": CITY, "strict": False}
        ],
        "tool_choice": "auto",
    }


@pytest.mark.parametrize("choice", [ToolChoice.NONE, ToolChoice.REQUIRED])
def test_the_tool_choice(choice: ToolChoice) -> None:
    _result, [sent] = answered(ChatRequest(ASK.messages, tools=TOOLS, tool_choice=choice))
    assert sent.json()["tool_choice"] == choice.value


def test_a_forced_tool_a_model_refuses_is_asked_for_in_words() -> None:
    said = {"message": "tool_choice 'required' is not supported.", "param": "tool_choice"}
    refused = Reply(status=400, body={"error": {"type": "invalid_request_error", **said}})
    request = ChatRequest(ASK.messages, system="Be brief.", tools=TOOLS, tool_choice=ToolChoice.REQUIRED)
    _result, [first, again] = answered(request, refused, OPENAI.reply(Answer(text="Hi."), stream=False))
    assert first.json()["tool_choice"] == "required"
    assert again.json()["tool_choice"] == "auto"
    assert again.json()["instructions"] == "Be brief.\n\nAnswer by calling one of the tools."


@pytest.mark.parametrize(("asked", "sent_as"), [(1, 16), (16, 16), (200, 200)])
def test_no_fewer_tokens_are_asked_for_than_the_api_takes(asked: int, sent_as: int) -> None:
    _result, [sent] = answered(ChatRequest(ASK.messages, max_output_tokens=asked))
    assert sent.json()["max_output_tokens"] == sent_as


def test_a_stream_is_asked_for() -> None:
    _result, [sent] = answered(ASK, stream=True)
    assert (sent.json()["stream"], sent.path) == (True, "/v1/responses")


class TestStructuredOutput:
    """LLM-12: strict where OpenAI's subset takes the schema, and as it is where it does not."""

    def test_a_schema_of_the_subset_is_sent_closed_and_strict(self) -> None:
        _result, [sent] = answered(ChatRequest(ASK.messages, output_schema=CITY))
        assert sent.json()["text"] == {
            "format": {
                "type": "json_schema",
                "name": "answer",
                "strict": True,
                "schema": {**CITY, "additionalProperties": False},
            }
        }

    @pytest.mark.parametrize(
        "schema",
        [
            {"type": "object", "properties": {"a": {"type": "string"}}},  # not every property is required
            {"type": "object", "properties": {"a": {"type": "string", "default": "b"}}, "required": ["a"]},
            {"type": "object", "additionalProperties": {"type": "string"}},
            {"type": "object", "properties": {"m": {"type": "object"}}, "required": ["m"]},
            {"type": "object", "properties": {"m": {"type": ["object", "null"]}}, "required": ["m"]},
            {"type": "array", "items": {"type": "string"}},
            {"anyOf": [CITY]},
        ],
        ids=["optional", "a default", "a map", "any object", "or nothing", "not an object", "anyOf at the root"],
    )
    def test_another_is_sent_as_it_is_and_not_strict(self, schema: dict[str, Any]) -> None:
        assert strict_schema(schema) is None
        _result, [sent] = answered(ChatRequest(ASK.messages, output_schema=schema))
        format_ = sent.json()["text"]["format"]
        assert (format_["strict"], format_["schema"]) == (False, schema)

    def test_a_reference_stands_alone(self) -> None:
        """Strict mode takes nothing beside a ``$ref``, and pydantic writes a described nested model with both."""

        class City(BaseModel):
            name: str

        class Trip(BaseModel):
            start: City = Field(description="Where from.")
            end: City | None = Field(description="Where to, if anywhere.")

        schema = Trip.model_json_schema()
        assert schema["properties"]["start"] == {"$ref": "#/$defs/City", "description": "Where from."}
        _result, [sent] = answered(ChatRequest(ASK.messages, output_schema=schema))
        format_ = sent.json()["text"]["format"]
        assert format_["strict"] is True
        assert format_["schema"]["properties"]["start"] == {"$ref": "#/$defs/City"}
        assert format_["schema"]["properties"]["end"] == {
            "anyOf": [{"$ref": "#/$defs/City"}, {"type": "null"}],
            "description": "Where to, if anywhere.",
        }

    def test_nested_objects_are_closed_too(self) -> None:
        schema = {
            "type": "object",
            "properties": {"all": {"type": "array", "items": {"$ref": "#/$defs/City"}}},
            "required": ["all"],
            "$defs": {"City": CITY},
        }
        strict = strict_schema(schema)
        assert strict is not None
        assert strict["$defs"]["City"]["additionalProperties"] is False


class TestWhatComesBack:
    REASONING: ClassVar[dict[str, Any]] = {
        "type": "reasoning",
        "id": "rs_1",
        "summary": [],
        "encrypted_content": "gAAAAAB-opaque",
    }
    CALL: ClassVar[dict[str, Any]] = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "weather",
        "arguments": '{"city": "Turin"}',
        "status": "completed",
    }

    def test_the_output_items_go_back_as_they_came(self) -> None:
        """LLM-16: with ``store: false`` the reasoning comes encrypted, and goes back with the call it led to."""
        first, _ = answered(ASK, Reply(body=response([self.REASONING, self.CALL])))
        history = (*ASK.messages, first.message, Message(Role.USER, (ToolResult("call_1", "weather", "rain"),)))
        _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
        assert sent.json()["input"][1:] == [
            self.REASONING,
            self.CALL,
            {"type": "function_call_output", "call_id": "call_1", "output": "rain"},
        ]

    def test_the_items_of_a_stream_go_back_as_they_came(self) -> None:
        """Each item is taken whole from the event that ends it, not from the answer's last event."""
        said = {"type": "output_text", "text": "Looking.", "annotations": []}
        message = {"type": "message", "id": "msg_1", "role": "assistant", "phase": "commentary", "content": [said]}

        def event(kind: str, **data: Any) -> bytes:
            return sse({"type": kind, **data}, kind)

        chunks = [
            event("response.output_item.added", output_index=0, item={"type": "reasoning", "id": "rs_1"}),
            event("response.output_item.done", output_index=0, item=self.REASONING),
            event("response.output_text.delta", output_index=1, delta="Looking."),
            event("response.output_item.done", output_index=1, item=message),
            event("response.output_item.done", output_index=2, item=self.CALL),
            event("response.completed", response=response([])),
        ]
        first, _ = answered(ASK, Reply(chunks=chunks), stream=True)
        history = (*ASK.messages, first.message, Message(Role.USER, (ToolResult("call_1", "weather", "rain"),)))
        _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
        assert sent.json()["input"][1:4] == [self.REASONING, message, self.CALL]

    def test_arguments_that_are_no_object_go_back_as_one(self) -> None:
        broken = {**self.CALL, "arguments": "[1]"}
        first, _ = answered(ASK, Reply(body=response([broken])))
        assert (first.tool_calls[0].malformed, dict(first.tool_calls[0].arguments)) == (True, {})
        history = (*ASK.messages, first.message, Message(Role.USER, (ToolResult("call_1", "weather", "?"),)))
        _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
        assert sent.json()["input"][1]["arguments"] == "{}"

    def test_cached_tokens_are_among_the_input(self) -> None:
        usage = {"input_tokens": 9, "input_tokens_details": {"cached_tokens": 4}, "output_tokens": 2}
        result, _ = answered(ASK, Reply(body=response([], usage=usage)))
        assert result.usage == Usage(9, 2, 4)

    def test_an_empty_answer(self) -> None:
        result, _ = answered(ASK, Reply(body=response([])))
        assert (result.message.parts, result.message.raw, result.stop_reason) == ((), None, StopReason.END)

    @pytest.mark.parametrize(
        ("why", "reason"),
        [
            ("max_output_tokens", StopReason.MAX_TOKENS),
            ("content_filter", StopReason.REFUSAL),
            ("max_messages", StopReason.OTHER),
        ],
    )
    def test_why_an_answer_is_incomplete(self, why: str, reason: StopReason) -> None:
        body = response([], "incomplete", incomplete_details={"reason": why})
        result, _ = answered(ASK, Reply(body=body))
        assert result.stop_reason is reason

    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    def test_a_flagged_prompt_is_a_refusal(self, stream: bool) -> None:
        said = "Invalid prompt: your prompt was flagged as potentially violating our usage policy."
        body = {"error": {"type": "invalid_request_error", "code": "invalid_prompt", "message": said}}
        result, _ = answered(ASK, Reply(status=400, body=body), stream=stream)
        assert result.stop_reason is StopReason.REFUSAL

    @pytest.mark.parametrize("code", ["bio_policy", "misalignment_policy_violation", "image_content_policy_violation"])
    def test_each_policy_that_fails_an_answer_is_a_refusal(self, code: str) -> None:
        failed = {
            "type": "response.failed",
            "response": {"status": "failed", "error": {"code": code, "message": "No."}},
        }
        result, _ = answered(ASK, Reply(chunks=[sse(failed, "response.failed")]), stream=True)
        assert result.stop_reason is StopReason.REFUSAL


class TestFailures:
    FAILED: ClassVar[dict[str, Any]] = {"code": "server_error", "message": "The server had an error."}

    @pytest.mark.parametrize(
        "reply",
        [
            Reply(body=response([], "failed", error=FAILED)),
            Reply(body=response([], "in_progress")),
        ],
        ids=["failed", "not finished"],
    )
    def test_a_whole_answer_that_is_none(self, reply: Reply) -> None:
        with provider_stub(reply) as stub, pytest.raises(DependencyUnavailableError):
            OPENAI.model(stub.url).complete(ASK)

    @pytest.mark.parametrize(
        "last",
        [
            {"type": "response.failed", "response": {"status": "failed", "error": FAILED}},
            {"type": "error", "code": "server_error", "message": "The server had an error."},
            {"type": "error", "error": FAILED},
        ],
        ids=["response.failed", "an error event", "an error event with an error"],
    )
    def test_a_stream_that_reports_a_failure(self, last: dict[str, Any]) -> None:
        chunks = [*OPENAI.events(Answer(text="Hello"))[:4], sse(last, last["type"])]
        with provider_stub(Reply(chunks=chunks)) as stub, pytest.raises(DependencyUnavailableError):
            list(OPENAI.model(stub.url).stream(ASK))

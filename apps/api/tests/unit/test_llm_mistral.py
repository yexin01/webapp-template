"""What Mistral's adapter does of its own, against a stub that answers as its API reference shows (LLM-11, LLM-12,
LLM-13, LLM-16). ``test_llm_http.py`` holds what every adapter shares."""

from __future__ import annotations

import json
import re
from typing import Any, ClassVar

import pytest

from app.kernel.errors import BudgetExceededError, DependencyUnavailableError
from app.modules.llm.domain import (
    ChatRequest,
    Message,
    Role,
    StopReason,
    TextDelta,
    TextPart,
    ToolCall,
    ToolChoice,
    ToolResult,
    ToolSpec,
)
from tests.llm_stubs import KEY, Answer, MistralDialect, Reply, provider_stub, sse

MISTRAL = MistralDialect()
CITY = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
TOOLS = (ToolSpec("weather", "The weather.", CITY),)
ASK = ChatRequest((Message.user("x"),))
_ID = re.compile(r"[a-zA-Z0-9]{9}")


def answered(request: ChatRequest, *replies: Reply, stream: bool = False) -> tuple[Any, list[Any]]:
    """The result of ``request``, and the requests the provider received."""
    with provider_stub(*(replies or (MISTRAL.reply(Answer(text="Hi."), stream=stream),))) as stub:
        model = MISTRAL.model(stub.url)
        if stream:
            *_, completed = model.stream(request)
            return completed.result, stub.requests
        return model.complete(request), stub.requests


def choice(message: dict[str, Any], finish: str = "stop") -> dict[str, Any]:
    return {"choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish}]}


def test_the_request() -> None:
    conversation = (
        Message.user("Weather in Turin?"),
        Message(Role.ASSISTANT, (TextPart("Looking."), ToolCall("Ab3defGh9", "weather", {"city": "Turin"}))),
        Message(Role.USER, (ToolResult("Ab3defGh9", "weather", "no clock", is_error=True), TextPart("Again?"))),
    )
    request = ChatRequest(conversation, system="Be brief.", tools=TOOLS, max_output_tokens=200, temperature=0.1)
    _result, [sent] = answered(request)
    assert (sent.method, sent.path) == ("POST", "/v1/chat/completions")
    assert sent.headers["authorization"] == f"Bearer {KEY}"
    assert sent.json() == {
        "model": "model-x",
        "max_tokens": 200,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "Weather in Turin?"},
            {
                "role": "assistant",
                "content": "Looking.",
                "tool_calls": [
                    {
                        "id": "Ab3defGh9",
                        "type": "function",
                        "function": {"name": "weather", "arguments": '{"city": "Turin"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "Ab3defGh9", "name": "weather", "content": "Error: no clock"},
            {"role": "user", "content": "Again?"},
        ],
        "tools": [
            {"type": "function", "function": {"name": "weather", "description": "The weather.", "parameters": CITY}}
        ],
        "tool_choice": "auto",
    }


@pytest.mark.parametrize(("choice_", "sent_as"), [(ToolChoice.NONE, "none"), (ToolChoice.REQUIRED, "any")])
def test_the_tool_choice(choice_: ToolChoice, sent_as: str) -> None:
    _result, [sent] = answered(ChatRequest(ASK.messages, tools=TOOLS, tool_choice=choice_))
    assert sent.json()["tool_choice"] == sent_as


def test_a_stream_is_asked_for_without_stream_options() -> None:
    """Mistral sends the usage in its last chunk unasked."""
    result, [sent] = answered(ASK, stream=True)
    assert sent.json()["stream"] is True
    assert "stream_options" not in sent.json()
    assert result.usage.output_tokens == 7


def test_a_schema_is_the_response_format() -> None:
    _result, [sent] = answered(ChatRequest(ASK.messages, output_schema=CITY))
    assert sent.json()["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "answer", "schema": {**CITY, "additionalProperties": False}, "strict": True},
    }


class TestCallIds:
    """A tool call's ID is nine letters and digits; one made elsewhere is mapped, in the call and in its result."""

    @pytest.mark.parametrize("foreign", ["toolu_01A09q90qw90lq917835lq9", "call_1", "gemini_call_0123456789abcdef"])
    def test_an_id_of_another_form_is_mapped(self, foreign: str) -> None:
        history = (
            *ASK.messages,
            Message(Role.ASSISTANT, (ToolCall(foreign, "weather", {}),)),
            Message(Role.USER, (ToolResult(foreign, "weather", "rain"),)),
        )
        _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
        _asked, turn, tool = sent.json()["messages"]
        mapped = turn["tool_calls"][0]["id"]
        assert _ID.fullmatch(mapped)
        assert tool["tool_call_id"] == mapped

    def test_different_ids_stay_different(self) -> None:
        calls = tuple(ToolCall(f"call_{n}", "weather", {}) for n in range(50))
        history = (*ASK.messages, Message(Role.ASSISTANT, calls), Message.user("y"))
        _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
        assert len({call["id"] for call in sent.json()["messages"][1]["tool_calls"]}) == 50

    def test_a_call_that_came_without_one_gets_one_of_that_form(self) -> None:
        message = {"content": "", "tool_calls": [{"function": {"name": "weather", "arguments": "{}"}}]}
        result, _ = answered(ASK, Reply(body=choice(message, "tool_calls")))
        [call] = result.tool_calls
        assert _ID.fullmatch(call.id)
        assert result.message.raw.content["tool_calls"][0]["id"] == call.id

    def test_an_answer_sent_back_keeps_its_calls_and_results_together(self) -> None:
        """Were its own ID of another form, the call and its result would still be given the same one."""
        call = {"id": "not-nine-long", "function": {"name": "weather", "arguments": "{}"}}
        first, _ = answered(ASK, Reply(body=choice({"tool_calls": [call]}, "tool_calls")))
        results = Message(Role.USER, (ToolResult("not-nine-long", "weather", "rain"),))
        _result, [sent] = answered(ChatRequest((*ASK.messages, first.message, results), tools=TOOLS))
        _asked, turn, tool = sent.json()["messages"]
        assert turn["tool_calls"][0]["id"] == tool["tool_call_id"]
        assert _ID.fullmatch(tool["tool_call_id"])

    def test_arguments_may_come_as_an_object(self) -> None:
        call = {"id": "Ab3defGh9", "function": {"name": "weather", "arguments": {"city": "Turin"}}}
        result, _ = answered(ASK, Reply(body=choice({"tool_calls": [call]}, "tool_calls")))
        assert dict(result.tool_calls[0].arguments) == {"city": "Turin"}


class TestReasoning:
    """A reasoning model's ``content`` is a list, whose thinking is not the answer and goes back with it."""

    THINKING: ClassVar[dict[str, Any]] = {
        "type": "thinking",
        "thinking": [{"type": "text", "text": "Hmm."}],
        "signature": "c2ln",
    }

    def test_a_whole_answer(self) -> None:
        content = [self.THINKING, {"type": "text", "text": "Rain."}]
        first, _ = answered(ASK, Reply(body=choice({"content": content})))
        assert first.text == "Rain."
        _result, [sent] = answered(ChatRequest((*ASK.messages, first.message, Message.user("y"))))
        assert sent.json()["messages"][1] == {"role": "assistant", "content": content}

    def test_a_streamed_answer(self) -> None:
        def chunk(content: Any, finish: str | None = None) -> bytes:
            return sse({"choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}]})

        def thought(text: str, **more: str) -> list[dict[str, Any]]:
            return [{"type": "thinking", "thinking": [{"type": "text", "text": text}], **more}]

        chunks = [
            chunk(thought("Let me ")),
            chunk(thought("see.", signature="c2ln")),
            chunk([{"type": "text", "text": "Ra"}]),
            chunk("in.", "stop"),
            sse("[DONE]"),
        ]
        with provider_stub(Reply(chunks=chunks)) as stub:
            events = list(MISTRAL.model(stub.url).stream(ASK))
        assert [event.text for event in events if isinstance(event, TextDelta)] == ["Ra", "in."]
        assert events[-1].result.message.raw.content["content"] == [
            {"type": "thinking", "thinking": [{"type": "text", "text": "Let me see."}], "signature": "c2ln"},
            {"type": "text", "text": "Rain."},
        ]

    def test_thinking_of_another_type_than_a_list_is_no_failure_of_ours(self) -> None:
        def chunk(content: Any, finish: str | None = None) -> bytes:
            return sse({"choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}]})

        chunks = [
            chunk([{"type": "thinking", "thinking": "oops"}]),
            chunk([{"type": "thinking", "thinking": [{"type": "text", "text": "Hmm."}]}]),
            chunk("Rain.", "stop"),
            sse("[DONE]"),
        ]
        with provider_stub(Reply(chunks=chunks)) as stub:
            *_, completed = MISTRAL.model(stub.url).stream(ASK)
        assert completed.result.text == "Rain."


class TestEndsAndFailures:
    @pytest.mark.parametrize(
        ("finish", "reason"),
        [
            ("stop", StopReason.END),
            ("length", StopReason.MAX_TOKENS),
            ("model_length", StopReason.MAX_TOKENS),
            ("something_new", StopReason.OTHER),
        ],
    )
    def test_every_finish_reason(self, finish: str, reason: StopReason) -> None:
        result, _ = answered(ASK, Reply(body=choice({"content": "a"}, finish)))
        assert result.stop_reason is reason

    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    def test_an_answer_that_ends_in_an_error_is_none(self, stream: bool) -> None:
        if stream:
            chunk = {"choices": [{"index": 0, "delta": {"content": "Ra"}, "finish_reason": "error"}]}
            reply = Reply(chunks=[sse(chunk), sse("[DONE]")])
        else:
            reply = Reply(body=choice({"content": "Ra"}, "error"))
        with provider_stub(reply) as stub:
            model = MISTRAL.model(stub.url)
            with pytest.raises(DependencyUnavailableError):
                list(model.stream(ASK)) if stream else model.complete(ASK)

    def test_a_payment_that_failed_is_a_used_up_budget(self) -> None:
        body = {"object": "error", "message": "Please resolve your last payment failure.", "code": "2302"}
        with provider_stub(Reply(status=402, body=body)) as stub, pytest.raises(BudgetExceededError):
            MISTRAL.model(stub.url).complete(ASK)

    def test_an_error_object_in_a_200_is_an_error(self) -> None:
        body = {"object": "error", "message": "no", "type": "internal_server_error", "code": "3000"}
        with provider_stub(Reply(text=json.dumps(body))) as stub, pytest.raises(DependencyUnavailableError):
            MISTRAL.model(stub.url).complete(ASK)

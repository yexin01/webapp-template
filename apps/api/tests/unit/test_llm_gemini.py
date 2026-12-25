"""What Gemini's adapter does of its own, against a stub that answers as its API reference shows (LLM-11, LLM-12,
LLM-13, LLM-16). ``test_llm_http.py`` holds what every adapter shares."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    ProviderRejectedError,
)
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
from tests.llm_stubs import (
    KEY,
    PIECE,
    PIECES,
    Answer,
    GeminiDialect,
    Reply,
    adapted,
    every_piece_takes_an_hour,
    provider_stub,
    sse,
)

GEMINI = GeminiDialect()
CITY = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
TOOLS = (ToolSpec("weather", "The weather.", CITY),)
ASK = ChatRequest((Message.user("x"),))


def answered(request: ChatRequest, *replies: Reply, stream: bool = False) -> tuple[Any, list[Any]]:
    """The result of ``request``, and the requests the provider received."""
    with provider_stub(*(replies or (GEMINI.reply(Answer(text="Hi."), stream=stream),))) as stub:
        model = GEMINI.model(stub.url)
        if stream:
            *_, completed = model.stream(request)
            return completed.result, stub.requests
        return model.complete(request), stub.requests


def candidate(parts: list[dict[str, Any]], finish: str | None = "STOP", **more: Any) -> dict[str, Any]:
    found: dict[str, Any] = {"content": {"role": "model", "parts": parts}}
    if finish:
        found["finishReason"] = finish
    return {"candidates": [found], **more}


def test_the_request() -> None:
    conversation = (
        Message.user("Weather in Turin?"),
        Message(Role.ASSISTANT, (TextPart("Looking."), ToolCall("abc1", "weather", {"city": "Turin"}))),
        Message(Role.USER, (ToolResult("abc1", "weather", "no clock", is_error=True), TextPart("Again?"))),
    )
    request = ChatRequest(conversation, system="Be brief.", tools=TOOLS, max_output_tokens=200, temperature=0.1)
    _result, [sent] = answered(request)
    assert (sent.method, sent.path) == ("POST", "/v1beta/models/model-x:generateContent")
    assert sent.headers["x-goog-api-key"] == KEY
    assert "authorization" not in sent.headers
    assert sent.json() == {
        "systemInstruction": {"parts": [{"text": "Be brief."}]},
        "generationConfig": {"maxOutputTokens": 200, "temperature": 0.1},
        "contents": [
            {"role": "user", "parts": [{"text": "Weather in Turin?"}]},
            {
                "role": "model",
                "parts": [
                    {"text": "Looking."},
                    {
                        "functionCall": {"name": "weather", "args": {"city": "Turin"}, "id": "abc1"},
                        "thoughtSignature": "skip_thought_signature_validator",
                    },
                ],
            },
            {
                "role": "user",
                "parts": [
                    {"functionResponse": {"name": "weather", "response": {"error": "no clock"}, "id": "abc1"}},
                    {"text": "Again?"},
                ],
            },
        ],
        "tools": [
            {"functionDeclarations": [{"name": "weather", "description": "The weather.", "parametersJsonSchema": CITY}]}
        ],
        "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
    }


@pytest.mark.parametrize(("choice", "mode"), [(ToolChoice.NONE, "NONE"), (ToolChoice.REQUIRED, "ANY")])
def test_the_tool_choice(choice: ToolChoice, mode: str) -> None:
    _result, [sent] = answered(ChatRequest(ASK.messages, tools=TOOLS, tool_choice=choice))
    assert sent.json()["toolConfig"] == {"functionCallingConfig": {"mode": mode}}


def test_a_stream_is_asked_for_as_server_sent_events() -> None:
    _result, [sent] = answered(ASK, stream=True)
    assert sent.path == "/v1beta/models/model-x:streamGenerateContent?alt=sse"


def test_a_schema_is_the_response_format() -> None:
    _result, [sent] = answered(ChatRequest(ASK.messages, output_schema=CITY))
    assert sent.json()["generationConfig"] == {
        "responseFormat": {"text": {"mimeType": "APPLICATION_JSON", "schema": CITY}}
    }


@pytest.mark.parametrize(
    "field", ["generation_config", "generationConfig", "generate_content_request.generation_config"]
)
def test_a_schema_refused_under_the_name_of_all_the_configuration_is_said_in_words(field: str) -> None:
    """Google's usual form names the configuration the field is in, and says which field in its words."""
    said = f"Invalid JSON payload received. Unknown name \"responseFormat\" at '{field}': Cannot find field."
    violations = [{"field": field, "description": said}]
    refused = Reply(
        status=400,
        body={
            "error": {
                "code": 400,
                "status": "INVALID_ARGUMENT",
                "message": said,
                "details": [{"@type": "type.googleapis.com/google.rpc.BadRequest", "fieldViolations": violations}],
            }
        },
    )
    request = ChatRequest(ASK.messages, output_schema=CITY)

    _result, [first, second] = answered(request, refused, GEMINI.reply(Answer(text='{"city": "Turin"}'), stream=False))

    assert "responseFormat" in first.json()["generationConfig"]
    assert "generationConfig" not in second.json()
    assert '"city"' in second.json()["systemInstruction"]["parts"][0]["text"]


class TestCallsWithoutAnId:
    """An ID is made for the application, and Gemini is never told it."""

    NO_ID: ClassVar[list[dict[str, Any]]] = [
        {"functionCall": {"name": "weather", "args": {"city": "Turin"}}, "thoughtSignature": "c2ln"}
    ]

    def test_one_is_made_and_each_call_gets_its_own(self) -> None:
        result, _ = answered(ASK, Reply(body=candidate(self.NO_ID * 2)))
        first, second = result.tool_calls
        assert first.id.startswith("gemini_call_")
        assert first.id != second.id

    def test_it_is_not_sent_back(self) -> None:
        first, _ = answered(ASK, Reply(body=candidate(self.NO_ID)))
        [call] = first.tool_calls
        results = Message(Role.USER, (ToolResult(call.id, "weather", "rain"),))
        _result, [sent] = answered(ChatRequest((*ASK.messages, first.message, results), tools=TOOLS))
        _asked, model, tool = sent.json()["contents"]
        assert model["parts"] == self.NO_ID  # as it came, signature included
        assert tool["parts"] == [{"functionResponse": {"name": "weather", "response": {"output": "rain"}}}]

    def test_a_call_rebuilt_from_parts_is_not_told_it_either(self) -> None:
        history = (
            *ASK.messages,
            Message(Role.ASSISTANT, (ToolCall("gemini_call_0123", "weather", {}),)),
            Message(Role.USER, (ToolResult("gemini_call_0123", "weather", "rain"),)),
        )
        _result, [sent] = answered(ChatRequest(history, tools=TOOLS))
        _asked, model, tool = sent.json()["contents"]
        assert model["parts"][0]["functionCall"] == {"name": "weather", "args": {}}
        assert "id" not in tool["parts"][0]["functionResponse"]


class TestWhatComesBack:
    def test_thoughts_are_kept_but_are_not_the_answer(self) -> None:
        parts = [{"text": "thinking about it", "thought": True}, {"text": "Rain.", "thoughtSignature": "c2ln"}]
        result, _ = answered(ASK, Reply(body=candidate(parts)))
        assert result.text == "Rain."
        assert result.message.raw.content == parts

    def test_streamed_pieces_of_plain_text_are_put_together(self) -> None:
        chunks = [
            sse(candidate([{"text": "thought", "thought": True}], None)),
            sse(candidate([{"text": "Ra"}], None)),
            sse(candidate([{"text": "in."}], None)),
            sse(candidate([{"text": "", "thoughtSignature": "c2ln"}], "STOP")),
        ]
        result, _ = answered(ASK, Reply(chunks=chunks), stream=True)
        assert result.text == "Rain."
        assert result.message.raw.content == [
            {"text": "thought", "thought": True},
            {"text": "Rain."},
            {"text": "", "thoughtSignature": "c2ln"},
        ]

    def test_thoughts_are_billed_as_output(self) -> None:
        usage = {
            "promptTokenCount": 9,
            "cachedContentTokenCount": 4,
            "candidatesTokenCount": 2,
            "thoughtsTokenCount": 5,
        }
        result, _ = answered(ASK, Reply(body=candidate([{"text": "a"}], usageMetadata=usage)))
        assert result.usage == Usage(9, 7, 4)

    @pytest.mark.parametrize(
        ("finish", "reason"),
        [
            ("STOP", StopReason.END),
            ("MAX_TOKENS", StopReason.MAX_TOKENS),
            ("SAFETY", StopReason.REFUSAL),
            ("RECITATION", StopReason.REFUSAL),
            ("PROHIBITED_CONTENT", StopReason.REFUSAL),
            ("MALFORMED_FUNCTION_CALL", StopReason.OTHER),
        ],
    )
    def test_every_finish_reason(self, finish: str, reason: StopReason) -> None:
        result, _ = answered(ASK, Reply(body=candidate([{"text": "a"}], finish)))
        assert result.stop_reason is reason

    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    def test_a_blocked_prompt_is_a_refusal(self, stream: bool) -> None:
        blocked = {"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": {"promptTokenCount": 3}}
        reply = Reply(chunks=[sse(blocked)]) if stream else Reply(body=blocked)
        result, _ = answered(ASK, reply, stream=stream)
        assert (result.stop_reason, result.message.parts) == (StopReason.REFUSAL, ())
        assert result.usage == Usage(3, 0)

    def test_a_filtered_stream_counts_the_tokens_it_had_reported(self) -> None:
        first = {
            **candidate([{"text": "Ra"}], None),
            "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 2},
        }
        chunks = [sse(first), GEMINI.stream_error("Output blocked by content filtering policy")]
        result, _ = answered(ASK, Reply(chunks=chunks), stream=True)
        assert (result.stop_reason, result.text, result.usage) == (StopReason.REFUSAL, "Ra", Usage(9, 2))

    @pytest.mark.parametrize("written", [False, True], ids=["as an event", "as lines"])
    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            ({"code": 503, "status": "UNAVAILABLE"}, DependencyUnavailableError),
            ({"code": 400, "message": "The input token count (9) exceeds the maximum."}, ContextTooLongError),
            (
                {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProject"}]}],
                },
                BudgetExceededError,
            ),
        ],
        ids=["unavailable", "too long", "the day's quota"],
    )
    def test_an_error_inside_a_stream(self, written: bool, error: dict[str, Any], expected: type[DomainError]) -> None:
        last = GEMINI.written_error(error) if written else sse({"error": error})
        chunks = [sse(candidate([{"text": "Ra"}], None)), last]
        with provider_stub(Reply(chunks=chunks)) as stub, pytest.raises(expected):
            list(GEMINI.model(stub.url).stream(ASK))

    def test_a_filter_written_on_lines_of_its_own_keeps_what_was_passed_on(self) -> None:
        first = {**candidate([{"text": "Ra"}], None), "usageMetadata": {"promptTokenCount": 9}}
        written = GEMINI.written_error({"code": 400, "message": "Output blocked by content filtering policy"})
        result, _ = answered(ASK, Reply(chunks=[sse(first), written]), stream=True)
        assert (result.stop_reason, result.text, result.usage) == (StopReason.REFUSAL, "Ra", Usage(9, 0))

    def test_lines_that_say_no_error_are_a_stream_cut_short(self) -> None:
        chunks = [sse(candidate([{"text": "Ra"}], None)), b'{\n  "candidates": []\n}\nand more']
        with provider_stub(Reply(chunks=chunks)) as stub, pytest.raises(DependencyUnavailableError):
            list(GEMINI.model(stub.url).stream(ASK))


@pytest.mark.parametrize(
    ("reason", "code"), [("API_KEY_INVALID", "auth_failed"), ("FIELD_VIOLATION", "invalid_request")]
)
def test_a_wrong_key_is_a_400_that_says_so(reason: str, code: str) -> None:
    info = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason, "domain": "googleapis.com"}
    error = {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid.", "details": [info]}
    with provider_stub(Reply(status=400, body={"error": error})) as stub:
        model = GEMINI.model(stub.url)
        assert model.check().error_code == code
        with pytest.raises(ProviderRejectedError):  # a call says the same either way: an operator has to look
            model.complete(ASK)


def test_the_check_reads_a_400_no_longer_than_its_deadline_allows(monkeypatch: pytest.MonkeyPatch) -> None:
    ended = every_piece_takes_an_hour(monkeypatch)
    # Read whole, it would say that the key is wrong.
    info = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}
    error = {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid.", "details": [info]}
    with provider_stub(Reply(status=400, body={"error": error})) as stub:
        result = GEMINI.model(stub.url).check()
    assert (result.error_code, ended) == ("invalid_request", [])


def limited(*details: dict[str, Any]) -> Reply:
    error = {"code": 429, "message": "Resource has been exhausted.", "status": "RESOURCE_EXHAUSTED"}
    return Reply(status=429, body={"error": {**error, "details": list(details)}})


class TestLimits:
    def test_a_quota_of_the_day_is_a_used_up_budget(self) -> None:
        violation = {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
        failure = {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [violation]}
        with provider_stub(limited(failure)) as stub, pytest.raises(BudgetExceededError):
            GEMINI.model(stub.url).complete(ASK)
        assert len(stub.requests) == 1

    @pytest.mark.parametrize("asked", ["nans", "soon", "2"])
    def test_a_wait_that_is_no_number_of_seconds_is_not_one(self, asked: str) -> None:
        retry = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": asked}
        good = GEMINI.reply(Answer(text="Hi."), stream=False)
        waits: list[float] = []
        with provider_stub(limited(retry), good) as stub:
            GEMINI.model(stub.url, sleep=waits.append).complete(ASK)
        assert waits == [0.5]  # the wait it would have taken without being told

    def test_the_wait_it_asks_for_in_the_error_is_waited(self) -> None:
        violation = {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}
        retry = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "2s"}
        good = GEMINI.reply(Answer(text="Hi."), stream=False)
        waits: list[float] = []
        with provider_stub(limited({"violations": [violation]}, retry), good) as stub:
            assert GEMINI.model(stub.url, sleep=waits.append).complete(ASK).text == "Hi."
        assert waits == [2.0]


def test_putting_a_streamed_answer_together_grows_no_faster_than_the_answer() -> None:
    """LLM-13: the pieces of text that are kept as one are joined once."""
    piece = {"candidates": [{"content": {"parts": [{"text": PIECE}]}}]}
    events = [*[piece] * PIECES, {"candidates": [{"finishReason": "STOP"}]}]
    result = adapted(GEMINI.model("http://127.0.0.1:9"), events)
    assert result.message.raw
    assert result.message.raw.content == [{"text": PIECE * PIECES}]

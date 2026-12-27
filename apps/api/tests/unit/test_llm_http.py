"""What the five adapters share, against a stub on the loopback address: the reader of server-sent events, the
retries, what a refusal becomes, a parameter a model refuses, and the bounds on an answer (LLM-13, LLM-16; LLM-02 and
LLM-03). ``test_llm_<provider>.py`` holds what one provider does differently."""

from __future__ import annotations

import gc
import gzip
import json
import logging
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from email.utils import formatdate
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from pydantic import BaseModel

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    ProviderRejectedError,
)
from app.modules.llm.adapters import CompatibleEmbeddings, OpenAICompatibleProvider
from app.modules.llm.adapters import http as llm_http
from app.modules.llm.adapters.errors import ProviderError, refused_part, verdict_of
from app.modules.llm.adapters.http import (
    MAX_EVENT_BYTES,
    BrokenAnswerError,
    ServerSentEvent,
    server_sent_events,
)
from app.modules.llm.api import Caller, LanguageModelService
from app.modules.llm.domain import (
    EMBEDDING_DIMENSIONS,
    BusyError,
    ChatRequest,
    Completed,
    ContextTooLongError,
    Counted,
    EmbeddingPurpose,
    Message,
    Role,
    StopReason,
    TextDelta,
    ToolCall,
    ToolResult,
    UnansweredError,
)
from app.modules.llm.service import generation
from tests.cpu_budget import within
from tests.deadlines import AMPLE_SECONDS, StandingClock, socket_waits
from tests.llm_stubs import (
    KEY,
    Answer,
    AnthropicDialect,
    CompatibleDialect,
    Dialect,
    GeminiDialect,
    OpenAIDialect,
    Recorded,
    Reply,
    Stub,
    every_piece_takes_an_hour,
    provider_stub,
)
from tests.waiting import wait_until

ANTHROPIC = AnthropicDialect()
OPENAI = OpenAIDialect()
COMPATIBLE = CompatibleDialect()
GEMINI = GeminiDialect()
HELLO = ChatRequest(messages=(Message.user("Hello"),))
GOOD = Reply(body=ANTHROPIC.whole(Answer(text="Hi.")))


def written(record: logging.LogRecord) -> str:
    """All of a log record: the message with any traceback, and every field the call added."""
    return f"{logging.Formatter().format(record)} {vars(record)}"


def events_of(*chunks: bytes, **options: Any) -> list[tuple[str, str]]:
    return [(e.event, e.data) for e in server_sent_events(iter(chunks), **options)]


# How vLLM words an input and an output limit that do not fit together (``serving_engine.py`` of v0.12.0, read
# 2026-12-22).
_VLLM_OVERFLOW = (
    "'max_tokens' or 'max_completion_tokens' is too large: 4096. This model's maximum context length is 8192 tokens"
)
# What Anthropic answers an account without data retention that asks for a model which needs it (its page on data
# retention, read 2026-12-26).
_NO_RETENTION = "In order to access this model, your organization or workspace must have data retention enabled."
# Characters of two, three and four bytes, and an escaped surrogate pair.
_TEXT = '{"text":"h\u00e9 \u6f22 \U0001f600 \\ud83d\\ude00"}'


class TestServerSentEvents:
    STREAM = f"event: delta\ndata: {_TEXT}\n\n: ping\n\ndata: [DONE]\n\n"
    EXPECTED = (("delta", _TEXT), ("", "[DONE]"))

    def test_a_cut_anywhere_gives_the_same_events(self) -> None:
        """LLM-13: the network cuts in the middle of a line, of a UTF-8 character and of an escaped surrogate pair."""
        raw = self.STREAM.encode()
        expected = list(self.EXPECTED)
        for cut in range(len(raw) + 1):
            assert events_of(raw[:cut], raw[cut:]) == expected, cut
        assert events_of(*(raw[i : i + 1] for i in range(len(raw)))) == expected

    @pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
    def test_every_line_end(self, end: str) -> None:
        raw = end.join(["event: a", "data: 1", "data:2", "id: 7", "retry: 9", "", ": keep-alive", "data: 3", "", ""])
        assert events_of(raw.encode()) == [("a", "1\n2"), ("", "3")]
        assert events_of(*(raw.encode()[i : i + 1] for i in range(len(raw)))) == [("a", "1\n2"), ("", "3")]

    def test_an_event_the_stream_ends_inside_is_dropped(self) -> None:
        assert events_of(b"data: 1\n\ndata: 2\n") == [("", "1")]
        assert events_of(b"data: 1\n\ndata: 2") == [("", "1")]

    def test_an_event_without_data_is_none(self) -> None:
        assert events_of(b"event: ping\n\n\n\ndata: 1\n\n") == [("", "1")]

    @pytest.mark.parametrize("chunks", [[b"data: " + b"x" * 200], [b"data: " + b"x" * 40 + b"\n"] * 5])
    def test_an_event_past_the_bound_is_refused(self, chunks: list[bytes]) -> None:
        with pytest.raises(BrokenAnswerError):
            events_of(*chunks, max_event_bytes=100)

    def test_lines_that_are_no_field_come_last_where_they_are_asked_for(self) -> None:
        stream = b'data: 1\n\nid: 7\nretry: 9\n: ping\n{\n  "error": 2\n}'
        events = events_of(stream[:9], stream[9:], keep_other_lines=True)
        assert events == [("", "1"), (llm_http.OTHER_LINES, '{\n  "error": 2\n}\n')]
        assert events_of(stream) == [("", "1")]

    def test_the_lines_that_are_kept_are_bounded(self) -> None:
        with pytest.raises(BrokenAnswerError):
            events_of(*[b"x" * 40 + b"\n"] * 5, max_event_bytes=100, keep_other_lines=True)

    def test_the_events_come_as_the_chunks_do(self) -> None:
        def chunks() -> Iterator[bytes]:
            yield b"data: 1\n\n"
            raise AssertionError("the reader asked for more before it passed the first event on")

        assert next(server_sent_events(chunks())) == ServerSentEvent("", "1")


def refusal(status: int, kind: str = "api_error", message: str = "", **more: Any) -> Reply:
    return Reply(status=status, body={"type": "error", "error": {"type": kind, "message": message, **more}})


def noted(stub: Stub, attempts: int = 1) -> None:
    """Wait until the stub has noted so many requests: it does so on a thread of its own, which can come to it after a
    client with little time has given up."""
    wait_until(lambda: len(stub.requests) >= attempts, f"{attempts} requests reach the provider")


def sleeps_of(*replies: Any, request: ChatRequest = HELLO, **options: Any) -> tuple[Any, list[float], int]:
    """``(what complete returned or raised, the waits, the requests sent)``."""
    waits: list[float] = []
    with provider_stub(*replies) as stub:
        model = ANTHROPIC.model(stub.url, sleep=waits.append, **options)
        try:
            outcome: Any = model.complete(request)
        except DomainError as error:
            outcome = error
        noted(stub, len(waits) + 1)
        return outcome, waits, len(stub.requests)


class TestRetries:
    """LLM-03: at most two, only when the request was surely not run, and within the answer's deadline."""

    @pytest.mark.parametrize("status", [429, 503, 529])
    def test_a_request_that_was_not_run_is_sent_again_with_a_growing_wait(self, status: int) -> None:
        outcome, waits, sent = sleeps_of(refusal(status), refusal(status), GOOD)
        assert (outcome.text, waits, sent) == ("Hi.", [0.5, 1.0], 3)

    def test_there_are_at_most_two_retries(self) -> None:
        outcome, waits, sent = sleeps_of(refusal(429, "rate_limit_error"))
        assert isinstance(outcome, DependencyUnavailableError)
        assert "busy" in outcome.public_message
        assert (len(waits), sent) == (2, 3)

    def test_a_chat_call_that_stays_busy_says_for_how_long_too(self) -> None:
        outcome, _, _ = sleeps_of(Reply(status=429, body={}, headers={"Retry-After": "600"}))
        assert isinstance(outcome, BusyError)
        assert outcome.retry_after_seconds == 600.0
        assert (outcome.status, outcome.code) == (503, "DEPENDENCY_UNAVAILABLE")  # what a caller saw before

    def test_the_providers_retry_after_is_waited_as_given(self) -> None:
        limited = Reply(status=429, body={}, headers={"Retry-After": "3"})
        outcome, waits, sent = sleeps_of(limited, GOOD, answer_timeout_seconds=10.0)
        assert (outcome.text, waits, sent) == ("Hi.", [3.0], 2)

    @pytest.mark.parametrize(
        "headers", [{"Retry-After": "600"}, {"x-should-retry": "false"}], ids=["does not fit", "told not to"]
    )
    def test_a_wait_that_does_not_fit_and_a_provider_that_says_no_end_it(self, headers: dict[str, str]) -> None:
        outcome, waits, sent = sleeps_of(Reply(status=429, body={}, headers=headers), GOOD)
        assert isinstance(outcome, DependencyUnavailableError)
        assert (waits, sent) == ([], 1)

    @pytest.mark.parametrize("stream", [False, True])
    def test_a_compatible_server_says_529_when_it_is_overloaded_too(self, stream: bool) -> None:
        waits: list[float] = []
        with provider_stub(Reply(status=529, body={}), COMPATIBLE.reply(Answer(text="Hi."), stream=stream)) as stub:
            model = COMPATIBLE.model(stub.url, sleep=waits.append)
            if stream:
                list(model.stream(HELLO))
            else:
                assert model.complete(HELLO).text == "Hi."
        assert (len(stub.requests), len(waits)) == (2, 1)

    @pytest.mark.parametrize("status", [500, 502, 504, 408])
    def test_a_failure_that_may_have_run_is_not_sent_again(self, status: int) -> None:
        outcome, waits, sent = sleeps_of(refusal(status), GOOD)
        assert isinstance(outcome, DependencyUnavailableError)
        assert (waits, sent) == ([], 1)

    @pytest.mark.parametrize(
        ("dialect", "status", "error"),
        [
            (ANTHROPIC, 500, {"type": "overloaded_error", "message": "Overloaded"}),
            (GEMINI, 504, {"code": 504, "status": "UNAVAILABLE", "message": "The deadline was exceeded."}),
            (COMPATIBLE, 502, {"type": "service_unavailable_error"}),
            (COMPATIBLE, 500, {"code": "rate_limit_exceeded"}),
            (COMPATIBLE, 408, {"type": "rate_limit_error"}),
        ],
        ids=["overloaded", "unavailable", "service unavailable", "rate limit code", "rate limit type"],
    )
    def test_the_status_alone_says_that_a_request_was_not_run(
        self, dialect: Dialect, status: int, error: dict[str, Any]
    ) -> None:
        """What the body calls the error only chooses it: any other status may have run, and be billed."""
        waits: list[float] = []
        with provider_stub(Reply(status=status, body={"error": error})) as stub:
            model = dialect.model(stub.url, sleep=waits.append)
            with pytest.raises(DependencyUnavailableError):
                model.complete(HELLO)
        assert (waits, len(stub.requests)) == ([], 1)

    def test_a_wait_in_milliseconds_is_preferred_and_a_date_is_waited_for(self) -> None:
        in_ms = Reply(status=429, body={}, headers={"retry-after-ms": "1500", "Retry-After": "9"})
        later = Reply(status=503, body={}, headers={"Retry-After": formatdate(time.time() + 30, usegmt=True)})
        outcome, waits, sent = sleeps_of(in_ms, later, GOOD, answer_timeout_seconds=60.0)
        assert (outcome.text, sent, waits[0]) == ("Hi.", 3, 1.5)
        assert 20.0 <= waits[1] <= 30.0  # a date names whole seconds, and some pass before it is read

    def test_a_date_that_has_passed_is_no_wait(self) -> None:
        past = Reply(status=503, body={}, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})
        outcome, waits, sent = sleeps_of(past, GOOD)
        assert (outcome.text, waits, sent) == ("Hi.", [0.0], 2)

    @pytest.mark.parametrize("value", ["soon", "-5", "nan", "inf"])
    def test_a_wait_that_says_nothing_is_not_followed(self, value: str) -> None:
        limited = Reply(status=429, body={}, headers={"retry-after-ms": value, "Retry-After": value})
        outcome, waits, sent = sleeps_of(limited, GOOD)
        assert (outcome.text, waits, sent) == ("Hi.", [0.5], 2)

    def test_a_connection_that_failed_before_sending_is_retried(self) -> None:
        waits: list[float] = []
        with socket.socket() as closed:  # held, so that no other test's server gets the port
            closed.bind(("127.0.0.1", 0))
            model = ANTHROPIC.model(f"http://127.0.0.1:{closed.getsockname()[1]}", sleep=waits.append)
            with pytest.raises(DependencyUnavailableError):
                model.complete(HELLO)
        assert waits == [0.5, 1.0]

    def test_a_read_that_timed_out_is_never_sent_again(self) -> None:
        def slow(_request: Recorded) -> Reply:
            time.sleep(0.6)
            return GOOD

        outcome, waits, sent = sleeps_of(slow, answer_timeout_seconds=0.2)
        assert isinstance(outcome, DependencyUnavailableError)
        assert (waits, sent) == ([], 1)

    def test_a_stream_that_began_is_never_sent_again(self) -> None:
        """LLM-13: the connection is lost after text arrived."""
        events = ANTHROPIC.events(Answer(text="Hello there"))[:4]
        with provider_stub(Reply(chunks=events, truncated=True), GOOD) as stub:
            seen: list[Any] = []
            stream = ANTHROPIC.model(stub.url).stream(HELLO)
            with pytest.raises(DependencyUnavailableError):
                seen.extend(stream)
        assert any(isinstance(event, TextDelta) for event in seen)
        assert all(isinstance(event, TextDelta | Counted) for event in seen)  # never ``Completed``
        assert len(stub.requests) == 1

    def test_the_whole_stream_shares_one_deadline(self) -> None:
        """Pauses that are each short enough for a read, but together longer than the answer may take."""
        first, *rest = ANTHROPIC.events(Answer(text="Hello there"))
        chunks: list[bytes | float] = [first, 0.2, rest[0], 0.2, rest[1], 0.2, *rest[2:]]
        with provider_stub(Reply(chunks=chunks)) as stub, pytest.raises(DependencyUnavailableError):
            list(ANTHROPIC.model(stub.url, answer_timeout_seconds=0.5).stream(HELLO))


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.WARNING, logger="app.modules.llm")
    return caplog


class TestRefusals:
    """LLM-02: the kernel's errors, never the provider's words, and a log line that names what an operator needs."""

    SECRET = "sk-quoted-by-the-provider and the user's own words"

    @pytest.mark.parametrize(
        ("status", "body", "expected"),
        [
            (401, {"error": {"type": "authentication_error"}}, ProviderRejectedError),
            (403, {"error": {"type": "permission_error"}}, ProviderRejectedError),
            (404, {"error": {"type": "not_found_error", "message": "model: nope"}}, ProviderRejectedError),
            (400, {"error": {"type": "invalid_request_error", "message": "messages: bad"}}, ProviderRejectedError),
            (400, {"error": {"type": "invalid_request_error", "message": _NO_RETENTION}}, ProviderRejectedError),
            (400, {"error": {"message": "prompt is too long: 9 tokens > 5 maximum"}}, ContextTooLongError),
            (400, {"error": {"code": "context_length_exceeded", "message": ""}}, ContextTooLongError),
            (400, {"object": "error", "message": "Prompt too long", "code": "3059"}, ContextTooLongError),
            (400, {"error": "this model's maximum context length is 8 tokens"}, ContextTooLongError),
            (413, {}, ContextTooLongError),
            (
                400,
                {"error": {"message": "The input token count (9) exceeds the maximum allowed."}},
                ContextTooLongError,
            ),
            (400, {"error": {"message": "Prompt contains 9 tokens, too large for model with 8"}}, ContextTooLongError),
            (400, {"error": {"type": "exceed_context_size_error", "message": ""}}, ContextTooLongError),
            (
                400,
                {"error": {"message": f"{_VLLM_OVERFLOW} and your request has 5 input tokens."}},
                ContextTooLongError,
            ),
            (400, {"error": {"message": f'Invalid value: "{_VLLM_OVERFLOW}"'}}, ProviderRejectedError),
            (400, {"error": {"message": "messages.1: 'the prompt is too long' is no name"}}, ProviderRejectedError),
            (400, {"error": {"message": "Invalid value: 'how big is a context window?'"}}, ProviderRejectedError),
            (400, {"error": {"message": "Invalid value: 'what is your usage policy?'"}}, ProviderRejectedError),
            (402, {}, BudgetExceededError),
            (429, {"error": {"type": "insufficient_quota"}}, BudgetExceededError),
            (429, {"error": {"code": "credit_balance_exhausted"}}, BudgetExceededError),
            (500, {"error": {"type": "api_error"}}, DependencyUnavailableError),
            (400, None, ProviderRejectedError),
        ],
    )
    def test_each_refusal_becomes_the_applications_error(
        self, log: pytest.LogCaptureFixture, status: int, body: Any, expected: type[DomainError]
    ) -> None:
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            body["error"].setdefault("message", self.SECRET)
        headers = {"request-id": "req_123"}
        outcome, waits, sent = sleeps_of(Reply(status=status, body=body, headers=headers), GOOD)
        assert type(outcome) is expected
        assert (waits, sent) == ([], 1), "a used-up quota and a refusal are not retried"
        said = outcome.public_message.lower()
        assert not any(name in said for name in ("anthropic", "openai", "gemini", "mistral", "secret", "sk-"))
        [record] = [r for r in log.records if r.message == "llm_call_failed"]
        assert (record.provider, record.action, record.http_status) == ("anthropic", "answer", status)
        assert record.provider_request_id == "req_123"
        line = written(record)
        assert not any(secret in line for secret in (self.SECRET, "model: nope", KEY))

    @pytest.mark.parametrize(
        "said",
        [
            "Output blocked by content filtering policy",
            "Invalid prompt: your prompt was flagged as potentially violating our usage policy.",
            "The response was filtered due to the prompt triggering Azure OpenAI's content management policy.",
            "Your request was rejected as a result of our safety system.",
        ],
    )
    def test_each_documented_filter_message_is_a_refusal(self, said: str) -> None:
        with provider_stub(Reply(status=400, body={"error": {"message": said}})) as stub:
            assert OPENAI.model(stub.url).complete(HELLO).stop_reason is StopReason.REFUSAL

    def test_a_refusal_never_reads_what_the_request_said(self) -> None:
        """A server may quote the request back in its list of problems. Nothing is made of those words: no parameter
        is left out, and the error is neither a length nor a filter."""
        quoted = "temperature is not supported. prompt is too long. usage policy. safety system."
        problem = {"loc": ["body", "messages", 0, "content"], "msg": "Field required", "input": quoted}
        request = ChatRequest(messages=HELLO.messages, temperature=0.2)
        with (
            provider_stub(Reply(status=422, body={"detail": [problem]}), GOOD) as stub,
            pytest.raises(ProviderRejectedError),
        ):
            COMPATIBLE.model(stub.url).complete(request)
        assert len(stub.requests) == 1

    def test_a_log_line_takes_only_a_bounded_name_from_the_provider(self, log: pytest.LogCaptureFixture) -> None:
        body = {"error": {"type": "x" * 65, "code": "has spaces\nand a second line"}}
        sleeps_of(Reply(status=500, body=body))
        [record] = [r for r in log.records if r.message == "llm_call_failed"]
        assert record.error_type == "unknown"

    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    def test_a_request_a_content_filter_refused_is_a_refusal_not_a_failure(self, stream: bool) -> None:
        body = {"error": {"type": "invalid_request_error", "message": "Output blocked by content filtering policy"}}
        with provider_stub(Reply(status=400, body=body)) as stub:
            model = ANTHROPIC.model(stub.url)
            if stream:
                [completed] = list(model.stream(HELLO))
                result = completed.result
            else:
                result = model.complete(HELLO)
        assert (result.stop_reason, result.message.parts, result.message.raw) == (StopReason.REFUSAL, (), None)
        assert len(stub.requests) == 1

    def test_a_stream_is_refused_when_it_is_asked_for_not_when_it_is_read(self) -> None:
        with provider_stub(refusal(401)) as stub, pytest.raises(ProviderRejectedError):
            ANTHROPIC.model(stub.url).stream(HELLO)

    def test_an_error_after_text_fails_the_stream(self, log: pytest.LogCaptureFixture) -> None:
        error = b'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}\n\n'
        events = ANTHROPIC.events(Answer(text="Hello there"))[:4]
        with provider_stub(Reply(chunks=[*events, error])) as stub:
            seen: list[Any] = []
            stream = ANTHROPIC.model(stub.url).stream(HELLO)
            with pytest.raises(DependencyUnavailableError):
                seen.extend(stream)
        assert seen
        assert not any(isinstance(event, Completed) for event in seen)
        assert len(stub.requests) == 1
        [record] = [r for r in log.records if r.message == "llm_call_failed"]
        assert (record.action, record.error_type) == ("stream", "overloaded_error")

    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    def test_a_200_that_is_no_answer_is_a_failure(self, stream: bool) -> None:
        reply = Reply(chunks=[b"data: <html>\n\n"]) if stream else Reply(text="<html>proxy login</html>")
        with provider_stub(reply) as stub:
            model = ANTHROPIC.model(stub.url)
            with pytest.raises(DependencyUnavailableError):
                list(model.stream(HELLO)) if stream else model.complete(HELLO)

    def test_a_redirect_is_refused_and_never_followed(self) -> None:
        """LLM-16: following one could carry the key to another host."""
        with provider_stub(GOOD) as elsewhere:
            moved = Reply(status=307, body={}, headers={"Location": f"{elsewhere.url}/v1/messages"})
            with provider_stub(moved) as stub, pytest.raises(ProviderRejectedError):
                ANTHROPIC.model(stub.url).complete(HELLO)
        assert (len(stub.requests), elsewhere.requests) == (1, [])


class TestBounds:
    def test_an_answer_larger_than_the_bound_is_refused(
        self, monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(llm_http, "MAX_ANSWER_BYTES", 100)
        for stream in (False, True):
            with provider_stub(ANTHROPIC.reply(Answer(text="a" * 500), stream=stream)) as stub:
                model = ANTHROPIC.model(stub.url)
                with pytest.raises(DependencyUnavailableError):
                    list(model.stream(HELLO)) if stream else model.complete(HELLO)
        assert [r.error_type for r in log.records] == ["too_large", "too_large"]

    def test_no_compression_is_asked_for(self) -> None:
        with provider_stub(GOOD) as stub:
            model = ANTHROPIC.model(stub.url)
            model.complete(HELLO)
            model.check()
        assert [request.headers["accept-encoding"] for request in stub.requests] == ["identity", "identity"]

    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    def test_a_compressed_answer_is_never_decompressed(self, stream: bool, log: pytest.LogCaptureFixture) -> None:
        """A small compressed answer can grow past any bound before the bound counts it. Decompressed, this one would
        be a good answer, so the failure shows that it was not."""
        answer = Answer(text="Hi.")
        raw = b"".join(ANTHROPIC.events(answer)) if stream else json.dumps(ANTHROPIC.whole(answer)).encode()
        reply = Reply(chunks=[gzip.compress(raw)], headers={"Content-Encoding": "gzip"})
        with provider_stub(reply) as stub:
            model = ANTHROPIC.model(stub.url)
            with pytest.raises(DependencyUnavailableError):
                list(model.stream(HELLO)) if stream else model.complete(HELLO)
        assert [r.error_type for r in log.records] == ["encoded"]
        assert len(stub.requests) == 1

    def test_a_compressed_refusal_is_told_by_its_status_alone(self) -> None:
        body = gzip.compress(json.dumps({"error": {"message": "prompt is too long"}}).encode())
        reply = Reply(status=400, chunks=[body], headers={"Content-Encoding": "gzip"})
        outcome, _waits, _sent = sleeps_of(reply)
        assert type(outcome) is ProviderRejectedError  # not ContextTooLongError: the body was not read

    def test_a_compressed_list_of_models_is_not_read(self) -> None:
        listed = gzip.compress(json.dumps({"data": [{"id": "model-x"}]}).encode())
        replies = (Reply(status=404, body={}), Reply(chunks=[listed], headers={"Content-Encoding": "gzip"}))
        with provider_stub(*replies) as stub:
            result = COMPATIBLE.model(stub.url).check()
        assert (result.ok, result.error_code, len(stub.requests)) == (False, "invalid_request", 2)


def unsupported(parameter: str, message: str = "") -> Reply:
    said = message or f"Unsupported parameter: '{parameter}' is not supported with this model."
    return Reply(status=400, body={"error": {"type": "invalid_request_error", "message": said, "param": parameter}})


def held_back(seconds: float, reply: Reply) -> Callable[[Recorded], Reply]:
    """``reply`` once ``seconds`` have passed: not even its status has arrived until then."""

    def answer(_: Recorded) -> Reply:
        time.sleep(seconds)
        return reply

    return answer


class TestALostAnswer:
    """A call that was sent and whose answer did not come may have run and be billed: it is an ``UnansweredError``,
    which is what has it counted (LLM-15). The superclass, which callers see, would not be."""

    @pytest.mark.parametrize("stream", [False, True], ids=["complete", "stream"])
    @pytest.mark.parametrize("dialect", [OPENAI, ANTHROPIC, COMPATIBLE], ids=lambda dialect: dialect.name)
    @pytest.mark.parametrize("loss", ["nothing comes", "it breaks off", "it stalls", "it closes without an answer"])
    def test_it_is_unanswered_and_not_sent_again(self, dialect: Dialect, loss: str, stream: bool) -> None:
        answer = Answer(text="Hello there")
        whole = dialect.reply(answer, stream=stream)
        first = dialect.events(answer)[0] if stream else b'{"id": '
        reply = {
            "nothing comes": held_back(1.0, whole),
            "it breaks off": Reply(chunks=[first], truncated=True) if stream else replace(whole, truncated=True),
            "it stalls": Reply(chunks=[first, 1.0]),
            "it closes without an answer": Reply(hang_up=True),
        }[loss]
        # A connection that closes waits for nothing, so it is given time enough to be sent again, were it to be.
        waits = {} if loss == "it closes without an answer" else {"answer_timeout_seconds": 0.4}
        with provider_stub(reply) as stub:
            model = dialect.model(stub.url, **waits)
            with pytest.raises(UnansweredError):
                list(model.stream(HELLO)) if stream else model.complete(HELLO)
            noted(stub)
            assert len(stub.requests) == 1


class TestTheDeadline:
    """LLM-03: one deadline over a call, its retries included."""

    def test_a_refusal_that_arrives_slowly_is_read_no_further(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ended = every_piece_takes_an_hour(monkeypatch)
        # Read whole, it would say that the request is too long for the model.
        told = {"error": {"type": "invalid_request_error", "message": "prompt is too long: 9 tokens > 8 maximum"}}
        outcome, waits, sent = sleeps_of(Reply(status=400, body=told), GOOD, answer_timeout_seconds=AMPLE_SECONDS)
        assert type(outcome) is ProviderRejectedError  # the status still says what happened
        assert (waits, sent, ended) == ([], 1, [])

    def test_a_list_of_models_that_arrives_slowly_is_read_no_further(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ended = every_piece_takes_an_hour(monkeypatch)
        listed = Reply(body={"data": [{"id": "model-x"}]})  # read whole, it names the model
        with provider_stub(Reply(status=404, body={}), listed) as stub:
            result = COMPATIBLE.model(stub.url).check()
        assert (result.ok, len(stub.requests), ended) == (False, 2, [])

    def test_nothing_is_retried_once_the_deadline_has_passed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A wait that took longer than it was asked to, as on a loaded machine."""
        now = [0.0]
        monkeypatch.setattr(llm_http, "time", SimpleNamespace(monotonic=lambda: now[0]))

        def overslept(_seconds: float) -> None:
            now[0] += 100

        with provider_stub(refusal(429), GOOD) as stub:
            model = ANTHROPIC.model(stub.url, sleep=overslept)
            with pytest.raises(DependencyUnavailableError):
                model.complete(HELLO)
        assert len(stub.requests) == 1

    def test_no_parameter_is_left_out_of_a_request_past_the_deadline(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now, sends = [0.0], []
        monkeypatch.setattr(llm_http, "time", SimpleNamespace(monotonic=lambda: now[0]))
        recognise = llm_http.refused_part

        def late(*args: Any) -> str | None:
            now[0] += 100
            return recognise(*args)

        monkeypatch.setattr(llm_http, "refused_part", late)
        with provider_stub(unsupported("temperature"), GOOD) as stub:
            model = ANTHROPIC.model(stub.url)
            send = model._send
            monkeypatch.setattr(model, "_send", lambda *args: (sends.append(args), send(*args))[1])
            with pytest.raises(DependencyUnavailableError):
                model.complete(ChatRequest(messages=HELLO.messages, temperature=0.2))
        assert len(sends) == 1

    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    @pytest.mark.parametrize(
        ("configured", "given"),
        [(30.0, 0.3), (0.3, 30.0), (0.3, None)],
        ids=["the caller's", "the configured one caps a longer one", "left out"],
    )
    def test_a_call_ends_at_the_shorter_of_the_two_limits(
        self, stream: bool, configured: float, given: float | None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def late(_request: Recorded) -> Reply:
            time.sleep(3)
            return ANTHROPIC.reply(Answer(text="Hi."), stream=stream)

        request = replace(HELLO, timeout_seconds=given)
        with provider_stub(late) as stub:
            model = ANTHROPIC.model(stub.url, answer_timeout_seconds=configured)
            waits = socket_waits(monkeypatch)
            with pytest.raises(DependencyUnavailableError):
                list(model.stream(request)) if stream else model.complete(request)
            noted(stub)
        assert waits
        assert max(waits) <= 0.3 + 1e-6  # no connect, write or read was allowed longer
        assert len(stub.requests) == 1

    @pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])
    @pytest.mark.parametrize("given", [0, -1.0, float("-inf")])
    def test_a_call_with_no_time_left_is_not_sent(self, stream: bool, given: float) -> None:
        with provider_stub(GOOD) as stub:
            model = ANTHROPIC.model(stub.url)
            with pytest.raises(DependencyUnavailableError):
                model.stream(replace(HELLO, timeout_seconds=given)) if stream else model.complete(
                    replace(HELLO, timeout_seconds=given)
                )
        assert stub.requests == []

    def test_a_wait_that_does_not_fit_the_callers_time_is_not_waited(self) -> None:
        busy = Reply(status=429, headers={"retry-after": "5"}, body={})
        request = replace(HELLO, timeout_seconds=2.0)
        outcome, waits, sent = sleeps_of(busy, GOOD, request=request, answer_timeout_seconds=30.0)
        assert isinstance(outcome, DependencyUnavailableError)
        assert (waits, sent) == ([], 1)

    def test_the_second_question_for_an_object_has_only_the_time_that_is_left(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A stub that answers each question in time by itself, and the second one too late for both together, by a
        clock that only the stub moves."""

        class City(BaseModel):
            name: str

        clock = StandingClock()
        monkeypatch.setattr(llm_http, "time", clock)
        monkeypatch.setattr(generation, "time", clock)

        def first(_request: Recorded) -> Reply:
            clock.advance(AMPLE_SECONDS - 10)
            return ANTHROPIC.reply(Answer(text="no"), stream=False)

        def second(_request: Recorded) -> Reply:
            clock.advance(20)
            return ANTHROPIC.reply(Answer(text='{"name": "Rome"}'), stream=False)

        with provider_stub(first, second) as stub:
            service = LanguageModelService(ANTHROPIC.model(stub.url))
            asked = replace(HELLO, timeout_seconds=AMPLE_SECONDS)
            with pytest.raises(DependencyUnavailableError):
                service.generate_object(Caller(uuid4(), None, "test"), asked, City)
        assert len(stub.requests) == 2


class TestAParameterAModelRefuses:
    """The request is sent again without it: once, and, for what belongs to the model, for as long as it runs."""

    def test_temperature_is_left_out_and_stays_left_out(self) -> None:
        request = ChatRequest(messages=HELLO.messages, temperature=0.2)
        good = OPENAI.reply(Answer(text="Hi."), stream=False)
        waits: list[float] = []
        with provider_stub(unsupported("temperature"), good) as stub:
            model = OPENAI.model(stub.url, sleep=waits.append)
            assert model.complete(request).text == "Hi."
            assert model.complete(request).text == "Hi."
        assert ["temperature" in body for body in stub.bodies] == [True, False, False]
        assert waits == [], "sending it again is no retry: the refused request was not run"

    def test_it_is_left_out_of_a_stream_too(self) -> None:
        request = ChatRequest(messages=HELLO.messages, temperature=0.2)
        with provider_stub(unsupported("temperature"), OPENAI.reply(Answer(text="Hi."), stream=True)) as stub:
            *_, completed = OPENAI.model(stub.url).stream(request)
        assert completed.result.text == "Hi."
        assert ["temperature" in body for body in stub.bodies] == [True, False]

    def test_a_provider_that_goes_on_refusing_ends_it(self) -> None:
        with provider_stub(unsupported("temperature")) as stub, pytest.raises(ProviderRejectedError):
            OPENAI.model(stub.url).complete(ChatRequest(messages=HELLO.messages, temperature=0.2))
        assert len(stub.requests) == 2

    def test_a_refusal_about_something_the_request_did_not_carry_is_a_refusal(self) -> None:
        with provider_stub(unsupported("temperature")) as stub, pytest.raises(ProviderRejectedError):
            OPENAI.model(stub.url).complete(HELLO)
        assert len(stub.requests) == 1

    def test_a_server_that_wants_the_newer_name_of_the_token_limit_gets_it(self) -> None:
        request = ChatRequest(messages=HELLO.messages, max_output_tokens=50)
        refused = unsupported("max_tokens", "'max_tokens' is not supported. Use 'max_completion_tokens' instead.")
        with provider_stub(refused, COMPATIBLE.reply(Answer(text="Hi."), stream=False)) as stub:
            model = COMPATIBLE.model(stub.url)
            model.complete(request)
            model.complete(request)
        assert [("max_tokens" in b, "max_completion_tokens" in b) for b in stub.bodies] == [
            (True, False),
            (False, True),
            (False, True),
        ]

    def test_a_server_that_takes_no_stream_options_is_asked_without(self) -> None:
        refused = unsupported("stream_options", "Extra inputs are not permitted: stream_options")
        with provider_stub(refused, COMPATIBLE.reply(Answer(text="Hi."), stream=True)) as stub:
            list(COMPATIBLE.model(stub.url).stream(HELLO))
        assert ["stream_options" in body for body in stub.bodies] == [True, False]

    def test_a_schema_is_said_in_words_for_that_request_only(self) -> None:
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
        request = ChatRequest(messages=HELLO.messages, output_schema=schema)
        good = OPENAI.reply(Answer(text='{"n": 1}'), stream=False)
        with provider_stub(unsupported("text.format", "Invalid schema for response_format"), good) as stub:
            model = OPENAI.model(stub.url)
            model.complete(request)
            model.complete(request)
        first, second, third = stub.bodies
        assert OPENAI.schema_sent(second) is None
        assert '"integer"' in second["instructions"]
        assert None not in (OPENAI.schema_sent(first), OPENAI.schema_sent(third))

    @pytest.mark.parametrize(
        "said",
        [
            "output_config.format.schema: The compiled grammar is too large.",
            "response_format: a schema may be nested at most 5 levels.",
        ],
        ids=["too large", "too deep"],
    )
    def test_a_schema_refused_for_its_size_is_said_in_words(self, said: str) -> None:
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
        request = ChatRequest(messages=HELLO.messages, output_schema=schema)
        good = OPENAI.reply(Answer(text='{"n": 1}'), stream=False)
        with provider_stub(Reply(status=400, body={"error": {"message": said}}), good) as stub:
            OPENAI.model(stub.url).complete(request)
        first, second = stub.bodies
        assert OPENAI.schema_sent(first) is not None
        assert OPENAI.schema_sent(second) is None

    @pytest.mark.parametrize(
        ("said", "param"),
        [
            ("temperature: Input should be less than or equal to 1", ""),
            ("Invalid value for 'temperature': it must be between 0 and 1, and more is not supported.", "temperature"),
            ("temperature 1.5 is not supported: it must be between 0 and 1.", ""),
            ("temperature: Field required", ""),
            ("messages.0.content: the text 'temperature is not supported' is too odd", ""),
            ("temperature is not supported", "messages"),  # the provider says which part it means
            ("temperature greater than 1 is not supported.", ""),
            ("temperature 1.5 is not allowed, it must be in [0, 1].", "temperature"),
        ],
        ids=[
            "out of range",
            "range by param",
            "range and words",
            "another fault",
            "quoted",
            "another part",
            "greater than",
            "an interval",
        ],
    )
    def test_nothing_is_left_out_for_another_fault(self, said: str, param: str) -> None:
        refused = Reply(status=400, body={"error": {"type": "invalid_request_error", "message": said, "param": param}})
        request = ChatRequest(messages=HELLO.messages, temperature=0.2)
        good = OPENAI.reply(Answer(text="Hi."), stream=False)
        with provider_stub(refused, good) as stub:
            model = OPENAI.model(stub.url)
            with pytest.raises(ProviderRejectedError):
                model.complete(request)
            model.complete(request)
        assert ["temperature" in body for body in stub.bodies] == [True, True]

    @pytest.mark.parametrize(
        "body",
        [
            {"error": {"message": "temperature is not supported with this model."}},
            {"error": {"message": "`temperature` is deprecated for this model."}},
            {"error": {"message": "`temperature` may only be set to 1 when thinking is enabled."}},
            {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model."}},
            {"error": {"message": "This model does not support temperature."}},
            {"error": {"message": "No.", "code": "unsupported_value", "param": "temperature"}},
            {"detail": [{"loc": ["body", "temperature"], "msg": "Extra inputs are not permitted"}]},
            {
                "error": {
                    "message": "Request contains an invalid argument.",
                    "details": [
                        {
                            "fieldViolations": [
                                {"field": "generation_config.temperature", "description": "Not supported here."}
                            ]
                        }
                    ],
                }
            },
        ],
        ids=["words", "deprecated", "only one value", "parameter first", "the model", "a code", "a list", "Google"],
    )
    def test_each_way_of_saying_a_parameter_is_not_taken(self, body: dict[str, Any]) -> None:
        request = ChatRequest(messages=HELLO.messages, temperature=0.2)
        good = OPENAI.reply(Answer(text="Hi."), stream=False)
        with provider_stub(Reply(status=400, body=body), good) as stub:
            assert OPENAI.model(stub.url).complete(request).text == "Hi."
        assert ["temperature" in sent for sent in stub.bodies] == [True, False]

    def test_a_parameter_is_remembered_only_once_the_request_without_it_was_answered(self) -> None:
        request = ChatRequest(messages=HELLO.messages, temperature=0.2)
        good = OPENAI.reply(Answer(text="Hi."), stream=False)
        with provider_stub(unsupported("temperature"), Reply(status=500, body={}), good) as stub:
            model = OPENAI.model(stub.url)
            with pytest.raises(DependencyUnavailableError):
                model.complete(request)
            model.complete(request)
        assert ["temperature" in body for body in stub.bodies] == [True, False, True]

    def test_each_part_left_out_writes_one_log_line(self, log: pytest.LogCaptureFixture) -> None:
        request = ChatRequest(messages=HELLO.messages, temperature=0.2, max_output_tokens=50)
        replies = (
            unsupported("temperature"),
            unsupported("max_tokens", "'max_tokens' is not supported. Use 'max_completion_tokens' instead."),
            COMPATIBLE.reply(Answer(text="Hi."), stream=False),
        )
        with provider_stub(*replies) as stub:
            model = COMPATIBLE.model(stub.url)
            model.complete(request)
            model.complete(request)  # both are remembered: nothing more is left out, or written
        dropped = [r for r in log.records if r.message == "llm_parameter_dropped"]
        assert [(r.provider, r.model, r.parameter) for r in dropped] == [
            ("openai_compatible", "model-x", "temperature"),
            ("openai_compatible", "model-x", "max_tokens"),
        ]
        assert "not supported" not in "".join(map(written, dropped))

    def test_a_token_limit_that_is_out_of_range_keeps_its_name(self) -> None:
        said = "'max_tokens' or 'max_completion_tokens' is too large: 100000. This model supports at most 16384."
        request = ChatRequest(messages=HELLO.messages, max_output_tokens=100_000)
        with provider_stub(unsupported("max_tokens", said)) as stub, pytest.raises(ProviderRejectedError):
            COMPATIBLE.model(stub.url).complete(request)
        assert len(stub.requests) == 1


class TestStreams:
    def test_closing_closes_the_connection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """LLM-13: read to the end, closed early, closed before reading, or dropped without either."""
        with provider_stub(ANTHROPIC.reply(Answer(text="Hello there"), stream=True)) as stub:
            model = ANTHROPIC.model(stub.url)
            responses: list[Any] = []
            send = model._client.send

            def spy(*args: Any, **kwargs: Any) -> Any:
                responses.append(send(*args, **kwargs))
                return responses[-1]

            monkeypatch.setattr(model._client, "send", spy)
            list(model.stream(HELLO))
            early = model.stream(HELLO)
            next(early)
            early.close()
            unread = model.stream(HELLO)
            unread.close()
            assert list(unread) == []
            dropped = model.stream(HELLO)
            del dropped
            gc.collect()
        assert [response.is_closed for response in responses] == [True, True, True, True]

    def test_text_is_passed_on_before_the_answer_ends(self) -> None:
        events = ANTHROPIC.events(Answer(text="Hello there"))
        release, sent_the_rest = threading.Event(), threading.Event()

        def hold_the_rest() -> None:
            release.wait(30)
            sent_the_rest.set()

        with provider_stub(Reply(chunks=[*events[:4], hold_the_rest, *events[4:]])) as stub:
            stream = ANTHROPIC.model(stub.url).stream(HELLO)
            try:
                assert next(event for event in stream if not isinstance(event, Counted)) == TextDelta("Hel")
                assert not sent_the_rest.is_set()  # it arrived while the rest was held back
            finally:
                release.set()
                stream.close()

    def test_half_a_tool_result_character_is_still_sent(self) -> None:
        """A tool may return half a surrogate pair, which UTF-8 cannot hold: it is written as an escape."""
        history = (
            Message.user("Look."),
            Message(Role.ASSISTANT, (ToolCall("toolu_1", "look", {}),)),
            Message(Role.USER, (ToolResult("toolu_1", "look", "cut \ud800 here"),)),
        )
        with provider_stub(GOOD) as stub:
            ANTHROPIC.model(stub.url).complete(ChatRequest(messages=history))
        assert ANTHROPIC.results_sent(stub.bodies[0]) == [("toolu_1", "cut \ud800 here")]


@pytest.mark.parametrize(
    "mark", ["a", ":", " ", "\u0301"], ids=["one character", "colons", "spaces", "combining marks"]
)
def test_reading_a_long_line_that_arrives_in_pieces_grows_no_faster_than_the_line(mark: str) -> None:
    """LLM-02: no piece of a line copies what has come of it again."""
    filling = mark.encode()
    line = b"data: " + filling * ((MAX_EVENT_BYTES - 6) // len(filling))
    pieces = [line[at : at + 512] for at in range(0, len(line), 512)]
    [event] = within(1.0, lambda: list(server_sent_events([*pieces, b"\n\n"])))
    assert len(event.data.encode()) == len(line) - len(b"data: ")


@pytest.mark.parametrize(
    "message",
    [
        "unsupported parameter" + " " * 65536 + "x",
        "unsupported parameter:" + " " * 65536 + "x",
        "temperature" + "a" * 65536,
        "temperature " + "\u0301" * 65536,
        "this model " + "model " * 10_000,
        "prompt contains " + "1" * 65536,
        "'max_tokens' or 'max_completion_tokens' is too large: " + "1" * 65536,
        "this model's maximum context length is 1 tokens " + "(1 in the " * 6_000,
        " " * 65536,
    ],
    ids=[
        "spaces",
        "spaces after a colon",
        "one word",
        "combining marks",
        "one word again",
        "a number",
        "a number again",
        "brackets",
        "only spaces",
    ],
)
def test_reading_a_refusal_grows_no_faster_than_its_message(message: str) -> None:
    """LLM-02: the words of the largest refusal that is read are matched in a time that grows as they do."""
    error = ProviderError(400, message=message)
    carried = frozenset({"temperature", "tool_choice", "max_tokens", "stream_options", "schema"})

    def read() -> None:
        verdict_of(error)
        refused_part(error, carried)

    within(1.0, read)


@pytest.mark.parametrize(
    "address", ["http://models.example.com/v1", "http://10.0.0.1:8000", "http://localhost.example.com"]
)
def test_an_adapter_sends_no_key_in_the_clear_to_another_machine(address: str) -> None:
    """The settings of an application refuse such an address; an adapter refuses it too, for one that has its own."""
    for adapter in (OpenAICompatibleProvider, CompatibleEmbeddings):
        with pytest.raises(ValueError, match="https"):
            adapter(model="model-x", timeout_seconds=1.0, api_key=KEY, base_url=address)


@pytest.mark.parametrize("address", ["http://localhost:1", "http://127.1.2.3:1", "http://[::1]:1", "https://a.example"])
def test_an_adapter_may_be_given_this_machine_without_tls(address: str) -> None:
    OpenAICompatibleProvider(model="model-x", timeout_seconds=1.0, base_url=address).close()


def test_nothing_for_this_machine_goes_through_the_environments_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """LLM-16: an ``http`` address is this machine's. Through a proxy the key, the prompt and the texts to embed would
    leave it in clear text."""
    vectors = {"data": [{"index": 0, "embedding": [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)}]}

    def answer(sent: Recorded) -> Reply:
        if sent.path.endswith("/chat/completions"):
            return COMPATIBLE.reply(Answer(text="Hi."), stream=False)
        return Reply(body=vectors if sent.path.endswith("/embeddings") else {"id": "model-x"})

    with provider_stub(answer) as proxy, provider_stub(answer) as own:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, proxy.url)
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        model = COMPATIBLE.model(f"{own.url}/v1", model="model-x")
        assert model.check().ok
        model.complete(HELLO)
        embedder = CompatibleEmbeddings(
            model="model-x",
            api_key=KEY,
            base_url=f"{own.url}/v1",
            timeout_seconds=AMPLE_SECONDS,
            answer_timeout_seconds=AMPLE_SECONDS,
        )
        embedder.embed(["A text of a user's."], EmbeddingPurpose.DOCUMENT)
    assert (len(own.requests), proxy.requests) == (3, [])


@pytest.mark.parametrize(
    ("address", "read"),
    [("https://models.internal.example", True), ("HTTPS://models.internal.example", True), ("http://[::1]:1", False)],
)
def test_only_an_https_address_reads_the_environments_proxy(address: str, read: bool) -> None:
    """An ``https`` address keeps the operator's proxy, which can only tunnel it."""
    model = OpenAICompatibleProvider(model="model-x", timeout_seconds=1.0, base_url=address)
    assert model._client.trust_env is read
    model.close()

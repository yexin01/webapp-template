"""What the five adapters share, against a stub on the loopback address: the reader of server-sent events, the
retries, what a refusal becomes, a parameter a model refuses, and the bounds on an answer (LLM-13, LLM-16; LLM-02 and
LLM-03). ``test_llm_<provider>.py`` holds what one provider does differently."""

from __future__ import annotations

import gc
import gzip
import json
import logging
import socket
import time
from collections.abc import Iterator
from email.utils import formatdate
from types import SimpleNamespace
from typing import Any

import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    ProviderRejectedError,
)
from app.kernel.infrastructure.observability import JsonFormatter
from app.modules.llm.adapters import http as llm_http
from app.modules.llm.adapters.http import BrokenAnswerError, ServerSentEvent, server_sent_events
from app.modules.llm.domain import (
    ChatRequest,
    Completed,
    ContextTooLongError,
    Message,
    Role,
    StopReason,
    TextDelta,
    ToolCall,
    ToolResult,
)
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
    provider_stub,
)

ANTHROPIC = AnthropicDialect()
OPENAI = OpenAIDialect()
COMPATIBLE = CompatibleDialect()
GEMINI = GeminiDialect()
HELLO = ChatRequest(messages=(Message.user("Hello"),))
GOOD = Reply(body=ANTHROPIC.whole(Answer(text="Hi.")))


def events_of(*chunks: bytes, **options: Any) -> list[tuple[str, str]]:
    return [(e.event, e.data) for e in server_sent_events(iter(chunks), **options)]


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

    def test_the_events_come_as_the_chunks_do(self) -> None:
        def chunks() -> Iterator[bytes]:
            yield b"data: 1\n\n"
            raise AssertionError("the reader asked for more before it passed the first event on")

        assert next(server_sent_events(chunks())) == ServerSentEvent("", "1")


def refusal(status: int, kind: str = "api_error", message: str = "", **more: Any) -> Reply:
    return Reply(status=status, body={"type": "error", "error": {"type": kind, "message": message, **more}})


def sleeps_of(*replies: Any, request: ChatRequest = HELLO, **options: Any) -> tuple[Any, list[float], int]:
    """``(what complete returned or raised, the waits, the requests sent)``."""
    waits: list[float] = []
    with provider_stub(*replies) as stub:
        model = ANTHROPIC.model(stub.url, sleep=waits.append, **options)
        try:
            outcome: Any = model.complete(request)
        except DomainError as error:
            outcome = error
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
            (COMPATIBLE, 529, {}),  # Anthropic's status, from a server that is not Anthropic
        ],
        ids=["overloaded", "unavailable", "service unavailable", "rate limit code", "rate limit type", "529"],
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
        later = Reply(status=503, body={}, headers={"Retry-After": formatdate(time.time() + 4, usegmt=True)})
        outcome, waits, sent = sleeps_of(in_ms, later, GOOD, answer_timeout_seconds=10.0)
        assert (outcome.text, sent, waits[0]) == ("Hi.", 3, 1.5)
        assert 2.0 <= waits[1] <= 4.0  # a date names whole seconds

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
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            port = closed.getsockname()[1]
        waits: list[float] = []
        model = ANTHROPIC.model(f"http://127.0.0.1:{port}", sleep=waits.append)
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
        assert seen
        assert all(isinstance(event, TextDelta) for event in seen)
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
            (400, {"error": {"message": "prompt is too long: 9 tokens > 5 maximum"}}, ContextTooLongError),
            (400, {"error": {"code": "context_length_exceeded", "message": ""}}, ContextTooLongError),
            (400, {"object": "error", "message": "Prompt too long", "code": "3059"}, ContextTooLongError),
            (400, {"error": "this model's maximum context length is 8 tokens"}, ContextTooLongError),
            (413, {}, ContextTooLongError),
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
        line = JsonFormatter().format(record)
        assert not any(secret in line for secret in (self.SECRET, "model: nope", KEY))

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


def dripped(start: bytes, end: bytes) -> list[bytes | float]:
    """A body of eight pauses, each short enough for one read, and two seconds together."""
    return [start, *[piece for _ in range(8) for piece in (0.25, b" ")], end]


class TestTheDeadline:
    """LLM-03: one deadline over a call, its retries included."""

    def test_a_refusal_that_arrives_slowly_is_read_no_further(self) -> None:
        started = time.monotonic()
        outcome, waits, sent = sleeps_of(
            Reply(status=400, chunks=dripped(b'{"error":', b"{}}")), GOOD, answer_timeout_seconds=0.5
        )
        assert time.monotonic() - started < 1.5
        assert type(outcome) is ProviderRejectedError  # the status still says what happened
        assert (waits, sent) == ([], 1)

    def test_a_list_of_models_that_arrives_slowly_is_read_no_further(self) -> None:
        listed = Reply(chunks=dripped(b'{"data": [', b'{"id": "model-x"}]}'))
        with provider_stub(Reply(status=404, body={}), listed) as stub:
            started = time.monotonic()
            result = COMPATIBLE.model(stub.url, timeout_seconds=0.5).check()
            assert time.monotonic() - started < 1.5
        assert (result.ok, len(stub.requests)) == (False, 2)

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
        with provider_stub(Reply(chunks=[*events[:4], 2.0, *events[4:]])) as stub:
            started = time.monotonic()
            stream = ANTHROPIC.model(stub.url).stream(HELLO)
            assert next(stream) == TextDelta("Hel")
            assert time.monotonic() - started < 1.5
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

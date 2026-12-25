"""The LLM providers' adapters: retries within the check's own timeout, the request ID a failed check logs, what
each provider receives on the wire, and the clients the container closes."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.kernel.errors import ProviderRejectedError
from app.kernel.infrastructure.observability import JsonFormatter
from app.modules.llm.adapters import AnthropicProvider, MockLLMProvider, OpenAICompatibleProvider, OpenAIProvider
from app.modules.llm.adapters import check as llm_adapters
from app.modules.llm.domain import ChatRequest, Message
from app.modules.llm.module import _provider, build_llm
from tests.conftest import make_settings


class TestLLMProviders:
    def make(self, cls: Any, handler: Any, timeout: float = 30.0, **options: Any) -> Any:
        """A provider whose client answers through ``handler``. It waits for nothing, and its delays are the exact
        exponential ones unless ``options`` say otherwise (``jitter=None`` keeps the provider's own jitter)."""
        options = {"sleep": lambda _s: None, "jitter": lambda delay: delay, **options}
        if options["jitter"] is None:
            del options["jitter"]
        provider = cls(api_key="sk-test-key-not-real-000", model="model-x", timeout_seconds=timeout, **options)
        provider._client = httpx.Client(base_url="https://llm.invalid", transport=httpx.MockTransport(handler))
        return provider

    @pytest.mark.parametrize("cls", [AnthropicProvider, OpenAIProvider])
    def test_success_uses_model_metadata_endpoint(self, cls: Any) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.path)
            return httpx.Response(200, json={"id": "model-x"})

        result = self.make(cls, handler).check()
        assert result.ok
        assert seen == ["/v1/models/model-x"]

    def test_auth_failure_is_not_retried(self) -> None:
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(401)

        result = self.make(AnthropicProvider, handler).check()
        assert not result.ok
        assert result.error_code == "auth_failed"
        assert calls == 1

    @pytest.mark.parametrize(
        ("response", "calls", "error"),
        [
            # Retried only with retry guidance short enough to honour (LLM-03).
            (lambda: httpx.Response(503, headers={"retry-after": "1"}), 3, "unavailable"),
            (lambda: httpx.Response(429, headers={"retry-after": "2"}), 3, "rate_limited"),
            (lambda: httpx.Response(429, headers={"retry-after": "60"}), 1, "rate_limited"),
            (lambda: httpx.Response(503), 1, "unavailable"),
            (lambda: httpx.Response(500), 1, "unavailable"),
            (lambda: httpx.Response(404), 1, "invalid_request"),
            # Retry-After takes ASCII digits only: other digits are no guidance, never an error.
            (lambda: httpx.Response(429, headers=[(b"retry-after", b"\xb2")]), 1, "rate_limited"),
            (lambda: httpx.Response(503, headers=[(b"retry-after", "\u0663".encode())]), 1, "unavailable"),
            # A date is guidance too: one that has passed asks for no wait.
            (lambda: httpx.Response(429, headers={"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"}), 3, "rate_limited"),
            (lambda: httpx.Response(429, headers={"retry-after": "Fri, 01 Jan 2100 00:00:00 GMT"}), 1, "rate_limited"),
        ],
    )
    def test_retries_only_with_retry_guidance(self, response: Any, calls: int, error: str) -> None:
        seen = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal seen
            seen += 1
            return response()

        result = self.make(OpenAIProvider, handler).check()
        assert (seen, result.error_code) == (calls, error)

    def test_retries_fit_inside_the_checks_own_timeout(self) -> None:
        """LLM-03: a retry whose wait cannot fit in LLM_TIMEOUT_SECONDS is not made."""
        timeouts: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"]["read"])
            return httpx.Response(429, headers={"retry-after": "2"})

        result = self.make(OpenAIProvider, handler, timeout=1.0).check()
        assert (len(timeouts), result.error_code) == (1, "rate_limited")  # a 2 s wait cannot fit in 1 s
        assert all(t <= 1.0 for t in timeouts)

    def test_a_retry_gets_only_what_is_left_of_the_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """LLM-03: attempts share LLM_TIMEOUT_SECONDS, so a late retry cannot run a full timeout past it."""
        now = [1_000.0]
        monkeypatch.setattr(llm_adapters, "time", SimpleNamespace(monotonic=lambda: now[0]))
        timeouts: list[dict[str, float]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"])
            if len(timeouts) == 1:
                now[0] += 25.0  # the first attempt used 25 s of the 30 s budget
                return httpx.Response(503, headers={"retry-after": "1"})
            return httpx.Response(200)

        def sleep(seconds: float) -> None:
            now[0] += seconds

        provider = OpenAIProvider(
            api_key="sk-test-key-not-real-000", model="model-x", timeout_seconds=30.0, sleep=sleep, jitter=lambda d: d
        )
        provider._client = httpx.Client(base_url="https://llm.invalid", transport=httpx.MockTransport(handler))
        assert provider.check().ok
        left = 30.0 - 25.0 - 1.0
        assert [t["read"] for t in timeouts] == [pytest.approx(30.0), pytest.approx(left)]
        assert all(timeouts[1][phase] == pytest.approx(left) for phase in ("write", "pool"))
        assert [t["connect"] for t in timeouts] == [3.0, 3.0]  # one address may take no more of what is left

    def test_connecting_to_one_address_has_a_bound_of_its_own(self) -> None:
        """LLM-03: a name's addresses are tried one after another, so a silent one leaves time for the next: in a
        check, in a compatible server's list of models, and in a call for an answer."""
        connects: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            connects.append(request.extensions["timeout"]["connect"])
            return httpx.Response(404 if request.method == "GET" else 401, stream=httpx.ByteStream(b""))

        openai = self.make(OpenAIProvider, handler)
        assert openai.check().error_code == "invalid_request"
        compatible = self.make(OpenAICompatibleProvider, handler, base_url="https://llm.invalid/v1")
        assert compatible.check().error_code == "invalid_request"
        with pytest.raises(ProviderRejectedError):
            openai.complete(ChatRequest(messages=(Message.user("hi"),)))
        assert connects == [3.0, 3.0, 3.0, 3.0]

    def test_the_response_body_is_never_read(self) -> None:
        """A slow or endless body cannot hold the check: only the status and headers matter."""

        class EndlessBody(httpx.SyncByteStream):
            def __iter__(self) -> Any:
                raise AssertionError("the body was read")

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=EndlessBody())

        assert self.make(AnthropicProvider, handler).check().ok

    def test_connection_failures_before_sending_are_retried(self) -> None:
        seen = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal seen
            seen += 1
            raise httpx.ConnectError("refused", request=request)

        assert self.make(AnthropicProvider, handler).check().error_code == "unavailable"
        assert seen == 3

    def test_timeout_normalized_and_never_retried(self) -> None:
        """A read timeout may mean the provider accepted the request."""
        seen = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal seen
            seen += 1
            raise httpx.ReadTimeout("slow", request=request)

        assert self.make(AnthropicProvider, handler).check().error_code == "timeout"
        assert seen == 1

    @staticmethod
    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    @staticmethod
    def connect_timed_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no answer to the connection", request=request)

    @pytest.mark.parametrize(
        ("failure", "error"),
        [("refused", "unavailable"), ("connect_timed_out", "timeout")],
        ids=["a refused connection", "a connection that timed out"],
    )
    @pytest.mark.parametrize("cls", [AnthropicProvider, OpenAIProvider])
    def test_the_default_backoff_has_jitter_between_half_and_all_of_the_exponential_delay(
        self, cls: Any, failure: str, error: str
    ) -> None:
        """Spec 15.3: exponential backoff with jitter, for both failures that are retried without the provider's
        guidance (nothing was sent). The exponential delay stays the upper bound, so the deadline logic and the
        longest wait are where they were."""
        waits: list[float] = []
        provider = self.make(cls, getattr(self, failure), sleep=waits.append, jitter=None)
        for _ in range(40):
            assert provider.check().error_code == error
        first, second = waits[0::2], waits[1::2]  # two retries a check
        assert len(first) == len(second) == 40
        assert all(0.25 <= wait <= 0.5 for wait in first)
        assert all(0.5 <= wait <= 1.0 for wait in second)
        assert len(set(first)) > 1  # spread, not one fixed delay

    def test_the_jitter_is_applied_to_the_exponential_delay_and_never_to_the_providers_own_retry_after(self) -> None:
        def halved(delay: float) -> float:
            return delay / 2

        guided: list[float] = []
        provider = self.make(
            OpenAIProvider,
            lambda request: httpx.Response(503, headers={"retry-after": "1"}),
            sleep=guided.append,
            jitter=halved,
        )
        assert provider.check().error_code == "unavailable"
        assert guided == [1.0, 1.0]  # the provider's own guidance, as given

        exponential: list[float] = []
        assert self.make(OpenAIProvider, self.refused, sleep=exponential.append, jitter=halved).check().ok is False
        assert exponential == [0.25, 0.5]

    @pytest.mark.parametrize("cls", [AnthropicProvider, OpenAIProvider])
    def test_close_closes_the_http_client(self, cls: Any) -> None:
        provider = self.make(cls, lambda request: httpx.Response(200))
        assert not provider._client.is_closed
        provider.close()
        assert provider._client.is_closed

    @staticmethod
    def failed_record(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
        [record] = [r for r in caplog.records if r.getMessage() == "llm_check_failed"]
        return record

    @pytest.mark.parametrize(
        ("cls", "header"),
        [(AnthropicProvider, "request-id"), (OpenAIProvider, "x-request-id")],
        ids=["anthropic", "openai"],
    )
    def test_a_failed_check_logs_the_request_id_the_provider_gave(
        self, cls: Any, header: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Its support asks for it. Each provider's own header: a class attribute, not a guess."""
        with caplog.at_level(logging.WARNING):
            result = self.make(
                cls, lambda request: httpx.Response(401, headers={header: "req_011CSdemo-Request.01"})
            ).check()
        assert result.error_code == "auth_failed"
        record = self.failed_record(caplog)
        assert record.provider_request_id == "req_011CSdemo-Request.01"  # type: ignore[attr-defined]
        line = json.loads(JsonFormatter().format(record))
        assert (line["msg"], line["provider"], line["error_code"]) == ("llm_check_failed", cls.name, "auth_failed")
        assert line["provider_request_id"] == "req_011CSdemo-Request.01"

    @pytest.mark.parametrize(
        ("cls", "header"),
        [(AnthropicProvider, "x-request-id"), (OpenAIProvider, "request-id")],
        ids=["anthropic reads no x-request-id", "openai reads no request-id"],
    )
    def test_a_request_id_in_the_other_providers_header_is_not_read(
        self, cls: Any, header: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            self.make(cls, lambda request: httpx.Response(401, headers={header: "req_other"})).check()
        assert "provider_request_id" not in vars(self.failed_record(caplog))

    def test_a_response_without_a_request_id_leaves_the_key_out(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            self.make(AnthropicProvider, lambda request: httpx.Response(401)).check()
        assert "provider_request_id" not in vars(self.failed_record(caplog))

    def test_a_failure_with_no_response_leaves_the_key_out(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            self.make(AnthropicProvider, self.refused).check()
        assert "provider_request_id" not in vars(self.failed_record(caplog))

    def test_the_request_id_is_that_of_the_attempt_the_error_code_describes(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        answers = iter(
            [
                httpx.Response(503, headers={"retry-after": "1", "request-id": "req_first"}),
                httpx.Response(503, headers={"retry-after": "1", "request-id": "req_second"}),
                httpx.Response(503, headers={"request-id": "req_last"}),
            ]
        )
        with caplog.at_level(logging.WARNING):
            assert self.make(AnthropicProvider, lambda request: next(answers)).check().error_code == "unavailable"
        assert self.failed_record(caplog).provider_request_id == "req_last"  # type: ignore[attr-defined]

    def test_an_earlier_attempts_request_id_is_not_put_on_a_later_failure_that_had_no_response(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(503, headers={"retry-after": "1", "request-id": "req_first"})
            raise httpx.ConnectError("refused", request=request)

        with caplog.at_level(logging.WARNING):
            assert self.make(AnthropicProvider, handler).check().error_code == "unavailable"
        assert calls == 3
        assert "provider_request_id" not in vars(self.failed_record(caplog))  # req_first is another request's

    @pytest.mark.parametrize(
        ("value", "logged"),
        [
            ("r" * 128, True),
            ("r" * 129, False),  # at most 128 characters
            ("req \x07", False),  # a control character
            ("req_\u00e9", False),  # not ASCII
            ("", False),
        ],
        ids=["128 characters", "129 characters", "control character", "not ASCII", "empty"],
    )
    def test_the_request_id_is_logged_only_when_it_is_printable_ascii_of_at_most_128_characters(
        self, value: str, logged: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            self.make(
                AnthropicProvider, lambda request: httpx.Response(401, headers=[(b"request-id", value.encode())])
            ).check()
        record = vars(self.failed_record(caplog))
        assert record.get("provider_request_id") == (value if logged else None)


LLM_KEY = "llm-key-not-real-" + "k" * 12


@pytest.fixture
def llm_wire(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Every request a provider sends. The provider is built through its own constructor, so its real base URL and
    headers are used; only the transport underneath is replaced, so nothing reaches the network."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"id": "model-x"})

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(handler)))
    return sent


class TestLLMProvidersOnTheWire:
    def test_anthropic_sends_its_key_and_api_version_to_its_own_host(self, llm_wire: list[httpx.Request]) -> None:
        provider = AnthropicProvider(api_key=LLM_KEY, model="model-x", timeout_seconds=30.0)
        assert provider.check().ok
        [request] = llm_wire
        assert (request.method, str(request.url)) == ("GET", "https://api.anthropic.com/v1/models/model-x")
        assert request.headers["x-api-key"] == LLM_KEY
        assert request.headers["anthropic-version"] == "2023-06-01"
        assert "authorization" not in request.headers

    def test_openai_sends_its_key_as_a_bearer_token_to_its_own_host(self, llm_wire: list[httpx.Request]) -> None:
        provider = OpenAIProvider(api_key=LLM_KEY, model="model-x", timeout_seconds=30.0)
        assert provider.check().ok
        [request] = llm_wire
        assert (request.method, str(request.url)) == ("GET", "https://api.openai.com/v1/models/model-x")
        assert request.headers["authorization"] == f"Bearer {LLM_KEY}"
        assert "x-api-key" not in request.headers
        assert "anthropic-version" not in request.headers

    @pytest.mark.parametrize(
        ("provider", "host", "auth_header", "expected"),
        [
            ("anthropic", "api.anthropic.com", "x-api-key", LLM_KEY),
            ("openai", "api.openai.com", "authorization", f"Bearer {LLM_KEY}"),
        ],
        ids=["anthropic", "openai"],
    )
    def test_llm_provider_chooses_the_adapter_and_the_settings_reach_the_wire(
        self, llm_wire: list[httpx.Request], provider: str, host: str, auth_header: str, expected: str
    ) -> None:
        """LLM_PROVIDER, LLM_API_KEY and LLM_MODEL, from the settings to the request the provider receives."""
        settings = make_settings(llm_mode="sandbox", llm_provider=provider, llm_api_key=LLM_KEY, llm_model="model-y")
        chosen = _provider(settings)
        assert chosen is not None
        assert chosen.name == provider
        assert chosen.check().model == "model-y"
        [request] = llm_wire
        assert (request.url.host, request.url.path) == (host, "/v1/models/model-y")
        assert request.headers[auth_header] == expected


class TestLLMClosers:
    """A provider that holds an HTTP client is closed with the container, as Clerk's is."""

    @staticmethod
    def build(settings: Any, **overrides: Any) -> Any:
        # Only handed on to the services and the routes: nothing here reads the database.
        kernel = SimpleNamespace(
            rate_limiter=None,
            analytics=None,
            store=None,
            clock=None,
            transactions=lambda repository: None,
            request_transaction=lambda: None,
        )
        auth = SimpleNamespace(personal=lambda: None, authenticate=lambda: None)
        return build_llm(settings, kernel, auth, overrides, lambda ctx: True)

    @pytest.mark.parametrize("name", ["anthropic", "openai"])
    def test_an_http_providers_client_is_closed_by_the_container(self, name: str) -> None:
        module = self.build(make_settings(llm_mode="sandbox", llm_provider=name, llm_api_key=LLM_KEY, llm_model="m"))
        provider = module.service._provider
        assert provider.name == name
        embeddings = module.embeddings._model  # OpenAI offers them, Anthropic does not
        held = [provider] if embeddings is None else [provider, embeddings]
        assert module.contribution.closers == [client.close for client in held]
        for closer in module.contribution.closers:
            closer()
        assert all(client._client.is_closed for client in held)

    @pytest.mark.parametrize(
        "settings",
        [make_settings(llm_mode="mock"), make_settings(llm_mode="disabled")],
        ids=["mock", "disabled"],
    )
    def test_the_mock_and_a_disabled_provider_hold_nothing_to_close(self, settings: Any) -> None:
        assert self.build(settings).contribution.closers == []

    def test_a_provider_a_test_hands_in_is_closed_only_when_it_holds_a_client(self) -> None:
        settings = make_settings(llm_mode="sandbox", llm_api_key=LLM_KEY, llm_model="m")
        http = AnthropicProvider(api_key=LLM_KEY, model="m", timeout_seconds=30.0)
        assert self.build(settings, llm_provider=http).contribution.closers == [http.close]
        http.close()
        assert self.build(settings, llm_provider=MockLLMProvider()).contribution.closers == []
        assert self.build(settings, llm_provider=None).contribution.closers == []

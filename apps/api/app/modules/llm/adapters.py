"""LLM provider adapters (spec §10).

The connectivity check retrieves the configured model's metadata. This proves
the key, network path, and model ID are valid without generating tokens, so
the check itself is not billed. Only the status line and headers are read,
never the body. Attempts share the timeout: each one gets what is left of it
(for connecting, sending, and each read), and a retry happens only if its
wait fits. It retries at most twice, and only when the provider provably did
not accept the request (LLM-03): the connection failed before anything was
sent, or a ``429``/``503`` came with retry guidance short enough to honour.
With no guidance the wait is exponential, spread by jitter (spec §15.3); the
provider's own guidance is waited as given.
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Callable

import httpx

from app.modules.llm.domain import LLMCheckResult

logger = logging.getLogger(__name__)

_MAX_RETRIES = 2
_MAX_BACKOFF_SECONDS = 5.0
# A provider's request ID, as far as a log line quotes it: printable ASCII, at most 128 characters.
_REQUEST_ID = re.compile(r"[\x20-\x7e]{1,128}")
# Not a secret: the system's source needs no seed, and a retry's spread has no use for a reproducible one.
_RANDOM = random.SystemRandom()


def _normalize_status(status: int) -> str:
    """Map an HTTP status to the normalized codes of LLM-02."""
    if status in (401, 403):
        return "auth_failed"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "unavailable"
    return "invalid_request"  # including 404: the configured model does not exist


def _equal_jitter(delay: float) -> float:
    """Between half of ``delay`` and all of it, so the exponential delay stays the upper bound and the deadline
    logic does not move."""
    return _RANDOM.uniform(delay / 2, delay)


def _request_id(response: httpx.Response, header: str) -> str | None:
    """The provider's own ID for this request, which its support asks for: bounded, so that a header cannot put
    anything else into a log line."""
    value = response.headers.get(header, "")
    return value if _REQUEST_ID.fullmatch(value) else None


def _retry_delay(response: httpx.Response) -> float | None:
    """The provider's own retry guidance, if it is short enough to wait for."""
    if response.status_code not in (429, 503):
        return None
    retry_after = response.headers.get("retry-after", "")
    # Delay-seconds are ASCII digits; ``isdigit`` alone also accepts superscripts that ``float`` rejects.
    if not (retry_after.isascii() and retry_after.isdigit()) or float(retry_after) > _MAX_BACKOFF_SECONDS:
        return None
    return float(retry_after)


class HttpModelCheck:
    name = "http"
    # The response header that carries the provider's own request ID: each provider names its own.
    request_id_header = ""

    def __init__(
        self,
        *,
        model: str,
        timeout_seconds: float,
        base_url: str,
        headers: dict[str, str],
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = _equal_jitter,
    ) -> None:
        self._model = model
        self._timeout = timeout_seconds
        self._sleep = sleep
        self._jitter = jitter
        self._client = httpx.Client(base_url=base_url, headers=headers, timeout=timeout_seconds)

    def close(self) -> None:
        self._client.close()

    def _path(self) -> str:
        raise NotImplementedError

    def _backoff(self, attempt: int) -> float:
        """The wait before a retry when the provider gave no guidance: exponential, with jitter."""
        return self._jitter(min(0.5 * 2**attempt, _MAX_BACKOFF_SECONDS))

    def check(self) -> LLMCheckResult:
        started = time.monotonic()
        deadline = started + self._timeout
        error = "unavailable"
        request_id: str | None = None
        for attempt in range(_MAX_RETRIES + 1):
            delay: float | None = None
            request_id = None  # only what the attempt that decides ``error`` was answered with
            try:
                remaining = max(deadline - time.monotonic(), 0.001)
                with self._client.stream("GET", self._path(), timeout=remaining) as response:
                    status, guidance = response.status_code, _retry_delay(response)
                    request_id = _request_id(response, self.request_id_header)
            except httpx.ConnectTimeout:
                # Nothing was sent, so the provider never saw the request.
                error, delay = "timeout", self._backoff(attempt)
            except httpx.ConnectError:
                error, delay = "unavailable", self._backoff(attempt)
            except httpx.TimeoutException:
                error = "timeout"  # the request may have been accepted: never retried
            except httpx.HTTPError:
                error = "unavailable"
            else:
                if status == 200:
                    return self._result(True, started, None)
                error, delay = _normalize_status(status), guidance
            if delay is None or attempt == _MAX_RETRIES or time.monotonic() + delay >= deadline:
                break
            self._sleep(delay)
        extra = {"provider": self.name, "error_code": error}
        if request_id is not None:
            extra["provider_request_id"] = request_id
        logger.warning("llm_check_failed", extra=extra)
        return self._result(False, started, error)

    def _result(self, ok: bool, started: float, error: str | None) -> LLMCheckResult:
        latency = int((time.monotonic() - started) * 1000)
        return LLMCheckResult(ok=ok, provider=self.name, model=self._model, latency_ms=latency, error_code=error)


class AnthropicProvider(HttpModelCheck):
    name = "anthropic"
    request_id_header = "request-id"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = _equal_jitter,
    ) -> None:
        super().__init__(
            model=model,
            timeout_seconds=timeout_seconds,
            base_url="https://api.anthropic.com",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            sleep=sleep,
            jitter=jitter,
        )

    def _path(self) -> str:
        return f"/v1/models/{self._model}"


class OpenAIProvider(HttpModelCheck):
    name = "openai"
    request_id_header = "x-request-id"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = _equal_jitter,
    ) -> None:
        super().__init__(
            model=model,
            timeout_seconds=timeout_seconds,
            base_url="https://api.openai.com",
            headers={"Authorization": f"Bearer {api_key}"},
            sleep=sleep,
            jitter=jitter,
        )

    def _path(self) -> str:
        return f"/v1/models/{self._model}"


class MockLLMProvider:
    """Deterministic provider for tests and mock mode (LLM-08)."""

    name = "mock"

    def __init__(self, *, ok: bool = True, error_code: str | None = None) -> None:
        self._ok = ok
        self._error = error_code

    def check(self) -> LLMCheckResult:
        return LLMCheckResult(ok=self._ok, provider=self.name, model="mock-model", latency_ms=0, error_code=self._error)

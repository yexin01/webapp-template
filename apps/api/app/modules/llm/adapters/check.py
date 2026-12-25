"""The connectivity check of every provider (spec §10.1, LLM-05).

The connectivity check retrieves the configured model's metadata. This proves
the key, network path, and model ID are valid without generating tokens, so
the check itself is not billed. Only the status line and headers are read,
never the body, save where an adapter says a status is not enough (Gemini's
``400``, a compatible server's ``200``). With a compatible server an OK check
proves the address and the model, not always the key: a server may show its
models to anyone, as OpenRouter's public list does. Attempts share the timeout: each one gets what is left of it
(for connecting, sending, and each read), and a retry happens only if its
wait fits. It retries at most twice, and only when the provider provably did
not accept the request (LLM-03): the connection failed before anything was
sent, or a ``429``/``503`` came with retry guidance short enough to honour.
With no guidance the wait is exponential, spread by jitter (spec §15.3); the
provider's own guidance is waited as given.
"""

from __future__ import annotations

import ipaddress
import logging
import random
import re
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

from app.modules.llm.domain import LLMCheckResult

logger = logging.getLogger(__name__)

MAX_RETRIES = 2
_MAX_BACKOFF_SECONDS = 5.0
# A provider's request ID, as far as a log line quotes it: printable ASCII, at most 128 characters.
_REQUEST_ID = re.compile(r"[\x20-\x7e]{1,128}")
# Not a secret: the system's source needs no seed, and a retry's spread has no use for a reproducible one.
_RANDOM = random.SystemRandom()


def _is_this_machine(host: str) -> bool:
    """The only one a key or a user's words may be sent to without TLS. The settings hold the same rule of their own:
    they may import nothing of this package (docs/architecture.md, Module anatomy)."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:  # a name: what it resolves to is not asked
        return False


def _normalize_status(status: int) -> str:
    """Map an HTTP status to the normalized codes of LLM-02."""
    if status in (401, 403):
        return "auth_failed"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "unavailable"
    return "invalid_request"  # including 404: the configured model does not exist


def equal_jitter(delay: float) -> float:
    """Between half of ``delay`` and all of it, so the exponential delay stays the upper bound and the deadline
    logic does not move."""
    return _RANDOM.uniform(delay / 2, delay)


def request_id_of(response: httpx.Response, header: str) -> str | None:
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
        jitter: Callable[[float], float] = equal_jitter,
    ) -> None:
        # The settings refuse this too. An application that has settings of its own is held to it here.
        if (address := urlsplit(base_url)).scheme == "http" and not _is_this_machine(address.hostname or ""):
            raise ValueError("A provider's address is https; http is accepted only to this machine.")
        self._model = model
        self._timeout = timeout_seconds
        self._sleep = sleep
        self._jitter = jitter
        # No redirect is followed: it could carry the key to another host. No compression is asked for, so that a
        # stream arrives as it is written and a size bound counts what was sent. An http address is this machine's
        # (above): a proxy the environment names would be sent the key, the prompt and the texts in clear text.
        self._client = httpx.Client(
            base_url=base_url,
            headers={"Accept-Encoding": "identity", **headers},
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=address.scheme == "https",
        )

    def close(self) -> None:
        self._client.close()

    def _path(self) -> str:
        raise NotImplementedError

    def _backoff(self, attempt: int) -> float:
        """The wait before a retry when the provider gave no guidance: exponential, with jitter."""
        return self._jitter(min(0.5 * 2**attempt, _MAX_BACKOFF_SECONDS))

    def check(self) -> LLMCheckResult:
        started = time.monotonic()
        error, request_id = self._probe(started + self._timeout)
        if error is None:
            return self._result(True, started, None)
        extra = {"provider": self.name, "error_code": error}
        if request_id is not None:
            extra["provider_request_id"] = request_id
        logger.warning("llm_check_failed", extra=extra)
        return self._result(False, started, error)

    def _check_error(self, response: httpx.Response, deadline: float) -> str:
        """The normalized error of an answer to the check that is no ``200``. Only the status is read, except by a
        provider whose status does not say what is wrong."""
        return _normalize_status(response.status_code)

    def _doubt(self, response: httpx.Response, deadline: float) -> str | None:
        """What is wrong with a ``200`` to the check, as a normalized error: nothing, except where a status is not
        enough."""
        return None

    def _probe(self, deadline: float) -> tuple[str | None, str | None]:
        """The check's requests, retries included: ``(None, None)`` if the model answered, else the normalized error
        and the provider's request ID of the attempt that decided it."""
        error = "unavailable"
        request_id: str | None = None
        for attempt in range(MAX_RETRIES + 1):
            delay: float | None = None
            request_id = None  # only what the attempt that decides ``error`` was answered with
            try:
                remaining = max(deadline - time.monotonic(), 0.001)
                with self._client.stream("GET", self._path(), timeout=remaining) as response:
                    status, guidance = response.status_code, _retry_delay(response)
                    request_id = request_id_of(response, self.request_id_header)
                    wrong = (self._doubt if status == 200 else self._check_error)(response, deadline)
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
                if wrong is None:
                    return None, None
                error, delay = wrong, guidance
            if delay is None or attempt == MAX_RETRIES or time.monotonic() + delay >= deadline:
                break
            self._sleep(delay)
        return error, request_id

    def _result(self, ok: bool, started: float, error: str | None) -> LLMCheckResult:
        latency = int((time.monotonic() - started) * 1000)
        return LLMCheckResult(ok=ok, provider=self.name, model=self._model, latency_ms=latency, error_code=error)

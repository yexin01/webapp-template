"""What every reranker adapter's call shares: one deadline, at most two retries and only where a call was surely not
accepted, a bounded answer that is checked before it is used, no redirect, and the same kernel error for the same kind
of failure. An adapter only says how its provider words a request, an answer and a refusal.

- **Retries** (RRK-03): a call is paid for, so it is sent again only when the provider surely did not accept it: the
  connection failed before the request was sent, or the answer was ``429`` or ``503``. A wait the provider names
  (``Retry-After``, in seconds or as a date) is made as given if it fits before the deadline; without one the wait is
  exponential, spread by jitter. Never after a read timeout or a lost connection, never after another ``5xx``, and
  never after a ``200`` that cannot be used: each of those may have been run and billed (ADR-0010 G5, item 4).
- **Deadline:** one for a call and its retries: the configured time, or the caller's if that is shorter; with none
  left, no attempt starts. It is not a watchdog. Connecting to one address of the provider's name takes at most
  ``CONNECT_SECONDS`` of what is left (the addresses are tried one after another), each later wait (to send, for the
  answer's headers, for each piece of the body) at most what was left when the attempt started, and the lookup of the
  name has no bound of the call's. So a name with several silent addresses, a slow lookup or a provider that sends in
  trickles can hold a call past it: a request that goes out late is still run, may be billed, and its answer is
  dropped. The body is checked against it between its pieces.
- **The answer** (RRK-04) is read up to ``MAX_RESPONSE_BYTES``, never unpacked, and must be an order of the documents
  that were sent (``domain.checked``): otherwise it is the provider's failure.
- **The address** is ``https``, or ``http`` to this machine: the key, the query and the documents are never sent in
  the clear over a network (``kernel.infrastructure.provider_address``), and the environment's proxy is never asked
  to carry an ``http`` call there. No redirect is followed: it would carry them to another host.

Nothing here logs an address, a body or a header: they hold the key, the query and the documents (RRK-05). A log line
names the provider, the status and the provider's short error code. An error says nothing of the provider's words.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.kernel.infrastructure.provider_address import may_be_sent, trust_env_for
from app.kernel.infrastructure.provider_http import (
    UnreadAnswerError,
    attempt_timeout,
    encoded,
    equal_jitter,
    parsed,
    read_bounded,
    refusal_code,
    retry_after,
)
from app.modules.rerank.domain import NotAnOrderError, Ranked, checked

logger = logging.getLogger(__name__)

# An order of 100 documents is a few kilobytes. More than this is not read, also from a server that repeats the
# documents although it was asked not to.
MAX_RESPONSE_BYTES = 2_000_000
MAX_RETRIES = 2
# The statuses that say a request was not accepted, so that sending it again cannot be billed twice.
_NOT_ACCEPTED = frozenset({429, 503})
_BACKOFF_SECONDS = 0.5

REFUSED = "The reranker refused the request. Try a shorter query or shorter documents."
PLAN_USED_UP = "The reranker's plan is used up. Try again later."
UNAVAILABLE = "The reranker is temporarily unavailable. Try again shortly."
_PLAN_USED_UP_WAIT_SECONDS = 3_600


def used_up() -> BudgetExceededError:
    """A plan that is used up (RRK-03): a budget error, to be tried again in an hour, since no provider says when its
    plan has room again."""
    return BudgetExceededError(_PLAN_USED_UP_WAIT_SECONDS, PLAN_USED_UP)


@dataclass(frozen=True)
class Refusal:
    """An answer that is not a success."""

    status: int
    body: Any  # the parsed JSON, or None
    headers: Mapping[str, str]

    def code(self, *path: str) -> str:
        """The provider's error code at ``path`` of the body, or "". Only a code is read, never free text, which can
        quote the query or a document. Without a ``path`` there is none to read: a body that is one string is not
        one."""
        return refusal_code(self.body, path)


class _NotSentError(Exception):
    """The connection failed before the request left: the provider never saw it."""


class _UnusableError(Exception):
    """An answer that is not used, being of another shape than the provider's."""


class HttpReranker:
    """The base of the adapters that call a provider over HTTPS."""

    name: str
    # What is added to the address for a call.
    path: str
    # Where the body of a refusal holds the provider's short error code, for the log line.
    code_path: tuple[str, ...] = ()
    # Where an answer holds its list, and each item of it its score: the first name that is there.
    list_names: tuple[str, ...] = ("results",)
    score_names: tuple[str, ...] = ("relevance_score",)
    # Whether an answer may be the list itself.
    bare_list = False

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = equal_jitter,
    ) -> None:
        # The settings refuse this too. An application that has settings of its own is held to it here.
        if not may_be_sent(base_url):
            raise ValueError(
                "A reranker's address is an https URL without credentials, query or fragment; http is accepted only "
                "to this machine."
            )
        self.model = model
        self._timeout = timeout_seconds
        self._sleep = sleep
        self._jitter = jitter
        # An answer is not to be compressed: what unpacks would be counted only after it was unpacked.
        headers = {"Accept-Encoding": "identity", "Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        # An ``http`` address is this machine's: a proxy from the environment would carry the key, the query and the
        # documents over the network in clear text (``trust_env_for``).
        self._client = httpx.Client(
            base_url=base_url, headers=headers, follow_redirects=False, trust_env=trust_env_for(base_url)
        )

    def close(self) -> None:
        self._client.close()

    # -- What a provider says of itself, in its adapter -------------------------------------------------------------

    def body(self, query: str, documents: Sequence[str]) -> dict[str, Any]:
        """The request in the provider's words. It asks for every document's rank (no ``top_n``), and not to have the
        documents repeated."""
        raise NotImplementedError

    def final_error(self, refusal: Refusal) -> DomainError | None:
        """The error of a refusal that trying again cannot help, when this provider says more than its status."""
        return None

    # -- The call ---------------------------------------------------------------------------------------------------

    def rerank(
        self, query: str, documents: Sequence[str], *, timeout_seconds: float | None = None
    ) -> tuple[Ranked, ...]:
        if not documents:  # nothing to rank: nothing is sent, so nothing is paid for
            return ()
        timeout = self._timeout if timeout_seconds is None else min(self._timeout, timeout_seconds)
        answer = self._fetch(self.body(query, documents), time.monotonic() + timeout)
        try:
            return checked(self._pairs(answer), len(documents))
        except (NotAnOrderError, _UnusableError):
            # Not asked for again: the call was answered, and may have been billed.
            self._failed(reason="unexpected_answer", status=200)
            raise DependencyUnavailableError(UNAVAILABLE) from None

    def _pairs(self, answer: Any) -> Iterator[tuple[object, object]]:
        """The index and the score of each result, as the answer's JSON holds them."""
        items = answer if self.bare_list else None
        if isinstance(answer, dict):
            items = next((answer[name] for name in self.list_names if name in answer), None)
        if not isinstance(items, list):
            raise _UnusableError("unexpected_answer")
        for item in items:
            if not isinstance(item, dict):
                raise _UnusableError("unexpected_answer")
            yield item.get("index"), next((item[name] for name in self.score_names if name in item), None)

    def _fetch(self, body: dict[str, Any], deadline: float) -> Any:
        """What the provider's ``200`` holds for a POST of ``body``, as parsed JSON. ``deadline`` is for all attempts
        together, with the exceptions the module's docstring names: the lookup of the name, and waits that add up."""
        content = encoded(body)
        attempt = 0
        while True:
            if time.monotonic() >= deadline:  # nothing is sent with no time left to read the answer
                self._failed(reason="no_time_left")
                raise DependencyUnavailableError(UNAVAILABLE)
            try:
                status, headers, answer = self._send(content, deadline)
            except _NotSentError as exc:
                if self._pause(attempt, None, deadline):
                    attempt += 1
                    continue
                self._failed(reason=str(exc))
                raise DependencyUnavailableError(UNAVAILABLE) from None
            except UnreadAnswerError as exc:
                self._failed(reason=f"answer_{exc.why}")
                raise DependencyUnavailableError(UNAVAILABLE) from None
            except httpx.HTTPError as exc:
                # Sent, and perhaps run: a read timeout or a lost connection. Never sent again (RRK-03). The type
                # only: a transport error's message can quote the address, or a header.
                self._failed(reason=type(exc).__name__)
                raise DependencyUnavailableError(UNAVAILABLE) from None
            if status == 200:
                return parsed(answer)
            refusal = Refusal(status, parsed(answer), headers)
            error = self.final_error(refusal)
            asked = retry_after(headers, now=time.time)
            if error is None and status in _NOT_ACCEPTED and self._pause(attempt, asked, deadline):
                attempt += 1
                continue
            self._failed(reason=refusal.code(*self.code_path), status=status)
            raise error or self._default_error(status)

    def _send(self, content: bytes, deadline: float) -> tuple[int, Mapping[str, str], bytes]:
        left = max(deadline - time.monotonic(), 0.001)
        try:
            with self._client.stream("POST", self.path, content=content, timeout=attempt_timeout(left)) as response:
                answer = b"".join(read_bounded(response, deadline, MAX_RESPONSE_BYTES, clock=time.monotonic))
                return response.status_code, response.headers, answer
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise _NotSentError(type(exc).__name__) from None

    def _pause(self, attempt: int, asked: float | None, deadline: float) -> bool:
        """Waits before another attempt, if one may be made: at most two, none whose wait does not fit before the
        deadline. A wait the provider asked for is made as given."""
        if attempt >= MAX_RETRIES:
            return False
        wait = asked if asked is not None else self._jitter(_BACKOFF_SECONDS * 2**attempt)
        if time.monotonic() + wait >= deadline:
            return False
        self._sleep(wait)
        return True

    def _default_error(self, status: int) -> DomainError:
        if status in (400, 413, 414, 422):
            return InvalidRequestError(REFUSED)
        if status == 402:
            return used_up()
        if status in (401, 403, 404, 405) or 300 <= status < 400:
            # The key, the model or the address this adapter was given: an operator has to act.
            return ProviderRejectedError()
        return DependencyUnavailableError(UNAVAILABLE)

    def _failed(self, *, reason: str, status: int | None = None) -> None:
        extra: dict[str, object] = {"provider": self.name, "reason": reason}
        if status is not None:
            extra["http_status"] = status
        logger.warning("rerank_request_failed", extra=extra)

"""What every search adapter's call shares: one deadline, at most two retries, a bounded answer, no redirect, and the
same kernel error for the same kind of failure.

The deadline is not a watchdog: connecting to one address of the provider's name takes at most ``CONNECT_SECONDS``
of the time left, each later wait at most what was left when the attempt started, so a provider that sends in trickles
can hold a call past it. The body is checked against it between its pieces.

Nothing here logs an address, a body or a header: they hold the query and the key (WEB-05). A log line names the
provider, the status and the provider's short error code.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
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
from app.kernel.infrastructure.provider_address import trust_env_for
from app.kernel.infrastructure.provider_http import (
    UnreadAnswerError,
    attempt_timeout,
    equal_jitter,
    parsed,
    read_bounded,
    refusal_code,
    retry_after,
)
from app.modules.websearch.domain import SearchResult

logger = logging.getLogger(__name__)

# A search's answer is some tens of kilobytes. More than this is not read.
MAX_RESPONSE_BYTES = 2_000_000
_MAX_RETRIES = 2
# A search only reads, so trying it again costs at most a second search.
_RETRYABLE = frozenset({429, 500, 502, 503, 504})
# A longer wait that a provider asks for is not made: the caller hears of the failure instead.
_MAX_WAIT_SECONDS = 5.0
_BACKOFF_SECONDS = 0.5

REFUSED_QUERY = "The search provider refused the query. Try a shorter or simpler one."
PLAN_USED_UP = "The search provider's plan is used up. Try again later."
UNAVAILABLE = "The search provider is temporarily unavailable. Try again shortly."
_PLAN_USED_UP_WAIT_SECONDS = 3_600
# The longest wait believed: the month a plan may have left.
_LONGEST_PLAN_WAIT_SECONDS = 31 * 86_400


def used_up(retry_after: float | None = None) -> BudgetExceededError:
    """A plan that is used up, to be tried again when the provider said, else in an hour (WEB-03)."""
    believed = retry_after if retry_after and retry_after <= _LONGEST_PLAN_WAIT_SECONDS else None
    return BudgetExceededError(int(believed or _PLAN_USED_UP_WAIT_SECONDS), PLAN_USED_UP)


@dataclass(frozen=True)
class Refusal:
    """An answer that is not a success."""

    status: int
    body: Any  # the parsed JSON, or None
    headers: Mapping[str, str]

    def code(self, *path: str) -> str:
        """The provider's error code at ``path`` of the body, or "" (also where the provider names no path). Only a
        code is read, never free text, which can quote the query."""
        return refusal_code(self.body, path)


class HttpSearchEngine:
    """The base of the adapters that call a provider over HTTPS."""

    name: str
    # Where the body of a refusal holds the provider's short error code, for the log line.
    code_path: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        base_url: str,
        headers: dict[str, str],
        timeout_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = equal_jitter,
    ) -> None:
        self._timeout = timeout_seconds
        self._sleep = sleep
        self._jitter = jitter
        # An answer is not to be compressed: what unpacks would be counted only after it was unpacked.
        headers = {**headers, "Accept-Encoding": "identity"}
        self._client = httpx.Client(
            base_url=base_url, headers=headers, follow_redirects=False, trust_env=trust_env_for(base_url)
        )

    def close(self) -> None:
        self._client.close()

    # -- What a provider says of itself, in its adapter -------------------------------------------------------------

    def final_error(self, refusal: Refusal) -> DomainError | None:
        """The error of a refusal that trying again cannot help, when this provider says more than its status."""
        return None

    def wait_hint(self, refusal: Refusal) -> float | None:
        """The seconds the provider asked to wait before another attempt."""
        return retry_after(refusal.headers)

    # -- The call ---------------------------------------------------------------------------------------------------

    def _fetch(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """The provider's JSON object for a POST of ``body``. ``timeout_seconds`` is for all attempts together, with
        the exception the module's docstring names: waits that add up."""
        deadline = time.monotonic() + self._timeout
        attempt = 0
        while True:
            try:
                status, headers, content = self._send(path, body, deadline)
            except UnreadAnswerError as exc:
                self._failed(reason=f"answer_{exc.why}")
                raise DependencyUnavailableError(UNAVAILABLE) from None
            except httpx.HTTPError as exc:
                if self._pause(attempt, None, deadline):
                    attempt += 1
                    continue
                # The type only: a transport error's message can quote the address, or a header.
                self._failed(reason=type(exc).__name__)
                raise DependencyUnavailableError(UNAVAILABLE) from None
            if status == 200:
                found = parsed(content)
                if isinstance(found, dict):
                    return found
                raise self._unexpected()
            refusal = Refusal(status, parsed(content), headers)
            error = self.final_error(refusal)
            if error is None and status in _RETRYABLE and self._pause(attempt, self.wait_hint(refusal), deadline):
                attempt += 1
                continue
            self._failed(reason=refusal.code(*self.code_path), status=status)
            raise error or self._default_error(status)

    def _send(self, path: str, body: dict[str, Any], deadline: float) -> tuple[int, Mapping[str, str], bytes]:
        left = max(deadline - time.monotonic(), 0.001)
        with self._client.stream("POST", path, json=body, timeout=attempt_timeout(left)) as response:
            content = b"".join(read_bounded(response, deadline, MAX_RESPONSE_BYTES, clock=time.monotonic))
            return response.status_code, response.headers, content

    def _pause(self, attempt: int, asked: float | None, deadline: float) -> bool:
        """Waits before another attempt, if one may be made: at most two, none that would not fit in the deadline."""
        if attempt >= _MAX_RETRIES:
            return False
        wait = asked if asked is not None else self._jitter(_BACKOFF_SECONDS * 2**attempt)
        if wait > _MAX_WAIT_SECONDS or time.monotonic() + wait >= deadline:
            return False
        self._sleep(wait)
        return True

    def _default_error(self, status: int) -> DomainError:
        if status in (400, 413, 414, 422):
            return InvalidRequestError(REFUSED_QUERY)
        if status == 402:
            return used_up()
        if status in (401, 403, 404, 405) or 300 <= status < 400:
            # The key, or the request this adapter built: an operator has to act.
            return ProviderRejectedError()
        return DependencyUnavailableError(UNAVAILABLE)

    def _results(
        self, items: object, *, snippet: Callable[[dict[str, Any]], object], published: str
    ) -> tuple[SearchResult, ...]:
        """The results made of the provider's list: an item that is not an object, or whose address cannot be shown,
        is left out. An answer without a list, or with a list none of whose items has an address, is not a search's
        answer."""
        if not isinstance(items, list):
            raise self._unexpected()
        pages = [item for item in items if isinstance(item, dict)]
        if items and not any(isinstance(item.get("url"), str) for item in pages):
            raise self._unexpected()  # the shape of the items changed: not the same as finding nothing
        found = (
            SearchResult.from_provider(
                url=item.get("url"), title=item.get("title"), snippet=snippet(item), published=item.get(published)
            )
            for item in pages
        )
        return tuple(result for result in found if result is not None)

    def _unexpected(self) -> DependencyUnavailableError:
        self._failed(reason="unexpected_answer", status=200)
        return DependencyUnavailableError(UNAVAILABLE)

    def _failed(self, *, reason: str, status: int | None = None) -> None:
        extra: dict[str, object] = {"provider": self.name, "reason": reason}
        if status is not None:
            extra["http_status"] = status
        logger.warning("websearch_request_failed", extra=extra)

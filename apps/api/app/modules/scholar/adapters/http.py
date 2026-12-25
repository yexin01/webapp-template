"""What every index adapter's call shares: one deadline, at most two retries, a bounded answer, no redirect, and the
same kernel error for the same kind of failure. Of an answer, as many records are read as the index was asked for,
since no deadline is checked while works are made of them.

A lookup is tried again after any failure that may pass. A search can be billed (OpenAlex), so it is sent again only
after a failure that shows the index did not take it: a connection that was not made, a 429 or a 503.

The deadline is not a watchdog: each wait to connect and for the answer's headers is bounded by the time left when
the attempt starts, not their sum, so an index that sends them in trickles can hold a call past it. The body is
checked against it between its pieces.

Nothing here logs an address, a body or a header (SCH-06): the address holds the query or the DOI, a header the key
and the operator's contact address, and a body can repeat any of them. A log line names the provider, the status
and, where the answer names one that the adapter knows, the index's reason. httpx writes the address into the text
of its errors and keeps the request, headers and all, on them: none of them leaves this module, and the error raised
in its place neither is chained to one nor has one as its context.
"""

from __future__ import annotations

import json
import logging
import random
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
from app.modules.scholar.domain import NOT_A_DOI, Work, WorkPartError, doi_in_path, is_doi

logger = logging.getLogger(__name__)

# Twenty-five works with a hundred authors each, and the institutions of each author, are a megabyte or two. More
# than this is not read. Read into objects, a byte of an answer can take 25 of memory (measured: an answer of empty
# objects), so this bound is about 200 MB for each call in flight.
MAX_RESPONSE_BYTES = 8_000_000
_MAX_RETRIES = 2
# What may pass: of a lookup, which only reads and costs nothing, all of it is tried again.
_RETRYABLE = frozenset({429, 500, 502, 503, 504})
# Of a search, only what shows that the index did not take it (the module's docstring).
_NOT_TAKEN = frozenset({429, 503})
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
# A longer wait that an index asks for is not made: the caller hears of the failure instead.
_MAX_WAIT_SECONDS = 5.0
_BACKOFF_SECONDS = 0.5

REFUSED_QUERY = "The scholarly index refused the query. Try a shorter or simpler one."
REFUSED_DOI = "The scholarly index refused this DOI."
PLAN_USED_UP = "The scholarly index's allowance is used up. Try again later."
UNAVAILABLE = "The scholarly index is temporarily unavailable. Try again shortly."
_PLAN_USED_UP_WAIT_SECONDS = 3_600
# The longest wait believed: the month a plan may have left.
_LONGEST_PLAN_WAIT_SECONDS = 31 * 86_400


def equal_jitter(delay: float) -> float:
    """Half of ``delay`` and a random part of the other half, so that instances do not retry together."""
    return delay / 2 + random.SystemRandom().uniform(0, delay / 2)


def seconds(value: str) -> float | None:
    """A header's whole number of seconds, or ``None``."""
    value = value.strip()
    return float(value) if value.isascii() and value.isdigit() else None


def used_up(retry_after: float | None = None) -> BudgetExceededError:
    """An allowance that is used up, to be tried again when the index said, else in an hour (SCH-03)."""
    believed = retry_after if retry_after and retry_after <= _LONGEST_PLAN_WAIT_SECONDS else None
    return BudgetExceededError(int(believed or _PLAN_USED_UP_WAIT_SECONDS), PLAN_USED_UP)


def an_object(value: object) -> dict[str, Any]:
    """``value`` when it is a JSON object, else an empty one: a record's member may be missing, null, or anything."""
    return value if isinstance(value, dict) else {}


def a_list(value: object) -> list[Any]:
    """``value`` when it is a JSON list, else an empty one."""
    return value if isinstance(value, list) else []


def a_word(value: object) -> str:
    """``value`` when it is text, else "": what is looked up in a table has to be text, and a record can hold a
    list where its word should be."""
    return value if isinstance(value, str) else ""


@dataclass(frozen=True)
class Refusal:
    """An answer that is not a success."""

    status: int
    body: Any  # the parsed JSON, or None
    headers: Mapping[str, str]
    lookup: bool = False  # whether a work was looked up by its DOI: otherwise a search

    def word(self, name: str, known: frozenset[str]) -> str:
        """The value of ``name`` in the body when it is one of the ``known`` words, else "". Nothing else of a
        refusal is read or logged: its free text can quote the query."""
        value = self.body.get(name) if isinstance(self.body, dict) else None
        return value if isinstance(value, str) and value in known else ""


def _parsed(content: bytes) -> Any:
    try:
        return json.loads(content)
    except (ValueError, RecursionError):  # not JSON, a number too long to read, or nested too deep
        return None


class _UnreadableError(Exception):
    """An answer that is not read: compressed although asked not to be, or larger than any index's."""


@dataclass(frozen=True)
class _NoAnswer:
    """An attempt that brought no answer: why, in a word that can be logged, whether another may help, and whether
    the request surely never reached the index."""

    reason: str
    again: bool = False
    unsent: bool = False


class HttpScholarIndex:
    """The base of the adapters that call an index over HTTPS."""

    name: str
    # The index's own bound on calls in flight from one caller, where it names one (``ports.ScholarIndex``).
    max_concurrent: int | None = None
    # The words by which this index's refusals say why, for the log line: only these are ever written down.
    reasons: frozenset[str] = frozenset()
    # The statuses by which this index answers a lookup of a DOI it has no work for.
    no_such_work: frozenset[int] = frozenset({404})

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
        headers = {"Accept": "application/json", **headers, "Accept-Encoding": "identity"}
        self._client = httpx.Client(base_url=base_url, headers=headers, follow_redirects=False)

    def close(self) -> None:
        self._client.close()

    # -- What an index says of itself, in its adapter ---------------------------------------------------------------

    def final_error(self, refusal: Refusal) -> DomainError | None:
        """The error of a refusal that trying again cannot help, when this index says more than its status."""
        return None

    def wait_hint(self, refusal: Refusal) -> float | None:
        """The seconds the index asked to wait before another attempt."""
        return seconds(refusal.headers.get("retry-after", ""))

    # -- The call ---------------------------------------------------------------------------------------------------

    def _fetch(self, path: str, params: Mapping[str, str], *, lookup: bool = False) -> dict[str, Any] | None:
        """The index's JSON object for a GET of ``path``, or ``None`` when a ``lookup`` asks for a work the index
        does not have (``no_such_work``).

        ``timeout_seconds`` is for all attempts together, with the exception the module's docstring names:
        connecting, and waiting for the answer's headers.
        """
        deadline = time.monotonic() + self._timeout
        retryable = _RETRYABLE if lookup else _NOT_TAKEN
        attempt = 0
        while True:
            answer = self._attempt(path, params, deadline)
            if isinstance(answer, _NoAnswer):
                if answer.again and (lookup or answer.unsent) and self._pause(attempt, None, deadline):
                    attempt += 1
                    continue
                self._failed(reason=answer.reason)
                raise DependencyUnavailableError(UNAVAILABLE)
            status, headers, content = answer
            if status == 200:
                found = _parsed(content)
                if isinstance(found, dict):
                    return found
                raise self._unexpected()
            if lookup and status in self.no_such_work:
                return None
            refusal = Refusal(status, _parsed(content), headers, lookup)
            error = self.final_error(refusal)
            if error is None and status in retryable and self._pause(attempt, self.wait_hint(refusal), deadline):
                attempt += 1
                continue
            self._failed(reason=refusal.word("reason", self.reasons), status=status)
            raise error or self._default_error(status, lookup=lookup)

    def _attempt(
        self, path: str, params: Mapping[str, str], deadline: float
    ) -> tuple[int, Mapping[str, str], bytes] | _NoAnswer:
        """One request's answer, or why there is none. The error that says why is not raised further and nothing is
        raised while it is handled: it holds the address and the request, and Python would keep it on whatever was
        raised there, as its context. Only its type's name is kept: its message quotes the address, and can quote
        a header."""
        try:
            return self._send(path, params, deadline)
        except _UnreadableError as exc:
            return _NoAnswer(str(exc))
        except httpx.InvalidURL:  # no transport error: an address that httpx would not write
            return _NoAnswer("InvalidURL")
        except httpx.HTTPError as exc:
            return _NoAnswer(type(exc).__name__, again=True, unsent=isinstance(exc, _NOT_SENT))

    def _send(self, path: str, params: Mapping[str, str], deadline: float) -> tuple[int, Mapping[str, str], bytes]:
        left = max(deadline - time.monotonic(), 0.001)
        with self._client.stream("GET", path, params=params, timeout=left) as response:
            if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                raise _UnreadableError("answer_compressed")
            content = bytearray()
            for chunk in response.iter_raw():
                content += chunk
                if len(content) > MAX_RESPONSE_BYTES:
                    raise _UnreadableError("answer_too_large")
                if time.monotonic() > deadline:
                    raise httpx.ReadTimeout("the answer took too long")
            return response.status_code, response.headers, bytes(content)

    def _pause(self, attempt: int, asked: float | None, deadline: float) -> bool:
        """Waits before another attempt, if one may be made: at most two, none that would not fit in the deadline."""
        if attempt >= _MAX_RETRIES:
            return False
        wait = asked if asked is not None else self._jitter(_BACKOFF_SECONDS * 2**attempt)
        if wait > _MAX_WAIT_SECONDS or time.monotonic() + wait >= deadline:
            return False
        self._sleep(wait)
        return True

    def _default_error(self, status: int, *, lookup: bool) -> DomainError:
        if status in (400, 413, 414, 422):
            return InvalidRequestError(REFUSED_DOI if lookup else REFUSED_QUERY)
        if status == 402:
            return used_up()
        if status in (401, 403, 404, 405) or 300 <= status < 400:
            # The key, or the request this adapter built, or an index that moved (a redirect is never followed: it
            # would send the key wherever the answer says): an operator has to act.
            return ProviderRejectedError()
        return DependencyUnavailableError(UNAVAILABLE)

    def _doi(self, doi: str, *, slashes: bool) -> str:
        """``doi`` as the end of a path of this index (``domain.doi_in_path``). Only a DOI in its one form is
        written there: its parts are never ``.`` or ``..``, which would name another path of the index."""
        if not is_doi(doi):
            raise InvalidRequestError(NOT_A_DOI)
        return doi_in_path(doi, slashes=slashes)

    # -- The answer -------------------------------------------------------------------------------------------------

    def _works(self, records: object, read: Callable[[dict[str, Any]], Work | None], *, most: int) -> tuple[Work, ...]:
        """The works made of the first ``most`` entries of the index's list, in its order: ``most`` is how many the
        index was asked for. A record that is no object, or that has no id, is left out. An answer without a list is
        not a search's answer.

        An answer has room for tens of thousands of short records, and no deadline is checked while works are made
        of them: what an index sends beyond what it was asked for is not read.

        A record whose making fails is left out too, counted and logged by the part that did not fit, never by its
        text. ``Work.from_index`` raises nothing; should a rule of the kernel and one of this pack ever disagree
        again, one stranger's record still does not fail the search it came in.
        """
        if not isinstance(records, list):
            raise self._unexpected()
        works: list[Work] = []
        unfit: dict[str, int] = {}
        for record in records[:most]:
            if not isinstance(record, dict):
                continue
            try:
                work = read(record)
            except ValueError as exc:
                part = exc.part if isinstance(exc, WorkPartError) else "unknown"
                unfit[part] = unfit.get(part, 0) + 1
                continue
            if work is not None:
                works.append(work)
        if unfit:
            extra = {"provider": self.name, "count": sum(unfit.values()), "parts": ",".join(sorted(unfit))}
            logger.warning("scholar_records_left_out", extra=extra)
        return tuple(works)

    def _work(self, record: dict[str, Any], read: Callable[[dict[str, Any]], Work | None]) -> Work:
        """The work made of a lookup's answer. One that makes no work is not a work's record: the index has the
        work, so the answer is neither "no such work" nor a work."""
        found = self._works([record], read, most=1)
        if not found:
            raise self._unexpected()
        return found[0]

    def _unexpected(self) -> DependencyUnavailableError:
        self._failed(reason="unexpected_answer", status=200)
        return DependencyUnavailableError(UNAVAILABLE)

    def _failed(self, *, reason: str, status: int | None = None) -> None:
        extra: dict[str, object] = {"provider": self.name, "reason": reason}
        if status is not None:
            extra["http_status"] = status
        logger.warning("scholar_request_failed", extra=extra)

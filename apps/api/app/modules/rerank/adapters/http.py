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
  ``_CONNECT_SECONDS`` of what is left (the addresses are tried one after another), each later wait (to send, for the
  answer's headers, for each piece of the body) at most what was left when the attempt started, and the lookup of the
  name has no bound of the call's. So a name with several silent addresses, a slow lookup or a provider that sends in
  trickles can hold a call past it: a request that goes out late is still run, may be billed, and its answer is
  dropped. The body is checked against it between its pieces.
- **The answer** (RRK-04) is read up to ``MAX_RESPONSE_BYTES``, never unpacked, and must be an order of the documents
  that were sent (``domain.checked``): otherwise it is the provider's failure.
- **The address** is ``https``, or ``http`` to this machine: the key, the query and the documents are never sent in
  the clear over a network. Which host is this machine is decided here and not by the interpreter (``may_be_sent``),
  and the environment's proxy is never asked to carry an ``http`` call there. No redirect is followed: it would carry
  them to another host.

Nothing here logs an address, a body or a header: they hold the key, the query and the documents (RRK-05). A log line
names the provider, the status and the provider's short error code. An error says nothing of the provider's words.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import random
import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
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
# The longest wait to connect to one address of the provider's name (the TLS handshake too): a silent first address
# must leave time to try the next.
_CONNECT_SECONDS = 3.0
_CODE = re.compile(r"[A-Z0-9_]{1,64}")
# Not a secret: the system's source needs no seed, and a retry's spread has no use for a reproducible one.
_RANDOM = random.SystemRandom()

REFUSED = "The reranker refused the request. Try a shorter query or shorter documents."
PLAN_USED_UP = "The reranker's plan is used up. Try again later."
UNAVAILABLE = "The reranker is temporarily unavailable. Try again shortly."
_PLAN_USED_UP_WAIT_SECONDS = 3_600
# This machine, as an address: every address of 127.0.0.0/8, and ::1 alone.
_LOOPBACK_V4 = ipaddress.IPv4Network("127.0.0.0/8")
_LOOPBACK_V6 = ipaddress.IPv6Address("::1")


def equal_jitter(delay: float) -> float:
    """Between half of ``delay`` and all of it, so that instances do not retry together and the exponential delay
    stays the upper bound."""
    return _RANDOM.uniform(delay / 2, delay)


def used_up() -> BudgetExceededError:
    """A plan that is used up (RRK-03): a budget error, to be tried again in an hour, since no provider says when its
    plan has room again."""
    return BudgetExceededError(_PLAN_USED_UP_WAIT_SECONDS, PLAN_USED_UP)


def asked_wait(headers: Mapping[str, str]) -> float | None:
    """The wait a refusal names in ``Retry-After``, in seconds or as a date; ``None`` where it names none that can be
    read."""
    given = headers.get("retry-after", "").strip()
    if given.isascii() and given.isdigit():  # ``isdigit`` alone also takes superscripts, which are no number
        return float(given)
    try:
        date = parsedate_to_datetime(given)
        if date.tzinfo is None:  # a date without a zone is one in UTC
            date = date.replace(tzinfo=UTC)
        return max(date.timestamp() - time.time(), 0.0)
    except (TypeError, ValueError, OverflowError):
        return None


def may_be_sent(url: str) -> bool:
    """Whether a key and a caller's text may be sent to ``url``: ``https`` anywhere, ``http`` only to this machine.

    The settings hold the same rule of their own (``settings.py``): they may import nothing of this package
    (docs/architecture.md, Module anatomy). A test holds the two to the same answers.
    """
    found = _scheme_and_host(url)
    if found is None:
        return False
    scheme, host = found
    return scheme == "https" or (scheme == "http" and _is_this_machine(host))


def _scheme_and_host(url: str) -> tuple[str, str] | None:
    """The scheme and the host of ``url``, in lower case, when it is written in printable ASCII without a space, has
    no query and no fragment, and its authority is nothing but a host and an optional port; ``None`` for any other
    address.

    The characters are checked before the address is parsed, and the authority is compared with the host and the port
    that were read from it, so that the answer does not depend on what an interpreter makes of a malformed address:
    ``urlsplit`` drops a tab and a line break from inside one, drops a space before it since Python 3.11.4 only, and
    ``http://[::1].example.com`` has the host ``::1`` to Python 3.12.7 and is no address at all to 3.12.13. Here each
    is none on every release. Credentials, a port that is no plain number and an empty port are refused the same way.
    A name in another script is written in its ASCII form (``xn--``).
    """
    if not all("!" <= char <= "~" for char in url) or "?" in url or "#" in url:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port  # reading it refuses a port out of range
    except ValueError:
        return None
    host = parts.hostname or ""
    written = f"[{host}]" if ":" in host else host
    if not host or parts.netloc.lower() != (written if port is None else f"{written}:{port}"):
        return None
    # A host in brackets is an IPv6 address and one of four numbers an IPv4 one, or the client refuses the address
    # when it is built. Whether a text parses as an address is the same on every release.
    labels = host.split(".")
    try:
        if ":" in host:
            ipaddress.IPv6Address(host)
        elif len(labels) == 4 and all(label.isdigit() for label in labels):
            ipaddress.IPv4Address(host)
    except ValueError:
        return None
    return parts.scheme, host


def _is_this_machine(host: str) -> bool:
    """Whether ``host``, in lower case and without the brackets of an IPv6 address, is this machine.

    Decided here, not by the interpreter: the name ``localhost``, an IPv4 address of ``127.0.0.0/8``, or ``::1``.
    Nothing else: not a name that resolves to this machine, not ``localhost.`` or ``127.0.0.1.`` with a trailing dot,
    not ``::1`` with a zone, and not an IPv4 address written as an IPv6 one (``::ffff:127.0.0.1``). Of that last form
    ``is_loopback`` says False before Python 3.12.4 and True since, and one setting must not be taken by one
    interpreter and refused by another.
    """
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:  # a name: what it resolves to is not asked
        return False
    if isinstance(address, ipaddress.IPv6Address):
        return address == _LOOPBACK_V6
    return address in _LOOPBACK_V4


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
        value = self.body if path else None
        for name in path:
            value = value.get(name) if isinstance(value, dict) else None
        return value if isinstance(value, str) and _CODE.fullmatch(value) else ""


def _parsed(content: bytes) -> Any:
    try:
        return json.loads(content)
    except (ValueError, RecursionError):  # not JSON, a number too long to read, or nested too deep
        return None


def _encoded(body: Mapping[str, Any]) -> bytes:
    try:
        return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    except UnicodeEncodeError:  # half a character, which the service's cleaning removes: written as an escape
        return json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode()


class _NotSentError(Exception):
    """The connection failed before the request left: the provider never saw it."""


class _UnusableError(Exception):
    """An answer that is not used: compressed although asked not to be, larger than any order, or of another shape."""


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
        # An ``http`` address is this machine's (``may_be_sent``): a proxy from the environment would carry the key,
        # the query and the documents over the network in clear text. An ``https`` one keeps it: a proxy only tunnels
        # those.
        https = base_url.lower().startswith("https:")
        self._client = httpx.Client(base_url=base_url, headers=headers, follow_redirects=False, trust_env=https)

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
        content = _encoded(body)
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
            except _UnusableError as exc:
                self._failed(reason=str(exc))
                raise DependencyUnavailableError(UNAVAILABLE) from None
            except httpx.HTTPError as exc:
                # Sent, and perhaps run: a read timeout or a lost connection. Never sent again (RRK-03). The type
                # only: a transport error's message can quote the address, or a header.
                self._failed(reason=type(exc).__name__)
                raise DependencyUnavailableError(UNAVAILABLE) from None
            if status == 200:
                return _parsed(answer)
            refusal = Refusal(status, _parsed(answer), headers)
            error = self.final_error(refusal)
            if error is None and status in _NOT_ACCEPTED and self._pause(attempt, asked_wait(headers), deadline):
                attempt += 1
                continue
            self._failed(reason=refusal.code(*self.code_path), status=status)
            raise error or self._default_error(status)

    def _send(self, content: bytes, deadline: float) -> tuple[int, Mapping[str, str], bytes]:
        left = max(deadline - time.monotonic(), 0.001)
        timeout = httpx.Timeout(left, connect=min(left, _CONNECT_SECONDS))
        try:
            with self._client.stream("POST", self.path, content=content, timeout=timeout) as response:
                if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                    raise _UnusableError("answer_compressed")
                read = bytearray()
                for chunk in response.iter_raw():
                    read += chunk
                    if len(read) > MAX_RESPONSE_BYTES:
                        raise _UnusableError("answer_too_large")
                    if time.monotonic() > deadline:
                        raise httpx.ReadTimeout("the answer took too long")
                return response.status_code, response.headers, bytes(read)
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

"""What a call to a provider over HTTP needs, once for every adapter: an answer read as it was sent and no further than
its bound and its deadline, the body of a request, the code of a refusal, the wait a provider asks for, and the waits
between attempts.

When to try again, which status means what and the words of each error stay with each adapter: they differ by
provider, and by whether a call is billed. Nothing here logs. An adapter passes its own clock, so that a test of it can
move one.
"""

from __future__ import annotations

import json
import random
import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

# The longest wait to connect to one address of a provider's name (the TLS handshake too): the addresses are tried one
# after another, and a silent first one must leave time for the next.
CONNECT_SECONDS = 3.0
_CODE = re.compile(r"[A-Z0-9_]{1,64}")
# Not a secret: the system's source needs no seed, and a retry's spread has no use for a reproducible one.
_RANDOM = random.SystemRandom()


class UnreadAnswerError(Exception):
    """A body that is not read to its end: ``why`` is ``"compressed"``, although no compression was asked for, or
    ``"too_large"``, past its bound."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def _read_timed_out() -> Exception:
    return httpx.ReadTimeout("the answer took too long")


def read_bounded(
    response: httpx.Response,
    deadline: float,
    max_bytes: int,
    *,
    clock: Callable[[], float],
    late: Callable[[], Exception] = _read_timed_out,
) -> Iterator[bytes]:
    """The body as it was sent, piece by piece. A compressed one is refused before any of it is read, since what
    unpacks would be counted only after it was unpacked; ``UnreadAnswerError`` also past ``max_bytes``. The first piece
    that arrives after ``deadline`` raises ``late()``: without one, ``httpx.ReadTimeout``, as for a read that timed
    out."""
    if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
        raise UnreadAnswerError("compressed")
    total = 0
    for piece in response.iter_raw():
        total += len(piece)
        if total > max_bytes:
            raise UnreadAnswerError("too_large")
        if clock() > deadline:
            raise late()
        yield piece


def attempt_timeout(left: float) -> httpx.Timeout:
    """The waits of one attempt that has ``left`` seconds: each at most that long, and connecting to one address at most
    ``CONNECT_SECONDS`` of it."""
    return httpx.Timeout(left, connect=min(left, CONNECT_SECONDS))


def parsed(content: bytes) -> Any:
    """The JSON of ``content``, or ``None``: not JSON (``NaN`` and ``Infinity`` are not), a number too long to read, or
    nested too deep."""
    try:
        return json.loads(content, parse_constant=_not_json)
    except (ValueError, RecursionError):
        return None


def _not_json(constant: str) -> float:
    raise ValueError(constant)


def encoded(body: Mapping[str, Any]) -> bytes:
    """``body`` as the JSON of a request, in UTF-8. Half a character, which cannot be written as one, is an escape."""
    try:
        return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    except UnicodeEncodeError:
        return json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode()


def refusal_code(body: object, path: Sequence[str]) -> str:
    """A provider's short error code at ``path`` of the body of a refusal, or "". Only a code is read, never free text,
    which can quote what was sent: without a ``path`` there is none to read, as a body that is one string is not one."""
    value = body if path else None
    for name in path:
        value = value.get(name) if isinstance(value, dict) else None
    return value if isinstance(value, str) and _CODE.fullmatch(value) else ""


def whole_seconds(value: str) -> float | None:
    """A header's whole number of seconds, or ``None``."""
    value = value.strip()
    return float(value) if value.isascii() and value.isdigit() else None  # ``isdigit`` alone takes superscripts too


def retry_after(headers: Mapping[str, str], *, now: Callable[[], float] = time.time) -> float | None:
    """The wait a response names in ``Retry-After``, in seconds or as a date; ``None`` where it names none that can be
    read. A date that has passed is no wait at all."""
    given = headers.get("retry-after", "").strip()
    if (seconds := whole_seconds(given)) is not None:
        return seconds
    try:
        date = parsedate_to_datetime(given)
        if date.tzinfo is None:  # a date without a zone is one in UTC
            date = date.replace(tzinfo=UTC)
        return max(date.timestamp() - now(), 0.0)
    except (TypeError, ValueError, OverflowError):
        return None


def equal_jitter(delay: float) -> float:
    """Between half of ``delay`` and all of it, so that instances do not try again together and the delay stays the
    upper bound."""
    return _RANDOM.uniform(delay / 2, delay)

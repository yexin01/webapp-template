"""Testing that a deadline is kept without measuring the machine (TEST-01).

A clock read around a call measures the call and whatever else the machine was doing: a test that compares it with a
limit close to the deadline fails when the machine is busy, with nothing wrong. What the code itself asked for does not
change with the load:

- ``StandingClock`` stands in for a module's ``time`` (``monkeypatch.setattr(module, "time", clock)``), so that what is
  left of a deadline passes only when the test says. A socket's own timeout still runs on the real clock.
- ``socket_waits`` records how long every connect, read and write on a socket may wait, as it is handed to the socket. A
  stall can only make what is left of a deadline, and so a recorded wait, shorter.

(For "this answers at once" see ``tests.promptness``; for limits on processor time, ``tests.cpu_budget``.)
"""

from __future__ import annotations

import math
import ssl
import time
from collections.abc import Iterable

import httpcore
import pytest

# A limit where a test proves nothing about time: a busy machine must not reach it. A test of a limit passes its own.
AMPLE_SECONDS = 60.0


class StandingClock:
    """``time.monotonic`` that stands until ``advance``. It starts at the next whole second of the real one, so that a
    deadline it gives to code that reads the real clock still lies ahead, and sums with halves and quarters are exact."""

    def __init__(self) -> None:
        self._now = float(math.ceil(time.monotonic()))

    def monotonic(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


def socket_waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The longest, in seconds, that each connect, read and write of ``httpcore``'s sockets (so those of ``httpx`` and
    of ``PublicHttp``) may wait, from now on and in the order of the calls; ``math.inf`` where no limit is given."""
    waits: list[float] = []

    def note(timeout: float | None) -> None:
        waits.append(math.inf if timeout is None else timeout)

    class Noted(httpcore.NetworkStream):
        def __init__(self, stream: httpcore.NetworkStream) -> None:
            self._stream = stream

        def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            note(timeout)
            return self._stream.read(max_bytes, timeout)

        def write(self, buffer: bytes, timeout: float | None = None) -> None:
            note(timeout)
            self._stream.write(buffer, timeout)

        def close(self) -> None:
            self._stream.close()

        def start_tls(
            self, ssl_context: ssl.SSLContext, server_hostname: str | None = None, timeout: float | None = None
        ) -> httpcore.NetworkStream:
            note(timeout)
            return Noted(self._stream.start_tls(ssl_context, server_hostname, timeout))

        def get_extra_info(self, info: str) -> object:
            return self._stream.get_extra_info(info)

    connect = httpcore.SyncBackend.connect_tcp

    def noted_connect(
        backend: httpcore.SyncBackend,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        note(timeout)
        return Noted(connect(backend, host, port, timeout, local_address, socket_options))

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", noted_connect)
    return waits

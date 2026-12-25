"""The two ways ``tests.deadlines`` tests a deadline without measuring the machine."""

from __future__ import annotations

import math
import time

import httpx
import pytest

from tests.deadlines import AMPLE_SECONDS, StandingClock, socket_waits
from tests.public_web import Names, client, reply, web_server


def test_a_standing_clock_starts_at_the_real_time_and_moves_only_when_told() -> None:
    before = time.monotonic()
    clock = StandingClock()
    started = clock.monotonic()
    assert before <= started <= time.monotonic() + 1
    time.sleep(0.02)  # real time passes, the clock does not
    assert clock.monotonic() == started
    clock.advance(58.5)
    assert clock.monotonic() - started == 58.5


@pytest.mark.parametrize(("limit", "noted"), [(AMPLE_SECONDS, AMPLE_SECONDS), (None, math.inf)])
def test_every_wait_an_http_client_gives_its_socket_is_noted(
    monkeypatch: pytest.MonkeyPatch, limit: float | None, noted: float
) -> None:
    waits = socket_waits(monkeypatch)
    with web_server(lambda _seen: reply(body=b"ok")) as site, httpx.Client(timeout=limit, trust_env=False) as http:
        assert http.get(f"http://127.0.0.1:{site.port}/").content == b"ok"

    assert len(waits) >= 3  # it connects, writes and reads
    assert set(waits) == {noted}


def test_the_waits_of_public_http_are_noted_as_what_is_left_of_its_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    waits = socket_waits(monkeypatch)
    with web_server(lambda _seen: reply(body=b"ok")) as site:
        page = client(Names({"site.test": ["127.0.0.1"]}), http=site).get(
            "http://site.test/", accept="*/*", max_bytes=100, deadline_seconds=AMPLE_SECONDS
        )

    assert page.body == b"ok"
    assert len(waits) >= 3
    assert all(0 < wait <= AMPLE_SECONDS for wait in waits)
    assert waits == sorted(waits, reverse=True)  # each is what is left, which only gets less

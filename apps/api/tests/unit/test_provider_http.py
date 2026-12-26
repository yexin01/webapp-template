"""What the adapters that call a provider over HTTP share (``kernel.infrastructure.provider_http``): an answer is read
as it was sent and no further than its bound and its deadline, what a refusal says is a code or nothing, a wait a
provider asks for is read in seconds or as a date, and a wait between attempts is spread."""

from __future__ import annotations

import time
from collections.abc import Iterator
from email.utils import formatdate

import httpx
import pytest

from app.kernel.infrastructure.provider_http import (
    UnreadAnswerError,
    attempt_timeout,
    encoded,
    equal_jitter,
    parsed,
    read_bounded,
    refusal_code,
    retry_after,
    whole_seconds,
)


class Pieces(httpx.SyncByteStream):
    def __init__(self, *pieces: bytes) -> None:
        self.pieces, self.taken = pieces, 0

    def __iter__(self) -> Iterator[bytes]:
        for piece in self.pieces:
            self.taken += 1
            yield piece


def body(response: httpx.Response, *, max_bytes: int = 100, deadline: float | None = None) -> bytes:
    within = time.monotonic() + 60 if deadline is None else deadline
    return b"".join(read_bounded(response, within, max_bytes, clock=time.monotonic))


class TestTheBody:
    def test_it_is_read_as_it_was_sent(self) -> None:
        answer = httpx.Response(200, headers={"Content-Encoding": " Identity "}, stream=Pieces(b"ab", b"c"))
        assert body(answer) == b"abc"

    @pytest.mark.parametrize("encoding", ["gzip", "br", "identity, gzip", ""])
    def test_a_compressed_one_is_refused_before_any_of_it_is_read(self, encoding: str) -> None:
        stream = Pieces(b"never read")
        with pytest.raises(UnreadAnswerError) as refused:
            body(httpx.Response(200, headers={"Content-Encoding": encoding}, stream=stream))
        assert (refused.value.why, stream.taken) == ("compressed", 0)

    def test_one_past_its_bound_is_given_up_there(self) -> None:
        stream = Pieces(b"a" * 60, b"b" * 60, b"c" * 60)
        with pytest.raises(UnreadAnswerError) as refused:
            body(httpx.Response(200, stream=stream), max_bytes=100)
        assert (refused.value.why, stream.taken) == ("too_large", 2)
        assert body(httpx.Response(200, stream=Pieces(b"a" * 100)), max_bytes=100) == b"a" * 100

    def test_one_still_arriving_after_the_deadline_is_a_read_that_timed_out(self) -> None:
        now = [10.0]

        def later() -> float:
            now[0] += 5.0
            return now[0]

        answer = httpx.Response(200, stream=Pieces(b"a", b"b", b"c"))
        with pytest.raises(httpx.ReadTimeout):
            list(read_bounded(answer, 17.0, 100, clock=later))

    def test_the_caller_can_name_the_error_of_a_late_one(self) -> None:
        answer = httpx.Response(200, stream=Pieces(b"a"))
        with pytest.raises(KeyError):
            list(read_bounded(answer, 0.0, 100, clock=lambda: 1.0, late=lambda: KeyError("late")))


@pytest.mark.parametrize(
    ("content", "found"),
    [(b'{"a": 1}', {"a": 1}), (b"[1]", [1]), (b"", None), (b"{", None), (b"\xff", None), (b"9" * 5_000, None)],
)
def test_the_json_of_an_answer_or_none(content: bytes, found: object) -> None:
    assert parsed(content) == found


def test_json_nested_too_deep_is_none() -> None:
    assert parsed(b"[" * 100_000 + b"]" * 100_000) is None


def test_a_request_body_keeps_its_letters_and_writes_half_a_character_as_an_escape() -> None:
    assert encoded({"q": "für"}) == '{"q":"für"}'.encode()
    assert encoded({"q": "a\ud800"}) == b'{"q":"a\\ud800"}'


class TestARefusalsCode:
    def test_it_is_read_at_the_path_of_the_body(self) -> None:
        assert refusal_code({"error": {"code": "RATE_LIMITED"}}, ("error", "code")) == "RATE_LIMITED"

    @pytest.mark.parametrize(
        ("found", "path"),
        [
            ({"error": {"code": "what did you search for?"}}, ("error", "code")),  # free text
            ({"error": {"code": "A" * 65}}, ("error", "code")),
            ({"error": {"code": 429}}, ("error", "code")),
            ({"error": "RATE_LIMITED"}, ("error", "code")),
            (["RATE_LIMITED"], ("error",)),
            ("RATE_LIMITED", ()),  # a body that is one string is free text
            ({"code": "X"}, ()),
            (None, ("error",)),
        ],
    )
    def test_nothing_else_is_read(self, found: object, path: tuple[str, ...]) -> None:
        assert refusal_code(found, path) == ""


class TestAWaitAProviderAsksFor:
    @pytest.mark.parametrize(
        ("given", "seconds"),
        [
            ("2", 2.0),
            (" 7 ", 7.0),
            ("0", 0.0),
            ("soon", None),
            ("1.5", None),
            ("-1", None),
            ("\u00b2", None),
            ("", None),
        ],
    )
    def test_whole_seconds(self, given: str, seconds: float | None) -> None:
        assert whole_seconds(given) == seconds
        assert retry_after({"retry-after": given}) == seconds

    def test_a_date_is_what_is_left_until_then(self) -> None:
        then = formatdate(1_000_060, usegmt=True)
        assert retry_after({"retry-after": then}, now=lambda: 1_000_000.0) == 60.0
        assert retry_after({"retry-after": then}, now=lambda: 2_000_000.0) == 0.0  # passed

    def test_a_date_without_a_zone_is_utc(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # On a machine whose own zone is UTC, a date read as the machine's time would come to the same.
        monkeypatch.setenv("TZ", "Asia/Tokyo")
        getattr(time, "tzset", lambda: None)()  # no tzset on Windows: the machine's zone stays
        try:
            assert retry_after({"retry-after": "Fri, 25 Dec 2026 12:00:03"}, now=lambda: 1_798_200_000.0) == 3.0
        finally:
            monkeypatch.undo()
            getattr(time, "tzset", lambda: None)()

    @pytest.mark.parametrize(
        "given",
        [
            "Fri, 99 Dec 2026 12:00:00 GMT",
            "Fri, 25 Dec 99999999 12:00:00 GMT",
            "Fri, 25 Dec 99999999999999999999 12:00:00 GMT",  # too large to be a number of the calendar at all
            ":::",
        ],
    )
    def test_a_date_that_is_none_is_no_wait(self, given: str) -> None:
        assert retry_after({"retry-after": given}) is None

    def test_no_header_is_no_wait(self) -> None:
        assert retry_after({}) is None


def test_the_wait_between_attempts_is_spread_and_never_longer_than_the_delay() -> None:
    waits = [equal_jitter(4.0) for _ in range(200)]
    assert all(2.0 <= wait <= 4.0 for wait in waits)
    assert len(set(waits)) > 1


@pytest.mark.parametrize(("left", "connect"), [(30.0, 3.0), (3.0, 3.0), (0.5, 0.5)])
def test_one_attempt_waits_for_what_is_left_and_less_to_connect(left: float, connect: float) -> None:
    assert attempt_timeout(left) == httpx.Timeout(left, connect=connect)

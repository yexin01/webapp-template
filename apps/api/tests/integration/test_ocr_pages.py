"""The pages of a day in the database (OCR-04): counted all at once or not at all, corrected after a call, and exact
when two readings take the last page at the same moment."""

from __future__ import annotations

import threading
from collections.abc import Callable

import pytest

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.errors import RateLimitedError
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

DAY = 86_400


@pytest.fixture
def limiter(harness: Harness) -> RateLimiter:
    return harness.container.kernel.rate_limiter


def rows(harness: Harness, bucket: str) -> list[tuple[object, ...]]:
    return superuser_query(
        harness.database_url, "SELECT hits FROM app.rate_limit_counters WHERE bucket_key = %s", (bucket,)
    )


def test_pages_are_counted_all_at_once_or_not_at_all(harness: Harness, limiter: RateLimiter) -> None:
    window = limiter.take("ocr:pages:test", 3, 5, DAY)
    with pytest.raises(RateLimitedError) as raised:
        limiter.take("ocr:pages:test", 3, 5, DAY)
    assert raised.value.retry_after_seconds == DAY / 2  # the clock stands at noon, and a day ends at midnight UTC
    assert limiter.used("ocr:pages:test", DAY) == 3
    limiter.take("ocr:pages:test", 2, 5, DAY)
    assert rows(harness, "ocr:pages:test") == [(5,)]
    assert window.hour == window.minute == 0


def test_more_than_a_day_holds_takes_nothing_and_writes_no_row(harness: Harness, limiter: RateLimiter) -> None:
    with pytest.raises(RateLimitedError):
        limiter.take("ocr:pages:test", 6, 5, DAY)
    assert rows(harness, "ocr:pages:test") == []
    assert limiter.used("ocr:pages:test", DAY) == 0


def test_a_count_is_corrected_in_the_window_it_was_taken_in(harness: Harness, limiter: RateLimiter) -> None:
    window = limiter.take("ocr:pages:test", 4, 10, DAY)
    limiter.settle("ocr:pages:test", window, -3)
    assert limiter.used("ocr:pages:test", DAY) == 1
    limiter.settle("ocr:pages:test", window, 20)  # billed past the limit: counted all the same
    assert limiter.used("ocr:pages:test", DAY) == 21
    limiter.settle("ocr:pages:test", window, -100)  # never below nothing
    assert limiter.used("ocr:pages:test", DAY) == 0
    limiter.take("ocr:pages:test", 2, 10, DAY)
    harness.clock.advance(days=1)
    limiter.settle("ocr:pages:test", window, -2)  # yesterday's pages are given back to yesterday
    assert limiter.used("ocr:pages:test", DAY) == 0
    assert sorted(rows(harness, "ocr:pages:test")) == [(0,)]


def test_the_window_of_a_day_is_the_day_of_utc(harness: Harness, limiter: RateLimiter) -> None:
    limiter.take("ocr:pages:test", 5, 5, DAY)
    harness.clock.advance(hours=12)
    limiter.take("ocr:pages:test", 5, 5, DAY)
    assert limiter.used("ocr:pages:test", DAY) == 5


@pytest.mark.parametrize("attempt", range(5))
def test_two_readings_at_the_last_page_take_it_once(harness: Harness, limiter: RateLimiter, attempt: int) -> None:
    limiter.take("ocr:pages:test", 9, 10, DAY)
    outcomes: list[str] = []
    start = threading.Barrier(2)

    def take() -> None:
        start.wait(10)
        try:
            limiter.take("ocr:pages:test", 1, 10, DAY)
        except RateLimitedError:
            outcomes.append("refused")
        else:
            outcomes.append("taken")

    run_together(take, take)
    assert sorted(outcomes) == ["refused", "taken"]
    assert limiter.used("ocr:pages:test", DAY) == 10


def run_together(*work: Callable[[], None]) -> None:
    threads = [threading.Thread(target=each) for each in work]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not any(thread.is_alive() for thread in threads)

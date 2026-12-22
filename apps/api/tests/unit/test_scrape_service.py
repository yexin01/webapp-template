"""``ScrapeService`` (SCR-05, SCR-07): the permission and the limits before anything is asked for, and the one log
line, which holds neither the address nor anything of the page."""

from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.errors import (
    BudgetExceededError,
    ForbiddenError,
    InvalidRequestError,
    NotConfiguredError,
    RateLimitedError,
)
from app.kernel.infrastructure.public_http import PublicHttp
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.scrape import service as scrape_service
from app.modules.scrape.domain import (
    SCRAPE_RUN,
    Link,
    NoPageError,
    OwnDayUsedUpError,
    PageContent,
    PageSource,
    SitePages,
    count_words,
)
from app.modules.scrape.service import ScrapeService

ADA = TenantContext(uuid.uuid4(), "user_ada", ContextKind.PERSONAL)
BEA = TenantContext(uuid.uuid4(), "user_bea", ContextKind.PERSONAL)
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
ADDRESS = "https://secret-host.example.com/private/path?token=abc"
PAGE = PageContent(
    final_url="https://secret-host.example.com/final",
    title="Secret title",
    description="",
    language="en",
    markdown="Three [little](https://x.example/words) words",
    links=(Link("https://x.example/words", "little"),),
    truncated=False,
    needs_javascript=False,
    status=200,
    received=512,
)


class _Store:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def increment_counter(self, bucket_key: str, window_start: datetime) -> int:
        self.counts[bucket_key] = self.counts.get(bucket_key, 0) + 1
        return self.counts[bucket_key]


class _Transactions:
    def __init__(self) -> None:
        self.repo = _Store()

    @contextmanager
    def as_system(self) -> Iterator[_Transactions]:
        yield self


class _Clock:
    def now(self) -> datetime:
        return NOW


class _Reader:
    def __init__(self, result: PageContent | Exception = PAGE) -> None:
        self.result = result
        self.reads: list[str] = []
        self.hold: threading.Event | None = None
        self.started = threading.Semaphore(0)

    def check_url(self, url: str) -> str:
        if "bad" in url:
            raise InvalidRequestError("never requested")
        return url

    def read(self, url: str) -> PageContent:
        self.reads.append(url)
        self.started.release()
        if self.hold is not None:
            assert self.hold.wait(5)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def list_pages(self, url: str) -> SitePages:
        self.reads.append(url)
        return SitePages(url, PageSource.SITEMAP, ("https://secret-host.example.com/a",), truncated=False)

    def close(self) -> None:
        pass


def service(reader: _Reader | None, tx: _Transactions, **limits: int) -> ScrapeService:
    return ScrapeService(
        reader,
        reader,
        RateLimiter(tx, _Clock()),  # type: ignore[arg-type]
        _Clock(),
        pages_per_user_per_minute=limits.get("per_user", 3),
        pages_per_user_per_day=limits.get("per_user_day", 1_000),
        pages_global_per_day=limits.get("overall", 100),
        max_concurrent_pages=limits.get("concurrent", 2),
    )


def test_the_address_of_a_page_is_answered_in_its_one_form() -> None:
    """An address from outside is shown and stored as ``web_address`` writes it, never as it was typed."""

    class _Normalizing(_Reader):
        def check_url(self, url: str) -> str:
            return PublicHttp("TestReader").normalize_url(url)

    reader = _Normalizing()

    page = service(reader, _Transactions()).read(ADA, " HTTPS://Secret-Host.example.com:443/a/../b\u00fc#part")

    assert page.url == "https://secret-host.example.com/b%C3%BC"
    assert reader.reads == [page.url]


def test_a_page_is_answered_with_the_address_asked_for_and_the_time_it_was_read() -> None:
    page = service(_Reader(), _Transactions()).read(ADA, ADDRESS)

    assert (page.url, page.final_url, page.title) == (ADDRESS, PAGE.final_url, PAGE.title)
    assert (page.words, page.fetched_at, page.links) == (3, NOW, PAGE.links)


def test_words_are_counted_without_the_addresses_of_links() -> None:
    assert count_words("# A title\n\nIt's 3.5 times [the size](https://very.example/long/address).") == 7
    assert count_words("| a | b |\n| --- | --- |") == 2


def test_reading_takes_the_permission_before_anything_else(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[object] = []

    def refuse(ctx: TenantContext, permission: object) -> None:
        asked.append(permission)
        raise ForbiddenError

    monkeypatch.setattr(scrape_service, "authorize", refuse)
    reader, tx = _Reader(), _Transactions()
    scrape = service(reader, tx)

    for call in (scrape.read, scrape.list_pages):
        with pytest.raises(ForbiddenError):
            call(ADA, ADDRESS)

    assert (asked, reader.reads, tx.repo.counts) == ([SCRAPE_RUN, SCRAPE_RUN], [], {})


def test_while_reading_is_off_nothing_is_asked_and_no_allowance_used() -> None:
    tx = _Transactions()

    for call in (service(None, tx).read, service(None, tx).list_pages):
        with pytest.raises(NotConfiguredError, match="SCRAPE_MODE=disabled"):
            call(ADA, ADDRESS)

    assert tx.repo.counts == {}


def test_an_address_that_is_never_read_is_refused_before_the_limits_count_it() -> None:
    reader, tx = _Reader(), _Transactions()

    with pytest.raises(InvalidRequestError):
        service(reader, tx).read(ADA, "bad")

    assert (reader.reads, tx.repo.counts) == ([], {})


def test_each_user_has_a_number_of_pages_a_minute() -> None:
    reader, tx = _Reader(), _Transactions()
    scrape = service(reader, tx, per_user=2)
    scrape.read(ADA, ADDRESS)
    scrape.list_pages(ADA, ADDRESS)  # a listing counts as a page

    with pytest.raises(RateLimitedError) as refused:
        scrape.read(ADA, ADDRESS)

    assert refused.value.code == "RATE_LIMITED"
    assert len(reader.reads) == 2
    assert tx.repo.counts["scrape:global"] == 2  # the refused one is not everyone's
    scrape.read(BEA, ADDRESS)


def test_everyone_together_has_a_number_of_pages_a_day() -> None:
    reader = _Reader()
    scrape = service(reader, _Transactions(), overall=1)
    scrape.read(ADA, ADDRESS)

    with pytest.raises(BudgetExceededError):
        scrape.read(BEA, ADDRESS)

    assert len(reader.reads) == 1


def test_a_persons_used_up_day_is_told_apart_from_everyones() -> None:
    """A job that reads for many people goes on after the one, and ends after the other."""
    scrape = service(_Reader(), _Transactions(), per_user_day=2, overall=3)
    scrape.read(ADA, ADDRESS)
    scrape.read(ADA, ADDRESS)
    with pytest.raises(OwnDayUsedUpError):
        scrape.read(ADA, ADDRESS)
    scrape.read(BEA, ADDRESS)

    with pytest.raises(BudgetExceededError) as everyones:
        scrape.read(BEA, ADDRESS)

    assert not isinstance(everyones.value, OwnDayUsedUpError)


def test_reads_in_flight_are_bounded_and_a_refused_one_uses_no_allowance() -> None:
    reader, tx = _Reader(), _Transactions()
    reader.hold = threading.Event()
    scrape = service(reader, tx, concurrent=1)
    first = threading.Thread(target=scrape.read, args=(ADA, ADDRESS))
    first.start()
    try:
        assert reader.started.acquire(timeout=5)
        with pytest.raises(RateLimitedError) as refused:
            scrape.read(BEA, ADDRESS)
    finally:
        reader.hold.set()
        first.join(5)

    assert refused.value.retry_after_seconds == 1
    assert f"scrape:user:{BEA.user_id}" not in tx.repo.counts


def test_a_place_is_given_back_when_a_read_fails_or_a_limit_refuses() -> None:
    reader = _Reader(NoPageError("gone", 404))
    scrape = service(reader, _Transactions(), concurrent=1, per_user=2)

    for _ in range(2):
        with pytest.raises(NoPageError):
            scrape.read(ADA, ADDRESS)
    with pytest.raises(RateLimitedError, match="Too many"):
        scrape.read(ADA, ADDRESS)
    with pytest.raises(NoPageError):
        scrape.read(BEA, ADDRESS)


def lines(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == scrape_service.__name__]


def everything(record: logging.LogRecord) -> str:
    return repr(vars(record)) + record.getMessage()


HOST_HASH = hashlib.sha256(b"secret-host.example.com").hexdigest()[:16]


@pytest.mark.parametrize(
    ("result", "status", "size", "outcome"),
    [
        (PAGE, 200, 512, "ok"),
        (NoPageError("The site has no page at this address.", 404), 404, 0, "INVALID_REQUEST"),
        (InvalidRequestError("never"), None, 0, "INVALID_REQUEST"),
        (RuntimeError("secret-host.example.com broke"), None, 0, "failed"),
    ],
)
def test_one_line_is_logged_for_each_read_without_the_address_or_the_page(
    caplog: pytest.LogCaptureFixture, result: PageContent | Exception, status: int | None, size: int, outcome: str
) -> None:
    caplog.set_level(logging.DEBUG)
    scrape = service(_Reader(result), _Transactions())

    if isinstance(result, Exception):
        with pytest.raises(type(result)):
            scrape.read(ADA, ADDRESS)
    else:
        scrape.read(ADA, ADDRESS)

    [line] = lines(caplog)
    assert line.getMessage() == "scrape_page_read"
    assert vars(line) | {"host_hash": HOST_HASH, "status": status, "bytes": size, "outcome": outcome} == vars(line)
    assert isinstance(line.duration_ms, int)  # type: ignore[attr-defined]
    for secret in ("secret-host", "private/path", "token", "Secret title", "little"):
        assert secret not in everything(line)


def test_a_listing_logs_one_line_of_its_own(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)

    service(_Reader(), _Transactions()).list_pages(ADA, ADDRESS)

    [line] = lines(caplog)
    assert (line.getMessage(), line.host_hash) == ("scrape_pages_listed", HOST_HASH)  # type: ignore[attr-defined]
    assert "secret-host" not in everything(line)


def test_a_refusal_by_a_limit_is_no_page_read(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    scrape = service(_Reader(), _Transactions(), per_user=0)

    with pytest.raises(RateLimitedError):
        scrape.read(ADA, ADDRESS)

    assert lines(caplog) == []

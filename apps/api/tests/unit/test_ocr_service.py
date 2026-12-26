"""A reading for a caller (OCR-02, OCR-04): the bounds, a place, the pages of the day, then the provider, and what of
a day's pages a call that failed gives back."""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from app.kernel.authorization import ADMIN_ONLY, Permission
from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidRequestError,
    NotConfiguredError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.ocr import service as ocr_service
from app.modules.ocr.domain import (
    DocumentTooLargeError,
    Recognition,
    ScanLimitError,
    UnansweredError,
    UnreadableDocumentError,
    Usage,
)
from app.modules.ocr.service import OcrService
from tests.ocr_pictures import png, tiff

PDF = b"%PDF-1.7\nbytes\n"
USER = uuid4()
WINDOW = datetime(2026, 12, 25, tzinfo=UTC)
GLOBAL = "ocr:pages:global"
MINE = f"ocr:pages:user:{USER}"


class Limiter:
    """The counters of the day, in memory: the same rules as the database's (tests/integration/test_ocr_pages.py)."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.steps: list[tuple[str, str, int]] = []

    def take(self, bucket: str, amount: int, limit: int, window_seconds: int) -> datetime:
        assert window_seconds == 86_400
        if self.counts.get(bucket, 0) + amount > limit:
            raise RateLimitedError(retry_after_seconds=600)
        self.counts[bucket] = self.counts.get(bucket, 0) + amount
        self.steps.append(("take", bucket, amount))
        return WINDOW

    def settle(self, bucket: str, window_start: datetime, delta: int) -> None:
        assert window_start == WINDOW
        if delta:
            self.counts[bucket] = max(self.counts.get(bucket, 0) + delta, 0)
            self.steps.append(("settle", bucket, delta))

    def used(self, bucket: str, window_seconds: int) -> int:
        return self.counts.get(bucket, 0)

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.counts[bucket] = self.counts.get(bucket, 0) + 1
        if self.counts[bucket] > limit:
            raise RateLimitedError(retry_after_seconds=600)


class Recognizer:
    name = "fake"
    model = "fake-1"
    max_document_bytes = 1_000_000
    max_document_pages = 1_000

    def __init__(self, answer: Any = None) -> None:
        self.calls: list[tuple[str, int]] = []
        self.answer = answer

    def recognize(self, data: bytes, media_type: str, max_pages: int) -> Recognition:
        self.calls.append((media_type, max_pages))
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is not None:
            return self.answer(max_pages) if callable(self.answer) else self.answer
        return Recognition(tuple(f"page {n}" for n in range(max_pages)), max_pages)

    def close(self) -> None:
        pass


def service(recognizer: Any = None, limiter: Limiter | None = None, **options: Any) -> OcrService:
    settings: dict[str, Any] = {
        "max_pages_per_file": 50,
        "max_concurrent_calls": 2,
        "pages_per_user_per_day": 100,
        "pages_global_per_day": 1_000,
        "wait_seconds": 0.0,
    }
    settings.update(options)
    return OcrService(recognizer, limiter or Limiter(), **settings)  # type: ignore[arg-type]


def person(user_id: Any = USER) -> TenantContext:
    return TenantContext(user_id=user_id, external_user_id="user_1", kind=ContextKind.PERSONAL)


def member() -> TenantContext:
    return TenantContext(
        user_id=USER,
        external_user_id="user_1",
        kind=ContextKind.ORGANIZATION,
        org_id=uuid4(),
        external_org_id="org_1",
        role=Role.MEMBER,
    )


# -- What is asked ----------------------------------------------------------------------------------------------------


def test_a_pdf_is_read_up_to_the_pages_of_a_file_and_says_when_it_was_cut() -> None:
    recognizer = Recognizer()
    reading = service(recognizer).recognize(person(), PDF, page_count=400)
    assert recognizer.calls == [("application/pdf", 50)]
    assert (len(reading.pages), reading.pages_billed, reading.cut) == (50, 50, True)
    reading = service(recognizer).recognize(person(), PDF, page_count=3)
    assert recognizer.calls[-1] == ("application/pdf", 3)
    assert reading == Recognition(("page 0", "page 1", "page 2"), 3, cut=False)


def test_a_picture_is_one_page_whatever_is_said_of_it() -> None:
    recognizer = Recognizer()
    reading = service(recognizer).recognize(member(), png(), page_count=12)
    assert recognizer.calls == [("image/png", 1)]
    assert (reading.cut, len(reading.pages)) == (False, 1)


def test_of_a_tiff_of_several_pages_the_first_is_read_and_the_reading_says_it_was_cut() -> None:
    recognizer = Recognizer()
    built = service(recognizer)
    user = person()
    reading = built.recognize(user, tiff(pages=3))
    assert recognizer.calls == [("image/tiff", 1)]
    assert (len(reading.pages), reading.pages_billed, reading.cut) == (1, 1, True)
    assert built.usage(user).pages_used_today == 1


def test_pages_the_recognizer_did_not_answer_are_empty_and_its_words_are_cleaned() -> None:
    recognizer = Recognizer(Recognition(("a\u202eb\x00\n\n",), 1))
    assert service(recognizer).recognize(person(), PDF, page_count=3).pages == ("ab", "", "")


@pytest.mark.parametrize(
    ("data", "page_count", "error"),
    [
        (b"plain text", None, UnreadableDocumentError),
        (b"\x89PNG\r\n\x1a\nnot a picture at all", None, UnreadableDocumentError),
        (PDF, None, InvalidRequestError),
        (PDF, 0, InvalidRequestError),
        (PDF, 1_001, DocumentTooLargeError),
        (png() + b"\x00" * 1_000_000, None, DocumentTooLargeError),
    ],
    ids=["text", "not a picture", "a pdf of unknown length", "a pdf of no page", "too many pages", "too large"],
)
def test_what_cannot_be_read_is_refused_before_anything_is_counted(
    data: bytes, page_count: int | None, error: type[Exception]
) -> None:
    recognizer, limiter = Recognizer(), Limiter()
    with pytest.raises(error):
        service(recognizer, limiter).recognize(person(), data, page_count=page_count)
    assert (recognizer.calls, limiter.counts) == ([], {})


def test_who_may_not_run_it_is_refused_before_anything_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """``ocr:run`` is the app's to narrow, and another module's reading asks for it as the route does."""
    monkeypatch.setattr(ocr_service, "OCR_RUN", Permission("ocr:run", personal=True, org_roles=ADMIN_ONLY))
    recognizer, limiter = Recognizer(), Limiter()
    for ask in ((lambda b: b.recognize(member(), png())), (lambda b: b.usage(member()))):
        with pytest.raises(ForbiddenError):
            ask(service(recognizer, limiter))
    assert (recognizer.calls, limiter.counts) == ([], {})


def test_a_file_exactly_as_large_as_the_recognizer_takes_is_read() -> None:
    recognizer = Recognizer()
    largest = png() + b"\x00" * (recognizer.max_document_bytes - len(png()))
    assert len(service(recognizer).recognize(person(), largest).pages) == 1
    most_pages = service(recognizer).recognize(person(), PDF, page_count=recognizer.max_document_pages)
    assert (len(most_pages.pages), most_pages.cut) == (50, True)


def test_a_disabled_reader_counts_nothing() -> None:
    limiter = Limiter()
    built = service(None, limiter)
    assert (built.available, built.provider, built.model) == (False, "", "")
    with pytest.raises(NotConfiguredError):
        built.recognize(person(), PDF, page_count=1)
    with pytest.raises(NotConfiguredError):
        built.read(PDF, page_count=1, charged_to=USER)
    assert limiter.counts == {}


# -- The pages of a day -------------------------------------------------------------------------------------------------


def test_the_pages_asked_for_are_counted_for_the_user_and_for_everyone() -> None:
    limiter = Limiter()
    built = service(Recognizer(), limiter)
    built.recognize(person(), PDF, page_count=3)
    built.read(PDF, page_count=2, charged_to=USER)
    assert limiter.counts == {MINE: 5, GLOBAL: 5}
    assert limiter.steps == [("take", MINE, 3), ("take", GLOBAL, 3), ("take", MINE, 2), ("take", GLOBAL, 2)]


@pytest.mark.parametrize(("billed", "kept"), [(0, 0), (1, 1), (3, 3), (5, 5)])
def test_what_was_billed_is_what_stays_counted(billed: int, kept: int) -> None:
    limiter = Limiter()
    service(Recognizer(Recognition(("x",) * 3, billed)), limiter).recognize(person(), PDF, page_count=3)
    assert limiter.counts == {MINE: kept, GLOBAL: kept}


@pytest.mark.parametrize(
    "error",
    [ProviderRejectedError(), BudgetExceededError(60), DependencyUnavailableError()],
    ids=["a refused key", "a used-up plan", "surely not run"],
)
def test_a_call_that_surely_did_not_run_gives_its_pages_back(error: Exception) -> None:
    limiter = Limiter()
    with pytest.raises(type(error)):
        service(Recognizer(error), limiter).recognize(person(), PDF, page_count=3)
    assert limiter.counts == {MINE: 0, GLOBAL: 0}


@pytest.mark.parametrize(
    "error",
    [UnansweredError(), UnreadableDocumentError(), DocumentTooLargeError(), InvalidRequestError(), RuntimeError("bug")],
    ids=["perhaps billed", "unreadable", "too large", "refused", "a fault"],
)
def test_a_call_that_may_have_been_billed_keeps_its_pages(error: Exception) -> None:
    limiter = Limiter()
    with pytest.raises(type(error)):
        service(Recognizer(error), limiter).recognize(person(), PDF, page_count=3)
    assert limiter.counts == {MINE: 3, GLOBAL: 3}


def test_a_user_past_their_pages_is_refused_and_uses_none_of_everyones() -> None:
    limiter = Limiter()
    recognizer = Recognizer()
    built = service(recognizer, limiter, pages_per_user_per_day=4)
    built.recognize(person(), PDF, page_count=3)
    with pytest.raises(ScanLimitError) as raised:
        built.recognize(person(), PDF, page_count=2)
    assert raised.value.retry_after_seconds == 600
    assert limiter.counts == {MINE: 3, GLOBAL: 3}
    assert len(recognizer.calls) == 1
    built.recognize(person(), PDF, page_count=1)  # the page that is left is read
    assert limiter.counts == {MINE: 4, GLOBAL: 4}


def test_a_used_up_day_of_everyone_gives_the_user_their_pages_back_and_is_said_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    limiter = Limiter()
    built = service(Recognizer(), limiter, pages_global_per_day=2, pages_per_user_per_day=50)
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            with pytest.raises(ScanLimitError):
                built.recognize(person(), PDF, page_count=3)
    assert limiter.counts[MINE] == 0
    said = [record for record in caplog.records if record.getMessage() == "ocr_budget_exhausted"]
    assert [record.scope for record in said] == ["global"]  # type: ignore[attr-defined]


def test_two_readings_at_the_last_page_of_the_day_read_one() -> None:
    limiter = Limiter()
    built = service(Recognizer(), limiter, pages_per_user_per_day=1)
    built.recognize(person(), png())
    with pytest.raises(ScanLimitError):
        built.recognize(person(), png())
    assert limiter.counts == {MINE: 1, GLOBAL: 1}


def test_what_is_used_and_left_today_is_the_users_and_never_more_than_everyones() -> None:
    limiter = Limiter()
    built = service(Recognizer(), limiter, pages_per_user_per_day=100, pages_global_per_day=110)
    assert built.usage(person()) == Usage(pages_used_today=0, pages_per_day=100, pages_left_today=100)
    built.recognize(person(), PDF, page_count=30)
    built.recognize(person(uuid4()), PDF, page_count=50)
    assert built.usage(person()) == Usage(pages_used_today=30, pages_per_day=100, pages_left_today=30)
    limiter.counts[MINE] = 130  # a bill past the limit
    assert built.usage(person()).pages_left_today == 0


# -- The places -------------------------------------------------------------------------------------------------------


class Holding(Recognizer):
    """A recognizer whose calls wait until the test lets them go."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Semaphore(0)
        self.release = threading.Event()

    def recognize(self, data: bytes, media_type: str, max_pages: int) -> Recognition:
        self.entered.release()
        assert self.release.wait(10)
        return super().recognize(data, media_type, max_pages)


def test_a_call_past_the_places_is_refused_before_it_is_counted() -> None:
    recognizer, limiter = Holding(), Limiter()
    built = service(recognizer, limiter, max_concurrent_calls=1)
    first = threading.Thread(target=built.recognize, args=(person(), png()))
    first.start()
    assert recognizer.entered.acquire(timeout=10)
    with pytest.raises(RateLimitedError) as raised:
        built.recognize(person(), png())
    with pytest.raises(RateLimitedError):
        built.read(png(), page_count=None, charged_to=USER)  # no time to wait in this service
    recognizer.release.set()
    first.join(10)
    assert raised.value.retry_after_seconds == 1
    assert limiter.counts == {MINE: 1, GLOBAL: 1}


def test_a_request_past_the_places_does_not_wait_for_one() -> None:
    recognizer = Holding()
    built = service(recognizer, max_concurrent_calls=1, wait_seconds=30.0)  # what the worker would wait
    first = threading.Thread(target=built.recognize, args=(person(), png()))
    first.start()
    assert recognizer.entered.acquire(timeout=10)
    started = time.monotonic()
    with pytest.raises(RateLimitedError):
        built.recognize(person(), png())
    waited = time.monotonic() - started
    recognizer.release.set()
    first.join(10)
    assert waited < 10


def test_a_reading_for_the_worker_waits_for_a_place() -> None:
    recognizer, limiter = Holding(), Limiter()
    built = service(recognizer, limiter, max_concurrent_calls=1, wait_seconds=10.0)
    first = threading.Thread(target=built.recognize, args=(person(), png()))
    first.start()
    assert recognizer.entered.acquire(timeout=10)
    waiting: list[Recognition] = []
    second = threading.Thread(target=lambda: waiting.append(built.read(png(), page_count=None, charged_to=USER)))
    second.start()
    recognizer.release.set()  # the first ends, and the second takes its place
    first.join(10)
    second.join(10)
    assert [len(reading.pages) for reading in waiting] == [1]
    assert limiter.counts == {MINE: 2, GLOBAL: 2}


def test_a_failed_call_gives_its_place_back() -> None:
    built = service(Recognizer(UnansweredError()), max_concurrent_calls=1)
    for _ in range(3):
        with pytest.raises(UnansweredError):
            built.recognize(person(), png())

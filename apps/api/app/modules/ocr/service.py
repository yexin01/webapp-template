"""Reading a scan for a caller (OCR-01, OCR-02, OCR-04): the bounds, a place, the pages of the day, then the
recognizer.

The files pack's worker and other modules (``api.py``) all read through here, so one set of bounds holds for each of
them. The pages a call asks for are counted before it is made, for the user and for everyone; what turns out not to be
billed is given back. Nothing of the file or of what was read of it is logged (OCR-05).
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from uuid import UUID

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize
from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    InvalidRequestError,
    NotConfiguredError,
    RateLimitedError,
)
from app.kernel.tenancy import TenantContext
from app.modules.ocr.domain import (
    OCR_RUN,
    PDF_TYPE,
    DocumentTooLargeError,
    Recognition,
    ScanLimitError,
    UnansweredError,
    UnreadableDocumentError,
    Usage,
    is_whole_picture,
    media_type,
    page_text,
)
from app.modules.ocr.ports import TextRecognizer

_log = logging.getLogger(__name__)
_DAY = 86_400
_USER, _EVERYONE = "ocr:pages:user:{}", "ocr:pages:global"
# How long the worker waits for a place among the calls in flight before it is told to try again later. Short enough to
# leave, within the time the platform gives a function, the time to read the file and to answer the call.
WAIT_SECONDS = 20.0


class OcrService:
    def __init__(
        self,
        recognizer: TextRecognizer | None,
        rate_limiter: RateLimiter,
        *,
        max_pages_per_file: int,
        max_concurrent_calls: int,
        pages_per_user_per_day: int,
        pages_global_per_day: int,
        wait_seconds: float = WAIT_SECONDS,
    ) -> None:
        self._recognizer = recognizer
        self._rate_limiter = rate_limiter
        self.max_pages_per_file = max_pages_per_file
        self._per_user = pages_per_user_per_day
        self._per_day = pages_global_per_day
        self._wait = wait_seconds
        # Calls to the provider in flight, per instance, whoever makes them.
        self._in_flight = threading.BoundedSemaphore(max_concurrent_calls)

    @property
    def available(self) -> bool:
        """Whether scans are read at all: False when OCR_MODE is disabled."""
        return self._recognizer is not None

    @property
    def provider(self) -> str:
        """The provider that is asked, or "" when reading is disabled."""
        return self._recognizer.name if self._recognizer else ""

    @property
    def model(self) -> str:
        return self._recognizer.model if self._recognizer else ""

    def recognize(self, ctx: TenantContext, data: bytes, *, page_count: int | None = None) -> Recognition:
        """The text of a PDF or a picture, page by page, for another module (``api.py``).

        ``data`` is read as its first bytes show: a PDF, of which ``page_count`` says how many pages it has, or a PNG,
        JPEG, WebP or TIFF picture, which is one page. The first ``max_pages_per_file`` pages of a PDF are read, and
        ``Recognition.cut`` says when it has more.

        Before the provider is called, in this order: ``ocr:run``, the bounds (``UnreadableDocumentError``,
        ``InvalidRequestError`` for a PDF of unknown length, ``DocumentTooLargeError``), a place among the calls in
        flight (``RateLimitedError``, without waiting), then the user's pages of today and everyone's
        (``ScanLimitError``). What the provider answers is described on the port (``ports.TextRecognizer``);
        ``UnansweredError`` is a call that may have run and been billed, so do not send it again.
        """
        authorize(ctx, OCR_RUN)
        return self._read(data, page_count, ctx.user_id, wait=0.0)

    def read(self, data: bytes, *, page_count: int | None, charged_to: UUID) -> Recognition:
        """As ``recognize``, for the worker, which acts for no request: the pages are counted against ``charged_to``,
        and a place among the calls in flight is waited for, a short while."""
        return self._read(data, page_count, charged_to, wait=self._wait)

    def usage(self, ctx: TenantContext) -> Usage:
        """The caller's pages of today (OCR-04)."""
        authorize(ctx, OCR_RUN)
        used = self._rate_limiter.used(_USER.format(ctx.user_id), _DAY)
        everyone = self._rate_limiter.used(_EVERYONE, _DAY)
        left = max(min(self._per_user - used, self._per_day - everyone), 0)
        return Usage(pages_used_today=used, pages_per_day=self._per_user, pages_left_today=left)

    def _read(self, data: bytes, page_count: int | None, user_id: UUID, *, wait: float) -> Recognition:
        recognizer = self._recognizer
        if recognizer is None:  # OCR_MODE=disabled: nothing to call, so no page is counted
            raise NotConfiguredError()
        kind = media_type(data)
        if kind is None or (kind != PDF_TYPE and not is_whole_picture(data)):
            raise UnreadableDocumentError()
        if kind == PDF_TYPE:
            if page_count is None or page_count < 1:
                raise InvalidRequestError("Say how many pages the PDF has.")
            total = page_count
        else:
            total = 1
        if len(data) > recognizer.max_document_bytes or total > recognizer.max_document_pages:
            raise DocumentTooLargeError()
        asked = min(total, self.max_pages_per_file)
        if not (self._in_flight.acquire(timeout=wait) if wait > 0 else self._in_flight.acquire(blocking=False)):
            raise RateLimitedError(retry_after_seconds=1)
        try:
            reading = self._counted(recognizer, data, kind, asked, user_id)
        finally:
            self._in_flight.release()
        pages = [page_text(page) for page in reading.pages[:asked]]
        pages += [""] * (asked - len(pages))
        return Recognition(tuple(pages), reading.pages_billed, cut=total > asked)

    def _counted(self, recognizer: TextRecognizer, data: bytes, kind: str, asked: int, user_id: UUID) -> Recognition:
        """The call, with its ``asked`` pages counted before it and corrected after it: what was billed stays counted,
        and a call that surely did not run gives its pages back."""
        mine = _USER.format(user_id)
        mine_window = self._take(mine, asked, self._per_user)
        try:
            everyone_window = self._take(_EVERYONE, asked, self._per_day)
        except ScanLimitError as error:
            self._rate_limiter.settle(mine, mine_window, -asked)
            self._say_exhausted(error.retry_after_seconds)
            raise

        def settle(delta: int) -> None:
            self._rate_limiter.settle(mine, mine_window, delta)
            self._rate_limiter.settle(_EVERYONE, everyone_window, delta)

        try:
            reading = recognizer.recognize(data, kind, asked)
        except UnansweredError:
            raise  # it may have run and been billed: the pages stay counted
        except (NotConfiguredError, BudgetExceededError, DependencyUnavailableError):
            settle(-asked)  # a refused key, a used-up plan, a call that did not reach the provider
            raise
        settle(reading.pages_billed - asked)
        return reading

    def _take(self, bucket: str, pages: int, limit: int) -> datetime:
        try:
            return self._rate_limiter.take(bucket, pages, limit, _DAY)
        except RateLimitedError as exc:
            raise ScanLimitError(exc.retry_after_seconds) from exc

    def _say_exhausted(self, seconds: int) -> None:
        """One warning a day, on every instance together, however many readings the used-up day then refuses."""
        try:
            self._rate_limiter.hit("ocr:exhausted", 1, _DAY)
        except RateLimitedError:
            return  # said today
        _log.warning("ocr_budget_exhausted", extra={"scope": "global", "retry_after_seconds": seconds})

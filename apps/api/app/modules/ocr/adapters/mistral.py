"""Mistral OCR (OCR-01, OCR-03, OCR-05): one synchronous call that takes the PDF or the picture itself.

Read on 2026-12-25 at docs.mistral.ai; no call was made to the API:

- ``/api/endpoint/ocr``: ``POST https://api.mistral.ai/v1/ocr`` with a Bearer key; ``model``; ``document``, a
  ``document_url`` or an ``image_url`` holding a Base64 data URI; ``pages``, numbered from 0; ``include_blocks`` and
  ``include_image_base64``. The answer: ``pages[]`` with ``index``, ``markdown`` and ``blocks``, and
  ``usage_info.pages_processed``. Its example numbers pages from 1, its field description from 0.
- ``/studio/document-processing/process-documents``: a picture is one page; a blank page may get words the model
  invents, which its empty ``blocks`` give away, unless no page of the answer has blocks.
- ``/resources/known-limitations``: 50 MB a document, 1,000 pages a PDF even where ``pages`` asks for fewer (400, code
  3730); only the pages asked for are billed.
- ``/resources/troubleshoot/studio-audio-ocr``: 400 with code 3310 for a file it cannot decode; a limit of 0 pages a
  minute (``x-ratelimit-limit-ocr-pages-minute``) is not ended by trying again.
- ``/resources/error-glossary``: the body of an error and its codes: 400 with code 1500 for a model it does not
  have, 422 for a field it does not take, and 402 for a used-up plan.

How the call is made:

- **Retries:** a page is paid for, so a call is sent again only when it surely did not run: the connection failed
  before the request left, or the answer was ``429`` or ``503``. At most two, waiting what ``Retry-After`` names when
  it fits. Never after a read timeout or a lost connection, another ``5xx`` or a ``200`` that cannot be used: each of
  those may have run and been billed, and is ``UnansweredError`` (ADR-0010 G16, item 4).
- **Deadline:** OCR_TIMEOUT_SECONDS for a call and its retries together. It is checked between the pieces of an answer;
  a lookup of the name, or a server that takes a request in trickles, can hold a call past it.
- **The answer** is read up to ``MAX_RESPONSE_BYTES`` and never unpacked.
- No redirect is followed, and nothing here logs the key, the file or what was read of it: a log line names the
  provider, the status and the provider's numeric code.
"""

from __future__ import annotations

import base64
import logging
import re
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.kernel.infrastructure.provider_http import (
    UnreadAnswerError,
    attempt_timeout,
    encoded,
    equal_jitter,
    parsed,
    read_bounded,
    refusal_code,
    retry_after,
)
from app.modules.ocr.domain import (
    PDF_TYPE,
    DocumentTooLargeError,
    Recognition,
    UnansweredError,
    UnreadableDocumentError,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://api.mistral.ai"
PATH = "/v1/ocr"
MAX_DOCUMENT_BYTES = 50_000_000
MAX_DOCUMENT_PAGES = 1_000
# A page of markdown and its blocks is some 15 kB, so a thousand are 15 MB; more than this is not read.
MAX_RESPONSE_BYTES = 20_000_000
MAX_RETRIES = 2
# The statuses that say a request was not accepted, so that sending it again cannot be billed twice.
_NOT_ACCEPTED = frozenset({429, 503})
_BACKOFF_SECONDS = 0.5
_PLAN_USED_UP_WAIT_SECONDS = 3_600
_CODE = re.compile(r"[0-9]{1,6}")
# What Mistral writes where a page held a picture it cut out: the picture's name, twice. The pictures are not asked
# for, so the reference points at nothing.
_PICTURE = re.compile(r"!\[img-[0-9]{1,6}\.(?:jpeg|jpg|png)\]\(img-[0-9]{1,6}\.(?:jpeg|jpg|png)\)")

REFUSED = "The text recognizer refused the request."
PLAN_USED_UP = "The text recognizer's plan is used up. Try again later."
UNAVAILABLE = "The text recognizer is temporarily unavailable. Try again shortly."


class _NotSentError(Exception):
    """The connection failed before the request left: the provider never saw it."""


class _UnusableError(Exception):
    """An answer of another shape than the reading expects."""


class MistralRecognizer:
    name = "mistral"
    max_document_bytes = MAX_DOCUMENT_BYTES
    max_document_pages = MAX_DOCUMENT_PAGES

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = equal_jitter,
    ) -> None:
        self.model = model
        self._timeout = timeout_seconds
        self._sleep = sleep
        self._jitter = jitter
        # An answer is not to be compressed: what unpacks would be counted only after it was unpacked.
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept-Encoding": "identity",
            "Content-Type": "application/json",
        }
        self._client = httpx.Client(base_url=BASE_URL, headers=headers, follow_redirects=False)

    def close(self) -> None:
        self._client.close()

    def recognize(self, data: bytes, media_type: str, max_pages: int) -> Recognition:
        if max_pages < 1:  # nothing to read: nothing is sent, so nothing is paid for
            return Recognition((), 0)
        deadline = time.monotonic() + self._timeout
        answer = self._fetch(self._request(data, media_type, max_pages), deadline)
        try:
            return _reading(answer, max_pages)
        except _UnusableError:
            # Not asked for again: the call was answered, and may have been billed.
            self._failed(reason="unexpected_answer", status=200)
            raise UnansweredError() from None

    def _request(self, data: bytes, media_type: str, pages: int) -> bytes:
        uri = f"data:{media_type};base64,{base64.b64encode(data).decode('ascii')}"
        kind = "document_url" if media_type == PDF_TYPE else "image_url"
        body: dict[str, Any] = {"model": self.model, "document": {"type": kind, kind: uri}}
        if media_type == PDF_TYPE:  # only these pages are read, and billed
            body["pages"] = list(range(pages))
        # The blocks of a page give away words the model invented for a blank one; its pictures are not needed.
        body |= {"include_blocks": True, "include_image_base64": False}
        return encoded(body)

    def _fetch(self, content: bytes, deadline: float) -> Any:
        """What the provider's ``200`` holds, as parsed JSON. ``deadline`` is for all attempts together."""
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
            except (UnreadAnswerError, httpx.HTTPError) as exc:
                # Sent, and perhaps run. The type only for a transport error: its message can quote a header.
                reason = f"answer_{exc.why}" if isinstance(exc, UnreadAnswerError) else type(exc).__name__
                self._failed(reason=reason)
                raise UnansweredError() from None
            if status == 200:
                return parsed(answer)
            code = _code(parsed(answer))
            error = _refused(status, code, headers)
            # A refusal that says the call did not run, of which trying again can help.
            again = type(error) is DependencyUnavailableError and status in _NOT_ACCEPTED
            if again and self._pause(attempt, retry_after(headers, now=time.time), deadline):
                attempt += 1
                continue
            self._failed(reason=code, status=status)
            raise error

    def _send(self, content: bytes, deadline: float) -> tuple[int, Mapping[str, str], bytes]:
        left = max(deadline - time.monotonic(), 0.001)
        try:
            with self._client.stream("POST", PATH, content=content, timeout=attempt_timeout(left)) as response:
                status = response.status_code
                try:
                    answer = b"".join(read_bounded(response, deadline, MAX_RESPONSE_BYTES, clock=time.monotonic))
                except UnreadAnswerError as exc:
                    if status == 200 or exc.why != "compressed":
                        raise
                    answer = b""  # a compressed refusal is not unpacked: its status says enough
                return status, response.headers, answer
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise _NotSentError(type(exc).__name__) from None

    def _pause(self, attempt: int, asked: float | None, deadline: float) -> bool:
        """Waits before another attempt, if one may be made: at most two, none whose wait does not fit before the
        deadline."""
        if attempt >= MAX_RETRIES:
            return False
        wait = asked if asked is not None else self._jitter(_BACKOFF_SECONDS * 2**attempt)
        if time.monotonic() + wait >= deadline:
            return False
        self._sleep(wait)
        return True

    def _failed(self, *, reason: str, status: int | None = None) -> None:
        extra: dict[str, object] = {"provider": self.name, "reason": reason}
        if status is not None:
            extra["http_status"] = status
        logger.warning("ocr_request_failed", extra=extra)


def _code(body: object) -> str:
    """Mistral's numeric code of an error, or "". Only a code is read, never its words, which may quote the file."""
    # The error glossary sends the code as a string, and some of Mistral's other errors as a number: both are read.
    if isinstance(body, dict) and type(body.get("code")) is int:
        body = {"code": str(body["code"])}
    code = refusal_code(body, ("code",))
    return code if _CODE.fullmatch(code) else ""


def _refused(status: int, code: str, headers: Mapping[str, str]) -> DomainError:
    """The error of an answer that is not a success, by its status and code."""
    if status == 400 and code == "3310":
        return UnreadableDocumentError()
    if status == 413 or (status == 400 and code == "3730"):
        return DocumentTooLargeError()
    if status == 402:  # the plan is used up: tried again later, since the provider does not say when it has room
        return BudgetExceededError(_PLAN_USED_UP_WAIT_SECONDS, PLAN_USED_UP)
    no_allowance = status == 429 and headers.get("x-ratelimit-limit-ocr-pages-minute", "").strip() == "0"
    # A model that is not there is a 400 of its own code, and a field the endpoint does not take a 422.
    ours = status in (401, 403, 404, 405, 422) or (status == 400 and code == "1500")
    if no_allowance or ours or 300 <= status < 400:
        # The key, the account, the model or the request's shape: an operator has to act, and no file is at fault.
        return ProviderRejectedError()
    if status in _NOT_ACCEPTED or status == 408:
        return DependencyUnavailableError(UNAVAILABLE)
    if 400 <= status < 500:
        return InvalidRequestError(REFUSED)
    return UnansweredError()


def _reading(answer: Any, asked: int) -> Recognition:
    """The text of each of the ``asked`` pages of an answer; ``_UnusableError`` for one of another shape."""
    entries = answer.get("pages") if isinstance(answer, dict) else None
    if not isinstance(entries, list) or len(entries) > MAX_DOCUMENT_PAGES:
        raise _UnusableError("unexpected_answer")
    found: dict[int, tuple[str, list[Any] | None]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise _UnusableError("unexpected_answer")
        index, markdown, blocks = entry.get("index"), entry.get("markdown"), entry.get("blocks")
        # ``type`` and not ``isinstance``: ``True`` is an ``int`` to the latter.
        if type(index) is not int or index < 0 or index in found or not isinstance(markdown, str):
            raise _UnusableError("unexpected_answer")
        if not (blocks is None or isinstance(blocks, list)):
            raise _UnusableError("unexpected_answer")
        found[index] = (markdown, blocks)
    # The reference numbers pages from 0, its own example from 1. Pages 0 to ``asked`` - 1 were asked for, so an answer
    # with no page 0 and a page ``asked`` can only be numbered from 1.
    if 0 not in found and asked in found:
        found = {index - 1: page for index, page in found.items()}
    with_blocks = any(blocks for _, blocks in found.values())
    pages = []
    for index in range(asked):
        markdown, blocks = found.get(index, ("", None))
        if with_blocks and blocks == []:  # a blank page, for which the model may invent words
            markdown = ""
        pages.append(_PICTURE.sub("", markdown))
    usage = answer.get("usage_info")
    billed = usage.get("pages_processed") if isinstance(usage, dict) else None
    if type(billed) is not int or not 0 <= billed <= MAX_DOCUMENT_PAGES:
        billed = asked
    return Recognition(tuple(pages), billed)

"""The recognizers (OCR-01, OCR-03, OCR-05): what Mistral receives, what of its answer is a page, how its errors are
told apart, which calls are sent again, and that neither the key nor the file is ever written down; and the mock.

Every call goes to a stub on the loopback address or to a fake transport: the evidence is mocked, and what the provider
really answers is taken from its documentation (docs/limitations.md).
"""

from __future__ import annotations

import base64
import json
import logging
import time
import traceback
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.modules.ocr.adapters import MistralRecognizer, MockRecognizer
from app.modules.ocr.adapters import mistral as adapter
from app.modules.ocr.domain import (
    DocumentTooLargeError,
    Recognition,
    UnansweredError,
    UnreadableDocumentError,
)
from tests.ocr_pictures import jpeg, png
from tests.stub_server import Recorded, stub_server

KEY = "canary-ocr-key-not-real-000"
PDF = b"%PDF-1.7\nCANARYFILE a private letter, as bytes\n"


def answer(*pages: str, billed: int | None = None, start: int = 0) -> dict[str, Any]:
    """An answer as the API reference shows one, with blocks on each page that holds text."""
    return {
        "pages": [
            {
                "index": start + number,
                "markdown": markdown,
                "images": [],
                "dimensions": {"dpi": 200, "height": 2200, "width": 1700},
                "blocks": [{"type": "text", "content": markdown}] if markdown else [],
            }
            for number, markdown in enumerate(pages)
        ],
        "model": "mistral-ocr-4-1",
        "usage_info": {"pages_processed": len(pages) if billed is None else billed, "doc_size_bytes": 1000},
        "document_annotation": None,
    }


def recognizer(**options: Any) -> MistralRecognizer:
    """An adapter that waits for nothing between attempts."""
    options = {"sleep": lambda _s: None, "jitter": lambda delay: delay, **options}
    return MistralRecognizer(
        api_key=options.pop("api_key", KEY),
        model=options.pop("model", "mistral-ocr-latest"),
        timeout_seconds=options.pop("timeout", 10.0),
        **options,
    )


class Streaming(httpx.MockTransport):
    """A fake transport whose answers are streams, as a server's are: the adapter reads the bytes as they arrive."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        if not response.is_stream_consumed:
            return response
        return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content))


def answering(handler: Callable[[httpx.Request], httpx.Response], **options: Any) -> MistralRecognizer:
    """An adapter whose client answers through ``handler``."""
    built = recognizer(**options)
    built._client = httpx.Client(
        base_url="https://api.mistral.ai",
        headers=built._client.headers,
        follow_redirects=False,
        transport=Streaming(handler),
    )
    return built


def fails(response: Callable[[], httpx.Response], **options: Any) -> tuple[DomainError, int]:
    """The error a call raises when every answer is ``response``, and how many requests were made."""
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return response()

    with pytest.raises(DomainError) as raised:
        answering(handler, **options).recognize(PDF, "application/pdf", 2)
    return raised.value, calls


def refusal(status: int, code: str | None = None, **headers: str) -> Callable[[], httpx.Response]:
    """A refusal as the error glossary words one."""
    body = {"object": "error", "message": "CANARYMESSAGE about the file", "type": "x", "code": code}
    return lambda: httpx.Response(status, json=body, headers=headers)


def request_for(data: bytes, media_type: str, pages: int) -> Recorded:
    """The one request a call makes, to a stub on the loopback address."""
    with stub_server(lambda _r: (200, answer(*["text"] * pages))) as stub:
        built = recognizer()
        built._client = httpx.Client(base_url=stub.url, headers=built._client.headers, trust_env=False)
        built.recognize(data, media_type, pages)
    [request] = stub.requests
    return request


# -- What is sent (OCR-01) ------------------------------------------------------------------------------------------


def test_the_key_goes_in_a_header_and_the_file_in_the_body() -> None:
    request = request_for(PDF, "application/pdf", 2)
    assert (request.method, request.path) == ("POST", "/v1/ocr")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["accept-encoding"] == "identity"  # an answer is not to be compressed
    assert KEY not in request.path


def test_a_pdf_is_sent_as_a_document_with_the_pages_asked_for_alone() -> None:
    assert request_for(PDF, "application/pdf", 3).json() == {
        "model": "mistral-ocr-latest",
        "document": {
            "type": "document_url",
            "document_url": "data:application/pdf;base64," + base64.b64encode(PDF).decode(),
        },
        "pages": [0, 1, 2],
        "include_blocks": True,
        "include_image_base64": False,
    }


@pytest.mark.parametrize(("data", "kind"), [(png(), "image/png"), (jpeg(), "image/jpeg")])
def test_a_picture_is_sent_as_an_image_without_pages(data: bytes, kind: str) -> None:
    assert request_for(data, kind, 1).json() == {
        "model": "mistral-ocr-latest",
        "document": {"type": "image_url", "image_url": f"data:{kind};base64," + base64.b64encode(data).decode()},
        "include_blocks": True,
        "include_image_base64": False,
    }


def test_the_adapter_says_what_it_takes_and_which_host_it_talks_to() -> None:
    built = recognizer()
    assert (built.name, built.model) == ("mistral", "mistral-ocr-latest")
    assert (built.max_document_bytes, built.max_document_pages) == (50_000_000, 1_000)
    assert str(built._client.base_url) == "https://api.mistral.ai"
    assert not built._client.follow_redirects
    built.close()
    assert built._client.is_closed


def test_asking_for_no_page_sends_nothing() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("nothing is paid for")

    assert answering(handler).recognize(PDF, "application/pdf", 0) == Recognition((), 0)


# -- What an answer becomes (OCR-01, OCR-03) ------------------------------------------------------------------------


def read(body: Any, pages: int = 3) -> Recognition:
    return answering(lambda _r: httpx.Response(200, json=body)).recognize(PDF, "application/pdf", pages)


def test_each_page_is_the_markdown_of_its_index() -> None:
    shuffled = answer("one", "two", "three")
    shuffled["pages"].reverse()
    assert read(shuffled) == Recognition(("one", "two", "three"), 3)


def test_the_placeholders_of_the_pictures_are_left_out() -> None:
    """Mistral writes ``![img-0.jpeg](img-0.jpeg)`` where a page held a picture: the pictures are not asked for, so
    the reference points at nothing."""
    body = answer("Total\n\n![img-0.jpeg](img-0.jpeg)\n![img-12.png](img-12.png)\nEnd ![a](https://example.com/a)")
    assert read(body, 1).pages == ("Total\n\n\n\nEnd ![a](https://example.com/a)",)


@pytest.mark.parametrize("unit", ["![img-", "![img-1.jpeg](img-", "![", "](img-0.jpeg)"])
def test_a_page_of_near_placeholders_is_read_in_time(unit: str) -> None:
    body = answer(unit * (1_000_000 // len(unit)))
    started = time.thread_time()
    read(body, 1)
    assert time.thread_time() - started < 2.0


def test_the_words_of_a_blank_page_are_dropped_when_other_pages_have_blocks() -> None:
    """Mistral's documented step against text it invents for an empty page: a page without blocks has none."""
    body = answer("real words", "invented words")
    body["pages"][1]["blocks"] = []
    assert read(body, 2).pages == ("real words", "")


def test_without_blocks_on_any_page_the_words_are_kept() -> None:
    """A model that returns no blocks: the check does not apply."""
    body = answer("one", "two")
    for page in body["pages"]:
        page["blocks"] = []
    assert read(body, 2).pages == ("one", "two")
    for page in body["pages"]:
        page["blocks"] = None
    assert read(body, 2).pages == ("one", "two")


def test_a_complete_answer_numbered_from_one_is_read_as_one() -> None:
    """The reference says pages are numbered from 0, and its own example numbers them from 1: a complete answer of
    ``1`` to the pages asked for can only be that."""
    assert read(answer("one", "two", "three", start=1)).pages == ("one", "two", "three")


def test_an_answer_numbered_from_one_that_left_a_page_out_keeps_its_numbering() -> None:
    """Pages 0 to 2 were asked for: an answer that holds a page 3 and no page 0 can only be numbered from 1."""
    body = answer("one", "two", "three", start=1)
    del body["pages"][1]
    assert read(body).pages == ("one", "", "three")
    assert read(answer("one", "two", "three", start=1), 1).pages == ("one",)


def test_an_answer_numbered_from_zero_that_left_the_first_page_out_keeps_its_numbering() -> None:
    """Pages 0 to 2 were asked for and no page 3 is answered, so nothing says the numbers start at 1."""
    body = answer("one", "two", "three")
    del body["pages"][0]
    assert read(body).pages == ("", "two", "three")


def test_pages_the_provider_left_out_are_empty() -> None:
    body = answer("one", "two", "three")
    del body["pages"][1]
    assert read(body) == Recognition(("one", "", "three"), 3)
    assert read({**answer(), "usage_info": {"pages_processed": 0}}) == Recognition(("", "", ""), 0)


def test_pages_that_were_not_asked_for_are_left_out() -> None:
    assert read(answer("one", "two", "three", "four"), 2).pages == ("one", "two")


@pytest.mark.parametrize(
    "usage", [None, {}, {"pages_processed": "3"}, {"pages_processed": True}, {"pages_processed": -1}, "3"]
)
def test_a_bill_that_cannot_be_read_counts_the_pages_asked_for(usage: Any) -> None:
    body = {**answer("one", billed=1), "usage_info": usage}
    assert read(body).pages_billed == 3


def test_a_bill_for_more_pages_than_asked_is_passed_on() -> None:
    assert read(answer("one", billed=5), 1).pages_billed == 5


def _entry(**changes: Any) -> dict[str, Any]:
    return {"index": 0, "markdown": "text", "blocks": [], **changes}


@pytest.mark.parametrize(
    "body",
    [
        "not an object",
        {},
        {"pages": "three"},
        {"pages": ["text"]},
        {"pages": [_entry(index=True)]},
        {"pages": [_entry(index="0")]},
        {"pages": [_entry(index=-1)]},
        {"pages": [_entry(index=None)]},
        {"pages": [_entry(), _entry()]},
        {"pages": [_entry(markdown=None)]},
        {"pages": [_entry(blocks="none")]},
        {"pages": [_entry(index=n) for n in range(1_001)]},
    ],
    ids=[
        "a string",
        "no pages",
        "pages not a list",
        "a page not an object",
        "an index that is a boolean",
        "an index that is a string",
        "a negative index",
        "no index",
        "a page twice",
        "no markdown",
        "blocks not a list",
        "more pages than a document has",
    ],
)
def test_an_answer_that_cannot_be_used_is_not_asked_for_again(body: Any) -> None:
    """It may be billed (OCR-03)."""
    raised, calls = fails(lambda: httpx.Response(200, json=body))
    assert (type(raised), calls) == (UnansweredError, 1)


@pytest.mark.parametrize(
    "response",
    [
        lambda: httpx.Response(200, content=b"not json"),
        lambda: httpx.Response(200, content=b"[" * 100_000),
        lambda: httpx.Response(200, content=b"x", headers={"content-encoding": "gzip"}),
    ],
    ids=["not json", "nested too deep", "compressed"],
)
def test_an_answer_that_cannot_be_read_is_not_asked_for_again(response: Callable[[], httpx.Response]) -> None:
    raised, calls = fails(response)
    assert (type(raised), calls) == (UnansweredError, 1)


def test_an_answer_larger_than_any_reading_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapter, "MAX_RESPONSE_BYTES", 10_000)
    raised, calls = fails(lambda: httpx.Response(200, json=answer("x" * 100_000)))
    assert (type(raised), calls) == (UnansweredError, 1)


@pytest.mark.parametrize(
    ("content", "headers", "reason"),
    # One byte, so that the fake response can be built: httpx unpacks a longer one there.
    [(b"x", {"content-encoding": "gzip"}, "answer_compressed"), (b"x" * 100, {}, "answer_too_large")],
)
def test_the_log_says_why_an_answer_was_not_read(
    content: bytes,
    headers: dict[str, str],
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(adapter, "MAX_RESPONSE_BYTES", 10)
    with caplog.at_level(logging.WARNING):
        fails(lambda: httpx.Response(200, content=content, headers=headers))
    [record] = [record for record in caplog.records if record.getMessage() == "ocr_request_failed"]
    assert record.reason == reason  # type: ignore[attr-defined]


def test_a_megabyte_for_one_page_is_passed_on() -> None:
    """The files pack bounds what it keeps; the adapter only what it reads."""
    assert read(answer("x" * 1_000_000), 1).pages == ("x" * 1_000_000,)


# -- Refusals and failures (OCR-03) ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (refusal(400, "3310"), UnreadableDocumentError),
        (refusal(400, "3730"), DocumentTooLargeError),
        (refusal(413), DocumentTooLargeError),
        (refusal(400, "1234"), InvalidRequestError),
        (refusal(400), InvalidRequestError),
        # A model that is not there (the error glossary: 400 with code 1500), or a field the endpoint does not take
        # (422): the operator's to set right, never the file's, which is tried again rather than failed at once.
        (refusal(400, "1500"), ProviderRejectedError),
        (refusal(422), ProviderRejectedError),
        (refusal(415), InvalidRequestError),
        (refusal(401), ProviderRejectedError),
        (refusal(403), ProviderRejectedError),
        (refusal(404), ProviderRejectedError),
        (refusal(405), ProviderRejectedError),
        (lambda: httpx.Response(302, headers={"location": "https://elsewhere.invalid/"}), ProviderRejectedError),
        (refusal(402, "2300"), BudgetExceededError),
        (refusal(408), DependencyUnavailableError),
    ],
)
def test_a_refusal_is_told_by_its_status_and_code_and_not_asked_again(
    response: Callable[[], httpx.Response], error: type[DomainError]
) -> None:
    raised, calls = fails(response)
    assert (type(raised), calls) == (error, 1)
    assert "CANARY" not in raised.public_message


def test_a_used_up_plan_is_a_budget_that_ends_later() -> None:
    raised, _ = fails(refusal(402, "2301"))
    assert isinstance(raised, BudgetExceededError)
    assert raised.retry_after_seconds == 3_600


@pytest.mark.parametrize("status", [429, 503])
def test_a_call_that_was_not_accepted_is_sent_again(status: int) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status) if calls < 3 else httpx.Response(200, json=answer("done"))

    assert answering(handler).recognize(PDF, "application/pdf", 1).pages == ("done",)
    assert calls == 3


@pytest.mark.parametrize("status", [429, 503])
def test_a_call_still_refused_after_two_retries_did_not_run(status: int) -> None:
    """``DependencyUnavailableError`` and not ``UnansweredError``: it was surely not run, and may be tried later."""
    raised, calls = fails(refusal(status, "1300"))
    assert (type(raised), calls) == (DependencyUnavailableError, 3)


def test_the_wait_the_provider_asks_for_is_made_when_it_fits() -> None:
    slept: list[float] = []
    _, calls = fails(refusal(429, "1300", **{"retry-after": "2"}), sleep=slept.append)
    assert (calls, slept) == (3, [2.0, 2.0])
    slept.clear()
    _, calls = fails(refusal(429, "1300", **{"retry-after": "60"}), sleep=slept.append)
    assert (calls, slept) == (1, [])


def test_a_limit_of_no_pages_a_minute_needs_an_operator() -> None:
    """The documentation: with ``x-ratelimit-limit-ocr-pages-minute`` 0, retrying does not help."""
    raised, calls = fails(refusal(429, "1300", **{"x-ratelimit-limit-ocr-pages-minute": "0"}))
    assert (type(raised), calls) == (ProviderRejectedError, 1)


@pytest.mark.parametrize(
    ("status", "error", "sent"),
    [(401, ProviderRejectedError, 1), (429, DependencyUnavailableError, 3), (500, UnansweredError, 1)],
)
def test_a_compressed_refusal_is_told_by_its_status(status: int, error: type[DomainError], sent: int) -> None:
    """Its body is not unpacked, so it has no code: the status alone says what happened."""
    refused = httpx.Response(status, content=b"x", headers={"content-encoding": "gzip"})
    raised, calls = fails(lambda: refused)
    assert (type(raised), calls) == (error, sent)


def test_a_code_given_as_a_number_is_read_as_one(caplog: pytest.LogCaptureFixture) -> None:
    """The glossary words a code as a string, and some of Mistral's error shapes give a number."""
    with caplog.at_level(logging.WARNING):
        raised, _ = fails(lambda: httpx.Response(400, json={"object": "error", "code": 3310}))
    assert type(raised) is UnreadableDocumentError
    [record] = [record for record in caplog.records if record.getMessage() == "ocr_request_failed"]
    assert record.reason == "3310"  # type: ignore[attr-defined]


@pytest.mark.parametrize("code", ["invalid_model", "CANARY_FILE", "3310 about the file", -3310, 33.1, True, ["3310"]])
def test_only_a_number_is_a_code(code: object, caplog: pytest.LogCaptureFixture) -> None:
    """Anything else could repeat what was sent: it decides nothing and is not written down (OCR-05)."""
    with caplog.at_level(logging.WARNING):
        raised, _ = fails(lambda: httpx.Response(400, json={"object": "error", "code": code}))
    assert type(raised) is InvalidRequestError
    [record] = [record for record in caplog.records if record.getMessage() == "ocr_request_failed"]
    assert record.reason == ""  # type: ignore[attr-defined]


@pytest.mark.parametrize("status", [500, 502, 504, 520, 599])
def test_a_server_that_may_have_run_the_call_is_not_asked_again(status: int) -> None:
    raised, calls = fails(refusal(status, "3000"))
    assert (type(raised), calls) == (UnansweredError, 1)


@pytest.mark.parametrize(
    "error",
    [httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError, httpx.WriteTimeout, httpx.WriteError],
)
def test_a_call_that_was_sent_and_not_answered_is_not_sent_again(error: type[httpx.TransportError]) -> None:
    """OCR-03: it may have been run and billed."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise error("lost", request=request)

    with pytest.raises(UnansweredError):
        answering(handler).recognize(PDF, "application/pdf", 1)
    assert calls == 1


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout])
def test_a_connection_that_failed_before_the_call_left_is_tried_again(error: type[httpx.TransportError]) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise error("refused", request=request)

    with pytest.raises(DependencyUnavailableError) as raised:
        answering(handler).recognize(PDF, "application/pdf", 1)
    assert not isinstance(raised.value, UnansweredError)
    assert calls == 3


def test_an_answer_still_arriving_at_the_deadline_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1_000.0]
    monkeypatch.setattr(adapter, "time", SimpleNamespace(monotonic=lambda: now[0], time=time.time))

    class Slow(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield b'{"pages": ['
            now[0] += 11.0  # past the 10 s of the call
            yield b"]}"

    raised, calls = fails(lambda: httpx.Response(200, stream=Slow()))
    assert (type(raised), calls) == (UnansweredError, 1)


def test_one_deadline_bounds_the_call_and_its_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1_000.0]
    monkeypatch.setattr(adapter, "time", SimpleNamespace(monotonic=lambda: now[0], time=time.time))
    timeouts: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"]["read"])
        if len(timeouts) == 1:
            now[0] += 7.0
            return httpx.Response(503, headers={"retry-after": "1"})
        return httpx.Response(200, json=answer("x"))

    def sleep(seconds: float) -> None:
        now[0] += seconds

    answering(handler, sleep=sleep).recognize(PDF, "application/pdf", 1)
    assert timeouts == [pytest.approx(10.0), pytest.approx(2.0)]


def test_nothing_is_sent_with_no_time_left() -> None:
    raised, calls = fails(refusal(500), timeout=0.0)
    assert (type(raised), calls) == (DependencyUnavailableError, 0)
    assert not isinstance(raised, UnansweredError)


# -- What is written down (OCR-05) ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "response",
    [refusal(400, "3310"), refusal(429, "1300"), refusal(500, "CANARYCODE"), lambda: httpx.Response(200, json={})],
    ids=["unreadable", "rate limited", "server error", "unusable"],
)
def test_neither_the_key_nor_the_file_is_written_down(
    response: Callable[[], httpx.Response], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        raised, _ = fails(response)
    written = "\n".join(
        [json.dumps({k: str(v) for k, v in record.__dict__.items()}) for record in caplog.records]
        + traceback.format_exception(raised)
        + [str(raised), repr(raised)]
    )
    for secret in (KEY, "CANARY", base64.b64encode(PDF).decode()[:40]):
        assert secret not in written
    assert any(record.getMessage() == "ocr_request_failed" for record in caplog.records)


def test_a_refusal_is_logged_with_its_provider_status_and_numeric_code(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        fails(refusal(400, "3310"))
    [record] = [record for record in caplog.records if record.getMessage() == "ocr_request_failed"]
    assert (record.provider, record.http_status, record.reason) == ("mistral", 400, "3310")  # type: ignore[attr-defined]


# -- The mock (OCR-01) ----------------------------------------------------------------------------------------------


def test_the_mock_answers_one_sentence_for_each_page_and_says_that_nothing_was_read() -> None:
    mock = MockRecognizer()
    reading = mock.recognize(PDF, "application/pdf", 3)
    assert reading.pages_billed == 3
    assert len(set(reading.pages)) == 3
    for number, page in enumerate(reading.pages, start=1):
        assert page == f"Mock text of page {number}: no provider read this file. Set OCR_MODE to sandbox to read it."
    assert (mock.name, mock.model) == ("mock", "")
    assert mock.recognize(png(), "image/png", 1).pages_billed == 1
    assert mock.recognize(PDF, "application/pdf", 0) == Recognition((), 0)
    mock.close()

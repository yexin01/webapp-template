"""Scans through the files pack (OCR-01 to OCR-05): a PDF without a text layer and a picture are read in the worker that
reads every upload, their pages become parts of the file, and what stops a reading is said of the file.

The recognizer is the pack's mock or one that answers what a test tells it to, so the evidence is mocked.
"""

from __future__ import annotations

import base64
import json
import logging
import traceback
from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx
import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.kernel.tenancy import Role
from app.modules.files.adapters.extraction import extract
from app.modules.identity.domain import ExternalMembership
from app.modules.ocr.domain import (
    DocumentTooLargeError,
    Recognition,
    UnansweredError,
    UnreadableDocumentError,
    media_type,
)
from tests.conftest import Harness, superuser_query
from tests.files_documents import pdf
from tests.integration.test_files_api import (  # noqa: F401 - the fixtures of the files API
    ACME,
    FILES,
    ORG_FILES,
    TEXT,
    declare,
    events,
    new_harness_fixture,
    outbox_of,
    put_file,
    run_job,
    send,
    status_of,
)
from tests.ocr_pictures import jpeg, png, tiff, webp
from tests.unit.test_ocr_adapters import answer, answering, refusal

pytestmark = pytest.mark.db

PDF_TYPE = "application/pdf"
SCAN = pdf(["", ""])  # two pages with no text layer
KEY = "canary-ocr-key-not-real-000"


class Scripted:
    """A recognizer that answers what it was told to, in turn; its last answer stays. ``on_call`` runs while a call is
    under way."""

    name, model = "scripted", ""
    max_document_bytes, max_document_pages = 50_000_000, 1_000

    def __init__(self, *answers: tuple[str, ...] | Exception, on_call: Callable[[], None] | None = None) -> None:
        self.answers = list(answers)
        self.on_call = on_call
        self.calls: list[tuple[str, int, int]] = []  # the type, the pages asked for, the bytes

    def recognize(self, data: bytes, media_type: str, max_pages: int) -> Recognition:
        self.calls.append((media_type, max_pages, len(data)))
        if self.on_call is not None:
            self.on_call()
        answer_now = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer_now, Exception):
            raise answer_now
        return Recognition(answer_now, pages_billed=max_pages)

    def close(self) -> None:
        pass


@pytest.fixture(name="scans")
def scans_fixture(new_harness: Callable[..., Harness]) -> Callable[..., Harness]:
    """A deployment that reads scans: with the pack's mock, or with ``recognizer``."""

    def factory(recognizer: Any = None, **settings: Any) -> Harness:
        overrides = {} if recognizer is None else {"text_recognizer": recognizer}
        return new_harness(settings_overrides={"ocr_mode": "mock", **settings}, **overrides)

    return factory


def parts_of(h: Harness, file_id: str) -> list[tuple[str, str]]:
    return superuser_query(
        h.database_url, "SELECT label, text FROM app.file_parts WHERE file_id = %s ORDER BY position", (file_id,)
    )


def pages_used(h: Harness, headers: dict[str, str]) -> int:
    body = h.client.get("/api/v1/ocr", headers=headers).json()
    return int(body["pages_used_today"])


def pages_counted(h: Harness) -> int:
    """The pages counted for users, whichever the day: the clock stands at the time of day the test runs at, so
    ``drain_later`` can pass midnight, where the day's count that the route gives starts again."""
    [(total,)] = superuser_query(
        h.database_url,
        "SELECT coalesce(sum(hits), 0) FROM app.rate_limit_counters WHERE bucket_key LIKE 'ocr:pages:user:%%'",
    )
    return int(total)


def drain_later(h: Harness, seconds: int = 3_700) -> None:
    h.clock.advance(seconds=seconds)
    run_job(h, "drain-outbox")


# -- What is read (OCR-01) -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n", b"\xef\xbb\xbf \r\n%PDF-1.4\n"],
    ids=["plain", "after a mark and spaces"],
)
def test_a_pdf_is_known_to_the_recognizer_as_the_files_reader_knows_it(data: bytes) -> None:
    assert media_type(data) == "application/pdf"
    assert extract(data, "application/pdf").detected_type == "application/pdf"


def test_a_pdf_without_a_text_layer_is_read_page_by_page(scans: Callable[..., Harness]) -> None:
    h = scans()
    alice = h.login("user_alice")
    file = put_file(h, alice, name="scan.pdf", media_type=PDF_TYPE, content=SCAN)
    body = h.client.get(f"{FILES}/{file['id']}", headers=alice).json()
    assert (body["status"], body["code"], body["detected_type"]) == ("ready", None, PDF_TYPE)
    items = h.client.get(f"{FILES}/{file['id']}/text", headers=alice).json()["items"]
    assert [(item["position"], item["label"]) for item in items] == [(1, "Page 1 (scan)"), (2, "Page 2 (scan)")]
    assert items[1]["text"] == "Mock text of page 2: no provider read this file. Set OCR_MODE to sandbox to read it."
    assert body["characters"] == sum(len(item["text"]) for item in items)
    assert pages_used(h, alice) == 2
    assert len(events(h, "files.file_ready")) == 1


@pytest.mark.parametrize(
    ("content", "declared", "detected"),
    [
        (png(), "image/png", "image/png"),
        (jpeg(), "image/jpeg", "image/jpeg"),
        (webp(), "image/webp", "image/webp"),
        (tiff(b"II"), "image/tiff", "image/tiff"),
        (tiff(b"MM"), "application/octet-stream", "image/tiff"),
        (png(), "text/plain", "image/png"),  # what it is comes from its bytes, never from what was declared
    ],
    ids=["png", "jpeg", "webp", "tiff", "tiff undeclared", "png declared as text"],
)
def test_a_picture_is_read_as_one_page(
    scans: Callable[..., Harness], content: bytes, declared: str, detected: str
) -> None:
    recognizer = Scripted(("Words of the picture",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="photo", media_type=declared, content=content)
    body = h.client.get(f"{FILES}/{file['id']}", headers=alice).json()
    assert (body["status"], body["code"], body["detected_type"]) == ("ready", None, detected)
    assert parts_of(h, file["id"]) == [("Page 1 (scan)", "Words of the picture")]
    assert recognizer.calls == [(detected, 1, len(content))]


def test_of_a_tiff_of_several_pages_the_first_is_read_and_the_part_says_so(scans: Callable[..., Harness]) -> None:
    """OCR-04: a recognizer reads one page of a picture, and the reader of the file is told what is missing."""
    recognizer = Scripted(("Words of the first page",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    content = tiff(pages=3)
    file = put_file(h, alice, name="fax.tiff", media_type="image/tiff", content=content)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert parts_of(h, file["id"]) == [("Page 1 (scan), the first of 3 pages", "Words of the first page")]
    assert recognizer.calls == [("image/tiff", 1, len(content))]


def test_a_picture_of_twenty_megabytes_is_read(scans: Callable[..., Harness]) -> None:
    content = png() + b"\x00" * (20_000_000 - len(png()) - 1_000)  # just under FILES_MAX_BYTES
    recognizer = Scripted(("large",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="large.png", media_type="image/png", content=content)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert recognizer.calls == [("image/png", 1, len(content))]


def test_bytes_declared_a_picture_that_hold_text_are_read_as_text(scans: Callable[..., Harness]) -> None:
    recognizer = Scripted(("never",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="notes.png", media_type="image/png", content=TEXT)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert parts_of(h, file["id"]) == [("Document", TEXT.decode())]
    assert recognizer.calls == []


def test_a_pdf_with_text_on_some_pages_is_not_recognized(scans: Callable[..., Harness]) -> None:
    """It has a text layer, so its pictures stay unread: the guide says so."""
    recognizer = Scripted(("never",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="mixed.pdf", media_type=PDF_TYPE, content=pdf(["A typed page", ""]))
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert parts_of(h, file["id"]) == [("Page 1", "A typed page")]
    assert (recognizer.calls, pages_used(h, alice)) == ([], 0)


def test_a_long_scan_is_read_up_to_the_pages_of_a_file_and_says_so(scans: Callable[..., Harness]) -> None:
    """OCR-03, OCR-04: the first OCR_MAX_PAGES_PER_FILE pages of 400 are asked for, and the last part says so."""
    recognizer = Scripted(tuple(f"words of page {n}" for n in range(1, 51)))
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="book.pdf", media_type=PDF_TYPE, content=pdf([""] * 400))
    assert status_of(h, alice, file["id"]) == ("ready", None)
    labels = [label for label, _ in parts_of(h, file["id"])]
    assert len(labels) == 50
    assert labels[0] == "Page 1 (scan)"
    assert labels[-1] == "Page 50 (scan), the first 50 of 400 pages"
    assert [(kind, asked) for kind, asked, _ in recognizer.calls] == [(PDF_TYPE, 50)]
    assert pages_used(h, alice) == 50


def test_a_scan_longer_than_the_recognizer_takes_is_too_large_and_costs_nothing(
    scans: Callable[..., Harness],
) -> None:
    recognizer = Scripted(("never",))
    recognizer.max_document_pages = 3
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="long.pdf", media_type=PDF_TYPE, content=pdf([""] * 4))
    assert status_of(h, alice, file["id"]) == ("failed", "too_large")
    assert (recognizer.calls, pages_used(h, alice)) == ([], 0)


def test_a_picture_that_is_not_one_is_damaged_and_costs_nothing(scans: Callable[..., Harness]) -> None:
    recognizer = Scripted(("never",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    content = b"\x89PNG\r\n\x1a\n" + b"garbage " * 100
    file = put_file(h, alice, name="broken.png", media_type="image/png", content=content)
    assert status_of(h, alice, file["id"]) == ("failed", "damaged")
    assert (recognizer.calls, pages_used(h, alice)) == ([], 0)


def test_with_reading_off_a_file_is_what_it_is_without_the_pack(new_harness: Callable[..., Harness]) -> None:
    h = new_harness()  # OCR_MODE=disabled
    alice = h.login("user_alice")
    scanned = put_file(h, alice, name="scan.pdf", media_type=PDF_TYPE, content=SCAN)
    assert status_of(h, alice, scanned["id"]) == ("unsupported", "no_text")
    for content, declared in ((png(), "image/png"), (tiff(b"II"), "image/tiff"), (jpeg(), "application/octet-stream")):
        picture = put_file(h, alice, name="photo", media_type=declared, content=content)
        assert status_of(h, alice, picture["id"]) == ("unsupported", "unsupported_type")
    assert pages_used(h, alice) == 0


# -- What the recognizer answers is text from outside (OCR-03) --------------------------------------------------------


@pytest.mark.parametrize(
    ("answered", "parts"),
    [
        (("only the first page",), [("Page 1 (scan)", "only the first page")]),
        (("", "only the second"), [("Page 2 (scan)", "only the second")]),
    ],
    ids=["fewer pages than asked", "a blank page"],
)
def test_a_short_answer_keeps_the_pages_it_gave(
    scans: Callable[..., Harness], answered: tuple[str, ...], parts: list[tuple[str, str]]
) -> None:
    h = scans(Scripted(answered))
    alice = h.login("user_alice")
    file = put_file(h, alice, name="scan.pdf", media_type=PDF_TYPE, content=SCAN)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert parts_of(h, file["id"]) == parts


@pytest.mark.parametrize("answered", [(), ("", "  \n "), ("\u200b\u200b", "\u2800")], ids=["none", "blank", "unseen"])
def test_an_answer_with_nothing_to_read_leaves_no_text(
    scans: Callable[..., Harness], answered: tuple[str, ...]
) -> None:
    h = scans(Scripted(answered))
    alice = h.login("user_alice")
    file = put_file(h, alice, name="scan.pdf", media_type=PDF_TYPE, content=SCAN)
    assert status_of(h, alice, file["id"]) == ("unsupported", "no_text")
    assert parts_of(h, file["id"]) == []


def test_a_megabyte_for_one_page_is_cut_into_parts_within_the_bounds(scans: Callable[..., Harness]) -> None:
    h = scans(Scripted(("word " * 200_000, "end")))
    alice = h.login("user_alice")
    file = put_file(h, alice, name="scan.pdf", media_type=PDF_TYPE, content=SCAN)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    parts = parts_of(h, file["id"])
    assert [label for label, _ in parts[:2]] == ["Page 1 (scan)", "Page 1 (scan) (2)"]
    assert parts[-1] == ("Page 2 (scan)", "end")
    assert max(len(text) for _, text in parts) <= 100_000
    assert "".join(text for _, text in parts[:-1]).split() == ["word"] * 200_000


def test_an_answer_past_the_bounds_of_a_file_is_too_large(scans: Callable[..., Harness]) -> None:
    h = scans(Scripted(("x" * 5_000_001,)))
    alice = h.login("user_alice")
    file = put_file(h, alice, name="photo.png", media_type="image/png", content=png())
    assert status_of(h, alice, file["id"]) == ("failed", "too_large")
    assert parts_of(h, file["id"]) == []


def test_hidden_characters_are_removed_and_markup_stays_text(scans: Callable[..., Harness]) -> None:
    h = scans(Scripted(("<script>alert(1)</script> pay\u200b \u202eeve\u202c now",)))
    alice = h.login("user_alice")
    file = put_file(h, alice, name="photo.png", media_type="image/png", content=png())
    [(label, text)] = parts_of(h, file["id"])
    assert (label, text) == ("Page 1 (scan)", "<script>alert(1)</script> pay eve now")


# -- The day's pages (OCR-04) ----------------------------------------------------------------------------------------


def test_a_day_whose_pages_are_used_up_says_so_and_the_file_can_be_uploaded_again(
    scans: Callable[..., Harness],
) -> None:
    h = scans(ocr_max_pages_per_file=2, ocr_pages_per_user_per_day=3, ocr_pages_global_per_day=100)
    alice = h.login("user_alice")
    first = put_file(h, alice, name="a.pdf", media_type=PDF_TYPE, content=SCAN)
    assert status_of(h, alice, first["id"]) == ("ready", None)
    second = put_file(h, alice, name="b.pdf", media_type=PDF_TYPE, content=SCAN)  # 2 more would pass 3
    assert status_of(h, alice, second["id"]) == ("unsupported", "scan_limit")
    [failed] = events(h, "files.file_failed")
    assert failed["code"] == "scan_limit"
    assert pages_used(h, alice) == 2
    third = put_file(h, alice, name="c.png", media_type="image/png", content=png())  # one page still fits
    assert status_of(h, alice, third["id"]) == ("ready", None)
    h.clock.advance(days=1)
    again = put_file(h, alice, name="b.pdf", media_type=PDF_TYPE, content=SCAN)
    assert status_of(h, alice, again["id"]) == ("ready", None)


def test_the_pages_of_an_organizations_file_count_against_whoever_uploaded_it(
    scans: Callable[..., Harness],
) -> None:
    h = scans()
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    bob = h.login("user_bob")
    file = put_file(h, bob, base=ORG_FILES, name="b.png", media_type="image/png", content=png())
    assert status_of(h, bob, file["id"], base=ORG_FILES) == ("ready", None)
    assert pages_used(h, bob) == 1


def test_everyones_pages_of_the_day_are_one_count(scans: Callable[..., Harness]) -> None:
    h = scans(ocr_max_pages_per_file=2, ocr_pages_per_user_per_day=2, ocr_pages_global_per_day=2)
    alice, bob = h.login("user_alice"), h.login("user_bob")
    assert status_of(h, alice, put_file(h, alice, media_type=PDF_TYPE, content=SCAN)["id"]) == ("ready", None)
    refused = put_file(h, bob, name="b.png", media_type="image/png", content=png())
    assert status_of(h, bob, refused["id"]) == ("unsupported", "scan_limit")
    assert pages_used(h, bob) == 0  # the refusal for everyone gives his own page back


# -- A recognizer that fails -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure", [DependencyUnavailableError("down"), ProviderRejectedError()], ids=["down or busy", "a refused key"]
)
def test_a_provider_that_is_down_is_tried_again_and_the_pages_are_given_back(
    scans: Callable[..., Harness], failure: Exception
) -> None:
    recognizer = Scripted(failure, ("recovered",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="photo.png", media_type="image/png", content=png())
    assert status_of(h, alice, file["id"]) == ("processing", None)
    assert pages_used(h, alice) == 0
    assert outbox_of(h, "files.uploaded") == [{"status": "pending", "attempts": 1}]
    drain_later(h)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert parts_of(h, file["id"]) == [("Page 1 (scan)", "recovered")]
    assert (len(recognizer.calls), pages_used(h, alice)) == (2, 1)


def test_a_provider_that_stays_down_leaves_the_file_failed(scans: Callable[..., Harness]) -> None:
    recognizer = Scripted(DependencyUnavailableError("down"))
    h = scans(recognizer, outbox_max_attempts=2)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="photo.png", media_type="image/png", content=png())
    drain_later(h)
    assert status_of(h, alice, file["id"]) == ("failed", "processing_failed")
    assert (len(recognizer.calls), pages_used(h, alice)) == (2, 0)


def test_a_call_that_may_have_been_billed_is_never_sent_again(scans: Callable[..., Harness]) -> None:
    """ADR-0010 G16 item 4: a time-out while the answer is read, or an answer that cannot be used."""
    recognizer = Scripted(UnansweredError(), ("never",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="scan.pdf", media_type=PDF_TYPE, content=SCAN)
    assert status_of(h, alice, file["id"]) == ("failed", "processing_failed")
    drain_later(h)
    assert (len(recognizer.calls), pages_counted(h)) == (1, 2)  # what may have been billed stays counted
    assert outbox_of(h, "files.uploaded") == [{"status": "processed", "attempts": 1}]


def test_an_answer_that_cannot_be_saved_has_the_file_read_again(
    scans: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The exception OCR-03 names: nothing says the file was read, so it is read, and billed, once more."""
    recognizer = Scripted(("read",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    service = h.container.files.service
    finish, saves = service._finish, []

    def fails_once(*arguments: Any) -> None:
        saves.append(arguments)
        if len(saves) == 1:
            raise RuntimeError("the database went away")
        finish(*arguments)

    monkeypatch.setattr(service, "_finish", fails_once)
    file = put_file(h, alice, name="photo.png", media_type="image/png", content=png())
    assert status_of(h, alice, file["id"]) == ("processing", None)
    drain_later(h)
    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert (len(recognizer.calls), pages_counted(h)) == (2, 2)


@pytest.mark.parametrize(
    ("refused", "code"),
    [
        (InvalidRequestError("content refused"), "processing_failed"),
        (UnreadableDocumentError(), "damaged"),
        (DocumentTooLargeError(), "too_large"),
    ],
    ids=["for its content", "unreadable", "too large"],
)
def test_a_file_the_recognizer_refuses_fails_at_once(
    scans: Callable[..., Harness], refused: DomainError, code: str
) -> None:
    recognizer = Scripted(refused)
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="photo.png", media_type="image/png", content=png())
    assert status_of(h, alice, file["id"]) == ("failed", code)
    drain_later(h)
    assert len(recognizer.calls) == 1


@pytest.mark.parametrize("attempts", [1, 8], ids=["on its last attempt", "with attempts left"])
def test_a_used_up_plan_is_waited_out_without_counting_an_attempt(scans: Callable[..., Harness], attempts: int) -> None:
    recognizer = Scripted(BudgetExceededError(3_600), ("read now",))
    h = scans(recognizer, outbox_max_attempts=attempts)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="photo.png", media_type="image/png", content=png())
    assert status_of(h, alice, file["id"]) == ("processing", None)
    assert outbox_of(h, "files.uploaded") == [{"status": "pending", "attempts": 0}]
    assert pages_used(h, alice) == 0
    drain_later(h)
    assert status_of(h, alice, file["id"]) == ("ready", None)


@pytest.mark.parametrize(
    ("base", "table", "marked"),
    [
        (FILES, "users", "clerk_user_id = 'user_alice'"),
        (ORG_FILES, "organizations", f"clerk_org_id = '{ACME}'"),
    ],
    ids=["a person", "an organization"],
)
def test_a_scan_that_waits_is_not_sent_once_its_owner_is_deleted(
    scans: Callable[..., Harness], base: str, table: str, marked: str
) -> None:
    """A used-up plan holds a scan back for hours. A provider is sent nothing of an account that is deleted meanwhile."""
    recognizer = Scripted(BudgetExceededError(3_600), ("read now",))
    h = scans(recognizer)
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    alice = h.login("user_alice")
    file = put_file(h, alice, base=base, name="photo.png", media_type="image/png", content=png())
    assert len(recognizer.calls) == 1
    superuser_query(h.database_url, f"UPDATE app.{table} SET deleted_at = now() WHERE {marked}")

    drain_later(h)

    assert len(recognizer.calls) == 1
    # As without a recognizer: it is said of the file, and nothing waits any more.
    state = "SELECT status, code FROM app.files WHERE id = %s"
    assert superuser_query(h.database_url, state, (file["id"],)) == [("unsupported", "unsupported_type")]
    assert outbox_of(h, "files.uploaded") == [{"status": "processed", "attempts": 1}]
    assert pages_counted(h) == 0


def test_a_recognizer_with_no_room_is_not_asked_again_within_half_a_minute(scans: Callable[..., Harness]) -> None:
    """However soon it says to come back: a worker that asks again at once finds no room again."""
    recognizer = Scripted(RateLimitedError(retry_after_seconds=1), ("read now",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    file = put_file(h, alice, name="photo.png", media_type="image/png", content=png())
    drain_later(h, seconds=29)
    assert (len(recognizer.calls), status_of(h, alice, file["id"])) == (1, ("processing", None))
    drain_later(h, seconds=2)
    assert (len(recognizer.calls), status_of(h, alice, file["id"])) == (2, ("ready", None))


def test_a_file_deleted_while_it_is_recognized_leaves_nothing(scans: Callable[..., Harness]) -> None:
    recognizer = Scripted(("read",))
    h = scans(recognizer)
    alice = h.login("user_alice")
    created = declare(h, alice, name="photo.png", media_type="image/png", content=png())
    file_id = created["file"]["id"]
    recognizer.on_call = lambda: h.container.files.service.delete(h.context("user_alice"), UUID(file_id), None)
    assert send(h, created["upload"], png()).status_code == 200
    assert h.client.post(f"{FILES}/{file_id}/complete", headers=alice).status_code == 200
    assert len(recognizer.calls) == 1
    assert h.client.get(f"{FILES}/{file_id}", headers=alice).status_code == 404
    assert parts_of(h, file_id) == []
    assert events(h, "files.file_ready") == events(h, "files.file_failed") == []
    assert outbox_of(h, "files.uploaded") == [{"status": "processed", "attempts": 1}]
    assert pages_used(h, alice) == 1  # it was read, and billed


# -- What is written down (OCR-05) -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "respond",
    [
        lambda: httpx.Response(200, json=answer("CANARYWORDS of the page")),
        refusal(401),
        refusal(500, "CANARYCODE"),
        refusal(400, "3310"),
    ],
    ids=["read", "a refused key", "a server error", "unreadable"],
)
def test_neither_the_key_nor_the_file_nor_its_words_are_written_down(
    scans: Callable[..., Harness], respond: Callable[[], Any], caplog: pytest.LogCaptureFixture
) -> None:
    content = png() + b"CANARYFILE"
    requests: list[httpx.Request] = []

    def answered(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return respond()

    mistral = answering(answered, api_key=KEY)
    h = scans(mistral, ocr_mode="sandbox", ocr_api_key=KEY)
    alice = h.login("user_alice")
    with caplog.at_level(logging.DEBUG):
        put_file(h, alice, name="photo.png", media_type="image/png", content=content)
    written = "\n".join(
        json.dumps({k: str(v) for k, v in record.__dict__.items()})
        + ("".join(traceback.format_exception(record.exc_info[1])) if record.exc_info else "")
        for record in caplog.records
    )
    assert requests  # it was asked, so there was something to write down
    for secret in (KEY, "CANARY", base64.b64encode(content).decode()):
        assert secret not in written

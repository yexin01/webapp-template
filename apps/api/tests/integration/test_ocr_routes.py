"""Reading scans over HTTP and from another module: who may ask what was used and what is left, what a setting shows,
and the diagnostics check (OCR-04, OCR-06). The recognizer is the mock or a fake: no provider is called here."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import anyio
import httpx
import pytest

from app.kernel.errors import ProviderRejectedError
from app.kernel.infrastructure.db import WORKER_ROLE
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.ocr.api import Recognition, ScanLimitError
from app.modules.ocr.probe import probe_picture
from tests.conftest import Harness
from tests.ocr_pictures import png
from tests.waiter_places import waiting_for_a_connection

pytestmark = pytest.mark.db

OCR = "/api/v1/ocr"
ACME = "org_acme"
ORG_OCR = f"/api/v1/orgs/{ACME}/ocr"
OPERATORS = {"diagnostics_operator_ids": "user_ops"}
SANDBOX = {**OPERATORS, "ocr_mode": "sandbox", "ocr_api_key": "test-key-not-real"}


class Reader:
    """A fake recognizer that reads ``words`` on every page, or raises ``error``."""

    name, model = "fake", "fake-model"
    max_document_bytes, max_document_pages = 50_000_000, 1_000

    def __init__(self, words: str = "SCAN", error: Exception | None = None) -> None:
        self.words, self.error = words, error
        self.sent: list[bytes] = []

    def recognize(self, data: bytes, media_type: str, max_pages: int) -> Recognition:
        self.sent.append(data)
        if self.error is not None:
            raise self.error
        return Recognition((self.words,) * max_pages, pages_billed=max_pages)

    def close(self) -> None:
        pass


def status(h: Harness, headers: dict[str, str], path: str = OCR) -> dict[str, Any]:
    response = h.client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_status_says_what_a_day_allows_and_what_is_left(make_harness: Callable[..., Harness]) -> None:
    h = make_harness({"ocr_mode": "mock"})
    alice = h.login("user_alice")
    assert status(h, alice) == {
        "enabled": True,
        "mode": "mock",
        "pages_used_today": 0,
        "pages_per_day": 100,
        "pages_left_today": 100,
        "max_pages_per_file": 50,
    }


def test_another_module_reads_through_the_service_and_its_pages_count(make_harness: Callable[..., Harness]) -> None:
    """OCR-04: ``OcrService.recognize``, for a person and in an organization; the pages are the person's own."""
    reader = Reader("words")
    h = make_harness({"ocr_mode": "mock", "ocr_pages_global_per_day": 60}, text_recognizer=reader)
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    alice, bob = h.login("user_alice"), h.login("user_bob")
    assert h.client.get(ORG_OCR, headers=alice).status_code == 200
    reading = h.container.ocr.service.recognize(h.context("user_alice", ACME), png())
    assert reading == Recognition(("words",), 1)
    assert status(h, alice)["pages_used_today"] == status(h, alice, ORG_OCR)["pages_used_today"] == 1
    bobs = status(h, bob)
    assert (bobs["pages_used_today"], bobs["pages_left_today"]) == (0, 59)  # everyone's day is the lower bound


def test_a_day_used_up_is_refused_before_the_recognizer(make_harness: Callable[..., Harness]) -> None:
    reader = Reader()
    h = make_harness(
        {"ocr_mode": "mock", "ocr_max_pages_per_file": 1, "ocr_pages_per_user_per_day": 1}, text_recognizer=reader
    )
    alice = h.login("user_alice")
    status(h, alice)
    h.container.ocr.service.recognize(h.context("user_alice"), png())
    with pytest.raises(ScanLimitError):
        h.container.ocr.service.recognize(h.context("user_alice"), png())
    assert len(reader.sent) == 1
    assert status(h, alice)["pages_left_today"] == 0


def test_with_reading_off_the_status_says_so(make_harness: Callable[..., Harness]) -> None:
    h = make_harness()  # OCR_MODE=disabled
    answered = status(h, h.login("user_alice"))
    assert (answered["enabled"], answered["mode"]) == (False, "disabled")


@pytest.mark.parametrize("path", [OCR, ORG_OCR])
def test_the_status_needs_a_signed_in_caller(harness: Harness, path: str) -> None:
    assert harness.client.get(path).status_code == 401


def test_a_stranger_to_an_organization_finds_no_status_of_it(make_harness: Callable[..., Harness]) -> None:
    h = make_harness()
    h.directory.set("user_bob", [])
    assert h.client.get(ORG_OCR, headers=h.login("user_bob")).status_code == 404


# -- The diagnostics check and the integrations page (OCR-06) ---------------------------------------------------------


def check(h: Harness) -> dict[str, Any]:
    return h.client.post("/api/v1/diagnostics/integrations/ocr/check", headers=h.login("user_ops")).json()


def test_the_diagnostics_check_reads_one_picture_of_one_word(make_harness: Callable[..., Harness]) -> None:
    reader = Reader("**SCAN**")
    h = make_harness(SANDBOX, text_recognizer=reader)
    result = check(h)
    assert result["outcome"] == "passed"
    assert "it read its word" in result["summary"]
    assert "counts against the pages of the day" in result["summary"]
    assert reader.sent == [probe_picture()]
    assert status(h, h.login("user_ops"))["pages_used_today"] == 1


def test_the_diagnostics_check_says_when_another_word_came_back(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(SANDBOX, text_recognizer=Reader("SEAN"))
    result = check(h)
    assert result["outcome"] == "passed"
    assert "did not read its word" in result["summary"]
    assert "OCR_MODEL" in result["summary"]


def test_the_diagnostics_check_of_the_mock_is_skipped_and_calls_nothing(make_harness: Callable[..., Harness]) -> None:
    reader = Reader()
    h = make_harness({**OPERATORS, "ocr_mode": "mock"}, text_recognizer=reader)
    assert check(h)["outcome"] == "skipped"
    assert reader.sent == []


def test_a_refused_key_fails_the_diagnostics_check_with_its_code(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(SANDBOX, text_recognizer=Reader(error=ProviderRejectedError()))
    result = check(h)
    assert (result["outcome"], result["error_code"]) == ("failed", "not_configured")


def test_the_integrations_page_names_the_provider_the_limits_and_no_secret(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness(SANDBOX, text_recognizer=Reader())
    listed = h.client.get("/api/v1/diagnostics/integrations", headers=h.login("user_ops"))
    assert listed.status_code == 200
    [ocr] = [entry for entry in listed.json()["integrations"] if entry["key"] == "ocr"]
    assert (ocr["name"], ocr["mode"]) == ("Reading scans", "sandbox")
    assert ocr["details"] == [
        "Provider: mistral",
        "Model: mistral-ocr-latest",
        "Limits: 50 pages a file, 100 pages a day per user, 1000 pages a day overall",
    ]
    assert "test-key-not-real" not in listed.text


def test_a_burst_of_reads_waits_at_its_gate_and_none_is_refused(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The status reads its counters on worker connections, so each request with a thread waits for one of those.
    More at once than there are places to wait must queue on the event loop, not be refused (ARCH-08)."""
    h = make_harness({"ocr_mode": "mock", "database_connect_timeout_seconds": 30})  # only ends a broken test
    alice = h.login("user_alice")
    assert h.client.get(OCR, headers=alice).status_code == 200  # the user is known from here
    database = h.container.kernel.database
    burst = 3 * database.role_waiters_limits[WORKER_ROLE]

    gates: list[anyio.Semaphore] = []
    semaphore = anyio.Semaphore

    def recorded(initial_value: int) -> anyio.Semaphore:
        gates.append(semaphore(initial_value))
        return gates[-1]

    monkeypatch.setattr(anyio, "Semaphore", recorded)
    pool = database._pool(WORKER_ROLE)
    held = [pool.getconn() for _ in range(pool.max_size)]
    answered: list[int] = []

    async def together() -> None:
        transport = httpx.ASGITransport(app=h.client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def ask() -> None:
                answered.append((await client.get(OCR, headers=alice)).status_code)

            with anyio.fail_after(60):  # only ends a broken test
                async with anyio.create_task_group() as group:
                    for _ in range(burst):
                        group.start_soon(ask)
                    # Each request is answered, waits for a connection, or waits for its turn.
                    queued = lambda: sum(gate.statistics().tasks_waiting for gate in gates)  # noqa: E731
                    while len(answered) + waiting_for_a_connection(database) + queued() < burst:
                        await anyio.sleep(0.01)
                    while held:
                        pool.putconn(held.pop())

    try:
        anyio.run(together)
    finally:
        while held:
            pool.putconn(held.pop())
    assert answered == [200] * burst

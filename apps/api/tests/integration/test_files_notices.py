"""A file that cannot be read tells the person who uploaded it (NTF-02, FILE-06): who is told, in which words, and that a
file that is read, deleted or nobody's tells no one. The port is stood in for, so this holds in an app without the
notifications pack too; what is stored for a user is ``test_files_notifications.py``'s."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from app.kernel.errors import DependencyUnavailableError
from app.kernel.events import DomainEvent
from app.kernel.infrastructure.db import PgTx
from app.kernel.notices import Notice
from app.kernel.tenancy import Role
from app.modules.files.adapters.local import LocalFileStore
from app.modules.files.api import FileFailed
from app.modules.files.ports import ObjectMissingError
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.files_documents import pdf
from tests.integration.test_files_api import (
    ACME,
    CRON_SECRET,
    FILES,
    ORG_FILES,
    events,
    put_file,
    run_job,
    status_of,
)

pytestmark = pytest.mark.db


class Told:
    """The notifier's port: what the module said, in the order it said it."""

    def __init__(self) -> None:
        self.notices: list[Notice] = []

    def notify(self, notice: Notice) -> None:
        self.notices.append(notice)


@pytest.fixture(name="told")
def told_fixture() -> Told:
    return Told()


@pytest.fixture(name="new_harness")
def new_harness_fixture(make_harness: Callable[..., Harness], tmp_path: Path, told: Told) -> Callable[..., Harness]:
    def factory(**settings_overrides: Any) -> Harness:
        settings = {
            "cron_secret": CRON_SECRET,
            "files_local_dir": str(tmp_path / "store"),
            "job_min_spacing_seconds": 0,  # tests run the sweep again at once
        }
        h = make_harness(settings_overrides={**settings, **settings_overrides}, notifier=told)
        h.clock.current = datetime.now(UTC)  # the database reads real time, and addresses are compared with both
        return h

    return factory


@pytest.fixture(name="h")
def h_fixture(new_harness: Callable[..., Harness]) -> Harness:
    return new_harness()


def user_of(h: Harness, external_user_id: str) -> UUID:
    return h.context(external_user_id).user_id


def failures(h: Harness) -> list[tuple[UUID, str]]:
    """The recorded ``files.file_failed`` events: (event, file)."""
    rows = superuser_query(
        h.database_url,
        "SELECT id, payload->>'file_id' FROM app.outbox WHERE event_type = 'files.file_failed' ORDER BY occurred_at",
    )
    return [(row[0], row[1]) for row in rows]


def stall(h: Harness, monkeypatch: pytest.MonkeyPatch, headers: dict[str, str], base: str = FILES) -> str:
    """An upload whose processing died: its events are gone and it has not moved for days, so only the sweep acts."""

    def down(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise DependencyUnavailableError("down")

    monkeypatch.setattr(LocalFileStore, "read", down)
    file = put_file(h, headers, base=base)
    superuser_query(h.database_url, "DELETE FROM app.outbox")
    superuser_query(
        h.database_url, "UPDATE app.files SET completed_at = now() - interval '3 days', processing_at = NULL"
    )
    return file["id"]


# -- Who is told, and what --------------------------------------------------------------------------------------------


def test_an_unsupported_file_tells_its_uploader_the_reason_and_links_to_the_page(h: Harness, told: Told) -> None:
    alice = h.login("user_alice")

    file = put_file(h, alice, name="scan.pdf", media_type="application/pdf", content=pdf(["", ""]))

    [(event, file_id)] = failures(h)
    assert file_id == file["id"]
    assert [(n.user_id, n.org_id, n.kind, n.title, n.body, n.link, n.key) for n in told.notices] == [
        (
            user_of(h, "user_alice"),
            None,
            "files.file_failed",
            "A file could not be read",
            "scan.pdf: it holds no text (a scanned or empty document).",
            "/files",
            f"files.file_failed:{event}",
        )
    ]
    kinds = {kind.name: kind.label for kind in h.container.kernel.notice_kinds.all()}
    assert kinds["files.file_failed"] == "A file could not be read"


def test_a_file_that_cannot_be_read_for_a_failure_tells_too(
    h: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise ObjectMissingError()

    monkeypatch.setattr(LocalFileStore, "read", gone)
    alice = h.login("user_alice")

    put_file(h, alice)

    assert [n.body for n in told.notices] == ["plan.txt: its bytes are no longer in the store."]


def test_a_file_that_is_read_tells_nobody(h: Harness, told: Told) -> None:
    alice = h.login("user_alice")

    file = put_file(h, alice)

    assert status_of(h, alice, file["id"]) == ("ready", None)
    assert told.notices == []
    assert failures(h) == []


def test_an_organizations_file_tells_the_member_who_uploaded_it(h: Harness, told: Told) -> None:
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    alice, bob = h.login("user_alice"), h.login("user_bob")
    assert h.client.get(ORG_FILES, headers=alice).status_code == 200

    put_file(h, bob, base=ORG_FILES, name="scan.pdf", media_type="application/pdf", content=pdf([""]))

    assert [(n.user_id, n.org_id) for n in told.notices] == [
        (user_of(h, "user_bob"), h.context("user_bob", ACME).org_id)
    ]


def test_a_reading_that_is_tried_again_tells_once_when_it_gives_up(
    new_harness: Callable[..., Harness], told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = new_harness(outbox_max_attempts=2)
    alice = h.login("user_alice")

    def down(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise DependencyUnavailableError("down")

    monkeypatch.setattr(LocalFileStore, "read", down)
    put_file(h, alice)
    assert (told.notices, failures(h)) == ([], [])

    h.clock.advance(seconds=3_600)
    run_job(h, "drain-outbox")

    assert [n.body for n in told.notices] == ["plan.txt: reading it failed."]


def test_where_no_child_can_be_started_the_uploader_is_told_at_the_last_attempt(
    new_harness: Callable[..., Harness], told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = new_harness(outbox_max_attempts=2)
    alice = h.login("user_alice")

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise OSError("fork not permitted")

    monkeypatch.setattr(subprocess, "run", refuse)
    put_file(h, alice)
    h.clock.advance(seconds=3_600)
    run_job(h, "drain-outbox")

    assert [n.body for n in told.notices] == ["plan.txt: reading it failed."]


def test_a_processing_the_sweep_marks_failed_tells_the_uploader(
    h: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = h.login("user_alice")
    file_id = stall(h, monkeypatch, alice)

    assert run_job(h, "sweep-files")["files_stalled"] == 1

    [(event, failed)] = failures(h)
    assert failed == file_id
    assert events(h, "files.file_failed") == [
        {"file_id": file_id, "user_id": str(user_of(h, "user_alice")), "org_id": None, "code": "processing_failed"}
    ]
    assert [(n.body, n.key) for n in told.notices] == [("plan.txt: reading it failed.", f"files.file_failed:{event}")]


# -- Who is not told --------------------------------------------------------------------------------------------------


def test_a_file_deleted_before_its_notice_is_told_of_nothing(
    h: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = h.login("user_alice")
    file_id = stall(h, monkeypatch, alice)
    h.container.files.service.sweep()  # outside a request: its events wait for a drain
    superuser_query(h.database_url, "DELETE FROM app.files WHERE id = %s", (file_id,))

    h.container.kernel.outbox.drain()

    assert len(failures(h)) == 1
    assert told.notices == []
    assert events_of(h) == [("processed", 1)]


def test_a_file_whose_uploaders_account_is_deleted_tells_nobody(
    h: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An organization's file outlives its uploader, and has nobody to tell."""
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    bob = h.login("user_bob")
    assert h.client.get(ORG_FILES, headers=bob).status_code == 200

    def down(store: LocalFileStore, key: str, *, limit: int) -> bytes:
        raise DependencyUnavailableError("down")

    monkeypatch.setattr(LocalFileStore, "read", down)
    put_file(h, bob, base=ORG_FILES)
    superuser_query(h.database_url, "DELETE FROM app.outbox")
    superuser_query(
        h.database_url, "UPDATE app.files SET completed_at = now() - interval '3 days', processing_at = NULL"
    )
    superuser_query(h.database_url, "DELETE FROM app.users WHERE clerk_user_id = 'user_bob'")

    h.container.files.service.sweep()
    h.container.kernel.outbox.drain()

    assert events(h, "files.file_failed")[0]["user_id"] is None
    assert told.notices == []
    assert events_of(h) == [("processed", 1)]


def test_a_file_deleted_with_its_account_tells_nobody_and_raises_nothing(
    h: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = h.login("user_alice")
    stall(h, monkeypatch, alice)
    h.container.files.service.sweep()
    superuser_query(h.database_url, "DELETE FROM app.users WHERE clerk_user_id = 'user_alice'")

    h.container.kernel.outbox.drain()

    assert told.notices == []
    assert events_of(h) == [("processed", 1)]


def events_of(h: Harness) -> list[tuple[str, int]]:
    rows = superuser_query(
        h.database_url, "SELECT status, attempts FROM app.outbox WHERE event_type = 'files.file_failed'"
    )
    return [(row[0], row[1]) for row in rows]


def test_the_notice_handler_run_twice_uses_one_key(h: Harness, told: Told) -> None:
    alice = h.login("user_alice")
    put_file(h, alice, name="scan.pdf", media_type="application/pdf", content=pdf([""]))
    superuser_query(
        h.database_url,
        "UPDATE app.outbox SET status = 'pending', attempts = 0, available_at = now() - interval '1 minute', "
        "processed_at = NULL WHERE event_type = 'files.file_failed'",
    )

    run_job(h, "drain-outbox")

    assert len(told.notices) == 2
    assert len({n.key for n in told.notices}) == 1  # the port stores the same key once (NTF-02)


# -- Names ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stored_name", "shown"),
    [
        pytest.param("n" * 255, "n" * 199 + "…", id="longer than the notice has room for"),
        pytest.param("invoice\u202efdp.exe", "invoicefdp.exe", id="with a character that reorders text"),
        pytest.param("two\nlines.txt", "two lines.txt", id="on two lines"),
    ],
)
def test_a_name_is_shown_on_one_line_without_hidden_characters_and_leaves_room_for_the_reason(
    h: Harness, told: Told, monkeypatch: pytest.MonkeyPatch, stored_name: str, shown: str
) -> None:
    """An upload refuses such a name; this is what a row that holds one is told with."""
    alice = h.login("user_alice")
    file_id = stall(h, monkeypatch, alice)
    superuser_query(h.database_url, "UPDATE app.files SET name = %s WHERE id = %s", (stored_name, file_id))

    run_job(h, "sweep-files")

    assert [n.body for n in told.notices] == [f"{shown}: reading it failed."]


# -- One transaction --------------------------------------------------------------------------------------------------


def refuse_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """No ``FileFailed`` can be recorded, as when the database stops between the two writes."""
    recording = PgTx.record

    def refused(tx: PgTx[Any], event: DomainEvent) -> None:
        if isinstance(event, FileFailed):
            raise RuntimeError("no event can be recorded")
        recording(tx, event)

    monkeypatch.setattr(PgTx, "record", refused)


def test_a_file_is_not_marked_as_unreadable_without_its_event(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    refuse_failures(monkeypatch)

    put_file(h, h.login("user_alice"), name="scan.pdf", media_type="application/pdf", content=pdf([""]))

    assert superuser_query(h.database_url, "SELECT status, code FROM app.files") == [("processing", None)]
    assert failures(h) == []


def test_the_sweep_marks_a_stalled_file_and_records_its_event_in_one_transaction(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash between the two would lose the telling, or tell of what did not happen."""
    stall(h, monkeypatch, h.login("user_alice"))
    with monkeypatch.context() as refusing:
        refuse_failures(refusing)
        with pytest.raises(RuntimeError, match="no event can be recorded"):
            h.container.files.service.sweep()
    assert superuser_query(h.database_url, "SELECT status, code FROM app.files") == [("processing", None)]

    h.container.files.service.sweep()

    # The row and its event carry one transaction's number: neither was committed on its own.
    assert superuser_query(
        h.database_url,
        "SELECT f.xmin = o.xmin FROM app.files f, app.outbox o WHERE o.event_type = 'files.file_failed'",
    ) == [(True,)]

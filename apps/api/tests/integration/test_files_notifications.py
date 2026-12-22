"""A file's notice as its user finds it (NTF-01, NTF-02): who sees it, and who is told nothing. It needs the
notifications pack's table and adapter beside the files pack, so it goes when either does."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.conftest import Harness, superuser_query
from tests.files_documents import pdf
from tests.integration.test_files_api import (  # noqa: F401 - the fixtures of the files API
    ACME,
    ORG_FILES,
    acme_fixture,
    alice_fixture,
    h_fixture,
    new_harness_fixture,
    put_file,
)
from tests.integration.test_files_notices import stall

pytestmark = pytest.mark.db

API = "/api/v1/notifications"


def scan(h: Harness, headers: dict[str, str], base: str = "/api/v1/files") -> str:
    """A scanned PDF: there is no text to read, so it ends as unsupported at once."""
    return put_file(h, headers, base=base, name="scan.pdf", media_type="application/pdf", content=pdf([""]))["id"]


def found(h: Harness, headers: dict[str, str]) -> list[dict[str, Any]]:
    response = h.client.get(API, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def stored_notifications(h: Harness) -> int:
    return superuser_query(h.database_url, "SELECT count(*) FROM app.notifications")[0][0]


def told_events(h: Harness) -> list[tuple[str, int]]:
    rows = superuser_query(
        h.database_url, "SELECT status, attempts FROM app.outbox WHERE event_type = 'files.file_failed'"
    )
    return [(row[0], row[1]) for row in rows]


def test_the_uploader_finds_the_notice_and_nobody_else_does(h: Harness, acme: dict[str, dict[str, str]]) -> None:
    scan(h, acme["bob"], base=ORG_FILES)

    assert [(n["kind"], n["title"], n["body"], n["link"], n["org_id"]) for n in found(h, acme["bob"])] == [
        (
            "files.file_failed",
            "A file could not be read",
            "scan.pdf: it holds no text (a scanned or empty document).",
            "/files",
            ACME,
        )
    ]
    assert found(h, acme["alice"]) == []  # the organization's administrator, who did not upload it
    assert found(h, acme["carol"]) == []  # a member of another organization


def test_a_user_turns_the_kind_off(h: Harness, alice: dict[str, str]) -> None:
    preferences = h.client.get(f"{API}/preferences", headers=alice).json()["items"]
    assert {"kind": "files.file_failed", "label": "A file could not be read", "enabled": True} in preferences
    off = h.client.put(f"{API}/preferences/files.file_failed", json={"enabled": False}, headers=alice)
    assert off.status_code == 200

    scan(h, alice)

    assert found(h, alice) == []
    assert told_events(h) == [("processed", 1)]


def test_the_notice_run_twice_is_one_notification(h: Harness, alice: dict[str, str]) -> None:
    scan(h, alice)
    superuser_query(
        h.database_url,
        "UPDATE app.outbox SET status = 'pending', attempts = 0, available_at = now() - interval '1 minute', "
        "processed_at = NULL WHERE event_type = 'files.file_failed'",
    )

    h.container.kernel.outbox.drain()

    assert told_events(h) == [("processed", 1)]
    assert stored_notifications(h) == 1


@pytest.mark.parametrize(
    "gone",
    [
        pytest.param(
            "DELETE FROM app.organization_memberships WHERE user_id = "
            "(SELECT id FROM app.users WHERE clerk_user_id = 'user_bob')",
            id="left the organization",
        ),
        pytest.param("UPDATE app.users SET deleted_at = now() WHERE clerk_user_id = 'user_bob'", id="account deleted"),
    ],
)
def test_an_uploader_who_is_no_longer_there_is_told_nothing_and_nothing_fails(
    h: Harness, acme: dict[str, dict[str, str]], monkeypatch: pytest.MonkeyPatch, gone: str
) -> None:
    """An organization's file outlives its uploader's membership: the event is handled, and nobody is told."""
    stall(h, monkeypatch, acme["bob"], base=ORG_FILES)
    superuser_query(h.database_url, gone)

    h.container.files.service.sweep()
    h.container.kernel.outbox.drain()

    assert told_events(h) == [("processed", 1)]
    assert stored_notifications(h) == 0


def test_the_files_notice_kind_is_declared_once(make_harness: Callable[..., Harness]) -> None:
    kinds = [kind.name for kind in make_harness().container.kernel.notice_kinds.all()]
    assert kinds.count("files.file_failed") == 1

"""A document's notice as its user finds it (NTF-01, NTF-02): who sees it, and who is told nothing. It needs the
notifications pack's table and adapter beside the rag pack, so it goes when either does."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from app.kernel.errors import DependencyUnavailableError
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.rag_helpers import Embedder, add_text, added, drain

pytestmark = pytest.mark.db

API = "/api/v1/notifications"
ACME = "org_acme"
REFUNDS = "Refunds are paid within fourteen days."


@pytest.fixture(name="h")
def h_fixture(make_harness: Callable[..., Harness]) -> Harness:
    """Alice administers Acme and Bob is a member of it; Carol administers another organization."""
    h = make_harness(embedding_model=Embedder())
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    h.directory.set("user_carol", [ExternalMembership("org_other", Role.ADMIN)])
    return h


def found(h: Harness, user: str) -> list[dict[str, Any]]:
    response = h.client.get(API, headers=h.login(user))
    assert response.status_code == 200, response.text
    return response.json()["items"]


def stored(h: Harness) -> int:
    return superuser_query(h.database_url, "SELECT count(*) FROM app.notifications")[0][0]


def test_the_member_who_added_it_finds_the_notice_and_nobody_else_does(h: Harness) -> None:
    for user in ("user_alice", "user_carol"):
        h.context(user)

    added(add_text(h, "user_bob", "Ours", REFUNDS, org=ACME))
    drain(h)

    assert [(n["kind"], n["title"], n["body"], n["link"], n["org_id"]) for n in found(h, "user_bob")] == [
        ("rag.document_ready", "A document can be searched", "Ours", "/knowledge", ACME)
    ]
    assert found(h, "user_alice") == []  # the organization's administrator, who did not add it
    assert found(h, "user_carol") == []  # a member of another organization


def test_both_kinds_can_be_turned_off_and_one_turned_off_stores_nothing(h: Harness) -> None:
    headers = h.login("user_alice")
    preferences = h.client.get(f"{API}/preferences", headers=headers).json()["items"]
    kinds = {p["kind"]: p["label"] for p in preferences if p["kind"].startswith("rag.")}
    assert kinds == {
        "rag.document_ready": "A document can be searched",
        "rag.document_failed": "A document could not be added",
    }
    off = h.client.put(f"{API}/preferences/rag.document_ready", json={"enabled": False}, headers=headers)
    assert off.status_code == 200

    added(add_text(h, "user_alice", "Mine", REFUNDS))
    drain(h)

    assert found(h, "user_alice") == []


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
def test_whoever_asked_and_is_no_longer_there_is_told_nothing_and_nothing_fails(
    make_harness: Callable[..., Harness], gone: str
) -> None:
    """An organization's document outlives the membership of who added it: the event is handled, and nobody is told."""
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = make_harness(embedding_model=embedder)
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    added(add_text(h, "user_bob", "Ours", REFUNDS, org=ACME))
    superuser_query(h.database_url, "UPDATE app.rag_documents SET updated_at = now() - interval '73 hours'")
    h.container.kernel.jobs.get("reindex-knowledge").run()  # outside a request: its event waits for a pass
    superuser_query(h.database_url, gone)

    drain(h)

    assert superuser_query(
        h.database_url, "SELECT status, attempts FROM app.outbox WHERE event_type = 'rag.document_failed'"
    ) == [("processed", 1)]
    assert stored(h) == 0

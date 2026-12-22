"""The knowledge base as a customer's server learns of it (HOOK-02): ``knowledge.document_ready`` and
``knowledge.document_failed``, with the document's ID and, of a failure, its code, to the endpoints of whoever owns the
document. It needs the outgoing-webhooks pack beside the rag pack, so it goes when either does."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest

from app.kernel.errors import BudgetExceededError, DependencyUnavailableError, ProviderRejectedError
from app.kernel.infrastructure.config import REPO_ROOT
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.rag.domain import DocumentCode
from tests.conftest import Harness
from tests.integration import test_outgoing_webhooks as webhooks
from tests.integration.test_outgoing_webhooks import (
    IN_ACME,
    PERSONAL,
    SANDBOX,
    Receiver,
    register,
    secret_of,
    signed_by,
)
from tests.integration.test_rag_ingestion import Extractor
from tests.rag_helpers import Embedder, add_file, add_text, added, drain, upload

pytestmark = pytest.mark.db

receiver = webhooks.receiver  # the fixture: a customer's server on the loopback address
ACME = "org_acme"
CRON_SECRET = "cron-secret-test_only-0123456789abcdef0123"  # test-only value
JOBS = {"cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0}
EVENTS = ["knowledge.document_ready", "knowledge.document_failed"]
REFUNDS = "Refunds are paid within fourteen days."


@pytest.fixture(name="new_harness")
def new_harness_fixture(make_harness: Callable[..., Harness], receiver: Receiver) -> Callable[..., Harness]:
    """Alice administers Acme and Bob is a member of it."""

    def factory(model: Embedder | None = None, *, extractor: Extractor | None = None, **settings: Any) -> Harness:
        h = make_harness(
            {**SANDBOX, **JOBS, **settings},
            outgoing_webhook_http=receiver.http,
            embedding_model=model or Embedder(),
            **({} if extractor is None else {"file_extractor": extractor}),
        )
        h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
        h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
        return h

    return factory


def subscribe(h: Harness, receiver: Receiver) -> None:
    """Acme's endpoint is ``/acme``, Bob's own ``/bob``: both ask for both events."""
    for user, path, name in (("user_alice", IN_ACME, "acme"), ("user_bob", PERSONAL, "bob")):
        register(h, h.login(user), receiver.url.replace("/in", f"/{name}"), EVENTS, path=path)


def sent(receiver: Receiver, endpoint: str) -> list[tuple[str, dict[str, Any]]]:
    """What the endpoint was sent: each event's name and data."""
    bodies = [json.loads(seen.body) for seen in receiver.requests if seen.target == f"/{endpoint}"]
    return [(body["type"], body["data"]) for body in bodies]


def test_an_organizations_document_is_sent_to_its_endpoint_with_its_id_alone(
    new_harness: Callable[..., Harness], receiver: Receiver
) -> None:
    h = new_harness()
    subscribe(h, receiver)

    document_id = added(add_text(h, "user_bob", "Ours", REFUNDS, org=ACME))
    drain(h)

    assert sent(receiver, "acme") == [("knowledge.document_ready", {"document_id": document_id})]
    assert sent(receiver, "bob") == []  # the member's own endpoint: the document is the organization's
    [endpoint] = h.client.get(IN_ACME, headers=h.login("user_alice")).json()["items"]
    secret = secret_of(h, h.login("user_alice"), endpoint["id"], path=IN_ACME)
    assert all(signed_by(secret, seen) for seen in receiver.requests)


def test_a_users_own_document_that_fails_is_sent_to_their_endpoint_with_the_code(
    new_harness: Callable[..., Harness], receiver: Receiver
) -> None:
    embedder = Embedder()
    embedder.failures = {1: DependencyUnavailableError("down")}
    h = new_harness(embedder, outbox_max_attempts=1)
    subscribe(h, receiver)

    document_id = added(add_text(h, "user_bob", "Mine", REFUNDS))
    drain(h)

    assert sent(receiver, "bob") == [
        ("knowledge.document_failed", {"document_id": document_id, "code": "embedding_failed"})
    ]
    assert sent(receiver, "acme") == []


def test_a_round_that_is_put_off_sends_nothing_until_the_document_ends(
    new_harness: Callable[..., Harness], receiver: Receiver
) -> None:
    embedder = Embedder()
    embedder.failures = {1: BudgetExceededError(3600)}
    h = new_harness(embedder)
    subscribe(h, receiver)

    document_id = added(add_text(h, "user_bob", "Ours", REFUNDS, org=ACME))
    assert sent(receiver, "acme") == []
    drain(h)

    assert sent(receiver, "acme") == [("knowledge.document_ready", {"document_id": document_id})]


def test_embedding_a_document_again_sends_nothing_unless_it_fails(
    new_harness: Callable[..., Harness], receiver: Receiver
) -> None:
    h = new_harness()
    subscribe(h, receiver)
    document_id = added(add_text(h, "user_bob", "Ours", REFUNDS, org=ACME))
    drain(h)

    for name, failures in (("mock-embedding-2", {}), ("mock-embedding-3", {1: ProviderRejectedError("refused")})):
        model = Embedder(name)
        model.failures = failures
        h = new_harness(model)
        assert h.client.get(
            "/api/v1/jobs/reindex-knowledge", headers={"Authorization": f"Bearer {CRON_SECRET}"}
        ).json()["summary"] == {"reindexed": 1, "failed": 0}
        drain(h)

    assert sent(receiver, "acme") == [
        ("knowledge.document_ready", {"document_id": document_id}),  # the first time
        ("knowledge.document_failed", {"document_id": document_id, "code": "not_configured"}),
    ]


def test_a_document_whose_file_cannot_be_read_is_sent_at_once(
    new_harness: Callable[..., Harness], receiver: Receiver
) -> None:
    h = new_harness(extractor=Extractor(failures=2), outbox_max_attempts=2)
    subscribe(h, receiver)
    file_id = upload(h, "user_bob", "handbook.txt", REFUNDS.encode())
    document_id = added(add_file(h, "user_bob", file_id))
    assert sent(receiver, "bob") == []

    drain(h)  # the files module gives up on the file

    failed = {"document_id": document_id, "code": "file_unreadable"}
    assert sent(receiver, "bob") == [("knowledge.document_failed", failed)]


def test_what_the_knowledge_events_hold(new_harness: Callable[..., Harness]) -> None:
    offered = new_harness().container.outgoing_webhooks.service.offered

    assert {offer.name: offer.data for offer in offered if offer.name.startswith("knowledge.")} == {
        "knowledge.document_ready": ("document_id",),
        "knowledge.document_failed": ("document_id", "code"),
    }


def test_the_guide_lists_every_code_of_knowledge_document_failed() -> None:
    """A receiver is written from the guide, so its list is held to the codes there are."""
    assert REPO_ROOT is not None
    guide = (REPO_ROOT / "docs" / "features" / "outgoing-webhooks.md").read_text(encoding="utf-8")
    [line] = [line for line in guide.splitlines() if line.startswith("- `code` of `knowledge.document_failed`:")]
    listed = re.findall(r"`([a-z_]+)`", line.partition(":")[2])
    assert listed == [code.value for code in DocumentCode]

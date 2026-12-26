"""Files as a customer's server learns of them (HOOK-02): ``file.ready``, ``file.failed`` and ``file.deleted``, with the
file's ID and, of a failure, its code, to the endpoints of whoever owns the file. It needs the outgoing-webhooks pack
beside the files pack, so it goes when either does."""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest

from app.kernel.infrastructure.config import REPO_ROOT
from app.kernel.tenancy import Role
from app.modules.files.api import FileCode
from app.modules.identity.adapters.repository import PgIdentityRepository
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.files_documents import pdf
from tests.integration import test_outgoing_webhooks as webhooks
from tests.integration.test_files_api import (  # noqa: F401 - the fixtures of the files API
    ACME,
    FILES,
    ORG_FILES,
    new_harness_fixture,
    put_file,
    run_job,
)
from tests.integration.test_files_notices import stall
from tests.integration.test_outgoing_webhooks import (
    IN_ACME,
    PERSONAL,
    SANDBOX,
    Receiver,
    drain,
    register,
    secret_of,
    signed_by,
)

pytestmark = pytest.mark.db

receiver = webhooks.receiver  # the fixture: a customer's server on the loopback address
EVENTS = ["file.ready", "file.failed", "file.deleted"]


@pytest.fixture(name="h")
def h_fixture(new_harness: Callable[..., Harness], receiver: Receiver) -> Harness:
    """Alice administers Acme and Bob is a member of it. Acme's endpoint is ``/acme``, Alice's own ``/alice`` and Bob's
    ``/bob``: all three ask for every file event."""
    h = new_harness(SANDBOX, outgoing_webhook_http=receiver.http)
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    for user, path, name in (
        ("user_alice", IN_ACME, "acme"),
        ("user_alice", PERSONAL, "alice"),
        ("user_bob", PERSONAL, "bob"),
    ):
        register(h, h.login(user), receiver.url.replace("/in", f"/{name}"), EVENTS, path=path)
    return h


def sent(receiver: Receiver, endpoint: str) -> list[tuple[str, dict[str, Any]]]:
    """What the endpoint was sent: each event's name and data."""
    bodies = [json.loads(seen.body) for seen in receiver.requests if seen.target == f"/{endpoint}"]
    return [(body["type"], body["data"]) for body in bodies]


def test_an_organizations_file_is_sent_to_its_endpoints_with_its_id_alone(h: Harness, receiver: Receiver) -> None:
    file_id = put_file(h, h.login("user_bob"), base=ORG_FILES)["id"]
    drain(h)

    assert sent(receiver, "acme") == [("file.ready", {"file_id": file_id})]
    assert sent(receiver, "bob") == []  # the uploader's own endpoint: the file is the organization's
    assert sent(receiver, "alice") == []
    [endpoint] = h.client.get(IN_ACME, headers=h.login("user_alice")).json()["items"]
    secret = secret_of(h, h.login("user_alice"), endpoint["id"], path=IN_ACME)
    assert all(signed_by(secret, seen) for seen in receiver.requests)


def test_a_users_own_file_is_sent_to_their_own_endpoints_alone(h: Harness, receiver: Receiver) -> None:
    file_id = put_file(h, h.login("user_alice"), base=FILES)["id"]
    drain(h)

    assert sent(receiver, "alice") == [("file.ready", {"file_id": file_id})]
    assert sent(receiver, "acme") == []
    assert sent(receiver, "bob") == []


def test_a_file_that_cannot_be_read_is_sent_with_the_code(h: Harness, receiver: Receiver) -> None:
    scan = put_file(
        h, h.login("user_bob"), base=ORG_FILES, name="scan.pdf", media_type="application/pdf", content=pdf([""])
    )
    drain(h)

    assert sent(receiver, "acme") == [("file.failed", {"file_id": scan["id"], "code": "no_text"})]


def test_a_deleted_file_is_sent(h: Harness, receiver: Receiver) -> None:
    bob = h.login("user_bob")
    file_id = put_file(h, bob, base=ORG_FILES)["id"]

    assert h.client.delete(f"{ORG_FILES}/{file_id}", headers=bob).status_code == 204
    drain(h)

    assert ("file.deleted", {"file_id": file_id}) in sent(receiver, "acme")
    assert sent(receiver, "bob") == []


def test_an_organization_that_is_gone_is_told_of_no_file_and_nothing_raises(h: Harness, receiver: Receiver) -> None:
    """An organization's endpoints go with it, and its files with their rows, which records no event of its own. A file
    deleted just before, whose event is still waiting, finds no endpoint."""
    alice = h.login("user_alice")
    deleted = put_file(h, alice, base=ORG_FILES)["id"]
    put_file(h, alice, base=ORG_FILES, name="stays.txt")
    drain(h)
    before = len(receiver.requests)
    h.container.files.service.delete(h.context("user_alice", ACME), UUID(deleted), None)  # outside a request

    superuser_query(h.database_url, "DELETE FROM app.organizations WHERE clerk_org_id = %s", (ACME,))
    drain(h)
    assert run_job(h, "sweep-files")["objects_failed"] == 0

    assert len(receiver.requests) == before
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.files") == [(0,)]
    # The files' objects are deleted. What stays queued is where they were uploaded to, for when those addresses expire.
    queued = superuser_query(h.database_url, "SELECT object_key FROM app.file_deletions")
    assert all(key.startswith("staging/") for (key,) in queued)
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.outbox WHERE status <> 'processed'") == [(0,)]


def test_system_work_tells_an_organization_that_is_marked_deleted_nothing(
    h: Harness, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its endpoints and files stay, and a job goes on with them: nobody can act for it, so nothing leaves in its
    name."""
    stall(h, monkeypatch, h.login("user_alice"), base=ORG_FILES)
    # What the identity module does for Clerk's organization.deleted: a mark, and no membership left.
    with h.container.kernel.transactions(PgIdentityRepository).as_system() as t:
        t.repo.mark_org_deleted(ACME)

    assert run_job(h, "sweep-files")["files_stalled"] == 1
    drain(h)

    assert receiver.requests == []
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.webhook_deliveries") == [(0,)]


def test_what_the_file_events_hold(h: Harness) -> None:
    offered = h.container.outgoing_webhooks.service.offered

    assert {offer.name: offer.data for offer in offered if offer.name.startswith("file.")} == {
        "file.ready": ("file_id",),
        "file.failed": ("file_id", "code"),
        "file.deleted": ("file_id",),
    }


def test_the_guide_lists_every_code_of_file_failed() -> None:
    """A receiver is written from the guide, so its list is held to the codes there are."""
    assert REPO_ROOT is not None
    lines = (REPO_ROOT / "docs" / "features" / "outgoing-webhooks.md").read_text(encoding="utf-8").splitlines()
    [first] = [number for number, line in enumerate(lines) if line.startswith("- `code` of `file.failed`:")]
    bullet = [lines[first], *itertools.takewhile(lambda line: line.startswith("  "), lines[first + 1 :])]
    listed = re.findall(r"`([a-z_]+)`", " ".join(bullet).partition(":")[2])
    assert listed == [code.value for code in FileCode]

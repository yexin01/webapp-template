"""The packs as one product, the whole way once: a file is uploaded to an organization, read, added to its knowledge base
and embedded; the member who did it asks the assistant, which searches the knowledge base and answers from the passage;
the member finds the notice, the organization's endpoint is sent ``knowledge.document_ready``, signed, and the tokens are
counted to the member. A member of another organization finds none of it.

The mock providers alone, as an app runs on its first day: nothing here scripts what a model says. It needs the llm,
files, rag, assistant, notifications and outgoing-webhooks packs, so it goes when any of them does."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.integration import test_outgoing_webhooks as webhooks
from tests.integration.test_files_api import (  # noqa: F401 - the fixtures of the files API
    ACME,
    ORG_FILES,
    OTHER,
    new_harness_fixture,
    put_file,
)
from tests.integration.test_outgoing_webhooks import SANDBOX, Receiver, register, secret_of, signed_by
from tests.rag_helpers import add_file, added, search

pytestmark = pytest.mark.db

receiver = webhooks.receiver  # the fixture: a customer's server on the loopback address
FILE = b"Refunds are paid within fourteen days of the request."
QUESTION = "search the knowledge base: when are refunds paid?"  # the mock model calls the tool these words name
EVENT = "knowledge.document_ready"


def in_org(org: str, path: str) -> str:
    return f"/api/v1/orgs/{org}/{path}"


def read(h: Harness, user: str, path: str) -> Any:
    response = h.client.get(path, headers=h.login(user))
    assert response.status_code == 200, response.text
    return response.json()


def ask(h: Harness, user: str, org: str, question: str) -> tuple[str, list[dict[str, Any]]]:
    """A new conversation of the organization with one question: its ID, and the events the answer was streamed as."""
    conversations = in_org(org, "assistant/conversations")
    started = h.client.post(conversations, headers=h.login(user))
    assert started.status_code == 201, started.text
    conversation = started.json()["id"]
    body = {"id": str(uuid4()), "text": question}
    answered = h.client.post(f"{conversations}/{conversation}/messages", json=body, headers=h.login(user))
    assert answered.status_code == 200, answered.text
    blocks = answered.text.split("\n\n")
    return conversation, [json.loads(block.removeprefix("data: ")) for block in blocks if block.startswith("data: ")]


def said(events: list[dict[str, Any]]) -> str:
    return "".join(event["text"] for event in events if event["type"] == "text")


def drain(h: Harness) -> None:
    """What the requests left in the outbox. The clock stands still, so that "today" is one day at any hour this runs."""
    h.container.kernel.outbox.drain()


def tokens(h: Harness, user: str) -> dict[str, int]:
    """The user's model tokens of today, by the feature they are counted under."""
    usage = read(h, user, "/api/v1/llm/usage")
    return {feature["feature"]: feature["used"] for feature in usage["features"]}


def test_from_an_uploaded_file_to_an_answer_a_notice_and_a_webhook(
    new_harness: Callable[..., Harness], receiver: Receiver
) -> None:
    h = new_harness(SANDBOX, outgoing_webhook_http=receiver.http)
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    h.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    h.directory.set("user_carol", [ExternalMembership(OTHER, Role.ADMIN)])
    for user, org, name in (("user_alice", ACME, "acme"), ("user_carol", OTHER, "other")):
        url = receiver.url.replace("/in", f"/{name}")
        register(h, h.login(user), url, [EVENT], path=in_org(org, "webhook-endpoints"))

    # Uploaded to the organization by a member, read, added to the knowledge base and embedded.
    file_id = put_file(h, h.login("user_bob"), base=ORG_FILES, name="refunds.txt", content=FILE)["id"]
    document_id = added(add_file(h, "user_bob", file_id, org=ACME))
    drain(h)
    assert read(h, "user_bob", in_org(ACME, f"rag/documents/{document_id}"))["status"] == "ready"
    # Ingestion's own tokens, before anything searches: the assistant's search counts under "rag" too.
    assert tokens(h, "user_bob")["rag"] > 0

    # The assistant searches the knowledge base and answers from the passage.
    conversation, events = ask(h, "user_bob", ACME, QUESTION)
    assert [e["name"] for e in events if e["type"] == "tool_started"] == ["search_knowledge"]
    assert [e["ok"] for e in events if e["type"] == "tool_finished"] == [True]
    assert FILE.decode() in said(events)
    assert events[-1]["type"] == "completed"
    drain(h)

    # The member finds the notice.
    [notice] = read(h, "user_bob", "/api/v1/notifications")["items"]
    assert (notice["kind"], notice["body"], notice["link"], notice["org_id"]) == (
        "rag.document_ready",
        "refunds.txt",
        "/knowledge",
        ACME,
    )

    # The organization's endpoint was sent the event, once, signed; nothing went to the other organization's.
    [sent] = receiver.requests
    assert sent.target == "/acme"
    body = json.loads(sent.body)
    assert (body["type"], body["data"]) == (EVENT, {"document_id": document_id})
    [endpoint] = read(h, "user_alice", in_org(ACME, "webhook-endpoints"))["items"]
    secret = secret_of(h, h.login("user_alice"), endpoint["id"], path=in_org(ACME, "webhook-endpoints"))
    assert signed_by(secret, sent)

    # The tokens of the embedding, the search and the answer are counted to the member, in the organization.
    used = tokens(h, "user_bob")
    assert set(used) == {"rag", "assistant"}
    assert all(used.values())
    counted = superuser_query(
        h.database_url,
        "SELECT DISTINCT u.clerk_user_id, o.clerk_org_id FROM app.llm_usage l "
        "JOIN app.users u ON u.id = l.user_id LEFT JOIN app.organizations o ON o.id = l.org_id",
    )
    assert counted == [("user_bob", ACME)]

    # A member of another organization finds none of it.
    theirs = in_org(OTHER, "")
    assert read(h, "user_carol", f"{theirs}files")["items"] == []
    assert h.client.get(f"{theirs}files/{file_id}", headers=h.login("user_carol")).status_code == 404
    assert h.client.get(f"{ORG_FILES}/{file_id}", headers=h.login("user_carol")).status_code == 404
    assert search(h, "user_carol", "when are refunds paid?", org=OTHER).json()["passages"] == []
    assert search(h, "user_carol", "when are refunds paid?", org=ACME).status_code == 404
    assert read(h, "user_carol", f"{theirs}rag/documents")["items"] == []
    assert read(h, "user_carol", f"{theirs}assistant/conversations")["items"] == []
    for org in (OTHER, ACME):
        path = in_org(org, f"assistant/conversations/{conversation}/messages")
        assert h.client.get(path, headers=h.login("user_carol")).status_code == 404
    _, their_answer = ask(h, "user_carol", OTHER, QUESTION)
    assert [e["name"] for e in their_answer if e["type"] == "tool_started"] == ["search_knowledge"]
    assert "fourteen days" not in said(their_answer)
    assert read(h, "user_carol", "/api/v1/notifications")["items"] == []
    [other_endpoint] = read(h, "user_carol", f"{theirs}webhook-endpoints")["items"]
    deliveries = read(h, "user_carol", f"{theirs}webhook-endpoints/{other_endpoint['id']}/deliveries")
    assert deliveries["items"] == []
    assert [request.target for request in receiver.requests] == ["/acme"]

"""A knowledge base document as an agent's resource (AGT-09): its text as it was cut into passages, with the caller's
rights, cut where it is long, and not before the document is ready.

Evidence: mocked (access tokens, membership directory, embeddings), local (PostgreSQL).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.rag import service as rag_service
from tests.conftest import Harness, superuser_query
from tests.mcp_client import ORGS_SCOPE, AgentTokenTable, call, challenged_scopes, result_of
from tests.rag_helpers import add_text, added, drain, passages

pytestmark = pytest.mark.db

ALICE, BOB = "user_alice", "user_bob"
ACME = "org_acme"
READ = ("knowledge:read",)
NOT_FOUND = {"code": -32602, "message": "Resource not found."}
CUT_NOTE = "\n\n[The text is cut here: it is longer than this server returns.]"


@pytest.fixture
def agents() -> AgentTokenTable:
    return AgentTokenTable()


@pytest.fixture
def h(make_harness: Callable[..., Harness], agents: AgentTokenTable) -> Harness:
    return make_harness({"mcp_enabled": True}, agent_verifier=agents)


def add(h: Harness, user: str, title: str, text: str, org: str | None = None) -> str:
    document_id = added(add_text(h, user, title, text, org=org))
    drain(h)
    return document_id


def read(h: Harness, token: str, uri: str) -> httpx.Response:
    return call(h.client, token, "resources/read", {"uri": uri})


def text_of(response: httpx.Response) -> str:
    [found] = result_of(response)["contents"]
    assert found["mimeType"] == "text/plain"
    text: str = found["text"]
    return text


def listed(h: Harness, token: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = result_of(call(h.client, token, "resources/list"))["resources"]
    return entries


def paragraphs(count: int) -> str:
    """Text of ``count`` paragraphs of about 300 characters, none the same: several passages from ten on."""
    return "\n\n".join(f"Paragraph {n}: " + f"refunds are paid within {n} days. " * 9 for n in range(count)).strip()


def test_a_document_is_listed_and_read_as_it_was_cut(h: Harness, agents: AgentTokenTable) -> None:
    text = paragraphs(30)
    document_id = add(h, ALICE, "Refunds", text)
    assert len(passages(h, document_id)) > 3
    token = agents.issue(ALICE, scopes=READ)
    [entry] = listed(h, token)
    assert (entry["uri"], entry["name"], entry["mimeType"]) == (
        f"app://knowledge/{document_id}",
        "Refunds",
        "text/plain",
    )
    assert text_of(read(h, token, entry["uri"])) == text


def test_a_long_document_is_cut_and_says_so(h: Harness, agents: AgentTokenTable) -> None:
    text = paragraphs(500)
    assert 100_000 < len(text) < 200_000
    document_id = add(h, ALICE, "Long", text)
    token = agents.issue(ALICE, scopes=READ)
    response = read(h, token, f"app://knowledge/{document_id}")
    got = text_of(response)
    assert got.endswith(CUT_NOTE)
    assert text.startswith(got.removesuffix(CUT_NOTE))
    assert len(response.content) <= 64 * 1024 + 200  # the result is bounded; the envelope adds its id


def test_the_passages_read_are_bounded_and_the_rest_is_said(
    h: Harness, agents: AgentTokenTable, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rag_service.knowledge, "_PASSAGES_READ", 1)
    text = paragraphs(20)
    document_id = add(h, ALICE, "Two passages", text)
    [first, *more] = passages(h, document_id)
    assert more
    token = agents.issue(ALICE, scopes=READ)
    assert text_of(read(h, token, f"app://knowledge/{document_id}")) == first[1] + CUT_NOTE


def test_a_document_that_is_not_ready_says_so_and_gives_no_text(h: Harness, agents: AgentTokenTable) -> None:
    document_id = add(h, ALICE, "Broken", "Secret words of a failed document.")
    superuser_query(
        h.database_url,
        "UPDATE app.rag_documents SET status = 'failed', code = 'embedding_failed' WHERE id = %s",
        (document_id,),
    )
    token = agents.issue(ALICE, scopes=READ)
    assert [entry["name"] for entry in listed(h, token)] == ["Broken"]
    got = text_of(read(h, token, f"app://knowledge/{document_id}"))
    assert got == "[This document has no text to read: its status is failed.]"


def test_another_tenants_document_is_not_found(h: Harness, agents: AgentTokenTable) -> None:
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER)])
    mine = add(h, ALICE, "Mine", "My words.")
    shared = add(h, ALICE, "Shared", "Our words.", org=ACME)
    bobs = add(h, BOB, "Bob's", "Bob's words.")
    token = agents.issue(ALICE, scopes=(*READ, ORGS_SCOPE), orgs=(ACME,))
    assert [entry["uri"] for entry in listed(h, token)] == [
        f"app://knowledge/{mine}",
        f"app://orgs/{ACME}/knowledge/{shared}",
    ]
    assert text_of(read(h, token, f"app://orgs/{ACME}/knowledge/{shared}")) == "Our words."
    for uri in (
        f"app://knowledge/{bobs}",
        f"app://knowledge/{shared}",
        f"app://orgs/{ACME}/knowledge/{mine}",
        f"app://orgs/{ACME}/knowledge/{bobs}",
    ):
        response = read(h, token, uri)
        assert (response.status_code, response.json()["error"]) == (400, NOT_FOUND), uri
    ungranted = agents.issue(ALICE, scopes=(*READ, ORGS_SCOPE))
    response = read(h, ungranted, f"app://orgs/{ACME}/knowledge/{shared}")
    assert response.json()["error"] == NOT_FOUND


def test_without_the_scope_no_document_is_listed_or_read(h: Harness, agents: AgentTokenTable) -> None:
    document_id = add(h, ALICE, "Mine", "My words.")
    token = agents.issue(ALICE)  # project:read only
    assert listed(h, token) == []
    assert challenged_scopes(read(h, token, f"app://knowledge/{document_id}")) == "knowledge:read"

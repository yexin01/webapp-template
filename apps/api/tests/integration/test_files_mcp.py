"""A file's text as an agent's resource (AGT-09): its labelled parts in order, with the caller's rights, bounded,
and a status instead of text until it has been read.

Evidence: mocked (access tokens, membership directory), local (PostgreSQL, the local file store).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.mcp_client import ORGS_SCOPE, AgentTokenTable, call, challenged_scopes, result_of

pytestmark = pytest.mark.db

ALICE, BOB = "user_alice", "user_bob"
ACME = "org_acme"
READ = ("file:read",)
NOT_FOUND = {"code": -32602, "message": "Resource not found."}
CUT_NOTE = "\n\n[The text is cut here: it is longer than this server returns.]"


@pytest.fixture
def agents() -> AgentTokenTable:
    return AgentTokenTable()


@pytest.fixture
def h(make_harness: Callable[..., Harness], agents: AgentTokenTable) -> Harness:
    return make_harness({"mcp_enabled": True}, agent_verifier=agents)


def upload(h: Harness, user: str, name: str, content: bytes, *, org: str | None = None, complete: bool = True) -> str:
    """Upload a text file to the local store as the browser does, and complete it: its text is then read."""
    base = "/api/v1/files" if org is None else f"/api/v1/orgs/{org}/files"
    headers = h.login(user)
    body = {"name": name, "media_type": "text/plain", "size_bytes": len(content)}
    created = h.client.post(base, json=body, headers=headers).json()
    address = urlsplit(created["upload"]["url"])
    put = f"{address.path}?{address.query}"
    assert h.client.put(put, content=content, headers=created["upload"]["headers"]).status_code == 200
    file_id: str = created["file"]["id"]
    if complete:
        assert h.client.post(f"{base}/{file_id}/complete", headers=headers).status_code == 200
    return file_id


def with_parts(h: Harness, file_id: str, texts: list[str]) -> None:
    """Replace a ready file's parts, so that a test can have them exactly as long as it needs."""
    superuser_query(h.database_url, "DELETE FROM app.file_parts WHERE file_id = %s", (file_id,))
    for position, text in enumerate(texts, start=1):
        superuser_query(
            h.database_url,
            "INSERT INTO app.file_parts (file_id, position, label, text) VALUES (%s, %s, %s, %s)",
            (file_id, position, f"Page {position}", text),
        )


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


def test_a_file_is_listed_and_read_as_its_labelled_parts(h: Harness, agents: AgentTokenTable) -> None:
    file_id = upload(h, ALICE, "notes.txt", b"the first words")
    with_parts(h, file_id, ["the first words", "the second words"])
    token = agents.issue(ALICE, scopes=READ)
    [entry] = listed(h, token)
    assert (entry["uri"], entry["name"]) == (f"app://files/{file_id}", "notes.txt")
    assert text_of(read(h, token, entry["uri"])) == "Page 1\nthe first words\n\nPage 2\nthe second words"


@pytest.mark.parametrize(("parts", "cut"), [(60, False), (250, True)], ids=["two-pages", "past-the-pages-read"])
def test_the_parts_read_are_bounded(h: Harness, agents: AgentTokenTable, parts: int, cut: bool) -> None:
    file_id = upload(h, ALICE, "many.txt", b"x")
    with_parts(h, file_id, [f"part {n}" for n in range(1, parts + 1)])
    token = agents.issue(ALICE, scopes=READ)
    got = text_of(read(h, token, f"app://files/{file_id}"))
    assert got.endswith(CUT_NOTE) is cut
    assert f"part {min(parts, 200)}" in got
    assert f"part {min(parts, 200) + 1}" not in got


def test_a_long_file_is_cut_and_says_so(h: Harness, agents: AgentTokenTable) -> None:
    file_id = upload(h, ALICE, "long.txt", b"x")
    with_parts(h, file_id, ["a" * 40_000, "b" * 40_000, "c" * 40_000])
    token = agents.issue(ALICE, scopes=READ)
    response = read(h, token, f"app://files/{file_id}")
    got = text_of(response)
    assert got.startswith("Page 1\naaa")
    assert got.endswith(CUT_NOTE)
    assert len(response.content) <= 64 * 1024 + 200  # the result is bounded; the envelope adds its id


def test_a_file_that_has_not_been_read_says_its_status(h: Harness, agents: AgentTokenTable) -> None:
    pending = upload(h, ALICE, "pending.txt", b"not yet confirmed", complete=False)
    locked = upload(h, ALICE, "locked.txt", b"secret words of a locked file")
    superuser_query(
        h.database_url, "UPDATE app.files SET status = 'unsupported', code = 'encrypted' WHERE id = %s", (locked,)
    )
    token = agents.issue(ALICE, scopes=READ)
    assert [entry["name"] for entry in listed(h, token)] == ["locked.txt", "pending.txt"]
    for file_id, status in ((pending, "pending"), (locked, "unsupported")):
        got = text_of(read(h, token, f"app://files/{file_id}"))
        assert got == f"[This file has no text to read: its status is {status}.]"


def test_another_tenants_file_is_not_found(h: Harness, agents: AgentTokenTable) -> None:
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER)])
    mine = upload(h, ALICE, "mine.txt", b"mine")
    shared = upload(h, ALICE, "shared.txt", b"ours", org=ACME)
    bobs = upload(h, BOB, "bobs.txt", b"bob's")
    token = agents.issue(ALICE, scopes=(*READ, ORGS_SCOPE), orgs=(ACME,))
    assert [entry["uri"] for entry in listed(h, token)] == [f"app://files/{mine}", f"app://orgs/{ACME}/files/{shared}"]
    assert "ours" in text_of(read(h, token, f"app://orgs/{ACME}/files/{shared}"))
    for uri in (f"app://files/{bobs}", f"app://files/{shared}", f"app://orgs/{ACME}/files/{mine}"):
        response = read(h, token, uri)
        assert (response.status_code, response.json()["error"]) == (400, NOT_FOUND), uri


def test_without_the_scope_no_file_is_listed_or_read(h: Harness, agents: AgentTokenTable) -> None:
    file_id = upload(h, ALICE, "mine.txt", b"mine")
    token = agents.issue(ALICE)  # project:read only
    assert listed(h, token) == []
    assert challenged_scopes(read(h, token, f"app://files/{file_id}")) == "file:read"

"""The whole way through an app that keeps the assistant and the knowledge base: a text file is uploaded in the page's
three steps, read and added to the knowledge base, and the assistant, asked about it, answers from it and names it as
the document the answer came from (AST-10). For a person and for an organization, and nothing of it for anyone else.

The routes the web app calls, with the mock models and the local file store, as an app runs on its first day: nothing
here scripts what a model says, and no provider is called. It needs the llm, files, rag and assistant packs, so it goes
when any of them does."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness
from tests.integration.test_assistant_api import events_of, messages, post, start
from tests.rag_helpers import add_file, added, document, upload

pytestmark = pytest.mark.db

ALICE = "user_alice"
BOB = "user_bob"
ACME = "org_acme"
OTHER = "org_other"
NAME = "holiday-policy.txt"
SENTENCE = "Every employee gets twenty eight days of paid leave a year."
CONTENT = f"Holiday policy\n\n{SENTENCE}\n".encode()
# The mock model calls the tool these words name.
QUESTION = "Search the knowledge base: how many days of paid leave does an employee get?"


def members(harness: Harness) -> None:
    harness.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER)])
    harness.directory.set(BOB, [ExternalMembership(OTHER, Role.ADMIN)])


def in_the_knowledge_base(harness: Harness, org: str | None) -> None:
    """Alice uploads the file, its text is read, and she adds it to the knowledge base."""
    file_id = upload(harness, ALICE, NAME, CONTENT, org=org)
    files = "/api/v1/files" if org is None else f"/api/v1/orgs/{org}/files"
    headers = harness.login(ALICE)
    read = harness.client.get(f"{files}/{file_id}", headers=headers).json()
    assert (read["status"], read["code"]) == ("ready", None)
    assert SENTENCE in harness.client.get(f"{files}/{file_id}/text", headers=headers).json()["items"][0]["text"]

    document_id = added(add_file(harness, ALICE, file_id, org=org))
    ready = document(harness, ALICE, document_id, org=org)
    assert (ready["status"], ready["title"]) == ("ready", NAME)
    assert ready["passage_count"] >= 1


def asked(harness: Harness, user: str, org: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """A new conversation with the question: the events of the stream, and the answer as it is stored."""
    conversation = start(harness, user, org)
    events = events_of(post(harness, conversation, QUESTION, user, org))
    [_, stored] = messages(harness, conversation, user, org)
    assert [event["name"] for event in events if event["type"] == "tool_started"] == ["search_knowledge"]
    assert [event["ok"] for event in events if event["type"] == "tool_finished"] == [True]
    assert (events[-1]["type"], stored["status"]) == ("completed", "complete")
    return events, stored


def documents_of(events: list[dict[str, Any]], answer: dict[str, Any]) -> tuple[list[list[str]], list[list[str]]]:
    """The documents each tool call named, as the stream said them and as the answer keeps them."""
    streamed = [event["documents"] for event in events if event["type"] == "tool_finished"]
    return streamed, [part["documents"] for part in answer["parts"] if part["type"] == "tool"]


def text_of(message: dict[str, Any]) -> str:
    return "".join(part["text"] for part in message["parts"] if part["type"] == "text")


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_an_uploaded_text_file_is_indexed_and_the_assistant_answers_from_it_and_names_it(
    harness: Harness, caplog: pytest.LogCaptureFixture, org: str | None
) -> None:
    members(harness)
    with caplog.at_level(logging.DEBUG, logger="app"):
        in_the_knowledge_base(harness, org)
        events, answer = asked(harness, ALICE, org)

    # It looked in the knowledge base, answered with what it found, and says which document that was.
    assert f'"title":"{NAME}"' in text_of(answer)
    assert SENTENCE in text_of(answer)
    assert documents_of(events, answer) == ([[NAME]], [[NAME]])
    # Neither the file's name nor what it says is in a log line (FILE-09, AST-09).
    logged = "\n".join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    assert "assistant_run_ended" in logged
    assert NAME not in logged
    assert SENTENCE not in logged


@pytest.mark.parametrize(
    ("org", "asker", "asker_org"),
    [(None, BOB, None), (ACME, BOB, OTHER), (ACME, ALICE, None)],
    ids=["another-person", "another-organization", "outside-the-organization"],
)
def test_the_assistant_does_not_answer_from_a_document_that_is_not_the_askers(
    harness: Harness, org: str | None, asker: str, asker_org: str | None
) -> None:
    members(harness)
    in_the_knowledge_base(harness, org)

    events, answer = asked(harness, asker, asker_org)  # it searched, the asker's own

    assert NAME not in text_of(answer)
    assert SENTENCE not in text_of(answer)
    assert documents_of(events, answer) == ([[]], [[]])
